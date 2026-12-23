"""Tests for Parquet ZSTD storage, deduplication, and monthly compaction."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from strecken_info_data.normalize import normalize_records
from strecken_info_data.storage import (
    compact_parquet_files,
    merge_snapshot_tables,
    monthly_parquet_path,
    read_parquet_table,
    write_parquet_table,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def test_merge_deduplicates_unchanged_and_tracks_state_changes(tmp_path: Path) -> None:
    """Identical snapshots refresh last_seen_at; mutations append a new state row."""
    raw = json.loads(
        (FIXTURES_DIR / "stoerungen_sample.json").read_text(encoding="utf-8"),
    )
    t1 = datetime(2026, 12, 23, 19, 0, 0, tzinfo=UTC)
    t2 = datetime(2026, 12, 23, 19, 30, 0, tzinfo=UTC)
    t3 = datetime(2026, 12, 23, 20, 0, 0, tzinfo=UTC)

    snap1 = normalize_records(
        "stoerungen", raw, snapshot_at=t1, revision=10, datenstand=None
    )
    merged1, stats1 = merge_snapshot_tables("stoerungen", None, snap1)
    assert stats1.new_ids == len(raw)
    assert stats1.total_rows == len(raw)

    # Re-ingest identical payload at t2: no new rows, last_seen_at advances
    snap2 = normalize_records(
        "stoerungen", raw, snapshot_at=t2, revision=11, datenstand=None
    )
    merged2, stats2 = merge_snapshot_tables("stoerungen", merged1, snap2)
    assert stats2.new_ids == 0
    assert stats2.state_changes == 0
    assert stats2.refreshed_rows == len(raw)
    assert stats2.total_rows == len(raw)

    rows2 = {r["id"]: r for r in merged2.to_pylist()}
    assert rows2["BZI_10290"]["first_seen_at"] == t1
    assert rows2["BZI_10290"]["last_seen_at"] == t2
    assert rows2["BZI_10290"]["state_changed_at"] == t1

    # Mutate one record at t3: preserves first_seen_at=t1, appends new state row
    mutated = [dict(item) for item in raw]
    mutated[0]["text"] = "Brücke wieder eingleisig befahrbar"
    snap3 = normalize_records(
        "stoerungen", mutated, snapshot_at=t3, revision=12, datenstand=None
    )
    merged3, stats3 = merge_snapshot_tables("stoerungen", merged2, snap3)
    assert stats3.state_changes == 1
    assert stats3.refreshed_rows == len(raw) - 1
    assert stats3.total_rows == len(raw) + 1

    versions = [r for r in merged3.to_pylist() if r["id"] == "BZI_10290"]
    assert len(versions) == 2
    assert versions[0]["first_seen_at"] == t1
    assert versions[1]["first_seen_at"] == t1
    assert versions[1]["state_changed_at"] == t3
    assert versions[1]["last_seen_at"] == t3

    # Verify ZSTD Parquet round-trip
    out_path = monthly_parquet_path(tmp_path, "stoerungen", t3)
    write_parquet_table(merged3, out_path)
    reloaded = read_parquet_table(out_path, "stoerungen")
    assert reloaded.num_rows == merged3.num_rows
    assert reloaded.to_pylist() == merged3.to_pylist()


def test_compact_parquet_files(tmp_path: Path) -> None:
    """Compacting multiple Parquet fragments produces one deduplicated file."""
    raw = json.loads(
        (FIXTURES_DIR / "baustellen_sample.json").read_text(encoding="utf-8"),
    )
    t1 = datetime(2026, 12, 1, 3, 0, 0, tzinfo=UTC)
    t2 = datetime(2026, 12, 2, 3, 0, 0, tzinfo=UTC)

    p1 = tmp_path / "baustellen-2026-12-01.parquet"
    p2 = tmp_path / "baustellen-2026-12-02.parquet"
    write_parquet_table(
        normalize_records(
            "baustellen", raw, snapshot_at=t1, revision=1, datenstand=None
        ),
        p1,
    )
    write_parquet_table(
        normalize_records(
            "baustellen", raw, snapshot_at=t2, revision=2, datenstand=None
        ),
        p2,
    )

    compacted = tmp_path / "out" / "baustellen-2026-12.parquet"
    stats = compact_parquet_files("baustellen", [p1, p2], compacted)
    assert stats.total_rows == len(raw)
    table = read_parquet_table(compacted, "baustellen")
    assert all(row["first_seen_at"] == t1 for row in table.to_pylist())
    assert all(row["last_seen_at"] == t2 for row in table.to_pylist())
