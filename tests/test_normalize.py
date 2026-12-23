"""Tests for fixture normalization, coordinate conversion, and state hashing."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from strecken_info_data.normalize import (
    BAUSTELLEN_SCHEMA,
    STOERUNGEN_SCHEMA,
    STRECKENRUHEN_SCHEMA,
    epsg3857_to_wgs84,
    normalize_records,
    normalize_stoerung,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def test_epsg3857_to_wgs84_rathenow() -> None:
    """Web Mercator coordinates for Rathenow convert accurately to WGS84."""
    lat, lon = epsg3857_to_wgs84(1375322.1469018436, 6909183.611560354)
    assert abs(lat - 52.603) < 0.01
    assert abs(lon - 12.354) < 0.01


def test_normalize_stoerungen_fixture() -> None:
    """Captured stoerungen fixture normalizes to canonical PyArrow schema."""
    raw = json.loads(
        (FIXTURES_DIR / "stoerungen_sample.json").read_text(encoding="utf-8"),
    )
    ts = datetime(2026, 12, 23, 19, 30, 0, tzinfo=UTC)
    table = normalize_records(
        "stoerungen",
        raw,
        snapshot_at=ts,
        revision=4044236,
        datenstand="2026-12-23T20:24:11.880923",
    )

    assert table.schema == STOERUNGEN_SCHEMA
    assert table.num_rows == len(raw)

    rows = {row["id"]: row for row in table.to_pylist()}
    first = rows["BZI_10290"]
    assert first["cause"] == "Störung am Fahrweg"
    assert first["subcause"] == "Brückenbeschädigung"
    assert first["gleis_einschraenkung"] == "SCHWER"
    assert first["vzg_streckennummern"] == [2871]
    assert first["ril100_von"] == ["EBLB", "EEK"]
    assert first["ril100_bis"] == ["EBLB", "EEK"]
    assert first["affects_spnv"] is True
    assert first["affects_sgv"] is True
    assert first["affects_spfv"] is False
    assert first["regionalbereiche"] == ["WEST"]
    assert first["first_seen_at"] == ts
    assert first["last_seen_at"] == ts
    assert first["state_changed_at"] == ts

    # Verify at least one fixture record with coordinates yields valid German lat/lon
    with_coords = [r for r in rows.values() if r["lat"] is not None]
    assert with_coords
    assert 47.0 <= with_coords[0]["lat"] <= 55.5
    assert 5.5 <= with_coords[0]["lon"] <= 15.5


def test_stoerung_state_hash_ignores_volatile_reference_timestamp() -> None:
    """Changing referenzZeitpunktFuerAblauf alone must not change state_hash."""
    raw = json.loads(
        (FIXTURES_DIR / "stoerungen_sample.json").read_text(encoding="utf-8"),
    )[0]
    ts1 = datetime(2026, 12, 23, 19, 0, 0, tzinfo=UTC)
    ts2 = datetime(2026, 12, 23, 19, 30, 0, tzinfo=UTC)

    modified = dict(raw)
    modified["referenzZeitpunktFuerAblauf"] = "2026-12-23T21:00:00.000000"

    row1 = normalize_stoerung(raw, snapshot_at=ts1, revision=1, datenstand=None)
    row2 = normalize_stoerung(modified, snapshot_at=ts2, revision=2, datenstand=None)
    assert row1["state_hash"] == row2["state_hash"]

    changed = dict(raw)
    changed["text"] = "Updated disruption text"
    row3 = normalize_stoerung(changed, snapshot_at=ts2, revision=2, datenstand=None)
    assert row3["state_hash"] != row1["state_hash"]


def test_normalize_baustellen_fixture() -> None:
    """Captured baustellen fixture normalizes to canonical PyArrow schema."""
    raw = json.loads(
        (FIXTURES_DIR / "baustellen_sample.json").read_text(encoding="utf-8"),
    )
    ts = datetime(2026, 12, 23, 19, 30, 0, tzinfo=UTC)
    table = normalize_records(
        "baustellen",
        raw,
        snapshot_at=ts,
        revision=4044236,
        datenstand="2026-12-18T15:19:29.894911",
    )

    assert table.schema == BAUSTELLEN_SCHEMA
    assert table.num_rows == len(raw)

    first = table.to_pylist()[0]
    assert first["id"] == "40237.1"
    assert first["vzg_streckennummern"] == [6512]
    assert first["ril100_von"] == "LRW"
    assert first["ril100_bis"] == "LRW"
    assert first["von_lat"] is not None
    assert first["von_lon"] is not None


def test_normalize_streckenruhen_and_empty_records() -> None:
    """Streckenruhen normalization handles both records and empty lists."""
    ts = datetime(2026, 12, 23, 19, 30, 0, tzinfo=UTC)
    empty = normalize_records(
        "streckenruhen",
        [],
        snapshot_at=ts,
        revision=1,
        datenstand=None,
    )
    assert empty.schema == STRECKENRUHEN_SCHEMA
    assert empty.num_rows == 0

    populated = normalize_records(
        "streckenruhen",
        [
            {
                "id": "SR-1",
                "zeitraum": {
                    "beginn": "2026-12-24T00:00:00",
                    "ende": "2026-12-24T06:00:00",
                },
                "streckennummern": [6100],
                "regionen": ["OST"],
            },
        ],
        snapshot_at=ts,
        revision=1,
        datenstand=None,
    )
    assert populated.num_rows == 1
    assert populated.to_pylist()[0]["id"] == "SR-1"
