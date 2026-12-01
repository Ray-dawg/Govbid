"""The notification inbox.

A notification is created at most once per event (a unique ``dedupe_key``), kept forever, and shown in
the app. Whether it ALSO goes out by email or WhatsApp is a separate, recorded decision (a row in
``notification_deliveries``) made only from the owner's settings: the recipient is never taken from
tender text, from a database row an agent could write, or from anything a model produced.

Tender text is untrusted. Anything that came from a tender (a title, a reason) goes through
``clean``/``quoted`` before it is put in a message: control characters and line breaks are removed
(so a title cannot add mail headers or fake a second paragraph), and it is cut to a fixed length.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import UTC
from typing import Any

from psycopg import AsyncConnection

from govbid.config import Settings
from govbid.db import Database, Jsonb, get_db
from govbid.repo.bids import as_uuid, as_uuid_or_none
from govbid.repo.errors import NotFound
from govbid.tenancy.effective import effective_settings

logger = logging.getLogger(__name__)

SEVERITIES = ("info", "attention", "urgent")
KINDS = (
    "deadline",
    "escalation",
    "approval",
    "tender_change",
    "submission",
    "acknowledgement",
    "outcome",
    "award_notice",
    "followup",
    "intel",
    "test",
)
CHANNELS = ("email", "whatsapp")

# Control characters, the Unicode line/paragraph separators and bidirectional overrides: none belongs in
# one line of an alert, and the last group can make text read differently from what it is.
_UNSAFE = re.compile("[\x00-\x1f\x7f-\x9f  ‎‏‪-‮⁦-⁩]+")


# Everything but newline and tab: PostgreSQL refuses NUL outright, and no alert needs the rest.
_STORAGE_UNSAFE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _storable(text: str) -> str:
    return _STORAGE_UNSAFE.sub("", text)


def _storable_detail(detail: dict[str, Any]) -> dict[str, Any]:
    """The same for a JSON document: a string with a NUL in it cannot be stored in ``jsonb``."""
    return json.loads(json.dumps(detail, default=str).replace(chr(92) + "u0000", ""))


def severity_rank(value: str) -> int:
    try:
        return SEVERITIES.index(value)
    except ValueError:
        raise ValueError(f"unknown severity {value!r}") from None


def clean(text: Any, limit: int = 200) -> str:
    """One safe line from untrusted text: no control characters, collapsed spaces, at most ``limit``."""
    one = " ".join(_UNSAFE.sub(" ", str(text or "")).split())
    return one if len(one) <= limit else one[: max(limit - 1, 1)].rstrip() + "…"


def quoted(text: Any, limit: int = 120) -> str:
    """Untrusted text, visibly marked as somebody else's words."""
    return f"“{clean(text, limit)}”"


def fmt_duration(seconds: float) -> str:
    """``3 days 4 h``, ``23 h 10 min``, ``12 min``: how long, in words a person reads at a glance."""
    minutes = max(int(seconds // 60), 0)
    days, rest = divmod(minutes, 1440)
    hours, mins = divmod(rest, 60)
    if days:
        return f"{days} day{'s' if days != 1 else ''} {hours} h"
    if hours:
        return f"{hours} h {mins} min"
    return f"{mins} min"


def fmt_when(moment: Any) -> str:
    """A moment in UTC, unambiguous. (The feed's closing times are fixed UTC-05:00; see OPEN_QUESTIONS 28.)"""
    if moment is None:
        return "unknown"
    return moment.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def mask_email(address: str) -> str:
    local, _, domain = address.partition("@")
    return f"{local[:1]}***@{domain}" if domain else "***"


def mask_number(number: str) -> str:
    return "…" + number[-4:] if number else "?"


@dataclass(frozen=True)
class Draft:
    """A notification not yet written."""

    dedupe_key: str
    kind: str
    severity: str
    title: str
    body: str
    rfp_id: Any = None
    detail: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"unknown notification kind {self.kind!r}")
        severity_rank(self.severity)
        if not self.dedupe_key.strip() or not self.title.strip():
            raise ValueError("a notification needs a key and a title")


def planned_channels(settings: Settings, severity: str) -> list[str]:
    """The outside channels this severity would use, from the settings alone."""
    if severity_rank(severity) < severity_rank(settings.NOTIFY_EXTERNAL_MIN_SEVERITY):
        return []
    channels = []
    if settings.NOTIFY_EMAIL_TO.strip():
        channels.append("email")
    if settings.NOTIFY_WHATSAPP_TO.strip():
        channels.append("whatsapp")
    return channels


def destination_for(settings: Settings, channel: str) -> str:
    return (
        settings.NOTIFY_EMAIL_TO.strip()
        if channel == "email"
        else settings.NOTIFY_WHATSAPP_TO.strip()
    )


def masked_destination(settings: Settings, channel: str) -> str:
    value = destination_for(settings, channel)
    return mask_email(value) if channel == "email" else mask_number(value)


async def _insert(conn: AsyncConnection, draft: Draft, settings: Settings) -> str | None:
    cur = await conn.execute(
        """
        INSERT INTO notifications (dedupe_key, kind, severity, rfp_id, title, body, detail)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (tenant_id, dedupe_key) DO NOTHING
        RETURNING id
        """,
        (
            draft.dedupe_key,
            draft.kind,
            draft.severity,
            as_uuid_or_none(draft.rfp_id),
            _storable(draft.title)[:300],
            _storable(draft.body)[:4000],
            Jsonb(_storable_detail(draft.detail)),
        ),
    )
    row = await cur.fetchone()
    if row is None:
        return None
    for channel in planned_channels(settings, draft.severity):
        await conn.execute(
            """
            INSERT INTO notification_deliveries (notification_id, channel, destination)
            VALUES (%s, %s, %s)
            """,
            (row["id"], channel, masked_destination(settings, channel)),
        )
    return str(row["id"])


async def publish(
    drafts: list[Draft],
    *,
    db: Database | None = None,
    settings: Settings | None = None,
    failures: list[str] | None = None,
) -> list[str]:
    """Write each notification that does not exist yet. Returns the ids of the new ones.

    One query finds which drafts already exist (so a sweep that sees a thousand old items costs one query,
    not a thousand transactions). Each new draft is its own transaction, so one bad draft cannot lose the
    others; a draft that could not be written is logged AND its key is appended to ``failures`` if the caller
    passed a list, so the caller can say so instead of reporting a clean run.
    """
    db = db or get_db()
    settings = settings or await effective_settings(db)
    created: list[str] = []
    if not drafts:
        return created
    known = {
        r["dedupe_key"]
        for r in await db.fetch_all(
            "SELECT dedupe_key FROM notifications WHERE dedupe_key = ANY(%s)",
            ([d.dedupe_key for d in drafts],),
        )
    }
    for draft in drafts:
        if draft.dedupe_key in known:
            continue
        try:
            async with db.transaction() as conn:
                new_id = await _insert(conn, draft, settings)
        except Exception:  # noqa: BLE001 - one bad draft must not stop the rest being written
            logger.exception("could not write notification %s", draft.dedupe_key)
            if failures is not None:
                failures.append(draft.dedupe_key)
            continue
        if new_id:
            created.append(new_id)
    return created


# ------------------------------------------------------------------------------------- reading


async def list_notifications(
    *,
    unread_only: bool = False,
    rfp_id: Any = None,
    kind: str | None = None,
    limit: int = 100,
    db: Database | None = None,
) -> list[dict[str, Any]]:
    clauses, params = ["TRUE"], []
    if unread_only:
        clauses.append("n.read_at IS NULL")
    if rfp_id is not None:
        clauses.append("n.rfp_id = %s")
        params.append(as_uuid(rfp_id))
    if kind is not None:
        clauses.append("n.kind = %s")
        params.append(kind)
    params.append(max(1, min(limit, 500)))
    return await (db or get_db()).fetch_all(
        f"""
        SELECT n.*, r.title AS bid_title, r.solicitation_number,
               COALESCE((SELECT jsonb_agg(jsonb_build_object(
                            'channel', d.channel, 'status', d.status, 'destination', d.destination,
                            'attempts', d.attempts, 'error', d.error, 'finished_at', d.finished_at)
                            ORDER BY d.channel)
                           FROM notification_deliveries d WHERE d.notification_id = n.id),
                        '[]'::jsonb) AS deliveries
          FROM notifications n LEFT JOIN rfps r ON r.id = n.rfp_id
         WHERE {" AND ".join(clauses)}
         ORDER BY n.created_at DESC, n.id LIMIT %s
        """,  # noqa: S608 - the clauses are fixed text; every value is a parameter
        tuple(params),
    )


async def unread_count(*, db: Database | None = None) -> int:
    return int(
        await (db or get_db()).fetch_val("SELECT count(*) FROM notifications WHERE read_at IS NULL")
        or 0
    )


async def mark_read(notification_id: Any, *, by: str, db: Database | None = None) -> dict[str, Any]:
    if not by.strip():
        raise ValueError("marking a notification read needs who")
    db = db or get_db()
    row = await db.fetch_one(
        "UPDATE notifications SET read_at = now(), read_by = %s "
        "WHERE id = %s AND read_at IS NULL RETURNING *",
        (by, as_uuid(notification_id)),
    )
    if row is not None:
        return row
    existing = await db.fetch_one(
        "SELECT * FROM notifications WHERE id = %s", (as_uuid(notification_id),)
    )
    if existing is None:
        raise NotFound(f"notification {notification_id} not found")
    return existing  # already read: reading twice is not an error


async def mark_all_read(*, by: str, db: Database | None = None) -> int:
    if not by.strip():
        raise ValueError("marking notifications read needs who")
    rows = await (db or get_db()).fetch_all(
        "UPDATE notifications SET read_at = now(), read_by = %s WHERE read_at IS NULL RETURNING id",
        (by,),
    )
    return len(rows)
