"""The company knowledge base, the rate card, drafts, readiness and the price.

All of it is behind the session. Verifying a fact or a rate is a person's act, recorded with who, when
and where it was checked; there is no agent tool that does it.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from govbid.api.deps import require_owner, require_user
from govbid.auth.service import Principal
from govbid.db import Jsonb, get_db
from govbid.drafting import readiness
from govbid.drafting.claims import DraftError, render
from govbid.drafting.locking import section_lock_key
from govbid.kb import pricing
from govbid.kb import service as kb
from govbid.repo.bids import as_uuid
from govbid.repo.errors import Conflict, NotFound
from govbid.safety import audit
from govbid.tools.catalog import _tender_text_for

router = APIRouter()

Kind = Literal[
    "certification", "registration", "status", "personnel", "past_performance", "capability",
    "insurance", "corporate",
]  # fmt: skip
Unit = Literal["hour", "day", "month", "unit", "fixed"]


def _wrap(exc: Exception) -> HTTPException:
    if isinstance(exc, NotFound):
        return HTTPException(status_code=404, detail="Not found")
    if isinstance(exc, Conflict):
        return HTTPException(status_code=409, detail=str(exc))
    return HTTPException(status_code=422, detail=str(exc))


def _id(value: str) -> Any:
    try:
        return as_uuid(value)
    except NotFound:
        raise HTTPException(status_code=404, detail="Not found") from None


class FactIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Kind
    title: str = Field(min_length=1, max_length=300)
    statement: str = Field(min_length=1, max_length=2000)
    key: Optional[str] = Field(None, max_length=120)
    data: dict[str, Any] = Field(default_factory=dict)
    source: Optional[str] = Field(None, max_length=1000)
    expires_at: Optional[date] = None


class FactEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Optional[Kind] = None
    title: Optional[str] = Field(None, min_length=1, max_length=300)
    statement: Optional[str] = Field(None, min_length=1, max_length=2000)
    key: Optional[str] = Field(None, max_length=120)
    data: Optional[dict[str, Any]] = None
    source: Optional[str] = Field(None, max_length=1000)
    expires_at: Optional[date] = None


class RateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: str = Field(min_length=1, max_length=200)
    unit: Unit
    rate: float = Field(gt=0, le=1_000_000)
    source: Optional[str] = Field(None, max_length=1000)
    expires_at: Optional[date] = None


class RateEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Optional[str] = Field(None, min_length=1, max_length=200)
    unit: Optional[Unit] = None
    rate: Optional[float] = Field(None, gt=0, le=1_000_000)
    source: Optional[str] = Field(None, max_length=1000)
    expires_at: Optional[date] = None


class VerifyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str = Field(min_length=3, max_length=1000)
    expires_at: Optional[date] = None


class ReasonBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=3, max_length=1000)


def _changes(body: BaseModel) -> dict[str, Any]:
    return {k: v for k, v in body.model_dump(exclude_unset=True).items()}


# ------------------------------------------------------------------------------ facts


@router.get("/kb/facts")
async def list_facts(kind: Optional[Kind] = None, usable: bool = Query(False)):
    rows = await kb.list_facts(kind=kind, usable_only=usable)
    return {"facts": rows, "count": len(rows)}


@router.post("/kb/facts", status_code=201)
async def create_fact(body: FactIn, principal: Principal = Depends(require_user)):
    try:
        return await kb.create_fact(created_by=principal.email, **body.model_dump())
    except ValueError as exc:
        raise _wrap(exc) from None


@router.get("/kb/facts/{fact_id}")
async def get_fact(fact_id: str):
    try:
        return {
            "fact": await kb.get_record("fact", _id(fact_id)),
            "history": await kb.history("fact", _id(fact_id)),
        }
    except (NotFound, ValueError) as exc:
        raise _wrap(exc) from None


@router.put("/kb/facts/{fact_id}")
async def edit_fact(fact_id: str, body: FactEdit, principal: Principal = Depends(require_user)):
    try:
        return await kb.edit("fact", _id(fact_id), actor=principal.email, changes=_changes(body))
    except (NotFound, ValueError) as exc:
        raise _wrap(exc) from None


@router.post("/kb/facts/{fact_id}/verify")
async def verify_fact(
    fact_id: str, body: VerifyBody, principal: Principal = Depends(require_owner)
):
    try:
        return await kb.verify(
            "fact",
            _id(fact_id),
            actor=principal.email,
            source=body.source,
            expires_at=body.expires_at,
        )
    except (NotFound, ValueError, Conflict) as exc:
        raise _wrap(exc) from None


@router.post("/kb/facts/{fact_id}/unverify")
async def unverify_fact(
    fact_id: str, body: ReasonBody, principal: Principal = Depends(require_owner)
):
    try:
        return await kb.unverify("fact", _id(fact_id), actor=principal.email, reason=body.reason)
    except (NotFound, ValueError) as exc:
        raise _wrap(exc) from None


@router.post("/kb/facts/{fact_id}/retire")
async def retire_fact(fact_id: str, principal: Principal = Depends(require_owner)):
    try:
        return await kb.set_active("fact", _id(fact_id), False, actor=principal.email)
    except NotFound as exc:
        raise _wrap(exc) from None


@router.post("/kb/facts/{fact_id}/restore")
async def restore_fact(fact_id: str, principal: Principal = Depends(require_owner)):
    try:
        return await kb.set_active("fact", _id(fact_id), True, actor=principal.email)
    except NotFound as exc:
        raise _wrap(exc) from None


# ------------------------------------------------------------------------------ rate card


@router.get("/kb/rates")
async def list_rates(usable: bool = Query(False)):
    rows = await kb.list_rates(usable_only=usable)
    return {"rates": rows, "count": len(rows)}


@router.post("/kb/rates", status_code=201)
async def create_rate(body: RateIn, principal: Principal = Depends(require_user)):
    try:
        return await kb.create_rate(created_by=principal.email, **body.model_dump())
    except ValueError as exc:
        raise _wrap(exc) from None


@router.put("/kb/rates/{rate_id}")
async def edit_rate(rate_id: str, body: RateEdit, principal: Principal = Depends(require_user)):
    try:
        return await kb.edit("rate", _id(rate_id), actor=principal.email, changes=_changes(body))
    except (NotFound, ValueError) as exc:
        raise _wrap(exc) from None


@router.post("/kb/rates/{rate_id}/verify")
async def verify_rate(
    rate_id: str, body: VerifyBody, principal: Principal = Depends(require_owner)
):
    try:
        return await kb.verify(
            "rate",
            _id(rate_id),
            actor=principal.email,
            source=body.source,
            expires_at=body.expires_at,
        )
    except (NotFound, ValueError, Conflict) as exc:
        raise _wrap(exc) from None


@router.post("/kb/rates/{rate_id}/unverify")
async def unverify_rate(
    rate_id: str, body: ReasonBody, principal: Principal = Depends(require_owner)
):
    try:
        return await kb.unverify("rate", _id(rate_id), actor=principal.email, reason=body.reason)
    except (NotFound, ValueError) as exc:
        raise _wrap(exc) from None


@router.post("/kb/rates/{rate_id}/retire")
async def retire_rate(rate_id: str, principal: Principal = Depends(require_owner)):
    try:
        return await kb.set_active("rate", _id(rate_id), False, actor=principal.email)
    except NotFound as exc:
        raise _wrap(exc) from None


# ------------------------------------------------------------------------------ drafts, readiness, price


async def _bid(bid_id: str) -> Any:
    rid = _id(bid_id)
    if not await get_db().fetch_val("SELECT EXISTS (SELECT 1 FROM rfps WHERE id = %s)", (rid,)):
        raise HTTPException(status_code=404, detail="Bid not found")
    return rid


@router.get("/bids/{bid_id}/sections")
async def list_sections(bid_id: str):
    rid = await _bid(bid_id)
    rows = await get_db().fetch_all(
        "SELECT section_number, title, content, status, agent_id, version, word_count, fact_ids, "
        "issues, blocking, updated_at FROM proposal_sections WHERE rfp_id = %s ORDER BY section_number",
        (rid,),
    )
    return {"sections": rows, "count": len(rows)}


class SectionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Optional[str] = Field(None, max_length=500)
    content: str = Field(max_length=100_000)
    status: Literal["draft", "review", "final"] = "draft"
    # The version of the section the person was looking at when they began editing (0 for a new section). A save
    # made against any other version is refused: it would silently throw away what someone, or a drafting job,
    # wrote in the meantime.
    expected_version: int = Field(ge=0, le=1_000_000)


@router.put("/bids/{bid_id}/sections/{section_number}")
async def edit_section(
    bid_id: str,
    section_number: str,
    body: SectionBody,
    principal: Principal = Depends(require_user),
):
    """A person edits a section. The same rules apply as to an agent: facts only by citation from the
    verified knowledge base, gaps stay as NEEDS INPUT, and a section with an open issue is a draft."""
    rid = await _bid(bid_id)
    db = get_db()
    try:
        r = await render(db, body.content, tender_text=await _tender_text_for(rid))
    except DraftError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if r.blocking and body.status != "draft":
        raise HTTPException(
            status_code=422,
            detail="A section with open issues stays a draft: "
            + "; ".join(i["detail"] for i in r.issues)[:600],
        )
    args = (
        body.title, r.text, body.status, principal.email, len(r.text.split()),
        [uuid.UUID(f) for f in r.fact_ids], Jsonb(r.snapshots), Jsonb(r.issues), r.blocking,
    )  # fmt: skip
    async with db.transaction() as conn:
        # One writer at a time per section: the version is read and the row written under the same lock, so
        # two saves cannot both pass the check.
        await conn.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
            (section_lock_key(principal.tenant_id, rid, section_number),),
        )
        cur = await conn.execute(
            "SELECT version FROM proposal_sections WHERE rfp_id = %s AND section_number = %s "
            "ORDER BY created_at LIMIT 1 FOR UPDATE",
            (rid, section_number),
        )
        current = await cur.fetchone()
        have = current["version"] if current else 0
        if have != body.expected_version:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Section {section_number} changed since you opened it (it is now at version {have}, "
                    f"you were editing version {body.expected_version}). Reload it, then make your change again."
                ),
            )
        if current:
            await conn.execute(
                "UPDATE proposal_sections SET title = COALESCE(%s, title), content = %s, status = %s, "
                "agent_id = %s, word_count = %s, fact_ids = %s, fact_snapshots = %s, issues = %s, "
                "blocking = %s, version = version + 1 WHERE rfp_id = %s AND section_number = %s",
                (*args, rid, section_number),
            )
        else:
            await conn.execute(
                "INSERT INTO proposal_sections (rfp_id, section_number, title, content, status, agent_id, "
                "word_count, fact_ids, fact_snapshots, issues, blocking) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (rid, section_number, *args),
            )
    await audit.record(
        "draft", principal.email, rfp_id=rid, subject=section_number,
        detail={"edited": True, "status": body.status, "issues": [i["code"] for i in r.issues]},
    )  # fmt: skip
    return {
        "section": section_number,
        "version": body.expected_version + 1,
        "status": body.status if not r.blocking else "draft",
        "issues": r.issues,
    }


@router.get("/bids/{bid_id}/readiness")
async def get_readiness(bid_id: str):
    rid = await _bid(bid_id)
    result = await readiness.check(get_db(), rid)
    return {"ready": result.ready, "issues": result.issues}


@router.get("/bids/{bid_id}/price")
async def get_price(bid_id: str):
    rid = await _bid(bid_id)
    return {"price": await pricing.current(rid)}


class PriceLine(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rate_card_id: str = Field(min_length=36, max_length=36)
    quantity: float = Field(gt=0, le=1_000_000)
    description: str = Field(min_length=1, max_length=300)


class PriceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lines: list[PriceLine] = Field(min_length=1, max_length=100)


@router.post("/bids/{bid_id}/price", status_code=201)
async def set_price(bid_id: str, body: PriceBody, principal: Principal = Depends(require_user)):
    """A person prices the bid from the verified rate card. The rate is never theirs to type."""
    rid = await _bid(bid_id)
    row = await pricing.propose(
        rid, [x.model_dump() for x in body.lines], created_by=principal.email
    )
    return {
        "status": row["status"],
        "total": row["total"],
        "lines": row["lines"],
        "issues": row["issues"],
    }
