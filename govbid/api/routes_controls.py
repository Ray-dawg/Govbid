"""System controls (kill switch, dry-run, caps, budgets) and the audit log.

Only an authenticated administrator can read or change these, every change is recorded by the
database itself in the append-only audit log, and no agent tool can reach any of it.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from govbid.api.deps import require_admin
from govbid.auth.service import Principal
from govbid.safety import audit, controls

router = APIRouter()


class ControlsUpdate(BaseModel):
    # strict: "yes" / 1 / "false" must not be coerced into a safety setting
    model_config = ConfigDict(extra="forbid", strict=True)

    kill_switch: Optional[bool] = None
    dry_run: Optional[bool] = None
    unattended_value_cap: Optional[float] = Field(default=None, ge=0)
    autonomous_channels: Optional[list[str]] = None
    daily_token_budget: Optional[int] = Field(default=None, ge=0)
    per_bid_token_budget: Optional[int] = Field(default=None, ge=0)
    daily_spend_budget_usd: Optional[float] = Field(default=None, ge=0)
    per_bid_spend_budget_usd: Optional[float] = Field(default=None, ge=0)


@router.get("/controls")
async def get_controls(_: Principal = Depends(require_admin)):
    current = await controls.get_controls()
    return {"controls": current.as_dict(), "usage_today": await controls.usage_today()}


@router.put("/controls")
async def update_controls(body: ControlsUpdate, principal: Principal = Depends(require_admin)):
    changes = body.model_dump(exclude_none=True)
    if not changes:
        raise HTTPException(status_code=422, detail="No changes supplied")
    try:
        updated = await controls.update_controls(changes, updated_by=principal.actor)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return {"controls": updated.as_dict()}


@router.get("/audit")
async def list_audit(
    event_type: Optional[str] = Query(None),
    rfp_id: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    _: Principal = Depends(require_admin),
):
    if event_type and event_type not in audit.EVENT_TYPES:
        raise HTTPException(status_code=422, detail="Unknown event_type")
    events = await audit.list_events(
        event_type=event_type, rfp_id=rfp_id, limit=limit, offset=offset
    )
    return {"events": events, "count": len(events), "limit": limit, "offset": offset}


@router.get("/audit/verify")
async def verify_audit(_: Principal = Depends(require_admin)):
    problems = await audit.verify_chain()
    return {"intact": not problems, "problems": problems}
