"""Tender documents, classification and the hand-off package.

Everything is behind the session requirement. Tender documents are untrusted: they are only ever
served as downloads (never rendered inline), with a fixed content type, and what they say is shown as
data.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from govbid.api.deps import rate_limit, require_user
from govbid.auth.service import Principal
from govbid.classification import LABELS, handoff
from govbid.classification.service import human_classification
from govbid.config import get_settings
from govbid.db import get_db
from govbid.documents import storage
from govbid.documents.fetch import DocumentFetcher
from govbid.documents.prepare import prepare_tender
from govbid.documents.service import add_upload
from govbid.repo.bids import as_uuid
from govbid.repo.errors import NotFound
from govbid.safety import audit

logger = logging.getLogger(__name__)
router = APIRouter()

# How a manual preparation builds its downloader. A seam for tests, which swap the HTTP boundary.
make_fetcher = DocumentFetcher

_DOC_LIST = (
    "id, parent_id, origin, source_url, name, status, reason, detected_type, size_bytes, sha256, "
    "page_count, text_chars, parse_method, ocr_pages, language, "
    "(SELECT x.id FROM tender_documents x WHERE x.replaces = tender_documents.id "
    "ORDER BY x.created_at LIMIT 1) AS resolved_by, attempts, fetched_at, "
    "parsed_at, (storage_key IS NOT NULL) AS stored"
)


def _bid_id(value: str) -> Any:
    try:
        return as_uuid(value)
    except NotFound:
        raise HTTPException(status_code=404, detail="Bid not found") from None


async def _require_bid(bid_id: Any) -> None:
    if not await get_db().fetch_val("SELECT EXISTS (SELECT 1 FROM rfps WHERE id = %s)", (bid_id,)):
        raise HTTPException(status_code=404, detail="Bid not found")


# ------------------------------------------------------------------------------ preparation


@router.get("/bids/{bid_id}/preparation")
async def preparation(bid_id: str):
    rid = _bid_id(bid_id)
    await _require_bid(rid)
    row = await get_db().fetch_one("SELECT * FROM tender_preparations WHERE rfp_id = %s", (rid,))
    return {"bid_id": str(rid), "preparation": row}


class PrepareBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Re-read documents already stored (after a parser improvement) instead of skipping them.
    force: bool = False


@router.post(
    "/bids/{bid_id}/prepare",
    status_code=202,
    dependencies=[rate_limit("prepare", "RATE_LIMIT_EXPENSIVE")],
)
async def start_preparation(
    request: Request,
    bid_id: str,
    body: Optional[PrepareBody] = None,
    principal: Principal = Depends(require_user),
):
    """Download, read and classify this tender now. Runs in the background; read the result from
    ``GET /bids/{id}/preparation``. Documents are fetched only where the host's robots.txt allows."""
    rid = _bid_id(bid_id)
    await _require_bid(rid)
    running = await get_db().fetch_val(
        "SELECT EXISTS (SELECT 1 FROM tender_preparations WHERE rfp_id = %s AND status = 'running' "
        "AND updated_at > now() - interval '30 minutes')",
        (rid,),
    )
    if running:
        raise HTTPException(status_code=409, detail="This tender is already being prepared.")
    force = bool(body and body.force)
    if force and await get_db().fetch_val(
        "SELECT tenant_id IS NULL FROM rfps WHERE id = %s", (rid,)
    ):
        raise HTTPException(
            status_code=403,
            detail="A shared tender is read by the platform; a business cannot force it to be read again.",
        )
    await audit.record(
        "document",
        principal.email,
        rfp_id=rid,
        subject="prepare",
        detail={"requested": True, "force": force},
    )

    async def _go() -> None:
        fetcher = make_fetcher()
        try:
            await prepare_tender(rid, fetcher=fetcher, force=force, requested_by=principal.email)
        except Exception:
            logger.exception("[prepare] manual preparation crashed")
        finally:
            await fetcher.aclose()

    tasks: set[asyncio.Task] = request.app.state.__dict__.setdefault("prepare_tasks", set())
    task = asyncio.create_task(_go(), name=f"prepare-{rid}")
    tasks.add(task)
    task.add_done_callback(tasks.discard)
    return {"started": True, "bid_id": str(rid)}


# ------------------------------------------------------------------------------ documents


@router.get("/bids/{bid_id}/documents")
async def list_documents(bid_id: str):
    rid = _bid_id(bid_id)
    await _require_bid(rid)
    rows = await get_db().fetch_all(
        f"SELECT {_DOC_LIST} FROM tender_documents WHERE rfp_id = %s ORDER BY created_at, id",  # noqa: S608
        (rid,),
    )
    return {"documents": rows, "count": len(rows)}


@router.get("/documents/{document_id}")
async def get_document(document_id: str, text: bool = Query(False)):
    try:
        did = as_uuid(document_id)
    except NotFound:
        raise HTTPException(status_code=404, detail="Document not found") from None
    cols = _DOC_LIST + (", text" if text else "")
    row = await get_db().fetch_one(f"SELECT {cols} FROM tender_documents WHERE id = %s", (did,))  # noqa: S608
    if row is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return row


@router.get("/documents/{document_id}/download")
async def download_document(document_id: str):
    """The original bytes, as an opaque download. Never rendered inline."""
    try:
        did = as_uuid(document_id)
    except NotFound:
        raise HTTPException(status_code=404, detail="Document not found") from None
    row = await get_db().fetch_one(
        "SELECT name, storage_key, tenant_id FROM tender_documents WHERE id = %s", (did,)
    )
    if row is None or not row["storage_key"]:
        raise HTTPException(status_code=404, detail="No stored copy of this document")
    try:
        # a shared tender document lives in the shared store; a business's own upload in its own
        data = await asyncio.to_thread(
            storage.get, row["storage_key"], shared=row["tenant_id"] is None
        )
    except storage.StorageError:
        raise HTTPException(
            status_code=500, detail="The stored copy is missing or damaged"
        ) from None
    safe = (
        "".join(c if c.isalnum() or c in "._- " else "_" for c in row["name"])[:120] or "document"
    )
    return Response(
        data,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{safe}"',
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox",
        },
    )


@router.post(
    "/bids/{bid_id}/documents",
    status_code=201,
    dependencies=[rate_limit("upload", "RATE_LIMIT_EXPENSIVE")],
)
async def upload_document(
    bid_id: str,
    file: UploadFile = File(...),
    replaces: Optional[str] = Form(None),
    principal: Principal = Depends(require_user),
):
    """Supply a document the system could not fetch (or a corrected one). The bid is prepared again."""
    rid = _bid_id(bid_id)
    await _require_bid(rid)
    limit = get_settings().DOCUMENT_MAX_BYTES
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(status_code=413, detail=f"The file is over the {limit}-byte limit.")
    if not data:
        raise HTTPException(status_code=422, detail="The file is empty.")
    replaced = None
    if replaces:
        try:
            replaced = as_uuid(replaces)
        except NotFound:
            raise HTTPException(status_code=422, detail="replaces is not a document id") from None
    doc_id = await add_upload(
        get_db(),
        rid,
        data,
        file.filename or "upload",
        replaces=replaced,
        uploaded_by=principal.email,
    )
    result = await prepare_tender(rid, fetcher=make_fetcher(), requested_by=principal.email)
    return {
        "document_id": doc_id,
        "preparation": result.status,
        "label": result.label,
        "eligible": result.eligible,
    }


# ------------------------------------------------------------------------------ classification


@router.get("/bids/{bid_id}/classification")
async def classification(bid_id: str):
    rid = _bid_id(bid_id)
    await _require_bid(rid)
    rows = await get_db().fetch_all(
        "SELECT id, label, method, rules_version, rationale, evidence, conflicts, blockers, "
        "documents_complete, language, autonomous_eligible, decided_by, created_at, content_hash "
        "FROM classifications WHERE rfp_id = %s ORDER BY seq DESC LIMIT 20",
        (rid,),
    )
    return {"bid_id": str(rid), "current": rows[0] if rows else None, "history": rows}


class ClassifyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: Literal["DIRECT", "ARIBA", "CONNECT_BRU", "OTHER", "UNKNOWN"]
    reason: str = Field(min_length=3, max_length=2000)


@router.post("/bids/{bid_id}/classification", status_code=201)
async def classify_by_person(
    bid_id: str, body: ClassifyBody, principal: Principal = Depends(require_user)
):
    """A person states how this tender is submitted, with the reason. It can make the tender
    eligible only if everything else is also in order (documents read, English, an ordinary RFP)."""
    rid = _bid_id(bid_id)
    await _require_bid(rid)
    assert body.label in LABELS
    row = await human_classification(
        get_db(), rid, body.label, body.reason, decided_by=principal.email
    )
    return {
        "id": str(row["id"]),
        "label": row["label"],
        "autonomous_eligible": row["autonomous_eligible"],
        "blockers": row["blockers"],
    }


# ------------------------------------------------------------------------------ hand-off


@router.get("/bids/{bid_id}/handoff")
async def handoff_package(bid_id: str, format: Literal["json", "markdown"] = Query("json")):
    rid = _bid_id(bid_id)
    await _require_bid(rid)
    package = await handoff.build(get_db(), rid)
    if format == "markdown":
        return PlainTextResponse(handoff.render_markdown(package), media_type="text/markdown")
    return package
