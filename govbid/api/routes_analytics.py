"""Aggregated pipeline analytics endpoint."""

from __future__ import annotations

import logging
from collections import Counter

from fastapi import APIRouter

from govbid.models.enums import PipelineStage

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/analytics")
async def get_analytics():
    """Return aggregated pipeline statistics."""
    from govbid.tools.supabase_tools import execute_supabase_query

    bids_result = await execute_supabase_query({"table": "bids"})
    logs_result = await execute_supabase_query({"table": "agent_logs"})

    bids = bids_result.get("records", [])
    logs = logs_result.get("records", [])

    total = len(bids)
    active_stages = {s.value for s in PipelineStage if s != PipelineStage.SUBMITTED}
    active = sum(1 for b in bids if b.get("stage") in active_stages)

    by_stage = Counter(b.get("stage", "unknown") for b in bids)
    by_department = Counter(b.get("department", "unknown") for b in bids)

    token_values = [lg.get("tokens_used", 0) for lg in logs if lg.get("tokens_used")]
    avg_tokens = round(sum(token_values) / len(token_values), 1) if token_values else 0

    return {
        "total_bids": total,
        "active_bids": active,
        "by_stage": dict(by_stage),
        "by_department": dict(by_department),
        "avg_tokens_per_run": avg_tokens,
        "total_agent_runs": len(logs),
    }
