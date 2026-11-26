"""Jobs and escalations: what the orchestrator is doing and what needs a human.

Everything here is behind the session requirement (default-closed router inclusion). Resolving
an escalation is a human act, recorded with who and why; it re-queues the bid only if the bid is
still opted in to unattended driving.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from govbid.api.deps import require_user
from govbid.auth.service import Principal
from govbid.orchestrator import driver, queue
from govbid.repo import escalations
from govbid.repo.errors import Conflict, NotFound

router = APIRouter()

_STATUSES = ("queued", "running", "succeeded", "failed", "cancelled")


@router.get("/jobs")
async def list_jobs(
    bid_id: Optional[str] = Query(None),
    status: Optional[str] = Query(None, pattern="^(queued|running|succeeded|failed|cancelled)$"),
    limit: int = Query(100, ge=1, le=500),
):
    try:
        rows = await queue.list_jobs(rfp_id=bid_id, status=status, limit=limit)
    except NotFound:
        raise HTTPException(status_code=404, detail="Bid not found") from None
    return {"jobs": rows, "count": len(rows)}


@router.get("/jobs/{job_id}")
async def get_job(job_id: str):
    try:
        return await queue.get_job(job_id)
    except NotFound:
        raise HTTPException(status_code=404, detail="Job not found") from None


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(job_id: str, principal: Principal = Depends(require_user)):
    try:
        return await queue.cancel_queued(job_id, cancelled_by=principal.email)
    except NotFound:
        raise HTTPException(status_code=404, detail="Job not found") from None
    except Conflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@router.get("/escalations")
async def list_escalations(open_only: bool = Query(True), limit: int = Query(100, ge=1, le=500)):
    rows = await escalations.list_escalations(open_only=open_only, limit=limit)
    return {"escalations": rows, "count": len(rows)}


class ResolveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resolution: str = Field(min_length=1, max_length=2000, description="What you did, and why")


@router.post("/escalations/{escalation_id}/resolve")
async def resolve_escalation(
    escalation_id: str, body: ResolveBody, principal: Principal = Depends(require_user)
):
    try:
        row = await escalations.resolve(
            escalation_id, resolved_by=principal.email, resolution=body.resolution
        )
    except NotFound:
        raise HTTPException(status_code=404, detail="Escalation not found") from None
    except Conflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    # Only a bid the operator opted in is picked up again; otherwise it waits for a human.
    job_id = await driver.continue_driving(row["rfp_id"], requested_by=principal.email)
    return {"escalation": row, "requeued_job_id": job_id}
