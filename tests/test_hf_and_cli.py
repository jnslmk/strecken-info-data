"""Tests for HuggingFace Hub sync and CLI subcommands."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

from huggingface_hub.utils import EntryNotFoundError

from strecken_info_data import cli
from strecken_info_data.client import (
    RevisionInfo,
    SnapshotResponse,
    StreckenInfoClient,
)
from strecken_info_data.hf import HuggingFaceStore

if TYPE_CHECKING:
    import pytest

    from strecken_info_data.config import DatasetName

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def test_hf_store_defaults_to_private_and_handles_missing_file(tmp_path: Path) -> None:
    """HuggingFaceStore creates private repos by default and handles 404 on download."""
    mock_api = MagicMock()
    mock_api.hf_hub_download.side_effect = EntryNotFoundError("not found")

    store = HuggingFaceStore(
        repo_id="alice/strecken-info-data",
        token="hf_test",  # noqa: S106
        api=mock_api,
    )
    dest = tmp_path / "stoerungen-2026-12.parquet"
    assert store.download_monthly_parquet("stoerungen", "2026-12", dest) is None

    dest.write_bytes(b"parquet")
    remote = store.upload_monthly_parquet("stoerungen", "2026-12", dest)
    assert remote == "monthly_processed_data/stoerungen-2026-12.parquet"
    mock_api.create_repo.assert_called_once_with(
        repo_id="alice/strecken-info-data",
        repo_type="dataset",
        private=True,
        exist_ok=True,
    )
    mock_api.upload_file.assert_called_once()


def test_hf_store_warns_when_public(caplog: pytest.LogCaptureFixture) -> None:
    """Setting private=False logs a licensing warning."""
    mock_api = MagicMock()
    with caplog.at_level(logging.WARNING):
        HuggingFaceStore(
            repo_id="alice/strecken-info-data",
            token="hf_test",  # noqa: S106
            private=False,
            api=mock_api,
        )
    assert "no open-data license grant" in caplog.text


def test_cli_fetch_dry_run_and_compact(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CLI fetch --dry-run writes Parquet and raw JSON, and compact succeeds."""
    raw = json.loads(
        (FIXTURES_DIR / "stoerungen_sample.json").read_text(encoding="utf-8"),
    )
    ts = datetime(2026, 12, 23, 20, 0, 0, tzinfo=UTC)

    def fake_fetch_dataset(
        _self: StreckenInfoClient,
        dataset: DatasetName,
        *,
        rolling_hours: int | None = None,  # noqa: ARG001
    ) -> SnapshotResponse:
        assert dataset == "stoerungen"
        return SnapshotResponse(
            dataset="stoerungen",
            fetched_at=ts,
            revision_info=RevisionInfo(revision=4044236),
            records=raw,
        )

    monkeypatch.setattr(cli.StreckenInfoClient, "fetch_dataset", fake_fetch_dataset)

    out_dir = tmp_path / "monthly_processed_data"
    raw_dir = tmp_path / "raw"
    code = cli.main(
        [
            "fetch",
            "--dataset",
            "stoerungen",
            "--output-dir",
            str(out_dir),
            "--raw-dir",
            str(raw_dir),
            "--dry-run",
        ],
    )
    assert code == 0
    parquet_file = out_dir / "stoerungen-2026-12.parquet"
    assert parquet_file.exists()
    assert list(raw_dir.glob("stoerungen-*.json"))

    compact_code = cli.main(
        [
            "compact",
            "--dataset",
            "stoerungen",
            "--month",
            "2026-12",
            "--input-dir",
            str(out_dir),
            "--output-dir",
            str(out_dir),
        ],
    )
    assert compact_code == 0


def test_cli_fetch_fails_loudly_on_empty_stoerungen(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Zero stoerungen records return exit code 1 unless --allow-empty is set."""
    ts = datetime(2026, 12, 23, 20, 0, 0, tzinfo=UTC)

    def fake_empty(
        _self: StreckenInfoClient,
        dataset: DatasetName,
        *,
        rolling_hours: int | None = None,  # noqa: ARG001
    ) -> SnapshotResponse:
        return SnapshotResponse(
            dataset=dataset,
            fetched_at=ts,
            revision_info=RevisionInfo(revision=1),
            records=[],
        )

    monkeypatch.setattr(cli.StreckenInfoClient, "fetch_dataset", fake_empty)

    code_fail = cli.main(
        [
            "fetch",
            "--dataset",
            "stoerungen",
            "--output-dir",
            str(tmp_path),
            "--dry-run",
        ],
    )
    assert code_fail == 1

    code_ok = cli.main(
        [
            "fetch",
            "--dataset",
            "stoerungen",
            "--output-dir",
            str(tmp_path),
            "--dry-run",
            "--allow-empty",
        ],
    )
    assert code_ok == 0
