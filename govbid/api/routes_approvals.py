"""Approval queue endpoints.

The decider is ALWAYS the authenticated user (never a field in the request body). Approving
requires the ``artifact_hash`` the reviewer saw: the approval authorises that exact artifact
version and nothing else. Rejecting requires written feedback, which is attached to the bid
when it is returned to the prior stage.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from govbid.api.deps import require_user
from govbid.auth import service as auth
from govbid.auth.service import Principal
from govbid.orchestrator.hitl import HITLManager
from govbid.repo import approvals as approvals_repo
from govbid.repo.errors import Conflict, NotFound

logger = logging.getLogger(__name__)
router = APIRouter()


class ApproveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifact_hash: str = Field(
        min_length=64, max_length=64, description="Hash shown with the approval"
    )
    notes: str | None = Field(default=None, max_length=5000)


class RejectBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    notes: str = Field(min_length=1, max_length=5000, description="Feedback returned with the bid")


@router.get("/approvals")
async def list_approvals():
    """Pending approvals, oldest first (each carries the ``artifact_hash`` to approve)."""
    rows = await approvals_repo.list_pending()
    return {"approvals": rows, "count": len(rows)}


async def _decide(approval_id: str, principal: Principal, **kwargs):
    try:
        row = await approvals_repo.decide(approval_id, decided_by=principal.email, **kwargs)
    except NotFound:
        raise HTTPException(status_code=404, detail="Approval item not found") from None
    except Conflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    # Apply right away so the operator sees the effect; the scheduler also applies on a timer.
    # Applying is idempotent and transactional, and a failure leaves the decision intact.
    applied = None
    try:
        while (outcome := await HITLManager().apply_next_approved()) is not None:
            if outcome["approval_id"] == str(row["id"]):
                applied = outcome
    except Exception:
        logger.exception("could not apply approval %s yet; it will be retried", row["id"])
    if row["checkpoint_type"] == "submission" and row["status"] == "approved":
        # An approved submission is acted on by a job, not applied here. Queue it now so the operator
        # does not wait for the next sweep; the worker's sweep would find it anyway.
        try:
            from govbid.submission import service as submission

            await submission.enqueue_released()
        except Exception:
            logger.exception("could not queue the release of approval %s yet", row["id"])
    return {"id": str(row["id"]), "status": row["status"], "applied": applied}


@router.post("/approvals/{approval_id}/approve")
async def approve_item(
    approval_id: str, body: ApproveBody, principal: Principal = Depends(require_user)
):
    # The final send gate binds the business: only its owner, or a person the owner has given the release
    # permission to by name, may open it. (Any approver may decide the earlier gates, and anyone may reject.)
    try:
        pending = await approvals_repo.get(approval_id)
    except (NotFound, ValueError):
        raise HTTPException(status_code=404, detail="Approval item not found") from None
    if pending["checkpoint_type"] == "submission" and not await auth.may_release(principal):
        raise HTTPException(
            status_code=403,
            detail="Releasing a bid needs the owner, or a person the owner has given the release permission.",
        )
    return await _decide(
        approval_id,
        principal,
        status="approved",
        notes=body.notes,
        artifact_hash=body.artifact_hash,
    )


@router.post("/approvals/{approval_id}/reject")
async def reject_item(
    approval_id: str, body: RejectBody, principal: Principal = Depends(require_user)
):
    return await _decide(approval_id, principal, status="rejected", notes=body.notes)
