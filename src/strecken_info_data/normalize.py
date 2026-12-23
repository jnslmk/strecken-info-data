"""Normalization, coordinate conversion, hashing, and Arrow schemas."""

from __future__ import annotations

import hashlib
import json
import math
from typing import TYPE_CHECKING, Any

import pyarrow as pa

if TYPE_CHECKING:
    from datetime import datetime

    from strecken_info_data.config import DatasetName

_WEB_MERCATOR_HALF_WORLD = 20_037_508.342789244

STOERUNGEN_SCHEMA = pa.schema(
    [
        pa.field("id", pa.string(), nullable=False),
        pa.field("snapshot_at", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("revision", pa.int64(), nullable=False),
        pa.field("datenstand", pa.string(), nullable=True),
        pa.field("first_seen_at", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("last_seen_at", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("state_changed_at", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("state_hash", pa.string(), nullable=False),
        pa.field("cause", pa.string(), nullable=True),
        pa.field("subcause", pa.string(), nullable=True),
        pa.field("text", pa.string(), nullable=True),
        pa.field("gleis_einschraenkung", pa.string(), nullable=True),
        pa.field("sammelmeldung", pa.bool_(), nullable=False),
        pa.field("geschlossen", pa.bool_(), nullable=False),
        pa.field("abgelaufen", pa.bool_(), nullable=False),
        pa.field("tageszeit", pa.string(), nullable=True),
        pa.field("beginn", pa.string(), nullable=True),
        pa.field("ende", pa.string(), nullable=True),
        pa.field("vzg_streckennummern", pa.list_(pa.int32()), nullable=False),
        pa.field("ril100_von", pa.list_(pa.string()), nullable=False),
        pa.field("ril100_bis", pa.list_(pa.string()), nullable=False),
        pa.field("ril100_betriebsstellen", pa.list_(pa.string()), nullable=False),
        pa.field("regionalbereiche", pa.list_(pa.string()), nullable=False),
        pa.field("regionen", pa.list_(pa.string()), nullable=False),
        pa.field("wirkungen", pa.list_(pa.string()), nullable=False),
        pa.field("verkehrsarten", pa.list_(pa.string()), nullable=False),
        pa.field("affects_spfv", pa.bool_(), nullable=False),
        pa.field("affects_spnv", pa.bool_(), nullable=False),
        pa.field("affects_sgv", pa.bool_(), nullable=False),
        pa.field("lat", pa.float64(), nullable=True),
        pa.field("lon", pa.float64(), nullable=True),
        pa.field("koordinaten_json", pa.string(), nullable=False),
        pa.field("abschnitte_json", pa.string(), nullable=False),
        pa.field("wirkungen_json", pa.string(), nullable=False),
        pa.field("leidis_incidents_json", pa.string(), nullable=False),
    ],
)

BAUSTELLEN_SCHEMA = pa.schema(
    [
        pa.field("id", pa.string(), nullable=False),
        pa.field("snapshot_at", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("revision", pa.int64(), nullable=False),
        pa.field("datenstand", pa.string(), nullable=True),
        pa.field("first_seen_at", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("last_seen_at", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("state_changed_at", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("state_hash", pa.string(), nullable=False),
        pa.field("arbeiten", pa.string(), nullable=True),
        pa.field("wirkung", pa.string(), nullable=True),
        pa.field("gleis_einschraenkung", pa.string(), nullable=True),
        pa.field("richtung", pa.string(), nullable=True),
        pa.field("beginn", pa.string(), nullable=True),
        pa.field("ende", pa.string(), nullable=True),
        pa.field("vzg_streckennummern", pa.list_(pa.int32()), nullable=False),
        pa.field("ril100_von", pa.string(), nullable=True),
        pa.field("langname_von", pa.string(), nullable=True),
        pa.field("ril100_bis", pa.string(), nullable=True),
        pa.field("langname_bis", pa.string(), nullable=True),
        pa.field("regionen", pa.list_(pa.string()), nullable=False),
        pa.field("von_lat", pa.float64(), nullable=True),
        pa.field("von_lon", pa.float64(), nullable=True),
        pa.field("bis_lat", pa.float64(), nullable=True),
        pa.field("bis_lon", pa.float64(), nullable=True),
        pa.field("gueltigkeiten_json", pa.string(), nullable=False),
        pa.field("koordinaten_json", pa.string(), nullable=False),
    ],
)

STRECKENRUHEN_SCHEMA = pa.schema(
    [
        pa.field("id", pa.string(), nullable=False),
        pa.field("snapshot_at", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("revision", pa.int64(), nullable=False),
        pa.field("datenstand", pa.string(), nullable=True),
        pa.field("first_seen_at", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("last_seen_at", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("state_changed_at", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("state_hash", pa.string(), nullable=False),
        pa.field("beginn", pa.string(), nullable=True),
        pa.field("ende", pa.string(), nullable=True),
        pa.field("vzg_streckennummern", pa.list_(pa.int32()), nullable=False),
        pa.field("regionen", pa.list_(pa.string()), nullable=False),
        pa.field("raw_json", pa.string(), nullable=False),
    ],
)

SCHEMAS: dict[DatasetName, pa.Schema] = {
    "stoerungen": STOERUNGEN_SCHEMA,
    "baustellen": BAUSTELLEN_SCHEMA,
    "streckenruhen": STRECKENRUHEN_SCHEMA,
}


def epsg3857_to_wgs84(x: float, y: float) -> tuple[float, float]:
    """Convert Web Mercator (EPSG:3857) meters to WGS84 (latitude, longitude).

    Args:
        x: Easting in meters.
        y: Northing in meters.

    Returns:
        Tuple of `(lat, lon)` in decimal degrees, rounded to 6 decimal places.
    """
    lon = (x / _WEB_MERCATOR_HALF_WORLD) * 180.0
    lat = math.degrees(
        2.0 * math.atan(math.exp((y / _WEB_MERCATOR_HALF_WORLD) * math.pi))
        - (math.pi / 2.0),
    )
    return round(lat, 6), round(lon, 6)


def _compact_json(value: object) -> str:
    """Serialize a Python object to deterministic compact JSON."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def compute_state_hash(canonical_fields: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 hex digest for state-change detection."""
    encoded = _compact_json(canonical_fields).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _extract_point_lat_lon(point: object) -> tuple[float | None, float | None]:
    """Extract `(lat, lon)` from a `{x, y}` Web Mercator coordinate dict."""
    if not isinstance(point, dict):
        return None, None
    x = point.get("x")
    y = point.get("y")
    if isinstance(x, (int, float)) and isinstance(y, (int, float)):
        return epsg3857_to_wgs84(float(x), float(y))
    return None, None


def _extract_centroid_lat_lon(
    koordinaten: object,
) -> tuple[float | None, float | None]:
    """Compute the mean WGS84 `(lat, lon)` across a list of `{x, y}` points."""
    if not isinstance(koordinaten, list):
        return None, None
    coords = [
        _extract_point_lat_lon(point)
        for point in koordinaten
        if isinstance(point, dict)
    ]
    valid = [(lat, lon) for lat, lon in coords if lat is not None and lon is not None]
    if not valid:
        return None, None
    mean_lat = sum(lat for lat, _ in valid) / len(valid)
    mean_lon = sum(lon for _, lon in valid) / len(valid)
    return round(mean_lat, 6), round(mean_lon, 6)


def _as_str_list(value: object) -> list[str]:
    """Coerce an iterable of strings into a sorted, deduplicated list."""
    if not isinstance(value, list):
        return []
    return sorted({str(item) for item in value if item is not None and str(item)})


def _as_int_list(value: object) -> list[int]:
    """Coerce an iterable of ints into a sorted, deduplicated list."""
    if not isinstance(value, list):
        return []
    result: set[int] = set()
    for item in value:
        if isinstance(item, int) and not isinstance(item, bool):
            result.add(item)
    return sorted(result)


def _as_dict(value: object) -> dict[str, Any]:
    """Return value if it is a dict, otherwise an empty dict."""
    return value if isinstance(value, dict) else {}


def _as_list(value: object) -> list[Any]:
    """Return value if it is a list, otherwise an empty list."""
    return value if isinstance(value, list) else []


def _as_opt_str(value: object) -> str | None:
    """Coerce a value to string or None."""
    if value is None:
        return None
    text = str(value)
    return text or None


def normalize_stoerung(
    raw: dict[str, Any],
    *,
    snapshot_at: datetime,
    revision: int,
    datenstand: str | None,
) -> dict[str, Any]:
    """Normalize a single `/api/stoerungen` JSON object."""
    record_id = str(raw["key"])
    zeitraum = _as_dict(raw.get("zeitraum"))
    abschnitte = _as_list(raw.get("abschnitte"))
    betriebsstellen = _as_list(raw.get("betriebsstellen"))
    wirkungen_raw = _as_list(raw.get("wirkungenMitVerkehrsarten"))
    koordinaten = _as_list(raw.get("koordinaten"))
    leidis = _as_list(raw.get("leidisIncidents"))

    vzg_numbers = sorted(
        {
            item["streckennummer"]
            for item in abschnitte
            if isinstance(item, dict)
            and isinstance(item.get("streckennummer"), int)
            and not isinstance(item.get("streckennummer"), bool)
        },
    )
    ril100_von = sorted(
        {
            str(item["von"]["ril100"])
            for item in abschnitte
            if isinstance(item, dict)
            and isinstance(item.get("von"), dict)
            and item["von"].get("ril100")
        },
    )
    ril100_bis = sorted(
        {
            str(item["bis"]["ril100"])
            for item in abschnitte
            if isinstance(item, dict)
            and isinstance(item.get("bis"), dict)
            and item["bis"].get("ril100")
        },
    )
    ril100_betriebsstellen = sorted(
        {
            str(item["ril100"])
            for item in betriebsstellen
            if isinstance(item, dict) and item.get("ril100")
        },
    )

    wirkungen = sorted(
        {
            str(item["wirkung"])
            for item in wirkungen_raw
            if isinstance(item, dict) and item.get("wirkung")
        },
    )
    verkehrsarten = sorted(
        {
            str(sector)
            for item in wirkungen_raw
            if isinstance(item, dict) and isinstance(item.get("verkehrsarten"), list)
            for sector in item["verkehrsarten"]
            if sector
        },
    )

    lat, lon = _extract_centroid_lat_lon(koordinaten)

    row_payload: dict[str, Any] = {
        "cause": _as_opt_str(raw.get("cause")),
        "subcause": _as_opt_str(raw.get("subcause")),
        "text": _as_opt_str(raw.get("text")),
        "gleis_einschraenkung": _as_opt_str(raw.get("gleisEinschraenkung")),
        "sammelmeldung": bool(raw.get("sammelmeldung", False)),
        "geschlossen": bool(raw.get("geschlossen", False)),
        "abgelaufen": bool(raw.get("abgelaufen", False)),
        "tageszeit": _as_opt_str(raw.get("tageszeit")),
        "beginn": _as_opt_str(zeitraum.get("beginn")),
        "ende": _as_opt_str(zeitraum.get("ende")),
        "vzg_streckennummern": vzg_numbers,
        "ril100_von": ril100_von,
        "ril100_bis": ril100_bis,
        "ril100_betriebsstellen": ril100_betriebsstellen,
        "regionalbereiche": _as_str_list(raw.get("regionalbereiche")),
        "regionen": _as_str_list(raw.get("regionen")),
        "wirkungen": wirkungen,
        "verkehrsarten": verkehrsarten,
        "affects_spfv": "SPFV" in verkehrsarten,
        "affects_spnv": "SPNV" in verkehrsarten,
        "affects_sgv": "SGV" in verkehrsarten,
        "lat": lat,
        "lon": lon,
        "koordinaten_json": _compact_json(koordinaten),
        "abschnitte_json": _compact_json(abschnitte),
        "wirkungen_json": _compact_json(wirkungen_raw),
        "leidis_incidents_json": _compact_json(leidis),
    }

    return {
        "id": record_id,
        "snapshot_at": snapshot_at,
        "revision": revision,
        "datenstand": datenstand,
        "first_seen_at": snapshot_at,
        "last_seen_at": snapshot_at,
        "state_changed_at": snapshot_at,
        "state_hash": compute_state_hash(row_payload),
        **row_payload,
    }


def normalize_baustelle(
    raw: dict[str, Any],
    *,
    snapshot_at: datetime,
    revision: int,
    datenstand: str | None,
) -> dict[str, Any]:
    """Normalize a single `/api/baustellen` JSON object."""
    record_id = str(raw["baustellenID"])
    zeitraum = _as_dict(raw.get("zeitraum"))
    koordinaten = _as_dict(raw.get("koordinaten"))
    gueltigkeiten = _as_list(raw.get("gueltigkeiten"))
    von_lat, von_lon = _extract_point_lat_lon(koordinaten.get("von"))
    bis_lat, bis_lon = _extract_point_lat_lon(koordinaten.get("bis"))

    row_payload: dict[str, Any] = {
        "arbeiten": _as_opt_str(raw.get("arbeiten")),
        "wirkung": _as_opt_str(raw.get("wirkung")),
        "gleis_einschraenkung": _as_opt_str(raw.get("gleisEinschraenkung")),
        "richtung": _as_opt_str(raw.get("richtung")),
        "beginn": _as_opt_str(zeitraum.get("beginn")),
        "ende": _as_opt_str(zeitraum.get("ende")),
        "vzg_streckennummern": _as_int_list(raw.get("streckennummern")),
        "ril100_von": _as_opt_str(raw.get("ril100Von")),
        "langname_von": _as_opt_str(raw.get("langnameVon")),
        "ril100_bis": _as_opt_str(raw.get("ril100Bis")),
        "langname_bis": _as_opt_str(raw.get("langnameBis")),
        "regionen": _as_str_list(raw.get("regionen")),
        "von_lat": von_lat,
        "von_lon": von_lon,
        "bis_lat": bis_lat,
        "bis_lon": bis_lon,
        "gueltigkeiten_json": _compact_json(gueltigkeiten),
        "koordinaten_json": _compact_json(koordinaten),
    }

    return {
        "id": record_id,
        "snapshot_at": snapshot_at,
        "revision": revision,
        "datenstand": datenstand,
        "first_seen_at": snapshot_at,
        "last_seen_at": snapshot_at,
        "state_changed_at": snapshot_at,
        "state_hash": compute_state_hash(row_payload),
        **row_payload,
    }


def normalize_streckenruhe(
    raw: dict[str, Any],
    *,
    snapshot_at: datetime,
    revision: int,
    datenstand: str | None,
) -> dict[str, Any]:
    """Normalize a single `/api/streckenruhen` JSON object."""
    record_id = str(
        raw.get("id")
        or raw.get("key")
        or raw.get("streckenruheID")
        or compute_state_hash(raw)[:16],
    )
    zeitraum = _as_dict(raw.get("zeitraum"))
    row_payload: dict[str, Any] = {
        "beginn": _as_opt_str(zeitraum.get("beginn")),
        "ende": _as_opt_str(zeitraum.get("ende")),
        "vzg_streckennummern": _as_int_list(raw.get("streckennummern")),
        "regionen": _as_str_list(raw.get("regionen")),
        "raw_json": _compact_json(raw),
    }
    return {
        "id": record_id,
        "snapshot_at": snapshot_at,
        "revision": revision,
        "datenstand": datenstand,
        "first_seen_at": snapshot_at,
        "last_seen_at": snapshot_at,
        "state_changed_at": snapshot_at,
        "state_hash": compute_state_hash(row_payload),
        **row_payload,
    }


def normalize_records(
    dataset: DatasetName,
    records: list[dict[str, Any]],
    *,
    snapshot_at: datetime,
    revision: int,
    datenstand: str | None,
) -> pa.Table:
    """Normalize raw JSON records for a dataset into a typed PyArrow Table.

    Args:
        dataset: Dataset name.
        records: List of raw JSON dictionaries from the API.
        snapshot_at: UTC timestamp when the snapshot was fetched.
        revision: Live API revision integer.
        datenstand: Optional upstream data timestamp from the WS handshake.

    Returns:
        Typed `pyarrow.Table` matching `SCHEMAS[dataset]`.
    """
    normalizers = {
        "stoerungen": normalize_stoerung,
        "baustellen": normalize_baustelle,
        "streckenruhen": normalize_streckenruhe,
    }
    fn = normalizers[dataset]
    rows = [
        fn(
            record,
            snapshot_at=snapshot_at,
            revision=revision,
            datenstand=datenstand,
        )
        for record in records
    ]
    schema = SCHEMAS[dataset]
    if not rows:
        return schema.empty_table()
    return pa.Table.from_pylist(rows, schema=schema)
