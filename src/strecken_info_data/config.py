"""Configuration constants and defaults for strecken-info-data."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

DatasetName = Literal["stoerungen", "baustellen", "streckenruhen"]

VALID_DATASETS: tuple[DatasetName, ...] = (
    "stoerungen",
    "baustellen",
    "streckenruhen",
)

DEFAULT_BASE_URL = "https://strecken-info.de/api"
DEFAULT_WS_URL = "wss://strecken-info.de/api/websocket"
DEFAULT_ORIGIN = "https://strecken-info.de"
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64; rv:132.0) Gecko/20100101 Firefox/132.0"
)

ALL_REGIONALBEREICHE: tuple[str, ...] = (
    "MITTE",
    "NORD",
    "OST",
    "SUED",
    "SUEDOST",
    "SUEDWEST",
    "WEST",
)

DEFAULT_ROLLING_HOURS: dict[DatasetName, int] = {
    "stoerungen": 2,
    "baustellen": 48,
    "streckenruhen": 24,
}


def build_filter_payload(
    *,
    rolling_hours: int = 2,
    regionalbereiche: tuple[str, ...] = ALL_REGIONALBEREICHE,
) -> dict[str, Any]:
    """Build the API filter payload expected by strecken-info.de POST endpoints.

    Args:
        rolling_hours: Rolling look-ahead window in hours (`zeitraum.stunden`).
        regionalbereiche: DB InfraGO regional areas to include.

    Returns:
        Dictionary matching the `filter` field expected by `/api/stoerungen`,
        `/api/baustellen`, and `/api/streckenruhen`.
    """
    return {
        "baustellenAktiv": True,
        "baustellenNurTotalsperrung": False,
        "streckenruhenAktiv": True,
        "stoerungenAktiv": True,
        "wirkungsdauer": 0,
        "zeitraum": {"type": "ROLLIEREND", "stunden": rolling_hours},
        "regionalbereiche": list(regionalbereiche),
        "streckennummern": [],
        "betriebsstellen": [],
    }


def _env_bool(name: str, *, default: bool) -> bool:
    """Parse a boolean environment variable."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True, slots=True)
class ArchiveConfig:
    """Runtime settings for fetching, storing, and uploading datasets."""

    base_url: str = DEFAULT_BASE_URL
    ws_url: str = DEFAULT_WS_URL
    origin: str = DEFAULT_ORIGIN
    user_agent: str = DEFAULT_USER_AGENT
    http_timeout_seconds: float = 60.0
    ws_timeout_seconds: float = 20.0
    output_dir: Path = field(default_factory=lambda: Path("monthly_processed_data"))
    raw_dir: Path | None = None
    hf_repo_id: str | None = field(
        default_factory=lambda: os.environ.get("HF_REPO_ID") or None,
    )
    hf_token: str | None = field(
        default_factory=lambda: os.environ.get("HF_TOKEN") or None,
    )
    hf_private: bool = field(
        default_factory=lambda: _env_bool("HF_PRIVATE", default=True),
    )
