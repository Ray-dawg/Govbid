"""Bid endpoints: list, detail, PDF upload, and stage advancement."""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse

from govbid.models.enums import AgentStatus, PipelineStage, Priority
from govbid.repo import bids as bids_repo
from govbid.repo.errors import NotFound

logger = logging.getLogger(__name__)
router = APIRouter()

MAX_UPLOAD_BYTES = 50 * 1024 * 1024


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


@router.post("/bids/ingest")
async def ingest_pdf(file: UploadFile = File(...)):
    """Create a bid from an uploaded PDF (text extraction only; no LLM involved).

    Fail closed: a non-PDF, an oversize file, or a PDF with no extractable text is rejected;
    nothing is created.
    """
    from govbid.services.pdf_service import extract_text

    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File too large")
    if not data.startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="Only PDF files are accepted")
    try:
        extracted = extract_text(data)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"Unreadable PDF: {exc}") from None

    text = "\n\n".join(p.text for p in extracted.pages if p.text.strip())
    if not text.strip():
        raise HTTPException(
            status_code=422,
            detail="PDF has no extractable text (scanned documents need OCR, which is not available yet)",
        )
    title = (extracted.metadata.title or "").strip() or (file.filename or "Uploaded tender")
    bid = await bids_repo.create_bid(title=title[:300], source="manual_upload", raw_text=text)
    return {"bid": bid, "pages": extracted.metadata.page_count}


@router.get("/bids/{bid_id}")
async def get_bid(bid_id: str):
    """Bid detail with requirements and drafted sections."""
    try:
        return await bids_repo.get_bid_detail(bid_id)
    except NotFound:
        raise HTTPException(status_code=404, detail="Bid not found") from None


@router.post("/bids/{bid_id}/advance")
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
