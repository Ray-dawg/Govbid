"""Activity log endpoint (agent_logs)."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Query

from govbid.repo import audit as audit_repo

router = APIRouter()


@router.get("/activity")
async def list_activity(
    agent_name: Optional[str] = Query(None),
    rfp_id: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    logs = await audit_repo.list_logs(
        agent_name=agent_name, rfp_id=rfp_id, limit=limit, offset=offset
    )
    return {"logs": logs, "count": len(logs), "limit": limit, "offset": offset}
