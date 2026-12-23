"""Parquet I/O, state-change deduplication, and monthly compaction."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import pyarrow as pa
import pyarrow.parquet as pq

from strecken_info_data.normalize import SCHEMAS

if TYPE_CHECKING:
    from datetime import datetime
    from pathlib import Path

    from strecken_info_data.config import DatasetName


@dataclass(frozen=True, slots=True)
class MergeStats:
    """Summary counters produced when merging a snapshot into a monthly table."""

    incoming_rows: int
    new_ids: int
    state_changes: int
    refreshed_rows: int
    total_rows: int


def monthly_parquet_filename(dataset: DatasetName, month: str) -> str:
    """Return the canonical monthly Parquet filename for a dataset and month."""
    return f"{dataset}-{month}.parquet"


def monthly_parquet_path(
    output_dir: Path,
    dataset: DatasetName,
    snapshot_at: datetime,
) -> Path:
    """Return the local output path for a dataset's monthly Parquet file."""
    month = snapshot_at.strftime("%Y-%m")
    return output_dir / monthly_parquet_filename(dataset, month)


def read_parquet_table(path: Path, dataset: DatasetName) -> pa.Table:
    """Read a Parquet file and cast it to the dataset's canonical schema."""
    table = pq.read_table(path)
    return table.cast(SCHEMAS[dataset])


def write_parquet_table(
    table: pa.Table,
    path: Path,
    *,
    compression_level: int = 9,
) -> Path:
    """Write a PyArrow table to a ZSTD-compressed Parquet file atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(f"{path.suffix}.tmp")
    pq.write_table(
        table,
        tmp_path,
        compression="zstd",
        compression_level=compression_level,
        use_dictionary=True,
        write_statistics=True,
    )
    tmp_path.replace(path)
    return path


def merge_snapshot_tables(
    dataset: DatasetName,
    existing: pa.Table | None,
    incoming: pa.Table,
) -> tuple[pa.Table, MergeStats]:
    """Merge an incoming snapshot table into an existing monthly table.

    Deduplication semantics:
    - Each row uniquely represents an `(id, state_hash)` version.
    - Re-observing the same `(id, state_hash)` updates `last_seen_at` and
      `snapshot_at` in place without adding duplicate rows.
    - Observing an existing `id` with a new `state_hash` preserves the earliest
      `first_seen_at` for that `id`, records `state_changed_at`, and appends the
      new state version row.
    - Rows are sorted deterministically by `(id, state_changed_at, state_hash)`.

    Args:
        dataset: Dataset name.
        existing: Existing monthly table, or `None` if starting fresh.
        incoming: Normalized table for the newly fetched snapshot.

    Returns:
        Tuple of `(merged_table, MergeStats)`.
    """
    schema = SCHEMAS[dataset]
    existing_rows: list[dict[str, Any]] = (
        existing.to_pylist() if existing is not None and existing.num_rows > 0 else []
    )
    incoming_rows: list[dict[str, Any]] = incoming.to_pylist()

    by_key: dict[tuple[str, str], dict[str, Any]] = {}
    earliest_seen_by_id: dict[str, datetime] = {}

    for row in existing_rows:
        rec_id = str(row["id"])
        state_hash = str(row["state_hash"])
        first_seen: datetime = row["first_seen_at"]
        if (
            rec_id not in earliest_seen_by_id
            or first_seen < earliest_seen_by_id[rec_id]
        ):
            earliest_seen_by_id[rec_id] = first_seen
        by_key[(rec_id, state_hash)] = row

    new_ids = 0
    state_changes = 0
    refreshed_rows = 0

    for row in incoming_rows:
        rec_id = str(row["id"])
        state_hash = str(row["state_hash"])
        key = (rec_id, state_hash)

        if key in by_key:
            current = by_key[key]
            current["first_seen_at"] = min(
                current["first_seen_at"],
                row["first_seen_at"],
            )
            current["last_seen_at"] = max(current["last_seen_at"], row["last_seen_at"])
            current["snapshot_at"] = max(current["snapshot_at"], row["snapshot_at"])
            if row["revision"] >= current["revision"]:
                current["revision"] = row["revision"]
                if row["datenstand"] is not None:
                    current["datenstand"] = row["datenstand"]
            refreshed_rows += 1
        elif rec_id in earliest_seen_by_id:
            earliest = min(earliest_seen_by_id[rec_id], row["first_seen_at"])
            earliest_seen_by_id[rec_id] = earliest
            merged_row = dict(row)
            merged_row["first_seen_at"] = earliest
            by_key[key] = merged_row
            state_changes += 1
        else:
            earliest_seen_by_id[rec_id] = row["first_seen_at"]
            by_key[key] = dict(row)
            new_ids += 1

    # Propagate earliest first_seen_at across all state versions of each id
    for row in by_key.values():
        row["first_seen_at"] = earliest_seen_by_id[str(row["id"])]

    sorted_rows = sorted(
        by_key.values(),
        key=lambda r: (str(r["id"]), r["state_changed_at"], str(r["state_hash"])),
    )

    merged_table = (
        pa.Table.from_pylist(sorted_rows, schema=schema)
        if sorted_rows
        else schema.empty_table()
    )
    stats = MergeStats(
        incoming_rows=len(incoming_rows),
        new_ids=new_ids,
        state_changes=state_changes,
        refreshed_rows=refreshed_rows,
        total_rows=merged_table.num_rows,
    )
    return merged_table, stats


def compact_parquet_files(
    dataset: DatasetName,
    input_paths: list[Path],
    output_path: Path,
) -> MergeStats:
    """Compact one or more Parquet files into a single deduplicated ZSTD file."""
    merged: pa.Table | None = None
    last_stats = MergeStats(0, 0, 0, 0, 0)
    for path in sorted(input_paths):
        table = read_parquet_table(path, dataset)
        merged, last_stats = merge_snapshot_tables(dataset, merged, table)

    final_table = merged if merged is not None else SCHEMAS[dataset].empty_table()
    write_parquet_table(final_table, output_path)
    return MergeStats(
        incoming_rows=last_stats.incoming_rows,
        new_ids=last_stats.new_ids,
        state_changes=last_stats.state_changes,
        refreshed_rows=last_stats.refreshed_rows,
        total_rows=final_table.num_rows,
    )
