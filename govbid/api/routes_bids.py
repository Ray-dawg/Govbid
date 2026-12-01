"""Bid endpoints: list, detail, PDF upload, and queueing stage work (never running it inline)."""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, ConfigDict, StrictBool

from govbid.api.deps import rate_limit, require_user
from govbid.auth.service import Principal
from govbid.db import get_db
from govbid.models.enums import PipelineStage, Priority
from govbid.orchestrator import driver, queue
from govbid.orchestrator.engine import BidOrchestrator
from govbid.repo import bids as bids_repo
from govbid.repo import escalations
from govbid.repo.errors import Conflict, NotFound
from govbid.safety import audit, controls
from govbid.services import ingest_service
from govbid.services.ingest_service import IngestError, ingest_pdf_bytes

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
    """List bids (rfp + stage) with optional filters."""
    rows = await bids_repo.list_bids(
        stage=stage.value if stage else None,
        department=department,
        priority=priority.value if priority else None,
        limit=limit,
        offset=offset,
    )
    return {"bids": rows, "count": len(rows)}


@router.post("/bids/ingest", dependencies=[rate_limit("ingest", "RATE_LIMIT_EXPENSIVE")])
async def ingest_pdf(file: UploadFile = File(...)):
    """Create a bid from an uploaded PDF (text extraction only; no LLM involved).

    Fail closed: a non-PDF, an oversize file, or a PDF with no extractable text is rejected;
    nothing is created.
    """
    data = await file.read(ingest_service.MAX_UPLOAD_BYTES + 1)
    try:
        return await ingest_pdf_bytes(data, file.filename, source="manual_upload")
    except IngestError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None


@router.get("/bids/{bid_id}")
async def get_bid(bid_id: str):
    """Bid detail with requirements and drafted sections."""
    try:
        return await bids_repo.get_bid_detail(bid_id)
    except NotFound:
        raise HTTPException(status_code=404, detail="Bid not found") from None


async def _require_drivable(bid_id: str) -> PipelineStage:
    """Shared preconditions for starting unattended work on a bid. Raises HTTPException."""
    try:
        stage = await bids_repo.get_stage(bid_id)
    except NotFound:
        stage = None
    if stage is None:
        raise HTTPException(status_code=404, detail="Bid not found")
    try:
        await controls.assert_running()
    except controls.ControlsError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    if not BidOrchestrator.has_transition(stage):
        raise HTTPException(status_code=409, detail=f"Nothing to run from stage '{stage.value}'.")
    if await escalations.has_open(bid_id):
        raise HTTPException(
            status_code=409,
            detail="This bid has an open escalation; a human must resolve it first.",
        )
    closed = await bids_repo.open_for_bidding(bid_id)
    if closed is not None:
        raise HTTPException(status_code=409, detail=f"Not running this bid: {closed}.")
    return stage


@router.post(
    "/bids/{bid_id}/advance",
    status_code=202,
    dependencies=[rate_limit("advance", "RATE_LIMIT_EXPENSIVE")],
)
async def advance_bid(bid_id: str, principal: Principal = Depends(require_user)):
    """Queue ONE run of the bid's current stage (idempotent: a second call is the same job).

    The work happens in a worker, never in this request. Gated transitions stop at a pending
    approval; read the outcome from ``GET /jobs/{job_id}``.
    """
    await _require_drivable(bid_id)
    job_id, created = await queue.enqueue(bid_id, requested_by=principal.email)
    return {"bid_id": bid_id, "job_id": job_id, "created": created}


class AutodriveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: StrictBool


@router.put("/bids/{bid_id}/autodrive")
async def set_autodrive(
    bid_id: str, body: AutodriveBody, principal: Principal = Depends(require_user)
):
    """Opt this bid in (or out) of unattended stage driving. Off by default; gates still apply:
    the system stops at every human approval whatever this is set to."""
    if body.enabled:
        await _require_drivable(bid_id)
    try:
        await bids_repo.set_autodrive(bid_id, body.enabled)
    except NotFound:
        raise HTTPException(status_code=404, detail="Bid not found") from None
    except Conflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    await audit.record(
        "decision",
        principal.email,
        rfp_id=bid_id,
        subject="autodrive",
        detail={"enabled": body.enabled},
    )
    job_id = None
    if body.enabled:
        job_id = await driver.continue_driving(bid_id, requested_by=principal.email)
    return {"bid_id": bid_id, "autodrive": body.enabled, "job_id": job_id}


# --------------------------------------------------------------------------------- opportunities

_LABELS = ("DIRECT", "ARIBA", "CONNECT_BRU", "OTHER", "UNKNOWN")
_VERDICTS = ("NO_BID", "NEEDS_INPUT", "PROCEED")
_SORTS = {
    "closing": "r.closing_date ASC NULLS LAST, r.id",
    "newest": "r.created_at DESC, r.id",
    "value": "r.estimated_value DESC NULLS LAST, r.id",
}


def _like(text: str) -> str:
    """A user's search words as a LIKE pattern: their % and _ are letters, not wildcards."""
    esc = chr(92)  # LIKE's default escape character
    escaped = text.replace(esc, esc + esc).replace("%", esc + "%").replace("_", esc + "_")
    return f"%{escaped}%"


@router.get("/opportunities")
async def list_opportunities(
    stage: Optional[PipelineStage] = Query(None),
    label: Optional[str] = Query(None, description="DIRECT, ARIBA, CONNECT_BRU, OTHER or UNKNOWN"),
    verdict: Optional[str] = Query(None, description="NO_BID, NEEDS_INPUT or PROCEED"),
    q: Optional[str] = Query(
        None, max_length=200, description="words in the title, number or department"
    ),
    needs_you: bool = Query(
        False, description="only bids with an open queue item or a pending approval"
    ),
    open_only: bool = Query(True, description="only tenders that are still open"),
    sort: str = Query("closing"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    """Every tender with what a person needs to triage it: stage, how it must be submitted, the hard-stop
    verdict, and whether it is waiting on them. One query, with the total, so a list of hundreds is cheap."""
    if label is not None and label not in _LABELS:
        raise HTTPException(status_code=422, detail=f"label must be one of: {', '.join(_LABELS)}")
    if verdict is not None and verdict not in _VERDICTS:
        raise HTTPException(
            status_code=422, detail=f"verdict must be one of: {', '.join(_VERDICTS)}"
        )
    if sort not in _SORTS:
        raise HTTPException(status_code=422, detail=f"sort must be one of: {', '.join(_SORTS)}")
    where, params = ["TRUE"], []
    if stage is not None:
        where.append("b.current_stage = %s")
        params.append(stage.value)
    if label is not None:
        where.append("c.label = %s")
        params.append(label)
    if verdict is not None:
        where.append("d.verdict = %s")
        params.append(verdict)
    if open_only:
        where.append("r.status = 'active'")
    if q and q.strip():
        where.append(
            "(r.title ILIKE %(q)s OR r.solicitation_number ILIKE %(q)s OR r.department ILIKE %(q)s)"
        )
    if needs_you:
        where.append(
            "(EXISTS (SELECT 1 FROM escalations e WHERE e.rfp_id = r.id AND e.resolved_at IS NULL) "
            "OR EXISTS (SELECT 1 FROM approval_queue a WHERE a.rfp_id = r.id AND a.status = 'pending'))"
        )
    base = f"""
        FROM rfps r
        JOIN bid_state b ON b.rfp_id = r.id
        LEFT JOIN current_classifications c ON c.rfp_id = r.id
        LEFT JOIN current_bid_decisions d ON d.rfp_id = r.id
        WHERE {" AND ".join(where)}
    """  # noqa: S608 - fixed fragments only; every value is a bound parameter
    named = {"q": _like(q.strip())} if q and q.strip() else {}
    # positional values and the named search pattern are bound together
    sql_params: dict[str, object] = {**named}
    sql = base
    for i, value in enumerate(params):
        sql = sql.replace("%s", f"%(p{i})s", 1)
        sql_params[f"p{i}"] = value
    db = get_db()
    total = await db.fetch_val(f"SELECT count(*) {sql}", sql_params)  # noqa: S608
    rows = await db.fetch_all(
        f"""
        SELECT r.id, r.title, r.solicitation_number, r.department, r.estimated_value, r.closing_date,
               r.status AS rfp_status, r.source, COALESCE(b.scope_decision, r.scope_status) AS scope_status, r.notice_type,
               b.current_stage AS stage, b.priority, b.go_no_go, b.qualification_score AS score,
               b.autodrive,
               c.label AS classification, c.autonomous_eligible, c.documents_complete, c.language,
               d.verdict AS decision,
               (SELECT count(*) FROM escalations e
                 WHERE e.rfp_id = r.id AND e.resolved_at IS NULL) AS open_items,
               (SELECT a.checkpoint_type FROM approval_queue a
                 WHERE a.rfp_id = r.id AND a.status = 'pending' ORDER BY a.created_at LIMIT 1)
                   AS pending_approval
        {sql}
        ORDER BY {_SORTS[sort]}
        LIMIT %(limit)s OFFSET %(offset)s
        """,  # noqa: S608
        {**sql_params, "limit": limit, "offset": offset},
    )
    return {"opportunities": rows, "total": int(total or 0), "limit": limit, "offset": offset}
