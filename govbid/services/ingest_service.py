"""Deterministic PDF ingestion: bytes in, a bid (rfp + bid_state) out. No LLM involved.

Shared by the upload API and the WhatsApp document handler. Fail closed: a non-PDF, an oversize
file, an unreadable PDF or a PDF with no extractable text creates nothing.
"""

from __future__ import annotations

import logging
from typing import Any

from govbid.repo import bids as bids_repo

logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 50 * 1024 * 1024


class IngestError(Exception):
    """The document was refused. ``status_code`` is the HTTP status the API should use."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


async def ingest_pdf_bytes(data: bytes, filename: str | None, *, source: str) -> dict[str, Any]:
    from govbid.services.pdf_service import extract_text

    if len(data) > MAX_UPLOAD_BYTES:
        raise IngestError(413, "File too large")
    if not data.startswith(b"%PDF-"):
        raise IngestError(400, "Only PDF files are accepted")
    try:
        extracted = extract_text(data)
    except ValueError as exc:
        raise IngestError(422, f"Unreadable PDF: {exc}") from None

    text = "\n\n".join(p.text for p in extracted.pages if p.text.strip())
    if not text.strip():
        raise IngestError(
            422,
            "PDF has no extractable text (scanned documents need OCR, which is not available yet)",
        )
    title = (extracted.metadata.title or "").strip() or (filename or "Uploaded tender")
    bid = await bids_repo.create_bid(title=title[:300], source=source, raw_text=text)

    # Keep the original as a tender document, so it is read, classified and handed over like any
    # other tender (Phase 4). The upload itself has already succeeded; classifying is best effort.
    from govbid.db import get_db
    from govbid.documents.prepare import prepare_tender
    from govbid.documents.service import add_upload

    await add_upload(
        get_db(), bid["id"], data, filename or "upload.pdf", uploaded_by=f"system:{source}"
    )
    try:
        await prepare_tender(bid["id"], requested_by=f"system:{source}")
    except Exception:
        logger.exception("[ingest] could not classify the uploaded tender %s", bid["id"])
    return {"bid": bid, "pages": extracted.metadata.page_count}
