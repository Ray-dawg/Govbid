"""Requirements and the bid / no-bid decision.

Everything is behind the session. Nothing here spends anything unless the model stage of requirement
extraction is switched on; the hard stops are free and are re-evaluated every time they are asked for.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from govbid.api.deps import rate_limit, require_user
from govbid.auth.service import Principal
from govbid.bidding.requirements import extract_requirements
from govbid.bidding.service import evaluate_bid
from govbid.db import get_db
from govbid.repo.bids import as_uuid
from govbid.repo.errors import NotFound
from govbid.safety import audit

logger = logging.getLogger(__name__)
router = APIRouter()


def _bid_id(value: str) -> Any:
    try:
        return as_uuid(value)
    except NotFound:
        raise HTTPException(status_code=404, detail="Bid not found") from None


async def _require_bid(rid: Any) -> None:
    if not await get_db().fetch_val("SELECT EXISTS (SELECT 1 FROM rfps WHERE id = %s)", (rid,)):
        raise HTTPException(status_code=404, detail="Bid not found")


@router.get("/bids/{bid_id}/requirements")
async def list_requirements(bid_id: str):
    rid = _bid_id(bid_id)
    await _require_bid(rid)
    db = get_db()
    rows = await db.fetch_all(
        "SELECT id, section_number, criterion_id, title, description, requirement_type, category, "
        "weight, origin, source_document_id, source_label, source_page, source_quote, "
        "compliance_status, extraction_id FROM requirements WHERE rfp_id = %s "
        "ORDER BY origin, criterion_id NULLS LAST, created_at",
        (rid,),
    )
    extraction = await db.fetch_one(
        "SELECT * FROM requirement_extractions WHERE rfp_id = %s ORDER BY created_at DESC LIMIT 1",
        (rid,),
    )
    return {"requirements": rows, "count": len(rows), "extraction": extraction}


class ExtractBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # None = follow REQUIREMENTS_LLM_ENABLED. True needs a configured model and a budget.
    use_model: Optional[bool] = None


@router.post(
    "/bids/{bid_id}/requirements/extract",
    status_code=202,
    dependencies=[rate_limit("extract", "RATE_LIMIT_EXPENSIVE")],
)
async def start_extraction(
    request: Request,
    bid_id: str,
    body: Optional[ExtractBody] = None,
    principal: Principal = Depends(require_user),
):
    rid = _bid_id(bid_id)
    await _require_bid(rid)
    use_model = body.use_model if body else None
    await audit.record(
        "decision",
        principal.email,
        rfp_id=rid,
        subject="requirements_extract",
        detail={"requested": True, "use_model": use_model},
    )

    async def _go() -> None:
        try:
            await extract_requirements(
                get_db(), rid, use_model=use_model, requested_by=principal.email
            )
        except Exception:
            logger.exception("[requirements] extraction crashed for %s", rid)

    tasks: set[asyncio.Task] = request.app.state.__dict__.setdefault("extract_tasks", set())
    task = asyncio.create_task(_go(), name=f"extract-{rid}")
    tasks.add(task)
    task.add_done_callback(tasks.discard)
    return {"started": True, "bid_id": str(rid)}


@router.get("/bids/{bid_id}/decision")
async def get_decision(bid_id: str):
    rid = _bid_id(bid_id)
    await _require_bid(rid)
    rows = await get_db().fetch_all(
        "SELECT id, verdict, stops, needs_input, facts, controls, rules_version, decided_by, "
        "created_at, content_hash FROM bid_decisions WHERE rfp_id = %s ORDER BY seq DESC LIMIT 20",
        (rid,),
    )
    return {"bid_id": str(rid), "current": rows[0] if rows else None, "history": rows}


@router.post("/bids/{bid_id}/decision/evaluate")
async def evaluate_now(bid_id: str, principal: Principal = Depends(require_user)):
    """Run the hard stops now. Free: no model is involved."""
    rid = _bid_id(bid_id)
    await _require_bid(rid)
    ev = await evaluate_bid(get_db(), rid, decided_by=principal.email)
    return {"bid_id": str(rid), "decision_id": str(ev.decision["id"]), **ev.verdict.as_json()}


class ScopeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: Literal["in_scope", "out_of_scope"]
    reason: str = Field(min_length=3, max_length=1000)


@router.post("/bids/{bid_id}/scope")
async def decide_scope(bid_id: str, body: ScopeBody, principal: Principal = Depends(require_user)):
    """A person settles whether a tender is goods or services (in scope). The notice's own
    categories are only a first guess; an amendment re-reads them, and a person decides again."""
    rid = _bid_id(bid_id)
    await _require_bid(rid)
    db = get_db()
    # A business's decision about a tender is its own: it is kept on ITS bid and never changes the
    # shared notice other businesses read.
    await db.execute(
        "UPDATE bid_state SET scope_decision = %s, scope_decision_reason = %s, scope_decided_by = %s, "
        "scope_decided_at = now() WHERE rfp_id = %s",
        (body.scope, body.reason, principal.email, rid),
    )
    await audit.record(
        "decision",
        principal.email,
        rfp_id=rid,
        subject="scope",
        detail={"scope": body.scope, "reason": body.reason},
    )
    ev = await evaluate_bid(db, rid, decided_by=principal.email)
    return {"bid_id": str(rid), "scope": body.scope, "verdict": ev.verdict.verdict}
