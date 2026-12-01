"""Deadlines, the notification inbox, and what happened to a bid after it was submitted.

Nothing here can approve, advance, send a bid or change a setting. A person can read alerts, mark them
read, record what the buyer said, ask for the advisory intelligence run, and send a test alert to check
the channels (a test alert obeys dry-run and the kill switch like any other).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from govbid.api.deps import rate_limit, require_user
from govbid.auth.service import Principal
from govbid.config import ConfigError, get_settings
from govbid.db import get_db
from govbid.repo.bids import as_uuid
from govbid.repo.errors import Conflict, NotFound
from govbid.safety import controls
from govbid.tenancy.effective import effective_settings
from govbid.tracking import deadlines, deliver, intel, notify, outcomes, sweep

router = APIRouter()


def _bid_id(value: str) -> Any:
    try:
        return as_uuid(value)
    except NotFound:
        raise HTTPException(status_code=404, detail="Bid not found") from None


async def _bid(bid_id: str) -> Any:
    rid = _bid_id(bid_id)
    if not await get_db().fetch_val("SELECT EXISTS (SELECT 1 FROM rfps WHERE id = %s)", (rid,)):
        raise HTTPException(status_code=404, detail="Bid not found")
    return rid


# ------------------------------------------------------------------------------------ deadlines


@router.get("/tracking/deadlines")
async def get_deadlines():
    """Every bid still in progress with its closing time, time left, and what it is waiting on."""
    return {
        "deadlines": await deadlines.upcoming(),
        "reminder_hours": get_settings().deadline_reminder_hours(),
    }


# ------------------------------------------------------------------------------------- the inbox


@router.get("/notifications")
async def list_notifications(
    unread: bool = False, bid_id: Optional[str] = None, kind: Optional[str] = None, limit: int = 100
):
    if kind is not None and kind not in notify.KINDS:
        raise HTTPException(
            status_code=422, detail=f"kind must be one of: {', '.join(notify.KINDS)}"
        )
    rid = await _bid(bid_id) if bid_id else None
    return {
        "notifications": await notify.list_notifications(
            unread_only=unread, rfp_id=rid, kind=kind, limit=limit
        ),
        "unread": await notify.unread_count(),
    }


@router.get("/notifications/channels")
async def channels():
    """How alerts would leave the system right now, and why they would not. Never shows a full address."""
    s = await effective_settings()  # THIS business's recipients and mailbox
    c = await controls.get_controls()
    email_problem = (
        "no recipient is configured (NOTIFY_EMAIL_TO)"
        if not s.NOTIFY_EMAIL_TO.strip()
        else deliver.smtp_problem(s)
        or (
            None
            if (s.NOTIFY_FROM or s.SUBMISSION_FROM).strip()
            else "no sender is configured (NOTIFY_FROM or SUBMISSION_FROM)"
        )
    )
    wa_problem = (
        "no recipient is configured (NOTIFY_WHATSAPP_TO)"
        if not s.NOTIFY_WHATSAPP_TO.strip()
        else deliver.whatsapp_problem(s)
    )
    return {
        "email": {
            "destination": notify.masked_destination(s, "email")
            if s.NOTIFY_EMAIL_TO.strip()
            else None,
            "ready": email_problem is None,
            "problem": email_problem,
        },
        "whatsapp": {
            "destination": notify.masked_destination(s, "whatsapp")
            if s.NOTIFY_WHATSAPP_TO.strip()
            else None,
            "ready": wa_problem is None,
            "problem": wa_problem,
            "note": "Meta delivers free-form text only within 24 hours of your last message to the number.",
        },
        "external_min_severity": s.NOTIFY_EXTERNAL_MIN_SEVERITY,
        "max_per_day_per_channel": s.NOTIFY_MAX_EXTERNAL_PER_DAY,
        "dry_run": c.dry_run,
        "kill_switch": c.kill_switch,
        "would_leave_the_system": not c.dry_run and not c.kill_switch,
    }


class TestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    severity: Literal["info", "attention", "urgent"] = "attention"


@router.post(
    "/notifications/test", dependencies=[rate_limit("notify_test", "RATE_LIMIT_EXPENSIVE")]
)
async def send_test(body: TestBody | None = None, principal: Principal = Depends(require_user)):
    """Create a test alert. It goes to the inbox always, and out only if dry-run and the kill switch allow."""
    import uuid

    severity = body.severity if body else "attention"
    ids = await notify.publish(
        [
            notify.Draft(
                dedupe_key=f"test:{uuid.uuid4()}",
                kind="test",
                severity=severity,
                title="Test alert from GovBid",
                body=f"Sent by {notify.clean(principal.email, 80)} to check the alert channels.",
            )
        ]
    )
    report = await deliver.deliver_due()
    return {
        "id": ids[0] if ids else None,
        "deliveries": [
            {k: d[k] for k in ("channel", "status", "destination", "error")}
            for d in await get_db().fetch_all(
                "SELECT channel, status, destination, error FROM notification_deliveries "
                "WHERE notification_id = %s ORDER BY channel",
                (ids[0],),
            )
        ]
        if ids
        else [],
        "held": report.held,
    }


@router.post("/notifications/read-all")
async def read_all(principal: Principal = Depends(require_user)):
    return {"marked": await notify.mark_all_read(by=principal.email)}


@router.post("/notifications/{notification_id}/read")
async def read_one(notification_id: str, principal: Principal = Depends(require_user)):
    try:
        row = await notify.mark_read(notification_id, by=principal.email)
    except NotFound:
        raise HTTPException(status_code=404, detail="Notification not found") from None
    return {"id": str(row["id"]), "read_at": row["read_at"], "read_by": row["read_by"]}


@router.post("/tracking/sweep", dependencies=[rate_limit("sweep", "RATE_LIMIT_EXPENSIVE")])
async def run_sweep():
    """Look for things to tell you about now (the worker does this every minute anyway)."""
    r = await sweep.run()
    return {
        "new_facts": r.new_facts,
        "notifications": r.notifications,
        "delivery": r.delivery.__dict__,
        "errors": r.errors,
    }


# ----------------------------------------------------------------------- after a bid is submitted


@router.get("/bids/{bid_id}/tracking")
async def get_tracking(bid_id: str):
    rid = await _bid(bid_id)
    events = await outcomes.timeline(rid)
    stage = await get_db().fetch_val(
        "SELECT current_stage FROM bid_state WHERE rfp_id = %s", (rid,)
    )
    return {
        "stage": stage,
        "submitted": stage == "submitted",
        **outcomes.derive_state(events),
        "timeline": events,
        "submission": await get_db().fetch_one(
            "SELECT id, channel, mode, status, destination, created_at, finished_at, resolved_by "
            "FROM submissions WHERE rfp_id = %s ORDER BY created_at DESC LIMIT 1",
            (rid,),
        ),
    }


class OutcomeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal[
        "acknowledged",
        "clarification_requested",
        "shortlisted",
        "won",
        "lost",
        "buyer_cancelled",
        "withdrawn",
        "note",
    ]
    reference: Optional[str] = Field(None, max_length=200)
    note: Optional[str] = Field(None, max_length=4000)
    occurred_at: Optional[datetime] = None


@router.post("/bids/{bid_id}/outcome")
async def record_outcome(
    bid_id: str, body: OutcomeBody, principal: Principal = Depends(require_user)
):
    """Record what the buyer said or decided. The system never decides a win or a loss itself."""
    rid = await _bid(bid_id)
    try:
        row = await outcomes.record(
            rid,
            kind=body.kind,
            recorded_by=principal.email,
            reference=body.reference,
            note=body.note,
            occurred_at=body.occurred_at,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except Conflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except NotFound:
        raise HTTPException(status_code=404, detail="Bid not found") from None
    return {
        "id": str(row["id"]),
        "kind": row["kind"],
        **outcomes.derive_state(await outcomes.timeline(rid)),
    }


# ---------------------------------------------------------------------------------------- intel


@router.get("/bids/{bid_id}/intel")
async def get_intel(bid_id: str):
    rid = await _bid(bid_id)
    row = await intel.latest(rid)
    return {"intel": row, "advisory": True}


@router.post("/bids/{bid_id}/intel", dependencies=[rate_limit("intel", "RATE_LIMIT_EXPENSIVE")])
async def request_intel(bid_id: str, principal: Principal = Depends(require_user)):
    """Queue the advisory intelligence run for a submitted bid (needs a language model and a budget)."""
    rid = await _bid(bid_id)
    try:
        job_id, created = await intel.request(rid, requested_by=principal.actor)
    except Conflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except NotFound:
        raise HTTPException(status_code=404, detail="Bid not found") from None
    except ConfigError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return {"job_id": job_id, "created": created}
