"""Closing-time tracking for bids that are still in progress.

A bid is *tracked* once a person has said yes to it (it is past ``discovered``) and until it is submitted.
For each one the sweep looks at the closing time and tells a person, once per threshold, as it nears.

Design choices, each deliberate:

  * **Reminders are keyed by the closing time they are about.** When the buyer moves the date, the
    reminders for the new date start again; the old date's are history.
  * **Only the tightest threshold already passed fires.** A tender first seen with three hours to go
    gets one "closes in 3 h" alert, not the whole 7 d / 3 d / 24 h / 4 h ladder at once.
  * **Severity comes from time, raised one step if the bid is waiting on a person.** A bid that is
    blocked on a decision only a person can make is more urgent than one that is simply moving. No
    attempt is made to guess how long a stage "should" take: that would be an invented number.
  * **A closing time that has passed with the bid unsubmitted is said once, urgently.** (Ingestion also
    raises an escalation when the feed shows the tender closed; this covers the days the feed has not
    been read.)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from govbid.config import Settings
from govbid.db import Database, get_db
from govbid.tenancy.effective import effective_settings
from govbid.tracking import notify
from govbid.tracking.notify import Draft

_QUERY = """
SELECT r.id, r.title, r.solicitation_number, r.closing_date, bs.current_stage AS stage,
       ARRAY(SELECT a.checkpoint_type FROM approval_queue a
              WHERE a.rfp_id = r.id AND a.status = 'pending' ORDER BY a.created_at) AS pending_approvals,
       ARRAY(SELECT e.kind FROM escalations e
              WHERE e.rfp_id = r.id AND e.resolved_at IS NULL ORDER BY e.created_at) AS open_escalations
  FROM rfps r JOIN bid_state bs ON bs.rfp_id = r.id
 WHERE bs.current_stage NOT IN ('discovered', 'submitted')
   AND r.status = 'active'
   AND r.closing_date IS NOT NULL
 ORDER BY r.closing_date, r.id
"""

_GATE = {
    "qualification": "your go / no-go decision",
    "compliance": "your review of the draft",
    "submission": "your final approval to send",
}


@dataclass(frozen=True)
class Tracked:
    rfp_id: Any
    title: str
    solicitation_number: str | None
    closing_at: datetime
    stage: str
    pending_approvals: tuple[str, ...]
    open_escalations: tuple[str, ...]

    def hours_left(self, now: datetime) -> float:
        return (self.closing_at - now).total_seconds() / 3600

    def waiting_on_a_person(self) -> list[str]:
        items = [_GATE.get(a, f"your approval ({a})") for a in self.pending_approvals]
        items += [
            f"an open item in the human queue ({e.replace('_', ' ')})"
            for e in self.open_escalations
        ]
        return items


async def tracked_bids(*, db: Database | None = None) -> list[Tracked]:
    rows = await (db or get_db()).fetch_all(_QUERY)
    return [
        Tracked(
            rfp_id=r["id"],
            title=r["title"],
            solicitation_number=r["solicitation_number"],
            closing_at=r["closing_date"],
            stage=r["stage"],
            pending_approvals=tuple(r["pending_approvals"] or ()),
            open_escalations=tuple(r["open_escalations"] or ()),
        )
        for r in rows
    ]


def severity_for(hours_left: float, waiting: bool) -> str:
    """By time: a day or less is urgent, three days or less needs attention; one step higher if the bid is
    waiting on a person."""
    base = 2 if hours_left <= 24 else 1 if hours_left <= 72 else 0
    return notify.SEVERITIES[min(base + (1 if waiting else 0), 2)]


def tightest_threshold(hours_left: float, thresholds: tuple[int, ...]) -> int | None:
    """The smallest reminder threshold that ``hours_left`` is already inside, or ``None``."""
    inside = [t for t in thresholds if hours_left <= t]
    return min(inside) if inside else None


def _label(t: Tracked) -> str:
    sol = f" ({notify.clean(t.solicitation_number, 40)})" if t.solicitation_number else ""
    return f"{notify.quoted(t.title)}{sol}"


def reminder_draft(t: Tracked, now: datetime, settings: Settings) -> Draft | None:
    hours = t.hours_left(now)
    closing_key = t.closing_at.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    waiting = t.waiting_on_a_person()

    if hours <= 0:
        # Said once, and only while it is recent news; a long-dead bid is not re-announced.
        if now - t.closing_at > timedelta(hours=settings.NOTIFY_EVENT_LOOKBACK_HOURS):
            return None
        return Draft(
            dedupe_key=f"deadline-missed:{t.rfp_id}:{closing_key}",
            kind="deadline",
            severity="urgent",
            rfp_id=t.rfp_id,
            title=f"Closing time passed, bid not submitted: {notify.clean(t.title, 80)}",
            body=(
                f"{_label(t)} closed at {notify.fmt_when(t.closing_at)} and this bid was never "
                f"submitted (it was at the '{t.stage}' stage). Nothing more will be sent for it. "
                "Check the tender notice: if the buyer has extended the closing time, "
                "the next feed read will pick it up."
            ),
            detail={"closing_at": t.closing_at.isoformat(), "stage": t.stage, "missed": True},
        )

    threshold = tightest_threshold(hours, settings.deadline_reminder_hours())
    if threshold is None:
        return None
    severity = severity_for(hours, bool(waiting))
    lines = [
        f"{_label(t)} closes in {notify.fmt_duration(hours * 3600)} ({notify.fmt_when(t.closing_at)}).",
        f"Stage: {t.stage}.",
    ]
    if waiting:
        lines.append("Waiting on you: " + "; ".join(waiting) + ".")
    reserved = settings.SUBMISSION_MIN_MINUTES_BEFORE_CLOSE
    if threshold <= 4:
        lines.append(
            f"The system never sends a bid in the last {reserved} minutes before closing; "
            "anything not sent by then has to be handed in by a person."
        )
    return Draft(
        dedupe_key=f"deadline:{t.rfp_id}:{closing_key}:{threshold}h",
        kind="deadline",
        severity=severity,
        rfp_id=t.rfp_id,
        title=f"Closes in {notify.fmt_duration(hours * 3600)}: {notify.clean(t.title, 80)}",
        body="\n".join(lines),
        detail={
            "closing_at": t.closing_at.isoformat(),
            "threshold_hours": threshold,
            "hours_left": round(hours, 2),
            "stage": t.stage,
            "waiting_on": waiting,
        },
    )


async def scan(
    *, db: Database | None = None, settings: Settings | None = None, now: datetime | None = None
) -> list[Draft]:
    settings = settings or await effective_settings(db)
    now = now or datetime.now(UTC)
    drafts = []
    for t in await tracked_bids(db=db):
        d = reminder_draft(t, now, settings)
        if d is not None:
            drafts.append(d)
    return drafts


async def upcoming(
    *, db: Database | None = None, settings: Settings | None = None, now: datetime | None = None
) -> list[dict[str, Any]]:
    """Every tracked bid with its closing time, how long is left, and what it is waiting on (for the app)."""
    settings = settings or await effective_settings(db)
    now = now or datetime.now(UTC)
    out = []
    for t in await tracked_bids(db=db):
        hours = t.hours_left(now)
        waiting = t.waiting_on_a_person()
        out.append(
            {
                "rfp_id": str(t.rfp_id),
                "title": t.title,
                "solicitation_number": t.solicitation_number,
                "closing_at": t.closing_at,
                "hours_left": round(hours, 2),
                "closed": hours <= 0,
                "stage": t.stage,
                "waiting_on": waiting,
                "severity": "urgent" if hours <= 0 else severity_for(hours, bool(waiting)),
            }
        )
    return out
