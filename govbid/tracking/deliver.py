"""Send the notifications that are due to the outside channels, once, and only when allowed.

Each delivery is one row. The rules, each pinned by a test:

  * kill switch on  -> nothing leaves and nothing is changed: deliveries stay pending until it is lifted;
  * dry-run on      -> nothing leaves; the message that WOULD have gone is kept (status ``would_send``)
                       and audited. Dry-run is ON until the owner turns it off;
  * a recipient comes from the settings only, and a WhatsApp recipient must also be on the allowlist;
  * the attempt is recorded (and audited) BEFORE the message is handed over; if the audit write fails
    nothing is sent;
  * the kill switch and dry-run are looked at again at the last moment;
  * "refused before the message was accepted" may be tried again a few times; "the connection died while
    the message was being handed over" is ``unknown`` and is NEVER retried (an alert may arrive twice
    if a person re-sends it; it must not arrive in a loop);
  * at most ``NOTIFY_MAX_EXTERNAL_PER_DAY`` non-urgent alerts per channel per 24 hours. Urgent alerts are
    exempt: they are one per event and a person must not miss them.

A notification is always in the inbox whatever happens here.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import format_datetime, make_msgid
from typing import Any

from govbid.config import Settings
from govbid.db import Database, Jsonb, get_db
from govbid.safety import audit, controls
from govbid.services import whatsapp_service
from govbid.submission.adapters.base import NotSent, Uncertain, valid_address
from govbid.submission.adapters.email import _is_local, smtp_transfer
from govbid.tenancy.effective import effective_settings
from govbid.tracking import notify

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
# Urgent alerts are exempt from the ordinary daily cap, but not from every cap: a source that keeps
# producing "urgent" events (a notice republished over and over) is bounded at this multiple of it.
URGENT_CEILING_FACTOR = 5
BACKOFF_SECONDS = (60, 300, 1800)
ACTOR = "system:notifications"


@dataclass
class DeliveryReport:
    sent: int = 0
    would_send: int = 0
    suppressed: int = 0
    retry_later: int = 0
    failed: int = 0
    unknown: int = 0
    held: bool = False  # the kill switch is on: nothing was attempted

    def total(self) -> int:
        return (
            self.sent
            + self.would_send
            + self.suppressed
            + self.retry_later
            + self.failed
            + self.unknown
        )


# ------------------------------------------------------------------------------------ rendering


def render_email(settings: Settings, row: dict[str, Any]) -> tuple[str, str, bytes]:
    """``(sender, recipient, raw message)``. Raises ``NotSent`` if it cannot be built safely."""
    sender = (settings.NOTIFY_FROM or settings.SUBMISSION_FROM).strip()
    recipient = settings.NOTIFY_EMAIL_TO.strip()
    if not valid_address(sender):
        raise NotSent("alert emails need NOTIFY_FROM (or SUBMISSION_FROM) to be a valid address")
    if not valid_address(recipient):
        raise NotSent("NOTIFY_EMAIL_TO is not a valid address")
    msg = EmailMessage(policy=SMTP)
    msg["From"] = sender
    msg["To"] = recipient
    msg["Subject"] = f"[GovBid {row['severity']}] {notify.clean(row['title'], 150)}"
    msg["Date"] = format_datetime(datetime.now(UTC))
    msg["Message-ID"] = make_msgid(domain=sender.rpartition("@")[2] or "govbid.invalid")
    msg["X-GovBid-Notification"] = str(row["notification_id"])
    msg.set_content(
        f"{row['body']}\n\n--\nGovBid sent this automatically. Open the app for the details; "
        "replying to this message does nothing."
    )
    return sender, recipient, msg.as_bytes()


def render_whatsapp(row: dict[str, Any]) -> str:
    return f"GovBid ({row['severity']}): {row['title']}\n\n{row['body']}"[:1500]


def smtp_problem(settings: Settings) -> str | None:
    if not settings.SMTP_HOST.strip():
        return "the email channel is not configured: this business has no mail server set"
    if settings.SMTP_SECURITY == "none" and not _is_local(settings.SMTP_HOST):
        return "alerts are never sent unencrypted to a host other than this machine"
    return None


def whatsapp_problem(settings: Settings) -> str | None:
    to = settings.NOTIFY_WHATSAPP_TO.strip()
    if not (settings.WHATSAPP_PHONE_NUMBER_ID and settings.WHATSAPP_ACCESS_TOKEN):
        return "WhatsApp is not configured (WHATSAPP_PHONE_NUMBER_ID, WHATSAPP_ACCESS_TOKEN)"
    if not settings.whatsapp_allowed_senders():
        return "WhatsApp is not available to this business (the platform has it switched off, or no number is verified)"
    if to not in settings.whatsapp_allowed_senders():
        return "NOTIFY_WHATSAPP_TO is not one of this business's registered WhatsApp numbers"
    return None


def _problem(settings: Settings, row: dict[str, Any]) -> str | None:
    """Why this delivery cannot be made at all (as opposed to failing in flight), or ``None``."""
    if row["channel"] == "email":
        if not settings.NOTIFY_EMAIL_TO.strip():
            return "no recipient is configured (NOTIFY_EMAIL_TO)"
        return smtp_problem(settings)
    if not settings.NOTIFY_WHATSAPP_TO.strip():
        return "no recipient is configured (NOTIFY_WHATSAPP_TO)"
    return whatsapp_problem(settings)


# -------------------------------------------------------------------------------------- the loop


_CLAIM = """
SELECT d.id AS delivery_id, d.notification_id, d.channel, d.attempts,
       n.kind, n.severity, n.title, n.body, n.rfp_id, n.dedupe_key, n.detail, n.created_at
  FROM notification_deliveries d JOIN notifications n ON n.id = d.notification_id
 WHERE d.status = 'pending' AND d.not_before <= COALESCE(%s::timestamptz, now())
 ORDER BY (n.severity = 'urgent') DESC, d.created_at, d.id
 LIMIT 1
   FOR UPDATE OF d SKIP LOCKED
"""


async def deliver_due(
    *,
    db: Database | None = None,
    settings: Settings | None = None,
    now: datetime | None = None,
    limit: int = 25,
) -> DeliveryReport:
    """Make every delivery that is due (up to ``limit``). Safe to run from any number of workers."""
    db = db or get_db()
    settings = settings or await effective_settings(db)
    # When the caller does not pin the time (a test time-travelling does), "due" is judged by the database's
    # own clock, the one that stamped the rows, so a row written a moment ago is never "not yet due".
    pinned = now
    now = pinned or datetime.now(UTC)
    report = DeliveryReport()
    for turn in range(limit):
        c = await controls.get_controls(db=db)
        if c.kill_switch:
            report.held = True
            break
        if turn == 0 and not c.dry_run:
            await rearm(db=db, settings=settings, now=now)
        step = await _one(db, settings, now, pinned)
        if step is None:
            break
        _count(report, step)
    return report


def _count(report: DeliveryReport, step: str) -> None:
    if step == "sent":
        report.sent += 1
    elif step == "would_send":
        report.would_send += 1
    elif step == "suppressed":
        report.suppressed += 1
    elif step == "retry_later":
        report.retry_later += 1
    elif step == "failed":
        report.failed += 1
    elif step == "unknown":
        report.unknown += 1


async def _one(
    db: Database, settings: Settings, now: datetime, pinned: datetime | None = None
) -> str | None:
    """Claim and make ONE delivery. Returns what became of it, or ``None`` when nothing was due."""
    # ---- transaction 1: decide, and record the attempt before making it ----------------------
    async with db.transaction() as conn:
        cur = await conn.execute(_CLAIM, (pinned,))
        row = await cur.fetchone()
        if row is None:
            return None
        did, channel = row["delivery_id"], row["channel"]
        # Read on the connection already held: asking the pool for a second one while holding this one
        # can deadlock a busy pool.
        c = await _controls_on(conn)
        if c.kill_switch:  # it came on since the loop looked: leave the row exactly as it is
            return None

        stale = await _stale_reason(conn, row, settings, now)
        if stale is not None:
            await conn.execute(
                "UPDATE notification_deliveries SET status = 'suppressed', error = %s, "
                "finished_at = %s WHERE id = %s",
                ("not sent: " + stale, now, did),
            )
            return "suppressed"

        problem = _problem(settings, row)
        message: Any = None
        if problem is None:
            try:
                message = (
                    render_email(settings, row) if channel == "email" else render_whatsapp(row)
                )
            except NotSent as exc:
                problem = str(exc)
        if problem is not None:
            # A setup problem is the owner's to fix, and fixing it must not lose the alert: it waits (and
            # is dropped as stale if the fix takes longer than ``NOTIFY_MAX_AGE_HOURS``).
            await conn.execute(
                "UPDATE notification_deliveries SET error = %s, not_before = %s WHERE id = %s",
                (problem[:500], now + timedelta(minutes=5), did),
            )
            return "retry_later"

        if c.dry_run:
            await conn.execute(
                "UPDATE notification_deliveries SET status = 'would_send', finished_at = %s, "
                "receipt = %s WHERE id = %s",
                (
                    now,
                    Jsonb(
                        {
                            "dry_run": True,
                            "channel": channel,
                            "subject": notify.clean(row["title"], 150),
                            "preview": row["body"][:300],
                            "note": "dry-run is on: this alert was NOT sent",
                        }
                    ),
                    did,
                ),
            )
            await audit.record(
                "outbound",
                ACTOR,
                rfp_id=row["rfp_id"],
                subject=f"notification:{channel}",
                detail={
                    "notification_id": str(row["notification_id"]),
                    "would_send": True,
                    "to": notify.masked_destination(settings, channel),
                    "title": notify.clean(row["title"], 120),
                },
                conn=conn,
            )
            return "would_send"

        urgent = row["severity"] == "urgent"
        if await _over_cap(conn, channel, settings, now, urgent=urgent):
            limit_now = settings.NOTIFY_MAX_EXTERNAL_PER_DAY * (
                URGENT_CEILING_FACTOR if urgent else 1
            )
            await conn.execute(
                "UPDATE notification_deliveries SET status = 'suppressed', error = %s, "
                "finished_at = %s WHERE id = %s",
                (
                    f"not sent: {limit_now} alerts per 24 hours already left by {channel}; "
                    "it is in the inbox",
                    now,
                    did,
                ),
            )
            return "suppressed"

        await conn.execute(
            "UPDATE notification_deliveries SET status = 'sending', attempts = attempts + 1 "
            "WHERE id = %s",
            (did,),
        )
        attempts = row["attempts"] + 1
        # An unaudited send must not happen: if this write fails, the whole transaction (including the
        # 'sending' row) is rolled back and nothing is sent.
        await audit.record(
            "outbound",
            ACTOR,
            rfp_id=row["rfp_id"],
            subject=f"notification:{channel}",
            detail={
                "notification_id": str(row["notification_id"]),
                "would_send": False,
                "attempt": attempts,
                "to": notify.masked_destination(settings, channel),
                "title": notify.clean(row["title"], 120),
            },
            conn=conn,
        )

    # ---- the last moment ---------------------------------------------------------------------------
    c = await controls.get_controls(db=db)
    if c.kill_switch or c.dry_run:
        await _finish(
            db,
            did,
            "pending",
            error="held back at the last moment (kill switch or dry-run was switched on)",
            attempts=attempts - 1,
            not_before=now + timedelta(seconds=BACKOFF_SECONDS[0]),
        )
        return "retry_later"

    # ---- the send ----------------------------------------------------------------------------------
    try:
        if channel == "email":
            sender, recipient, raw = message
            code, reply = await asyncio.to_thread(smtp_transfer, settings, sender, [recipient], raw)
            receipt = {
                "smtp_response": f"{code} {reply}",
                "accepted_at": datetime.now(UTC).isoformat(),
            }
        else:
            wamid = await whatsapp_service.send_text_checked(
                settings.WHATSAPP_PHONE_NUMBER_ID,
                settings.WHATSAPP_ACCESS_TOKEN,
                settings.NOTIFY_WHATSAPP_TO.strip(),
                message,
            )
            receipt = {"message_id": wamid, "accepted_at": datetime.now(UTC).isoformat()}
    except NotSent as exc:
        if attempts >= MAX_ATTEMPTS:
            await _finish(db, did, "failed", error=str(exc)[:500])
            return "failed"
        delay = BACKOFF_SECONDS[min(attempts, len(BACKOFF_SECONDS)) - 1]
        await _finish(
            db, did, "pending", error=str(exc)[:500], not_before=now + timedelta(seconds=delay)
        )
        return "retry_later"
    except Exception as exc:  # noqa: BLE001 - Uncertain, or anything we cannot account for
        # Whatever happened after the message may have left, it is not safe to send it again.
        await _finish(db, did, "unknown", error=f"{type(exc).__name__}: {exc}"[:500])
        if not isinstance(exc, Uncertain):
            logger.exception("notification delivery %s ended in an unexpected error", did)
        return "unknown"
    await _finish(db, did, "sent", receipt=receipt)
    return "sent"


class _Gate:
    """The two controls a delivery looks at, read on the caller's own connection."""

    def __init__(self, kill_switch: bool, dry_run: bool) -> None:
        self.kill_switch = kill_switch
        self.dry_run = dry_run


async def _controls_on(conn: Any) -> _Gate:
    # "halted" is the tenant's own kill switch OR the platform's OR a suspension (row security: this tenant's row)
    cur = await conn.execute(
        "SELECT tenant_halted(tenant_id) AS kill_switch, dry_run FROM system_controls"
    )
    row = await cur.fetchone()
    if row is None:  # fail closed, exactly as ``controls.get_controls`` does
        return _Gate(kill_switch=True, dry_run=True)
    return _Gate(bool(row["kill_switch"]), bool(row["dry_run"]))


async def _over_cap(
    conn: Any, channel: str, settings: Settings, now: datetime, *, urgent: bool = False
) -> bool:
    cur = await conn.execute(
        """
        SELECT count(*) AS n FROM notification_deliveries
         WHERE channel = %s AND status IN ('sent', 'sending', 'unknown') AND updated_at > %s
        """,
        (channel, now - timedelta(hours=24)),
    )
    limit = settings.NOTIFY_MAX_EXTERNAL_PER_DAY * (URGENT_CEILING_FACTOR if urgent else 1)
    return int((await cur.fetchone())["n"]) >= limit


async def _stale_reason(
    conn: Any, row: dict[str, Any], settings: Settings, now: datetime
) -> str | None:
    """Why this alert is no longer worth sending, or ``None``. An alert held back (kill switch, setup
    problem, a refusal) must not be flushed out later as if it were news: "closes in 3 h" for a bid that
    closed yesterday, or an item someone already resolved."""
    if now - row["created_at"] > timedelta(hours=settings.NOTIFY_MAX_AGE_HOURS):
        return f"it is over {settings.NOTIFY_MAX_AGE_HOURS} hours old; it is in the inbox"
    detail = row["detail"] or {}
    kind = row["kind"]
    if kind == "deadline" and not detail.get("missed") and detail.get("closing_at"):
        try:
            closing = datetime.fromisoformat(str(detail["closing_at"]))
        except ValueError:
            return None
        if closing <= now:
            return "the closing time it warned about has passed"
    if kind == "escalation" and detail.get("escalation_id"):
        cur = await conn.execute(
            "SELECT resolved_at IS NOT NULL AS done FROM escalations WHERE id = %s",
            (detail["escalation_id"],),
        )
        found = await cur.fetchone()
        if found is not None and found["done"]:
            return "the item it was about has been resolved"
    if kind == "approval" and detail.get("approval_id"):
        cur = await conn.execute(
            "SELECT status FROM approval_queue WHERE id = %s", (detail["approval_id"],)
        )
        found = await cur.fetchone()
        if found is not None and found["status"] != "pending":
            return "the approval it asked for has been decided"
    return None


async def rearm(*, db: Database, settings: Settings, now: datetime) -> int:
    """Called when delivery is live. Alerts still fresh enough to matter that never left (rehearsed in
    dry-run, or raised before a recipient was configured) are queued, so going live does not silently drop
    what is still open. Older ones stay in the inbox only. Returns how many were queued."""
    cutoff = now - timedelta(hours=settings.NOTIFY_MAX_AGE_HOURS)
    minimum = notify.severity_rank(settings.NOTIFY_EXTERNAL_MIN_SEVERITY)
    severities = [s for s in notify.SEVERITIES if notify.severity_rank(s) >= minimum]
    queued = 0
    async with db.transaction() as conn:
        cur = await conn.execute(
            """
            UPDATE notification_deliveries d
               SET status = 'pending', finished_at = NULL, not_before = %s,
                   error = 'queued again: dry-run was switched off'
              FROM notifications n
             WHERE n.id = d.notification_id AND d.status = 'would_send' AND n.created_at > %s
            """,
            (now, cutoff),
        )
        queued += cur.rowcount
        for channel in notify.CHANNELS:
            if not notify.destination_for(settings, channel):
                continue
            cur = await conn.execute(
                """
                INSERT INTO notification_deliveries (notification_id, channel, destination, not_before)
                SELECT n.id, %s, %s, %s FROM notifications n
                 WHERE n.created_at > %s AND n.severity = ANY(%s)
                   AND NOT EXISTS (SELECT 1 FROM notification_deliveries x
                                    WHERE x.notification_id = n.id AND x.channel = %s)
                """,
                (
                    channel,
                    notify.masked_destination(settings, channel),
                    now,
                    cutoff,
                    severities,
                    channel,
                ),
            )
            queued += cur.rowcount
    return queued


async def _finish(
    db: Database,
    delivery_id: Any,
    status: str,
    *,
    error: str | None = None,
    receipt: dict[str, Any] | None = None,
    attempts: int | None = None,
    not_before: datetime | None = None,
) -> None:
    """Record how an attempt ended. Only a delivery still ``sending`` can be finished."""
    sets = ["status = %s", "error = %s"]
    params: list[Any] = [status, error]
    if receipt is not None:
        sets.append("receipt = %s")
        params.append(Jsonb(receipt))
    if status in ("sent", "failed", "unknown"):
        sets.append("finished_at = now()")
    if attempts is not None:
        sets.append("attempts = %s")
        params.append(attempts)
    if not_before is not None:
        sets.append("not_before = %s")
        params.append(not_before)
    params.append(delivery_id)
    await db.execute(
        f"UPDATE notification_deliveries SET {', '.join(sets)} "  # noqa: S608 - fixed column names
        "WHERE id = %s AND status = 'sending'",
        tuple(params),
    )


async def recover_stuck(
    *, db: Database | None = None, settings: Settings | None = None, now: datetime | None = None
) -> int:
    """A delivery left ``sending`` by a worker that died is ``unknown``: it may have gone, so it is
    never sent again. Returns how many were marked."""
    settings = settings or await effective_settings(db)
    now = now or datetime.now(UTC)
    wait = max(settings.SMTP_TIMEOUT_SECONDS * 10, 600)
    rows = await (db or get_db()).fetch_all(
        """
        UPDATE notification_deliveries
           SET status = 'unknown', finished_at = %s,
               error = 'the worker stopped while this was being sent; it may have been delivered'
         WHERE status = 'sending' AND updated_at < %s
        RETURNING id
        """,
        (now, now - timedelta(seconds=wait)),
    )
    return len(rows)
