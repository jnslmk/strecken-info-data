"""Tests for the strecken-info.de HTTP and WebSocket client."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from strecken_info_data.client import (
    RevisionInfo,
    StaleRevisionError,
    StreckenInfoClient,
    StreckenInfoError,
    parse_revision_message,
)


def test_parse_revision_handshake_message() -> None:
    """Parse a HANDSHAKE message where revision is a top-level int."""
    raw = json.dumps(
        {
            "type": "HANDSHAKE",
            "revision": 4044236,
            "stoerungenDatenstand": "2026-12-23T20:24:11.880923",
            "baustellenDatenstand": "2026-12-18T15:19:29.894911",
        },
    )
    info = parse_revision_message(raw)
    assert info.revision == 4044236
    assert info.datenstand_for("stoerungen") == "2026-12-23T20:24:11.880923"
    assert info.datenstand_for("baustellen") == "2026-12-18T15:19:29.894911"
    assert info.datenstand_for("streckenruhen") is None


def test_parse_revision_new_revision_message() -> None:
    """Parse a NEW_REVISION message where revision is a nested dict."""
    raw = json.dumps(
        {
            "type": "NEW_REVISION",
            "revision": {
                "nummer": 4044224,
                "stoerungenDatenstand": "2026-12-23T19:59:10.138477",
                "baustellenDatenstand": "2026-12-18T15:19:29.894911",
            },
        },
    )
    info = parse_revision_message(raw)
    assert info.revision == 4044224
    assert info.stoerungen_datenstand == "2026-12-23T19:59:10.138477"


@pytest.mark.parametrize(
    "raw",
    [
        "not-json",
        "[]",
        json.dumps({"revision": True}),
        json.dumps({"revision": {"nummer": "bad"}}),
    ],
)
def test_parse_revision_invalid_payloads(raw: str) -> None:
    """Invalid websocket payloads raise StreckenInfoError."""
    with pytest.raises(StreckenInfoError):
        parse_revision_message(raw)


def test_fetch_dataset_retries_once_on_stale_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stale revision 400 triggers one revision refresh and succeeds."""
    calls: list[int] = []
    revisions = iter([RevisionInfo(revision=100), RevisionInfo(revision=101)])

    def handler(request: httpx.Request) -> httpx.Response:
        body: dict[str, Any] = json.loads(request.content.decode("utf-8"))
        rev = int(body["revision"])
        calls.append(rev)
        if rev == 100:
            return httpx.Response(
                400,
                json={
                    "message": "Ungültige Revision",
                    "details": [],
                    "error_type": "invalid_request",
                },
            )
        return httpx.Response(200, json=[{"key": "BZI_1"}])

    transport = httpx.MockTransport(handler)
    with (
        httpx.Client(transport=transport) as http_client,
        StreckenInfoClient(http_client=http_client) as client,
    ):
        monkeypatch.setattr(client, "fetch_revision", lambda: next(revisions))
        snapshot = client.fetch_dataset("stoerungen")

    assert calls == [100, 101]
    assert snapshot.revision_info.revision == 101
    assert snapshot.records == [{"key": "BZI_1"}]


def test_fetch_dataset_raises_after_stale_retry_exhausted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Repeated stale revision errors raise StaleRevisionError."""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={"message": "Ungültige Revision", "error_type": "invalid_request"},
        )

    transport = httpx.MockTransport(handler)
    with (
        httpx.Client(transport=transport) as http_client,
        StreckenInfoClient(http_client=http_client) as client,
    ):
        monkeypatch.setattr(client, "fetch_revision", lambda: RevisionInfo(revision=1))
        with pytest.raises(StaleRevisionError):
            client.fetch_dataset("stoerungen", max_stale_retries=1)


def test_fetch_dataset_raises_on_http_500() -> None:
    """Non-200 HTTP errors raise StreckenInfoError."""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="Internal Server Error")

    transport = httpx.MockTransport(handler)
    with (
        httpx.Client(transport=transport) as http_client,
        StreckenInfoClient(http_client=http_client) as client,
        pytest.raises(StreckenInfoError, match="Unexpected HTTP 500"),
    ):
        client.fetch_dataset("stoerungen", revision_info=RevisionInfo(revision=42))


def test_fetch_dataset_raises_on_non_list_json() -> None:
    """Non-list JSON responses raise StreckenInfoError."""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"unexpected": True})

    transport = httpx.MockTransport(handler)
    with (
        httpx.Client(transport=transport) as http_client,
        StreckenInfoClient(http_client=http_client) as client,
        pytest.raises(StreckenInfoError, match="Expected JSON list"),
    ):
        client.fetch_dataset("baustellen", revision_info=RevisionInfo(revision=42))
