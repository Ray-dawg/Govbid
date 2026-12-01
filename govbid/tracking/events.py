"""Work out what a person should be told, from the state of the database.

Every scan here is **level-triggered**: it looks at the current state (an open escalation, a pending
approval, a tender change in the last two days, a submission that finished) and returns a draft for each
thing worth saying, with a stable key. Writing a draft whose key already exists does nothing, so a scan
can be run every minute, by any number of workers, after a crash, and each thing is still said once.

No scan writes anything but the notification, and none can approve, advance, send or change a setting.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from govbid.config import Settings
from govbid.db import Database
from govbid.repo import escalations as esc
from govbid.tracking import notify
from govbid.tracking.notify import Draft

_URGENT_ESCALATIONS = {
    esc.SUBMISSION_FAILED,
    esc.SUBMISSION_UNCERTAIN,
    esc.SUBMISSION_TOO_LATE,
    esc.TENDER_CANCELLED,
    esc.TENDER_CLOSED,
}

_GATE_WORDS = {
    "qualification": "go / no-go decision",
    "compliance": "review of the draft",
    "submission": "final approval to send",
}


def _bid(row: dict[str, Any]) -> str:
    sol = (
        f" ({notify.clean(row.get('solicitation_number'), 40)})"
        if row.get("solicitation_number")
        else ""
    )
    return f"{notify.quoted(row['title'])}{sol}"


def _words(kind: str) -> str:
    return kind.replace("_", " ")


def _closing_line(closing: datetime | None, now: datetime) -> str:
    if closing is None:
        return ""
    left = (closing - now).total_seconds()
    if left <= 0:
        return f" The tender closed at {notify.fmt_when(closing)}."
    return f" It closes in {notify.fmt_duration(left)} ({notify.fmt_when(closing)})."


# ------------------------------------------------------------------------------- the human queue


async def escalations(db: Database, settings: Settings, now: datetime) -> list[Draft]:
    rows = await db.fetch_all(
        """
        SELECT e.id, e.kind, e.reason, r.id AS rfp_id, r.title, r.solicitation_number
          FROM escalations e JOIN rfps r ON r.id = e.rfp_id
         WHERE e.resolved_at IS NULL ORDER BY e.created_at
        """
    )
    return [
        Draft(
            dedupe_key=f"escalation:{r['id']}",
            kind="escalation",
            severity="urgent" if r["kind"] in _URGENT_ESCALATIONS else "attention",
            rfp_id=r["rfp_id"],
            title=f"Needs you ({_words(r['kind'])}): {notify.clean(r['title'], 80)}",
            body=(
                f"{_bid(r)}: {notify.clean(r['reason'], 600)}\n"
                "This bid will not move until a person resolves it."
            ),
            detail={"escalation_id": str(r["id"]), "escalation_kind": r["kind"]},
        )
        for r in rows
    ]


async def approvals(db: Database, settings: Settings, now: datetime) -> list[Draft]:
    rows = await db.fetch_all(
        """
        SELECT a.id, a.checkpoint_type, r.id AS rfp_id, r.title, r.solicitation_number, r.closing_date
          FROM approval_queue a JOIN rfps r ON r.id = a.rfp_id
         WHERE a.status = 'pending' ORDER BY a.created_at
        """
    )
    out = []
    for r in rows:
        gate = _GATE_WORDS.get(r["checkpoint_type"], r["checkpoint_type"])
        soon = r["closing_date"] is not None and (r["closing_date"] - now) <= timedelta(hours=24)
        out.append(
            Draft(
                dedupe_key=f"approval:{r['id']}",
                kind="approval",
                severity="urgent" if soon else "attention",
                rfp_id=r["rfp_id"],
                title=f"Waiting for your {gate}: {notify.clean(r['title'], 80)}",
                body=f"{_bid(r)} is waiting for your {gate}.{_closing_line(r['closing_date'], now)}",
                detail={"approval_id": str(r["id"]), "checkpoint": r["checkpoint_type"]},
            )
        )
    return out


# ------------------------------------------------------------------------------ the tender itself

_TENDER_EVENTS = (
    "amended",
    "closing_date_changed",
    "cancelled",
    "closed",
    "reopened",
    "missing",
    "scope_changed",
)


async def tender_changes(db: Database, settings: Settings, now: datetime) -> list[Draft]:
    since = now - timedelta(hours=settings.NOTIFY_EVENT_LOOKBACK_HOURS)
    rows = await db.fetch_all(
        """
        SELECT te.id, te.kind, te.detail, r.id AS rfp_id, r.title, r.solicitation_number,
               bs.current_stage AS stage
          FROM tender_events te
          JOIN rfps r ON r.id = te.rfp_id
          JOIN bid_state bs ON bs.rfp_id = r.id
         WHERE te.kind = ANY(%s) AND te.created_at > %s AND bs.current_stage <> 'discovered'
         ORDER BY te.id
        """,
        (list(_TENDER_EVENTS), since),
    )
    out = []
    for r in rows:
        submitted = r["stage"] == "submitted"
        kind, detail = r["kind"], r["detail"] or {}
        severity = "attention"
        if kind == "closing_date_changed":
            to = detail.get("to")
            direction = detail.get("direction", "")
            what = f"The closing time moved {direction}" + (
                f": {detail.get('from', '?')} → {to}." if to else "."
            )
            severity = "urgent" if direction == "earlier" else "attention"
        elif kind == "amended":
            number = notify.clean(detail.get("to_amendment"), 20)
            changed = ", ".join(
                notify.clean(f, 30) for f in (detail.get("changed_fields") or [])[:8]
            )
            what = "The tender was amended" + (f" (amendment {number})" if number else "")
            what += f"; changed: {changed}." if changed else "."
            if detail.get("material") is False:
                severity = "info"  # a wording or metadata change: in the inbox, not an alert
        elif kind == "cancelled":
            what, severity = "The buyer cancelled this tender.", "urgent"
        elif kind == "closed":
            what = "The tender is now closed."
            severity = "info" if submitted else "urgent"
        elif kind == "reopened":
            what = "The tender is listed as open again."
        elif kind == "missing":
            what = "The tender is no longer listed as open, and no cancellation was published."
        else:
            what = "Whether this tender is in scope changed."
        if (
            submitted
            and kind in ("amended", "closing_date_changed")
            and not (kind == "amended" and detail.get("material") is False)
        ):
            what += (
                " You already submitted a bid: read the change, because the buyer may expect an "
                "updated bid."
            )
            severity = "urgent"
        out.append(
            Draft(
                dedupe_key=f"tender-event:{r['id']}",
                kind="tender_change",
                severity=severity,
                rfp_id=r["rfp_id"],
                title=f"Tender {_words(kind)}: {notify.clean(r['title'], 80)}",
                body=f"{_bid(r)}: {what}",
                detail={"tender_event_id": r["id"], "event": kind, "stage": r["stage"]},
            )
        )
    return out


# ----------------------------------------------------------------------------------- submissions


async def submissions(db: Database, settings: Settings, now: datetime) -> list[Draft]:
    since = now - timedelta(hours=settings.NOTIFY_EVENT_LOOKBACK_HOURS)
    rows = await db.fetch_all(
        """
        SELECT s.id, s.channel, s.mode, s.status, s.destination, s.authorisation, s.authorised_by,
               s.finished_at, s.error, s.receipt, r.id AS rfp_id, r.title, r.solicitation_number,
               r.closing_date
          FROM submissions s JOIN rfps r ON r.id = s.rfp_id
         WHERE s.status <> 'sending'
           AND (s.status IN ('awaiting_confirmation', 'unknown')
                OR COALESCE(s.finished_at, s.created_at) > %s)
         ORDER BY s.created_at
        """,
        (since,),
    )
    out = []
    for s in rows:
        status = s["status"]
        where = notify.clean(s["destination"], 120)
        closing = _closing_line(s["closing_date"], now)
        if status == "sent" and s["channel"] == "email":
            severity, title = "attention", "Bid sent"
            by = "the owner's release policy" if s["authorisation"] == "policy" else "your approval"
            body = (
                f"{_bid(s)} was accepted by our mail server for {where} at "
                f"{notify.fmt_when(s['finished_at'])}, released by {by}. Acceptance by our mail server is "
                "not receipt by the buyer: watch for their acknowledgement and record it in the app."
            )
        elif status == "sent":
            severity, title = "info", "Bid recorded as submitted by hand"
            body = f"{_bid(s)}: you confirmed it was submitted by hand ({s['authorised_by']})."
        elif status == "rehearsed":
            severity, title = "info", "Bid rehearsed, nothing sent"
            body = (
                f"{_bid(s)}: dry-run is on, so the exact message was prepared and kept but NOT sent. "
                "Switch dry-run off and approve again to send it."
            )
        elif status == "awaiting_confirmation":
            severity, title = "urgent", "Package ready: submit it by hand"
            body = (
                f"{_bid(s)} cannot be sent by the system (channel: {s['channel']}). The finished "
                f"package is ready for you to submit yourself, then confirm it in the app with the "
                f"reference you were given.{closing}"
            )
        elif status == "failed":
            severity, title = "urgent", "Sending the bid failed"
            body = (
                f"{_bid(s)}: nothing was sent. {notify.clean(s['error'], 400)} "
                f"It needs a person.{closing}"
            )
        else:  # unknown
            severity, title = "urgent", "Not known whether the bid was sent"
            body = (
                f"{_bid(s)}: the connection failed while the bid was being handed over, so it may "
                "have been delivered. It will NOT be sent again automatically. Check the mailbox, then "
                f"confirm or cancel it in the app.{closing}"
            )
        out.append(
            Draft(
                dedupe_key=f"submission:{s['id']}:{status}",
                kind="submission",
                severity=severity,
                rfp_id=s["rfp_id"],
                title=f"{title}: {notify.clean(s['title'], 80)}",
                body=body,
                detail={"submission_id": str(s["id"]), "status": status, "channel": s["channel"]},
            )
        )
    return out


# ------------------------------------------------------------------ after the bid is in the buyer's hands

_RESPONSES = (
    "acknowledged",
    "clarification_requested",
    "shortlisted",
    "won",
    "lost",
    "buyer_cancelled",
    "withdrawn",
)


async def outcome_facts(db: Database, settings: Settings, now: datetime) -> list[Draft]:
    since = now - timedelta(hours=settings.NOTIFY_EVENT_LOOKBACK_HOURS)
    rows = await db.fetch_all(
        """
        SELECT o.id, o.kind, o.detail, r.id AS rfp_id, r.title, r.solicitation_number
          FROM bid_outcomes o JOIN rfps r ON r.id = o.rfp_id
         WHERE o.source <> 'operator' AND o.created_at > %s ORDER BY o.created_at
        """,
        (since,),
    )
    out = []
    for o in rows:
        d = o["detail"] or {}
        if o["kind"] == "award_notice_found":
            vendor = notify.clean(d.get("vendor_name"), 120) or "an unnamed vendor"
            same = d.get("same_name_as_ours")
            hint = (
                "The vendor's name matches our legal name."
                if same is True
                else "The vendor's name does NOT match our legal name (names can be spelled differently)."
                if same is False
                else "We could not compare it with our legal name."
            )
            value = f" for {d['award_value']:,.2f}" if d.get("award_value") else ""
            out.append(
                Draft(
                    dedupe_key=f"outcome:{o['id']}",
                    kind="award_notice",
                    severity="attention",
                    rfp_id=o["rfp_id"],
                    title=f"Award notice published: {notify.clean(o['title'], 80)}",
                    body=(
                        f"{_bid(o)}: an award notice names {vendor}{value}. {hint} This is a lead, "
                        "not a verdict: read the notice and record the outcome yourself."
                        + (
                            f"\n{notify.clean(d.get('source_url'), 300)}"
                            if d.get("source_url")
                            else ""
                        )
                    ),
                    detail={"outcome_id": str(o["id"]), "same_name_as_ours": same},
                )
            )
        elif o["kind"] == "buyer_cancelled":
            out.append(
                Draft(
                    dedupe_key=f"outcome:{o['id']}",
                    kind="outcome",
                    severity="urgent",
                    rfp_id=o["rfp_id"],
                    title=f"Buyer cancelled the tender: {notify.clean(o['title'], 80)}",
                    body=f"{_bid(o)}: the CanadaBuys feed reports this tender as cancelled after you submitted.",
                    detail={"outcome_id": str(o["id"])},
                )
            )
    return out


async def missing_acknowledgements(db: Database, settings: Settings, now: datetime) -> list[Draft]:
    """A bid accepted by our mail server with no buyer response recorded after ``ACK_EXPECTED_HOURS``."""
    cutoff = now - timedelta(hours=settings.ACK_EXPECTED_HOURS)
    rows = await db.fetch_all(
        """
        SELECT s.id, s.destination, s.finished_at, r.id AS rfp_id, r.title, r.solicitation_number,
               r.closing_date
          FROM submissions s
          JOIN rfps r ON r.id = s.rfp_id
          JOIN bid_state bs ON bs.rfp_id = r.id
         WHERE s.mode = 'live' AND s.channel = 'email' AND s.status = 'sent'
           AND s.finished_at < %s AND bs.current_stage = 'submitted'
           AND NOT EXISTS (SELECT 1 FROM bid_outcomes o
                            WHERE o.rfp_id = s.rfp_id AND o.kind = ANY(%s))
        """,
        (cutoff, list(_RESPONSES)),
    )
    out = []
    for r in rows:
        open_still = r["closing_date"] is not None and r["closing_date"] > now
        out.append(
            Draft(
                dedupe_key=f"ack-missing:{r['id']}",
                kind="acknowledgement",
                severity="urgent" if open_still else "attention",
                rfp_id=r["rfp_id"],
                title=f"No acknowledgement yet: {notify.clean(r['title'], 80)}",
                body=(
                    f"{_bid(r)} was accepted by our mail server at {notify.fmt_when(r['finished_at'])}, "
                    f"but no reply from the buyer is recorded after {settings.ACK_EXPECTED_HOURS} hours. "
                    "Check the bid mailbox and the tender notice; if the buyer has acknowledged it, "
                    "record that in the app."
                    + (
                        " The tender is still open, so there is time to send it again by hand "
                        "if it never arrived."
                        if open_still
                        else ""
                    )
                ),
                detail={"submission_id": str(r["id"])},
            )
        )
    return out


async def outcome_followups(db: Database, settings: Settings, now: datetime) -> list[Draft]:
    cutoff = now - timedelta(days=settings.OUTCOME_FOLLOWUP_DAYS)
    rows = await db.fetch_all(
        """
        SELECT r.id AS rfp_id, r.title, r.solicitation_number, r.closing_date
          FROM rfps r JOIN bid_state bs ON bs.rfp_id = r.id
         WHERE bs.current_stage = 'submitted' AND r.closing_date IS NOT NULL AND r.closing_date < %s
           AND NOT EXISTS (SELECT 1 FROM bid_outcomes o
                            WHERE o.rfp_id = r.id AND o.kind IN ('won', 'lost', 'buyer_cancelled', 'withdrawn'))
        """,
        (cutoff,),
    )
    return [
        Draft(
            dedupe_key=f"followup:{r['rfp_id']}",
            kind="followup",
            severity="attention",
            rfp_id=r["rfp_id"],
            title=f"No outcome recorded yet: {notify.clean(r['title'], 80)}",
            body=(
                f"{_bid(r)} closed {notify.fmt_when(r['closing_date'])}, over "
                f"{settings.OUTCOME_FOLLOWUP_DAYS} days ago, and no outcome has been recorded. Look for "
                "the award notice on CanadaBuys, or ask the buyer, and record what you find."
            ),
            detail={},
        )
        for r in rows
    ]


async def intel_ready(db: Database, settings: Settings, now: datetime) -> list[Draft]:
    since = now - timedelta(hours=settings.NOTIFY_EVENT_LOOKBACK_HOURS)
    rows = await db.fetch_all(
        """
        SELECT i.id, r.id AS rfp_id, r.title, r.solicitation_number
          FROM bid_intel i JOIN rfps r ON r.id = i.rfp_id WHERE i.created_at > %s
        """,
        (since,),
    )
    return [
        Draft(
            dedupe_key=f"intel:{r['id']}",
            kind="intel",
            severity="info",
            rfp_id=r["rfp_id"],
            title=f"Competitive intelligence ready: {notify.clean(r['title'], 80)}",
            body=f"{_bid(r)}: an advisory intelligence summary is ready. It is a reading aid; nothing uses it.",
            detail={"intel_id": str(r["id"])},
        )
        for r in rows
    ]


ALL = (
    escalations,
    approvals,
    tender_changes,
    submissions,
    outcome_facts,
    missing_acknowledgements,
    outcome_followups,
    intel_ready,
)
