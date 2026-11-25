"""Approval queue endpoints."""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from govbid.repo import approvals as approvals_repo
from govbid.repo.errors import Conflict, NotFound

logger = logging.getLogger(__name__)
router = APIRouter()


class ApprovalDecision(BaseModel):
    decided_by: Optional[str] = Field(default=None, max_length=200)
    notes: Optional[str] = Field(default=None, max_length=5000)


@router.get("/approvals")
async def list_approvals():
    """Pending approvals, oldest first."""
    rows = await approvals_repo.list_pending()
    return {"approvals": rows, "count": len(rows)}


async def _decide(approval_id: str, status: str, body: ApprovalDecision | None):
    body = body or ApprovalDecision()
    try:
        row = await approvals_repo.decide(
            approval_id, status=status, decided_by=body.decided_by, notes=body.notes
        )
    except NotFound:
        raise HTTPException(status_code=404, detail="Approval item not found") from None
    except Conflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return {"id": str(row["id"]), "status": row["status"]}


@router.post("/approvals/{approval_id}/approve")
async def approve_item(approval_id: str, body: ApprovalDecision | None = None):
    return await _decide(approval_id, "approved", body)


@router.post("/approvals/{approval_id}/reject")
async def reject_item(approval_id: str, body: ApprovalDecision | None = None):
    return await _decide(approval_id, "rejected", body)
