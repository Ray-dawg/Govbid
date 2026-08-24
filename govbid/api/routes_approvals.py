"""Approval queue endpoints."""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

logger = logging.getLogger(__name__)
router = APIRouter()


class ApprovalAction(BaseModel):
    resolved_by: Optional[str] = None


@router.get("/approvals")
async def list_approvals():
    """List pending approvals from approval_queue."""
    from govbid.tools.supabase_tools import execute_supabase_query

    result = await execute_supabase_query({
        "table": "approval_queue",
        "filters": [{"column": "status", "operator": "eq", "value": "pending"}],
        "order_by": "created_at",
    })
    records = result.get("records", [])
    return {"approvals": records, "count": len(records)}


@router.post("/approvals/{approval_id}/approve")
async def approve_item(approval_id: str, body: ApprovalAction | None = None):
    """Approve a pending approval item."""
    from govbid.tools.supabase_tools import execute_supabase_query, execute_supabase_update

    check = await execute_supabase_query({
        "table": "approval_queue",
        "filters": [{"column": "id", "operator": "eq", "value": approval_id}],
        "limit": 1,
    })
    if not check.get("records"):
        raise HTTPException(status_code=404, detail="Approval item not found")

    updates: dict = {"status": "approved"}
    if body and body.resolved_by:
        updates["resolved_by"] = body.resolved_by

    await execute_supabase_update({
        "table": "approval_queue",
        "updates": updates,
        "filters": [{"column": "id", "operator": "eq", "value": approval_id}],
    })
    return {"id": approval_id, "status": "approved"}


@router.post("/approvals/{approval_id}/reject")
async def reject_item(approval_id: str, body: ApprovalAction | None = None):
    """Reject a pending approval item."""
    from govbid.tools.supabase_tools import execute_supabase_query, execute_supabase_update

    check = await execute_supabase_query({
        "table": "approval_queue",
        "filters": [{"column": "id", "operator": "eq", "value": approval_id}],
        "limit": 1,
    })
    if not check.get("records"):
        raise HTTPException(status_code=404, detail="Approval item not found")

    updates: dict = {"status": "rejected"}
    if body and body.resolved_by:
        updates["resolved_by"] = body.resolved_by

    await execute_supabase_update({
        "table": "approval_queue",
        "updates": updates,
        "filters": [{"column": "id", "operator": "eq", "value": approval_id}],
    })
    return {"id": approval_id, "status": "rejected"}
