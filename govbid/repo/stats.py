"""Aggregates computed in SQL (never by loading whole tables into Python)."""

from __future__ import annotations

from typing import Any

from govbid.db import Database, get_db


async def pipeline_stats(*, db: Database | None = None) -> dict[str, Any]:
    db = db or get_db()
    by_stage = await db.fetch_all(
        "SELECT current_stage AS stage, count(*)::int AS n FROM bid_state GROUP BY 1"
    )
    by_dept = await db.fetch_all(
        """
        SELECT coalesce(r.department, 'unknown') AS department, count(*)::int AS n
          FROM rfps r JOIN bid_state b ON b.rfp_id = r.id GROUP BY 1
        """
    )
    runs = await db.fetch_one(
        """
        SELECT count(*) FILTER (WHERE action = 'agent_run')::int AS total_agent_runs,
               coalesce(avg(token_count) FILTER (WHERE action = 'agent_run' AND token_count > 0), 0)::float
                   AS avg_tokens_per_run
          FROM agent_logs
        """
    )
    stage_counts = {r["stage"]: r["n"] for r in by_stage}
    total = sum(stage_counts.values())
    return {
        "total_bids": total,
        "active_bids": total - stage_counts.get("submitted", 0),
        "by_stage": stage_counts,
        "by_department": {r["department"]: r["n"] for r in by_dept},
        "avg_tokens_per_run": round(runs["avg_tokens_per_run"], 1),
        "total_agent_runs": runs["total_agent_runs"],
    }
