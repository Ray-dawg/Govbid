"""Tender ingestion, READ ONLY for a business: when the feed was read, what it changed, and each tender's
history. The tender data is shared by every business and written only by platform work.

Starting a run is platform administration (``POST /api/platform/ingestion/runs``, platform staff only): a
business can never make the platform reach out, so it cannot be used to spend the platform's polite-access
budget or to run shared work under a scope it does not have.
"""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from govbid.db import get_db
from govbid.repo.bids import as_uuid
from govbid.repo.errors import NotFound

logger = logging.getLogger(__name__)
router = APIRouter()

# (who started a run is the platform's business, not a tenant's: no ``requested_by`` here)
_RUN_COLUMNS = (
    "id, feed, url, trigger, status, started_at, finished_at, counts, error, "
    "http->>'sha256' AS sha256, http->>'etag' AS etag"
)


@router.get("/ingestion/runs")
async def list_runs(
    feed: Optional[str] = Query(None, pattern=r"^(open|new|status_\d{4}_\d{4})$"),
    status: Optional[str] = Query(None, pattern="^(running|succeeded|unchanged|failed)$"),
    limit: int = Query(50, ge=1, le=200),
):
    clauses: list[str] = []
    params: list[object] = []
    if feed:
        clauses.append("feed = %s")
        params.append(feed)
    if status:
        clauses.append("status = %s")
        params.append(status)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = await get_db().fetch_all(
        f"SELECT {_RUN_COLUMNS} FROM feed_runs {where} ORDER BY started_at DESC LIMIT %s",  # noqa: S608
        [*params, limit],
    )
    return {"runs": rows, "count": len(rows)}


@router.get("/ingestion/runs/{run_id}")
async def get_run(run_id: str):
    try:
        rid = as_uuid(run_id)
    except NotFound:
        raise HTTPException(status_code=404, detail="Run not found") from None
    db = get_db()
    run = await db.fetch_one(f"SELECT {_RUN_COLUMNS} FROM feed_runs WHERE id = %s", (rid,))  # noqa: S608
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    rejects = await db.fetch_all(
        "SELECT row_number, reference_number, reason FROM feed_rejects "
        "WHERE run_id = %s ORDER BY row_number LIMIT 200",
        (rid,),
    )
    return {"run": run, "rejects": rejects}


_TENDER_COLUMNS = """
    r.id, r.reference_number, r.title, r.solicitation_number, r.department, r.category,
    r.closing_date, r.published_date, r.status, r.scope_status, r.scope_reason, r.notice_type,
    r.procurement_method, r.amendment_number, r.notice_url,
    cardinality(r.attachment_urls) AS attachments,
    r.feed_state, r.first_seen_at, r.last_seen_at, b.current_stage AS stage
"""


@router.get("/tenders")
async def list_tenders(
    scope: Optional[str] = Query(None, pattern="^(in_scope|out_of_scope|unknown)$"),
    status: Optional[str] = Query(None, pattern="^(active|closed|cancelled|awarded)$"),
    q: Optional[str] = Query(None, min_length=2, max_length=100),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    clauses = ["r.reference_number IS NOT NULL"]
    params: list[object] = []
    if scope:
        clauses.append("r.scope_status = %s")
        params.append(scope)
    if status:
        clauses.append("r.status = %s")
        params.append(status)
    if q:
        clauses.append("(r.title ILIKE %s OR r.solicitation_number ILIKE %s)")
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        params += [like, like]
    rows = await get_db().fetch_all(
        f"SELECT {_TENDER_COLUMNS} FROM rfps r LEFT JOIN bid_state b ON b.rfp_id = r.id "  # noqa: S608
        f"WHERE {' AND '.join(clauses)} ORDER BY r.closing_date, r.id LIMIT %s OFFSET %s",
        [*params, limit, offset],
    )
    return {"tenders": rows, "count": len(rows)}


@router.get("/tenders/{tender_id}/history")
async def tender_history(tender_id: str):
    """Every version the feed has shown for this tender and every event, oldest first."""
    try:
        rid = as_uuid(tender_id)
    except NotFound:
        raise HTTPException(status_code=404, detail="Tender not found") from None
    db = get_db()
    tender = await db.fetch_one(
        f"SELECT {_TENDER_COLUMNS} FROM rfps r LEFT JOIN bid_state b ON b.rfp_id = r.id "  # noqa: S608
        "WHERE r.id = %s AND r.reference_number IS NOT NULL",
        (rid,),
    )
    if tender is None:
        raise HTTPException(status_code=404, detail="Tender not found")
    versions = await db.fetch_all(
        "SELECT id, amendment_number, content_hash, seen_at, run_id, record "
        "FROM tender_versions WHERE rfp_id = %s ORDER BY id",
        (rid,),
    )
    events = await db.fetch_all(
        "SELECT id, kind, detail, run_id, created_at FROM tender_events "
        "WHERE rfp_id = %s ORDER BY id",
        (rid,),
    )
    return {"tender": tender, "versions": versions, "events": events}
