"""Command-line interface for fetching, compacting, and uploading snapshots."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from strecken_info_data.client import StreckenInfoClient, StreckenInfoError
from strecken_info_data.config import (
    VALID_DATASETS,
    ArchiveConfig,
    DatasetName,
)
from strecken_info_data.hf import HuggingFaceStore
from strecken_info_data.normalize import normalize_records
from strecken_info_data.storage import (
    compact_parquet_files,
    merge_snapshot_tables,
    monthly_parquet_filename,
    monthly_parquet_path,
    read_parquet_table,
    write_parquet_table,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

logger = logging.getLogger(__name__)


def _build_parser() -> argparse.ArgumentParser:
    """Create the top-level argument parser."""
    parser = argparse.ArgumentParser(
        prog="strecken-info-data",
        description=(
            "Archive DB InfraGO strecken-info.de snapshots to monthly ZSTD Parquet "
            "datasets and optionally sync them to HuggingFace Hub."
        ),
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging verbosity (default: INFO).",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    fetch_cmd = subparsers.add_parser(
        "fetch",
        help="Fetch a snapshot, merge into monthly Parquet, and optionally upload.",
    )
    fetch_cmd.add_argument(
        "--dataset",
        required=True,
        choices=list(VALID_DATASETS),
        help="Target endpoint to archive.",
    )
    fetch_cmd.add_argument(
        "--rolling-hours",
        type=int,
        default=None,
        help="Override rolling look-ahead window in hours (zeitraum.stunden).",
    )
    fetch_cmd.add_argument(
        "--output-dir",
        type=Path,
        default=Path("monthly_processed_data"),
        help="Directory for monthly Parquet files.",
    )
    fetch_cmd.add_argument(
        "--raw-dir",
        type=Path,
        default=None,
        help="Optional directory to persist raw JSON snapshots for debugging/replay.",
    )
    fetch_cmd.add_argument(
        "--upload",
        action="store_true",
        help="Sync existing monthly Parquet from HuggingFace and upload merged result.",
    )
    fetch_cmd.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch and write locally without uploading to HuggingFace Hub.",
    )
    fetch_cmd.add_argument(
        "--hf-repo-id",
        default=None,
        help="HuggingFace dataset repo ID (defaults to HF_REPO_ID env var).",
    )
    fetch_cmd.add_argument(
        "--allow-empty",
        action="store_true",
        help=(
            "Do not fail when the API returns 0 records "
            "(always allowed for streckenruhen)."
        ),
    )

    compact_cmd = subparsers.add_parser(
        "compact",
        help="Re-compact one or more Parquet files into a single monthly Parquet.",
    )
    compact_cmd.add_argument(
        "--dataset",
        required=True,
        choices=list(VALID_DATASETS),
        help="Dataset schema to apply.",
    )
    compact_cmd.add_argument(
        "--month",
        required=True,
        help="Target month in YYYY-MM format.",
    )
    compact_cmd.add_argument(
        "--input-dir",
        type=Path,
        default=Path("monthly_processed_data"),
        help="Directory containing Parquet files matching <dataset>-<month>*.parquet.",
    )
    compact_cmd.add_argument(
        "--output-dir",
        type=Path,
        default=Path("monthly_processed_data"),
        help="Destination directory for the compacted monthly Parquet file.",
    )
    compact_cmd.add_argument(
        "--upload",
        action="store_true",
        help="Upload compacted Parquet file to HuggingFace Hub.",
    )
    compact_cmd.add_argument(
        "--hf-repo-id",
        default=None,
        help="HuggingFace dataset repo ID (defaults to HF_REPO_ID env var).",
    )

    return parser


def _create_hf_store(
    config: ArchiveConfig,
    repo_id_override: str | None,
) -> HuggingFaceStore:
    """Instantiate a HuggingFaceStore from CLI flags and environment variables."""
    repo_id = repo_id_override or config.hf_repo_id
    if not repo_id:
        msg = "HF_REPO_ID environment variable or --hf-repo-id is required for upload."
        raise ValueError(msg)
    if not config.hf_token:
        msg = "HF_TOKEN environment variable is required for HuggingFace upload."
        raise ValueError(msg)
    return HuggingFaceStore(
        repo_id=repo_id,
        token=config.hf_token,
        private=config.hf_private,
    )


def run_fetch(args: argparse.Namespace) -> int:
    """Execute the `fetch` subcommand."""
    dataset: DatasetName = args.dataset
    config = ArchiveConfig(output_dir=args.output_dir, raw_dir=args.raw_dir)
    do_upload = bool(args.upload) and not bool(args.dry_run)

    with StreckenInfoClient(config=config) as client:
        snapshot = client.fetch_dataset(
            dataset,
            rolling_hours=args.rolling_hours,
        )

    if (
        len(snapshot.records) == 0
        and not args.allow_empty
        and dataset != "streckenruhen"
    ):
        logger.error(
            "API returned 0 records for %s (rev %d). Failing loudly; pass "
            "--allow-empty to override.",
            dataset,
            snapshot.revision_info.revision,
        )
        return 1

    if config.raw_dir is not None:
        config.raw_dir.mkdir(parents=True, exist_ok=True)
        stamp = snapshot.fetched_at.strftime("%Y%m%dT%H%M%SZ")
        raw_path = config.raw_dir / f"{dataset}-{stamp}.json"
        raw_path.write_text(
            json.dumps(snapshot.records, ensure_ascii=False),
            encoding="utf-8",
        )
        logger.info("Saved raw snapshot to %s", raw_path)

    incoming = normalize_records(
        dataset,
        snapshot.records,
        snapshot_at=snapshot.fetched_at,
        revision=snapshot.revision_info.revision,
        datenstand=snapshot.revision_info.datenstand_for(dataset),
    )

    month = snapshot.fetched_at.strftime("%Y-%m")
    target_path = monthly_parquet_path(config.output_dir, dataset, snapshot.fetched_at)

    store: HuggingFaceStore | None = None
    if do_upload:
        store = _create_hf_store(config, args.hf_repo_id)
        store.download_monthly_parquet(dataset, month, target_path)

    existing = (
        read_parquet_table(target_path, dataset) if target_path.exists() else None
    )
    merged, stats = merge_snapshot_tables(dataset, existing, incoming)
    write_parquet_table(merged, target_path)

    logger.info(
        "Merged %s (%s): incoming=%d new_ids=%d state_changes=%d refreshed=%d "
        "total=%d -> %s (%d bytes)",
        dataset,
        month,
        stats.incoming_rows,
        stats.new_ids,
        stats.state_changes,
        stats.refreshed_rows,
        stats.total_rows,
        target_path,
        target_path.stat().st_size,
    )

    if store is not None:
        commit_msg = (
            f"chore({dataset}): archive rev {snapshot.revision_info.revision} "
            f"(+{stats.new_ids} new, ~{stats.state_changes} changed, "
            f"{stats.total_rows} total)"
        )
        store.upload_monthly_parquet(
            dataset,
            month,
            target_path,
            commit_message=commit_msg,
        )

    return 0


def run_compact(args: argparse.Namespace) -> int:
    """Execute the `compact` subcommand."""
    dataset: DatasetName = args.dataset
    month: str = args.month
    config = ArchiveConfig(output_dir=args.output_dir)
    target_path = args.output_dir / monthly_parquet_filename(dataset, month)

    store: HuggingFaceStore | None = None
    if args.upload:
        store = _create_hf_store(config, args.hf_repo_id)
        if not target_path.exists():
            store.download_monthly_parquet(dataset, month, target_path)

    pattern = f"{dataset}-{month}*.parquet"
    input_paths = sorted(args.input_dir.glob(pattern))
    if not input_paths:
        logger.error("No Parquet files matching %s in %s", pattern, args.input_dir)
        return 1

    stats = compact_parquet_files(dataset, input_paths, target_path)
    logger.info(
        "Compacted %d file(s) into %s (%d rows, %d bytes)",
        len(input_paths),
        target_path,
        stats.total_rows,
        target_path.stat().st_size,
    )

    if store is not None:
        commit_msg = f"chore({dataset}): compact {month} ({stats.total_rows} rows)"
        store.upload_monthly_parquet(
            dataset,
            month,
            target_path,
            commit_message=commit_msg,
        )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        if args.command == "fetch":
            return run_fetch(args)
        if args.command == "compact":
            return run_compact(args)
    except (StreckenInfoError, ValueError):
        logger.exception("Command failed")
        return 1
    return 0  # pragma: no cover


if __name__ == "__main__":
    sys.exit(main())
