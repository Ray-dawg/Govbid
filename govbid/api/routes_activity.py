"""Activity log endpoint."""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Query

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/activity")
async def list_activity(
    agent_name: Optional[str] = Query(None),
    rfp_id: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    """Query agent_logs with optional filters."""
    from govbid.tools.supabase_tools import execute_supabase_query

    filters = []
    if agent_name:
        filters.append({"column": "agent_name", "operator": "eq", "value": agent_name})
    if rfp_id:
        filters.append({"column": "rfp_id", "operator": "eq", "value": rfp_id})

    result = await execute_supabase_query({
        "table": "agent_logs",
        "filters": filters,
        "limit": limit,
        "offset": offset,
        "order_by": "-created_at",
    })
    records = result.get("records", [])
    return {"logs": records, "count": len(records), "limit": limit, "offset": offset}
