"""Bid CRUD + stage advancement endpoints."""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from govbid.models.enums import PipelineStage, Priority

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/bids")
async def list_bids(
    stage: Optional[PipelineStage] = Query(None),
    department: Optional[str] = Query(None),
    priority: Optional[Priority] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    """List bids with optional filters."""
    from govbid.tools.supabase_tools import execute_supabase_query

    filters = []
    if stage:
        filters.append({"column": "stage", "operator": "eq", "value": stage.value})
    if department:
        filters.append({"column": "department", "operator": "eq", "value": department})
    if priority:
        filters.append({"column": "priority", "operator": "eq", "value": priority.value})

    result = await execute_supabase_query({
        "table": "bids",
        "filters": filters,
        "limit": limit,
        "offset": offset,
        "order_by": "-created_at",
    })
    records = result.get("records", [])
    return {"bids": records, "count": len(records)}


@router.get("/bids/{bid_id}")
async def get_bid(bid_id: str):
    """Get full bid detail with requirements, sections, and pricing."""
    from govbid.tools.supabase_tools import execute_supabase_query

    result = await execute_supabase_query({
        "table": "bids",
        "filters": [{"column": "id", "operator": "eq", "value": bid_id}],
        "limit": 1,
    })
    records = result.get("records", [])
    if not records:
        raise HTTPException(status_code=404, detail="Bid not found")

    bid = records[0]

    reqs = await execute_supabase_query({
        "table": "requirements",
        "filters": [{"column": "rfp_id", "operator": "eq", "value": bid_id}],
    })
    sections = await execute_supabase_query({
        "table": "proposal_sections",
        "filters": [{"column": "rfp_id", "operator": "eq", "value": bid_id}],
    })

    return {
        "bid": bid,
        "requirements": reqs.get("records", []),
        "sections": sections.get("records", []),
    }


@router.post("/bids/{bid_id}/advance")
async def advance_bid(bid_id: str):
    """Advance bid to next pipeline stage via orchestrator."""
    from govbid.orchestrator.engine import BidOrchestrator
    from govbid.tools.supabase_tools import execute_supabase_query

    result = await execute_supabase_query({
        "table": "bids",
        "filters": [{"column": "id", "operator": "eq", "value": bid_id}],
        "limit": 1,
    })
    if not result.get("records"):
        raise HTTPException(status_code=404, detail="Bid not found")

    orchestrator = BidOrchestrator()
    agent_result = await orchestrator.advance_bid(bid_id)
    return {"bid_id": bid_id, "result": agent_result.model_dump()}
