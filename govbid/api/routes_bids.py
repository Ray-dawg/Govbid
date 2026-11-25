"""Bid endpoints: list, detail, PDF upload, and stage advancement."""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse

from govbid.api.deps import rate_limit
from govbid.models.enums import AgentStatus, PipelineStage, Priority
from govbid.repo import bids as bids_repo
from govbid.repo.errors import NotFound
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


@router.post("/bids/{bid_id}/advance", dependencies=[rate_limit("advance", "RATE_LIMIT_EXPENSIVE")])
async def advance_bid(bid_id: str):
    """Run the next stage's agents. Gated transitions stop at a pending approval."""
    from govbid.orchestrator.engine import BidOrchestrator

    try:
        await bids_repo.get_bid_summary(bid_id)
    except NotFound:
        raise HTTPException(status_code=404, detail="Bid not found") from None

    result = await BidOrchestrator().advance_bid(bid_id)
    payload = {"bid_id": bid_id, "result": result.model_dump()}
    if result.status == AgentStatus.ERROR:
        return JSONResponse(status_code=409, content=payload)
    return payload
