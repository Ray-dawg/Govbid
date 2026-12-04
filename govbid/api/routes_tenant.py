"""A business's own administration: who its users are, its mailboxes and alert recipients, its settings, its
onboarding checklist, who from the platform may look at its data, and an export of everything it owns.

Every route runs for the session's tenant (``require_user`` sets the scope from the session). Reading is for
anyone signed in; changing anything is for an OWNER. Passwords and mailbox secrets are never returned.
"""

from __future__ import annotations

import uuid
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from govbid.api.deps import require_owner, require_user
from govbid.auth import service as auth
from govbid.auth.passwords import WeakPassword
from govbid.auth.service import Principal
from govbid.config import ConfigError
from govbid.db import get_db
from govbid.tenancy import channels, metering, onboarding, support
from govbid.tenancy import service as tenants
from govbid.tenancy import settings as tenant_settings

router = APIRouter()


# ------------------------------------------------------------------------------ the business


@router.get("/tenant")
async def get_tenant(principal: Principal = Depends(require_user)):
    row = await get_db().fetch_one("SELECT id, slug, name, status, created_at FROM tenants")
    return {"tenant": row, "you": {"email": principal.email, "role": principal.role}}


@router.get("/tenant/onboarding")
async def get_onboarding(_: Principal = Depends(require_user)):
    return await onboarding.checklist()


# ------------------------------------------------------------------------------ settings


class SettingsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interest: Optional[dict[str, list[str]]] = None
    min_hours_to_close: Optional[int] = None
    notify_min_severity: Optional[str] = None
    notify_max_per_day: Optional[int] = None


@router.get("/tenant/settings")
async def get_settings_(_: Principal = Depends(require_user)):
    return (await tenant_settings.get()).as_dict()


@router.put("/tenant/settings")
async def put_settings(body: SettingsBody, principal: Principal = Depends(require_owner)):
    try:
        updated = await tenant_settings.put(
            body.model_dump(exclude_unset=True), updated_by=principal.actor
        )
    except tenant_settings.SettingsError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return updated.as_dict()


# ------------------------------------------------------------------------------ channels


class ChannelBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = False
    # only the bid mailbox has one; stored encrypted and never returned
    password: Optional[str] = Field(default=None, max_length=1024)


@router.get("/tenant/channels")
async def get_channels(_: Principal = Depends(require_user)):
    return {"channels": await channels.describe()}


@router.put("/tenant/channels/{kind}")
async def put_channel(kind: str, body: ChannelBody, principal: Principal = Depends(require_owner)):
    if kind not in channels.KINDS:
        raise HTTPException(status_code=404, detail="No such channel")
    try:
        out = await channels.put(
            kind,
            body.config,
            enabled=body.enabled,
            password=body.password,
            updated_by=principal.actor,
        )
    except channels.ChannelError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except ConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    from govbid.safety import audit

    await audit.record(
        "control_change", principal.actor, subject=f"channel:{kind}",
        detail={"enabled": body.enabled, "config": out.get("config"), "password_changed": body.password is not None},
    )  # fmt: skip
    return {"channel": out}


# ------------------------------------------------------------------------------ users


class UserCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=1024)
    role: Literal["owner", "approver", "viewer"] = "viewer"


class UserChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Optional[Literal["owner", "approver", "viewer"]] = None
    is_active: Optional[bool] = None
    can_release: Optional[bool] = None  # the permission to release a bid (an owner always can)


@router.get("/tenant/users")
async def list_users(_: Principal = Depends(require_user)):
    return {"users": await auth.list_users()}


@router.post("/tenant/users", status_code=201)
async def create_user(body: UserCreate, principal: Principal = Depends(require_owner)):
    try:
        user = await auth.create_user(body.email, body.password, role=body.role)
    except WeakPassword as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except auth.UserExists:
        raise HTTPException(
            status_code=409, detail="That email address is already in use."
        ) from None
    return {"user": {k: user[k] for k in ("id", "email", "role", "is_active", "created_at")}}


@router.patch("/tenant/users/{user_id}")
async def change_user(
    user_id: str, body: UserChange, principal: Principal = Depends(require_owner)
):
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=422, detail="No changes supplied")
    try:
        row = await auth.update_user(user_id, actor=principal.actor, **changes)
    except auth.LastOwner as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if row is None:
        raise HTTPException(status_code=404, detail="No such user")
    return {"user": row}


class MfaResetBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=3, max_length=500)  # why: kept in the business's audit log


@router.post("/tenant/users/{user_id}/mfa/reset")
async def reset_user_mfa(
    user_id: str, body: MfaResetBody, principal: Principal = Depends(require_owner)
):
    """An owner takes a colleague's second factor away because they lost it and have no recovery code. The
    colleague is signed out everywhere and sets a new one up at their next sign-in. Never one's own (that is what
    the recovery codes are for), and never something platform staff can do: support access is read-only."""
    try:
        target = uuid.UUID(user_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="No such user") from None
    if str(target) == principal.user_id:
        raise HTTPException(
            status_code=422,
            detail="You cannot reset your own second factor here: sign in with a recovery code, "
            "or ask another owner.",
        )
    removed = await auth.reset_user_mfa(target, actor=principal.actor, reason=body.reason)
    if removed is None:
        raise HTTPException(status_code=404, detail="No such user")
    return {"reset": True, "had_second_factor": removed}


# ------------------------------------------------------------------------------ support access


class GrantBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=3, max_length=500)
    hours: int = Field(default=24, ge=1, le=24 * 7)


@router.get("/tenant/support-grants")
async def list_grants(_: Principal = Depends(require_user)):
    return {"grants": await support.list_grants()}


@router.post("/tenant/support-grants", status_code=201)
async def create_grant(body: GrantBody, principal: Principal = Depends(require_owner)):
    try:
        grant = await support.create_grant(
            reason=body.reason, hours=body.hours, granted_by=principal.actor
        )
    except support.GrantError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return {"grant": grant}


@router.delete("/tenant/support-grants/{grant_id}")
async def revoke_grant(grant_id: str, principal: Principal = Depends(require_owner)):
    try:
        done = await support.revoke_grant(grant_id, by=principal.actor)
    except Exception:  # an id that is not a UUID is simply not a grant
        done = False
    if not done:
        raise HTTPException(status_code=404, detail="No active grant with that id")
    return {"revoked": True}


# ------------------------------------------------------------------------------ usage


@router.get("/tenant/usage")
async def my_usage(
    start: str = Query(..., description="start of the period, inclusive"),
    end: str = Query(..., description="end of the period, exclusive"),
    format: Literal["json", "csv"] = Query("json"),
    principal: Principal = Depends(require_user),
):
    """This business's own usage in a period (model calls and tokens, what it did): the same numbers the platform
    would bill from. It can see nothing but its own."""
    try:
        report = await metering.tenant_report(principal.tenant_id, start, end)
    except metering.PeriodError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if format == "csv":
        return Response(
            content=metering.to_csv(report), media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="usage.csv"'},
        )  # fmt: skip
    return report


# ------------------------------------------------------------------------------ export


@router.get("/tenant/export")
async def export(principal: Principal = Depends(require_owner)):
    """Everything this business owns, as one JSON document (secrets and credentials are left out)."""
    from govbid.db.scope import require_tenant_id
    from govbid.safety import audit

    bundle = await tenants.export_tenant(require_tenant_id())
    await audit.record(
        "tenant", principal.actor, subject="export", detail={"counts": bundle["counts"]}
    )
    return bundle
