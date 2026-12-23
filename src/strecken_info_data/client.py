"""HTTP and WebSocket client for DB InfraGO's strecken-info.de API."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Self

import httpx
from websockets.sync.client import connect as ws_connect

from strecken_info_data.config import (
    DEFAULT_ROLLING_HOURS,
    ArchiveConfig,
    DatasetName,
    build_filter_payload,
)

if TYPE_CHECKING:
    from types import TracebackType

logger = logging.getLogger(__name__)

STALE_REVISION_MARKERS = ("ungültige revision", "revision_outdated")


class StreckenInfoError(RuntimeError):
    """Base error raised for strecken-info.de API failures."""


class StaleRevisionError(StreckenInfoError):
    """Raised when the API rejects a request due to an outdated revision."""


@dataclass(frozen=True, slots=True)
class RevisionInfo:
    """Metadata returned by the strecken-info.de websocket handshake."""

    revision: int
    stoerungen_datenstand: str | None = None
    baustellen_datenstand: str | None = None

    def datenstand_for(self, dataset: DatasetName) -> str | None:
        """Return the matching upstream data timestamp for a dataset."""
        if dataset == "stoerungen":
            return self.stoerungen_datenstand
        if dataset == "baustellen":
            return self.baustellen_datenstand
        return None


@dataclass(frozen=True, slots=True)
class SnapshotResponse:
    """Raw snapshot response for a single strecken-info.de endpoint."""

    dataset: DatasetName
    fetched_at: datetime
    revision_info: RevisionInfo
    records: list[dict[str, Any]]


def parse_revision_message(raw_message: str | bytes) -> RevisionInfo:
    """Parse a `HANDSHAKE` or `NEW_REVISION` websocket message into RevisionInfo.

    Args:
        raw_message: JSON text or bytes received from `wss://strecken-info.de/api/websocket`.

    Returns:
        Parsed `RevisionInfo` containing the integer revision and data timestamps.

    Raises:
        StreckenInfoError: If the payload is not valid JSON or lacks a revision integer.
    """
    try:
        payload = json.loads(raw_message)
    except json.JSONDecodeError as exc:
        msg = f"Invalid JSON from websocket: {exc}"
        raise StreckenInfoError(msg) from exc

    if not isinstance(payload, dict):
        msg = f"Unexpected websocket payload type: {type(payload).__name__}"
        raise StreckenInfoError(msg)

    raw_revision = payload.get("revision")
    if isinstance(raw_revision, int) and not isinstance(raw_revision, bool):
        return RevisionInfo(
            revision=raw_revision,
            stoerungen_datenstand=_opt_str(payload.get("stoerungenDatenstand")),
            baustellen_datenstand=_opt_str(payload.get("baustellenDatenstand")),
        )

    if isinstance(raw_revision, dict):
        nummer = raw_revision.get("nummer")
        if isinstance(nummer, int) and not isinstance(nummer, bool):
            return RevisionInfo(
                revision=nummer,
                stoerungen_datenstand=_opt_str(
                    raw_revision.get("stoerungenDatenstand"),
                ),
                baustellen_datenstand=_opt_str(
                    raw_revision.get("baustellenDatenstand"),
                ),
            )

    msg = f"Websocket payload did not contain an integer revision: {payload!r}"
    raise StreckenInfoError(msg)


def _opt_str(value: object) -> str | None:
    """Return value as str if it is a non-empty string, otherwise None."""
    return value if isinstance(value, str) and value else None


def _is_stale_revision_response(response: httpx.Response) -> bool:
    """Check whether an HTTP 400/409 response indicates an outdated revision."""
    if response.status_code not in {400, 409}:
        return False
    body_lower = response.text.lower()
    return any(marker in body_lower for marker in STALE_REVISION_MARKERS)


class StreckenInfoClient:
    """Client for fetching live snapshots from strecken-info.de."""

    def __init__(
        self,
        *,
        config: ArchiveConfig | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        """Initialize the client with reusable HTTP session headers."""
        cfg = config or ArchiveConfig()
        self._base_url = cfg.base_url.rstrip("/")
        self._ws_url = cfg.ws_url
        self._origin = cfg.origin
        self._user_agent = cfg.user_agent
        self._ws_timeout = cfg.ws_timeout_seconds
        self._owns_client = http_client is None
        self._http = http_client or httpx.Client(
            headers={
                "User-Agent": cfg.user_agent,
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "de-DE,de;q=0.9,en;q=0.5",
                "Origin": cfg.origin,
                "Referer": f"{cfg.origin}/",
            },
            timeout=cfg.http_timeout_seconds,
        )

    def __enter__(self) -> Self:
        """Enter context manager."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        """Close owned HTTP resources on exit."""
        self.close()

    def close(self) -> None:
        """Close the underlying HTTP client if owned by this instance."""
        if self._owns_client:
            self._http.close()

    def fetch_revision(self) -> RevisionInfo:
        """Open the websocket, send HANDSHAKE, read the revision, and close.

        Returns:
            Current `RevisionInfo` from the live websocket.

        Raises:
            StreckenInfoError: If connecting or reading the handshake fails.
        """
        handshake = json.dumps({"type": "HANDSHAKE", "revision": None})
        headers = {
            "Origin": self._origin,
            "User-Agent": self._user_agent,
        }
        try:
            with ws_connect(
                self._ws_url,
                additional_headers=headers,
                open_timeout=self._ws_timeout,
                close_timeout=5.0,
            ) as ws:
                ws.send(handshake)
                raw_message = ws.recv(timeout=self._ws_timeout)
        except Exception as exc:
            msg = f"Failed to fetch live revision from {self._ws_url}: {exc}"
            raise StreckenInfoError(msg) from exc

        info = parse_revision_message(raw_message)
        logger.info("Obtained live revision %d", info.revision)
        return info

    def fetch_dataset(
        self,
        dataset: DatasetName,
        *,
        rolling_hours: int | None = None,
        revision_info: RevisionInfo | None = None,
        max_stale_retries: int = 1,
    ) -> SnapshotResponse:
        """Fetch a dataset snapshot, retrying once if the revision becomes stale.

        Args:
            dataset: Endpoint name (`stoerungen`, `baustellen`, or `streckenruhen`).
            rolling_hours: Optional override for `zeitraum.stunden`.
            revision_info: Optional pre-fetched revision to reuse across calls.
            max_stale_retries: Number of times to refresh revision on stale error.

        Returns:
            `SnapshotResponse` with raw JSON records and fetch metadata.

        Raises:
            StaleRevisionError: If the revision remains stale after retries.
            StreckenInfoError: If the HTTP request fails or returns non-list JSON.
        """
        hours = (
            rolling_hours
            if rolling_hours is not None
            else DEFAULT_ROLLING_HOURS[dataset]
        )
        filter_payload = build_filter_payload(rolling_hours=hours)
        current_revision = revision_info or self.fetch_revision()

        for attempt in range(max_stale_retries + 1):
            try:
                records = self._post_dataset(
                    dataset=dataset,
                    revision=current_revision.revision,
                    filter_payload=filter_payload,
                )
            except StaleRevisionError:
                if attempt >= max_stale_retries:
                    raise
                logger.warning(
                    "Revision %d rejected as stale for %s; refreshing once",
                    current_revision.revision,
                    dataset,
                )
                current_revision = self.fetch_revision()
            else:
                return SnapshotResponse(
                    dataset=dataset,
                    fetched_at=datetime.now(tz=UTC),
                    revision_info=current_revision,
                    records=records,
                )

        msg = f"Exhausted retries fetching {dataset}"  # pragma: no cover
        raise StreckenInfoError(msg)  # pragma: no cover

    def _post_dataset(
        self,
        *,
        dataset: DatasetName,
        revision: int,
        filter_payload: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Execute a single POST call for an endpoint."""
        url = f"{self._base_url}/{dataset}"
        body = {"revision": revision, "filter": filter_payload}
        try:
            response = self._http.post(url, json=body)
        except httpx.HTTPError as exc:
            msg = f"HTTP error calling {url}: {exc}"
            raise StreckenInfoError(msg) from exc

        if _is_stale_revision_response(response):
            msg = f"Stale revision {revision} for {dataset}: {response.text[:200]}"
            raise StaleRevisionError(msg)

        if response.status_code != httpx.codes.OK:
            msg = (
                f"Unexpected HTTP {response.status_code} from {url}: "
                f"{response.text[:300]}"
            )
            raise StreckenInfoError(msg)

        try:
            data = response.json()
        except ValueError as exc:
            msg = f"Invalid JSON from {url}: {exc}"
            raise StreckenInfoError(msg) from exc

        if not isinstance(data, list):
            msg = f"Expected JSON list from {url}, got {type(data).__name__}"
            raise StreckenInfoError(msg)

        return [item for item in data if isinstance(item, dict)]
