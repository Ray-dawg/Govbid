"""Assembly and submission: the package, the files a person supplies, and what happened when it went.

Everything is behind the session. Approving the final gate is the ordinary ``POST /approvals/{id}/approve``
(it carries the package's hash). Nothing here sends anything: sending is a worker job, started only by
an approval, and re-checked at the moment it runs. A person can confirm or cancel a submission that was
handed to them or whose outcome is unknown.
"""

from __future__ import annotations

import asyncio
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from govbid.api.deps import rate_limit, require_user
from govbid.auth.service import Principal
from govbid.config import get_settings
from govbid.db import get_db
from govbid.documents import storage
from govbid.repo.bids import as_uuid
from govbid.repo.errors import Conflict, NotFound
from govbid.safety import audit
from govbid.submission import checks, service
from govbid.submission.plan import make_plan

router = APIRouter()


def _bid_id(value: str) -> Any:
    try:
        return as_uuid(value)
    except NotFound:
        raise HTTPException(status_code=404, detail="Bid not found") from None


async def _bid(bid_id: str) -> Any:
    rid = _bid_id(bid_id)
    if not await get_db().fetch_val("SELECT EXISTS (SELECT 1 FROM rfps WHERE id = %s)", (rid,)):
        raise HTTPException(status_code=404, detail="Bid not found")
    return rid


# ------------------------------------------------------------------------------ the package


@router.get("/bids/{bid_id}/package")
async def get_package(bid_id: str):
    rid = await _bid(bid_id)
    db = get_db()
    row = await db.fetch_one("SELECT * FROM current_submission_packages WHERE rfp_id = %s", (rid,))
    plan = await make_plan(db, rid)
    return {
        "package": row,
        "plan": plan.as_context(),
        "channel_problems": service.channel_problems(get_settings(), plan)
        if plan.mode == "live"
        else [],
    }


@router.post("/bids/{bid_id}/package", dependencies=[rate_limit("package", "RATE_LIMIT_EXPENSIVE")])
async def build_package(bid_id: str, principal: Principal = Depends(require_user)):
    """Assemble and check the package now (the engine does this itself when a bid reaches READY)."""
    rid = await _bid(bid_id)
    prepared = await service.prepare(get_db(), rid, created_by=principal.email)
    return {
        "ready": prepared.ok,
        "blockers": prepared.blockers,
        "package": prepared.package,
        "plan": prepared.plan.as_context(),
    }


@router.get("/bids/{bid_id}/package/files/{name}")
async def download_package_file(bid_id: str, name: str):
    """A file of the current package, so the person approving can read what they are approving."""
    rid = await _bid(bid_id)
    row = await get_db().fetch_one(
        "SELECT * FROM current_submission_packages WHERE rfp_id = %s AND status = 'ready'", (rid,)
    )
    if row is None:
        raise HTTPException(status_code=404, detail="There is no ready package")
    entry = next((f for f in row["manifest"]["files"] if f["name"] == name), None)
    if entry is None:
        raise HTTPException(status_code=404, detail="No such file in the package")
    try:
        data = await asyncio.to_thread(storage.get, entry["sha256"])
    except storage.StorageError:
        raise HTTPException(
            status_code=500, detail="The stored file is missing or damaged"
        ) from None
    return Response(
        content=data,
        media_type=entry["media_type"] or "application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{entry["name"]}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


# ------------------------------------------------------------------------------ files a person supplies


@router.get("/bids/{bid_id}/attachments")
async def list_attachments(bid_id: str):
    rid = await _bid(bid_id)
    rows = await get_db().fetch_all(
        "SELECT id, requirement_id, kind, name, filename, media_type, sha256, bytes, note, "
        "uploaded_by, active, created_at FROM bid_attachments WHERE rfp_id = %s ORDER BY created_at",
        (rid,),
    )
    forms = await get_db().fetch_all(
        "SELECT id, title, description FROM requirements WHERE rfp_id = %s AND category = 'form' "
        "AND requirement_type = 'mandatory' ORDER BY id",
        (rid,),
    )
    return {"attachments": rows, "required_forms": forms}


@router.post(
    "/bids/{bid_id}/attachments", dependencies=[rate_limit("attach", "RATE_LIMIT_EXPENSIVE")]
)
async def add_attachment(
    bid_id: str,
    file: UploadFile = File(...),
    name: str = Form(..., min_length=1, max_length=200),
    kind: str = Form("supporting"),
    requirement_id: Optional[str] = Form(None),
    principal: Principal = Depends(require_user),
):
    """A person supplies a completed form or a supporting file. The system never fills in or signs one."""
    rid = await _bid(bid_id)
    if kind not in ("form", "supporting"):
        raise HTTPException(status_code=422, detail="kind must be 'form' or 'supporting'")
    req_id = None
    if requirement_id:
        req_id = _bid_id(requirement_id)
        if not await get_db().fetch_val(
            "SELECT EXISTS (SELECT 1 FROM requirements WHERE id = %s AND rfp_id = %s)",
            (req_id, rid),
        ):
            raise HTTPException(status_code=422, detail="That requirement is not part of this bid")
    limit = int(get_settings().SUBMISSION_MAX_FILE_MB * 1024**2)
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(status_code=413, detail=f"The file is over the {limit}-byte limit.")
    if not data:
        raise HTTPException(status_code=422, detail="The file is empty.")
    real = checks.sniff(data)
    if real is None:
        raise HTTPException(
            status_code=422,
            detail="Only PDF, Word (.docx), Excel (.xlsx), PNG and JPEG files are accepted, and "
            "the file's contents must match its type.",
        )
    filename = checks.safe_filename(file.filename or name)
    if not filename.lower().endswith(real):  # the real type decides the extension
        filename = checks.safe_filename(filename.rsplit(".", 1)[0] + real)
    key = await asyncio.to_thread(storage.put, data)
    row = await get_db().fetch_one(
        "INSERT INTO bid_attachments (rfp_id, requirement_id, kind, name, filename, media_type, sha256, "
        "storage_key, bytes, uploaded_by) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
        "RETURNING id, filename",
        (rid, req_id, kind, name.strip(), filename, checks.ALLOWED[real], key, key, len(data),
         principal.email),
    )  # fmt: skip
    await audit.record(
        "submission", principal.email, rfp_id=rid, subject=str(row["id"]),
        detail={"event": "attachment_added", "kind": kind, "file": filename, "sha256": key},
    )  # fmt: skip
    return {"id": str(row["id"]), "filename": row["filename"], "sha256": key}


class WaiveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requirement_id: str = Field(min_length=36, max_length=36)
    reason: str = Field(min_length=1, max_length=2000)


@router.post("/bids/{bid_id}/attachments/waive")
async def waive_form(bid_id: str, body: WaiveBody, principal: Principal = Depends(require_user)):
    """A person states that a mandatory form does not apply to this bid, and why. It is on the record."""
    rid = await _bid(bid_id)
    req_id = _bid_id(body.requirement_id)
    if not await get_db().fetch_val(
        "SELECT EXISTS (SELECT 1 FROM requirements WHERE id = %s AND rfp_id = %s)", (req_id, rid)
    ):
        raise HTTPException(status_code=422, detail="That requirement is not part of this bid")
    row = await get_db().fetch_one(
        "INSERT INTO bid_attachments (rfp_id, requirement_id, kind, name, note, uploaded_by) "
        "VALUES (%s, %s, 'not_applicable', 'Not applicable', %s, %s) RETURNING id",
        (rid, req_id, body.reason.strip(), principal.email),
    )
    await audit.record(
        "submission", principal.email, rfp_id=rid, subject=str(row["id"]),
        detail={"event": "form_waived", "requirement": str(req_id), "reason": body.reason.strip()},
    )  # fmt: skip
    return {"id": str(row["id"])}


@router.post("/bids/{bid_id}/attachments/{attachment_id}/deactivate")
async def deactivate_attachment(
    bid_id: str, attachment_id: str, principal: Principal = Depends(require_user)
):
    rid = await _bid(bid_id)
    aid = _bid_id(attachment_id)
    n = await get_db().execute(
        "UPDATE bid_attachments SET active = false, deactivated_by = %s, deactivated_at = now() "
        "WHERE id = %s AND rfp_id = %s AND active",
        (principal.email, aid, rid),
    )
    if n == 0:
        raise HTTPException(status_code=404, detail="No such active attachment")
    await audit.record(
        "submission", principal.email, rfp_id=rid, subject=str(aid),
        detail={"event": "attachment_deactivated"},
    )  # fmt: skip
    return {"id": str(aid), "active": False}


# ------------------------------------------------------------------------------ what happened


@router.get("/bids/{bid_id}/submission")
async def get_submission(bid_id: str):
    rid = await _bid(bid_id)
    rows = await get_db().fetch_all(
        "SELECT id, package_id, approval_id, channel, mode, status, destination, authorisation, "
        "authorised_by, receipt, error, created_at, finished_at, resolved_by "
        "FROM submissions WHERE rfp_id = %s ORDER BY created_at DESC",
        (rid,),
    )
    stage = await get_db().fetch_val(
        "SELECT current_stage FROM bid_state WHERE rfp_id = %s", (rid,)
    )
    return {"stage": stage, "submissions": rows}


class ConfirmBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reference: str = Field(
        min_length=1, max_length=500, description="The confirmation the buyer or portal gave you"
    )
    notes: Optional[str] = Field(default=None, max_length=2000)


class CancelBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=2000)


@router.post("/bids/{bid_id}/submission/confirm")
async def confirm_submission(
    bid_id: str, body: ConfirmBody, principal: Principal = Depends(require_user)
):
    """The bid WAS submitted: by hand (a portal, Ariba, post), or an uncertain send did arrive."""
    rid = await _bid(bid_id)
    try:
        return await service.confirm(
            rid, confirmed_by=principal.email, reference=body.reference, notes=body.notes
        )
    except Conflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@router.post("/bids/{bid_id}/submission/cancel")
async def cancel_submission(
    bid_id: str, body: CancelBody, principal: Principal = Depends(require_user)
):
    """The bid was NOT submitted. The approval is spent; reaching READY again asks for a new one."""
    rid = await _bid(bid_id)
    try:
        return await service.cancel(rid, cancelled_by=principal.email, reason=body.reason)
    except Conflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
