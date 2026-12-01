"""Shared setup for the Phase 8 tests.

Nothing here can reach a real person. Alert emails go to the same loopback SMTP sink the Phase 7 tests use
(``smtp_sink``); WhatsApp goes to a small HTTP server this process starts on 127.0.0.1 that behaves the way
Meta's does (accepts, refuses with its own error body, or drops the connection mid-request). Bids are built
through the real repositories; only their stage is set directly, the way ``force_stage`` always has.
"""

from __future__ import annotations

import json
import socket
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from aiohttp import web

from govbid.config import get_settings
from govbid.db import Database
from govbid.safety import controls
from govbid.tracking import notify

from .channel_helpers import set_channels
from .conftest import force_stage, make_bid

OPERATOR_EMAIL = "operator@company.example"
OPERATOR_WA = "15550001111"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ------------------------------------------------------------------------ a loopback "Meta"


class WhatsAppSink:
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.mode = "accept"  # accept | refuse | outside_window | drop | no_id
        self.port = 0

    async def handle(self, request: web.Request) -> web.StreamResponse:
        body = await request.json()
        self.requests.append(
            {"path": request.path, "auth": request.headers.get("Authorization"), "body": body}
        )
        if self.mode == "drop":
            request.transport.abort()  # the connection dies after the message was handed over
            return web.Response()
        if self.mode == "refuse":
            return web.json_response(
                {"error": {"message": "Invalid parameter", "code": 100}}, status=400
            )
        if self.mode == "outside_window":
            return web.json_response(
                {
                    "error": {
                        "message": "Re-engagement message: more than 24 hours have passed",
                        "code": 131047,
                    }
                },
                status=400,
            )
        if self.mode == "no_id":
            return web.json_response({"messages": []})
        return web.json_response({"messages": [{"id": "wamid.TEST123"}]})


@pytest.fixture
async def whatsapp_sink(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[WhatsAppSink]:
    sink = WhatsAppSink()
    app = web.Application()
    app.router.add_post("/v21.0/{phone}/messages", sink.handle)
    runner = web.AppRunner(app)
    await runner.setup()
    sink.port = free_port()
    await web.TCPSite(runner, "127.0.0.1", sink.port).start()
    monkeypatch.setenv("WHATSAPP_API_BASE", f"http://127.0.0.1:{sink.port}/v21.0")
    monkeypatch.setenv("WHATSAPP_PHONE_NUMBER_ID", "PHONE1")
    monkeypatch.setenv("WHATSAPP_ACCESS_TOKEN", "test-token-not-real")
    get_settings.cache_clear()
    await set_channels(
        db, WHATSAPP_ALLOWED_SENDERS=OPERATOR_WA
    )  # the business registered this number
    try:
        yield sink
    finally:
        await runner.cleanup()
        get_settings.cache_clear()


# ----------------------------------------------------------------------------- configuration


async def alert_email(db: Database, **extra: str) -> None:
    """Alerts by email to the operator (the SMTP settings come from the ``smtp_sink`` fixture).

    ``NOTIFY_EXTERNAL_MIN_SEVERITY`` / ``NOTIFY_MAX_EXTERNAL_PER_DAY`` are the business's own, stricter-than-
    the-platform choices (its settings), as they were the operator's before there were businesses."""
    from govbid.tenancy import settings as tenant_settings

    mine: dict[str, Any] = {}
    if "NOTIFY_EXTERNAL_MIN_SEVERITY" in extra:
        mine["notify_min_severity"] = extra.pop("NOTIFY_EXTERNAL_MIN_SEVERITY")
    if "NOTIFY_MAX_EXTERNAL_PER_DAY" in extra:
        mine["notify_max_per_day"] = int(extra.pop("NOTIFY_MAX_EXTERNAL_PER_DAY"))
    if mine:
        await tenant_settings.put(mine, updated_by="test-setup", db=db)
    await set_channels(db, NOTIFY_EMAIL_TO=OPERATOR_EMAIL, **extra)


async def alert_whatsapp(db: Database, to: str = OPERATOR_WA) -> None:
    await set_channels(db, NOTIFY_WHATSAPP_TO=to)


async def go_live(db: Database) -> None:
    await controls.update_controls({"dry_run": False}, updated_by="test-setup", db=db)


async def kill(db: Database, on: bool = True) -> None:
    await controls.update_controls({"kill_switch": on}, updated_by="test-setup", db=db)


# ---------------------------------------------------------------------------------- factories


def draft(key: str = "k1", severity: str = "attention", **kw: Any) -> notify.Draft:
    return notify.Draft(
        dedupe_key=key,
        kind=kw.pop("kind", "test"),
        severity=severity,
        title=kw.pop("title", f"Title {key}"),
        body=kw.pop("body", f"Body {key}"),
        **kw,
    )


async def tracked_bid(
    db: Database, *, hours: float | None = 100, stage: str = "drafting", **overrides: Any
) -> dict[str, Any]:
    """A bid past 'discovered' with a closing time ``hours`` from now."""
    bid = await make_bid(db, **overrides)
    await set_closing(db, bid["id"], hours)
    await force_stage(db, bid["id"], stage)
    return bid


async def set_closing(db: Database, rfp_id: Any, hours: float | None) -> datetime | None:
    when = None if hours is None else datetime.now(UTC) + timedelta(hours=hours)
    await db.execute("UPDATE rfps SET closing_date = %s WHERE id = %s", (when, rfp_id))
    return when


async def submitted_bid(db: Database, **overrides: Any) -> dict[str, Any]:
    """A bid at the 'submitted' stage (set up directly, as ``force_stage`` does for every stage)."""
    bid = await make_bid(db, **overrides)
    await set_closing(db, bid["id"], 24 * 5)
    await force_stage(db, bid["id"], "submitted")
    return bid


async def notifications(db: Database, **where: Any) -> list[dict[str, Any]]:
    clause = " AND ".join(f"{k} = %s" for k in where) or "TRUE"
    return await db.fetch_all(
        f"SELECT * FROM notifications WHERE {clause} ORDER BY created_at, id",  # noqa: S608
        tuple(where.values()),
    )


async def deliveries(db: Database) -> list[dict[str, Any]]:
    return await db.fetch_all(
        "SELECT d.*, n.dedupe_key, n.severity FROM notification_deliveries d "
        "JOIN notifications n ON n.id = d.notification_id ORDER BY d.created_at, d.id"
    )


def dumps(value: Any) -> str:
    return json.dumps(value, default=str)
