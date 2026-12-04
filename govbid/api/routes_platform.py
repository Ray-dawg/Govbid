"""The platform's own administration: tenants, platform controls, usage, health, support access.

This is a different door from a business's: separate staff accounts, separate sessions (and cookies), and a
separate scope. Platform staff can create, suspend and export tenants, see counts and usage, run the shared
tender ingestion, and change the platform's own switches. They cannot read any business's bids, drafts,
prices or facts: the platform scope sees no tenant-owned row at all. The one way in is a SUPPORT GRANT the
business itself gave, which is time-limited and read-only, and every use is written to the business's audit
trail and to the platform's.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from govbid.api.deps import SAFE_METHODS, client_ip, rate_limit
from govbid.auth import mfa
from govbid.auth.passwords import WeakPassword
from govbid.auth.service import InvalidCredentials, MfaRequired, token_hash
from govbid.config import ConfigError, get_settings
from govbid.db import get_db
from govbid.db.scope import platform_scope, tenant_scope
from govbid.safety import audit
from govbid.tenancy import lifecycle, metering, platform_auth, support
from govbid.tenancy import service as tenants
from govbid.tenancy.platform_auth import StaffPrincipal

logger = logging.getLogger(__name__)

PLATFORM_COOKIE = "govbid_platform_session"
PLATFORM_CSRF_COOKIE = "govbid_platform_csrf"

router = APIRouter(prefix="/platform")
protected = APIRouter()


# ------------------------------------------------------------------------------ staff sign-in


_staff_bearer = HTTPBearer(
    auto_error=False, scheme_name="PlatformStaffBearer", description="Staff session token"
)


async def require_staff(
    request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(_staff_bearer)
):
    """Authenticate platform staff and run the request as platform work (no tenant)."""
    via_cookie = False
    if credentials is not None and credentials.scheme.lower() == "bearer":
        token = credentials.credentials
    else:
        token = request.cookies.get(PLATFORM_COOKIE, "")
        via_cookie = bool(token)
    staff = await platform_auth.staff_for_token(token) if token else None
    if staff is None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if via_cookie and request.method not in SAFE_METHODS:
        sent = request.headers.get("x-csrf-token", "")
        if not sent or not staff.csrf_hash or token_hash(sent) != staff.csrf_hash:
            raise HTTPException(status_code=403, detail="CSRF check failed")
    request.state.staff = staff
    with platform_scope(actor=staff.actor):
        yield staff


class StaffLogin(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=1024)
    transport: Literal["cookie", "bearer"] = "cookie"


def _staff_session_body(
    staff: StaffPrincipal, expires_at, csrf: str, token: str, transport: str, response: Response
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "expires_at": expires_at,
        "csrf_token": csrf,
        "staff": {"id": staff.staff_id, "email": staff.email},
    }
    if transport == "bearer":
        out["access_token"] = token
    else:
        s = get_settings()
        age = s.PLATFORM_SESSION_TTL_HOURS * 3600
        response.set_cookie(
            PLATFORM_COOKIE, token, max_age=age, httponly=True, secure=s.SESSION_COOKIE_SECURE,
            samesite="strict", path="/",
        )  # fmt: skip
        response.set_cookie(
            PLATFORM_CSRF_COOKIE, csrf, max_age=age, httponly=False, secure=s.SESSION_COOKIE_SECURE,
            samesite="strict", path="/",
        )  # fmt: skip
    return out


def _sign_in_unavailable(exc: ConfigError) -> HTTPException:
    return HTTPException(status_code=503, detail=f"Sign-in is not available: {exc}")


@router.post("/auth/login", dependencies=[rate_limit("login", "RATE_LIMIT_LOGIN")])
async def staff_login(body: StaffLogin, request: Request, response: Response):
    """A staff member's password makes no session: every staff member must show a second factor, so this answers
    with the challenge for the next step (``/auth/mfa/verify``, or ``/auth/mfa/challenge/enrol/*`` the first time)."""
    try:
        token, staff, expires_at, csrf = await platform_auth.login(
            body.email, body.password, client_ip=client_ip(request), transport=body.transport
        )
    except MfaRequired as step:
        return {
            "mfa": {"kind": step.kind, "challenge": step.challenge, "expires_in": step.expires_in}
        }
    except ConfigError as exc:
        raise _sign_in_unavailable(exc) from None
    except InvalidCredentials:
        raise HTTPException(status_code=401, detail="Invalid email or password") from None
    return _staff_session_body(staff, expires_at, csrf, token, body.transport, response)


class StaffChallengeCode(BaseModel):
    model_config = ConfigDict(extra="forbid")

    challenge: str = Field(min_length=20, max_length=4000)
    code: str = Field(min_length=1, max_length=64)


class StaffChallengeOnly(BaseModel):
    model_config = ConfigDict(extra="forbid")

    challenge: str = Field(min_length=20, max_length=4000)


class StaffCode(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=64)


def _enrolment_body(e: mfa.Enrolment) -> dict[str, Any]:
    return {"secret": e.secret, "uri": e.uri, "issuer": e.issuer, "account": e.account}


@router.post("/auth/mfa/verify", dependencies=[rate_limit("login", "RATE_LIMIT_LOGIN")])
async def staff_mfa_verify(body: StaffChallengeCode, request: Request, response: Response):
    try:
        (
            token,
            staff,
            expires_at,
            csrf,
            verified,
            transport,
        ) = await platform_auth.complete_mfa_login(
            body.challenge, body.code, client_ip=client_ip(request)
        )
    except ConfigError as exc:
        raise _sign_in_unavailable(exc) from None
    except InvalidCredentials:
        raise HTTPException(status_code=401, detail="That code did not work") from None
    out = _staff_session_body(staff, expires_at, csrf, token, transport, response)
    out["second_factor"] = {
        "method": verified.method,
        "recovery_codes_left": verified.recovery_codes_left,
    }
    return out


@router.post(
    "/auth/mfa/challenge/enrol/begin", dependencies=[rate_limit("login", "RATE_LIMIT_LOGIN")]
)
async def staff_mfa_challenge_enrol_begin(body: StaffChallengeOnly, request: Request):
    try:
        who, _, _ = await platform_auth.enrolment_for_challenge(
            body.challenge, client_ip=client_ip(request)
        )
        return _enrolment_body(await mfa.begin(who, replace=False))
    except ConfigError as exc:
        raise _sign_in_unavailable(exc) from None
    except InvalidCredentials:
        raise HTTPException(
            status_code=401, detail="That sign-in has expired; start again"
        ) from None
    except mfa.AlreadyEnrolled:
        raise HTTPException(
            status_code=409, detail="A second factor is already set up: sign in with it"
        ) from None


@router.post(
    "/auth/mfa/challenge/enrol/confirm", dependencies=[rate_limit("login", "RATE_LIMIT_LOGIN")]
)
async def staff_mfa_challenge_enrol_confirm(
    body: StaffChallengeCode, request: Request, response: Response
):
    try:
        (
            token,
            staff,
            expires_at,
            csrf,
            codes,
            transport,
        ) = await platform_auth.complete_enrolment_login(
            body.challenge, body.code, client_ip=client_ip(request)
        )
    except ConfigError as exc:
        raise _sign_in_unavailable(exc) from None
    except InvalidCredentials:
        raise HTTPException(
            status_code=401, detail="That sign-in has expired; start again"
        ) from None
    except (mfa.InvalidCode, mfa.NothingToConfirm):
        raise HTTPException(
            status_code=422, detail="That code did not match; try the next one"
        ) from None
    except mfa.AlreadyEnrolled:
        raise HTTPException(
            status_code=409, detail="A second factor is already set up: sign in with it"
        ) from None
    out = _staff_session_body(staff, expires_at, csrf, token, transport, response)
    out["recovery_codes"] = codes
    return out


@protected.post("/auth/logout")
async def staff_logout(response: Response, staff: StaffPrincipal = Depends(require_staff)):
    await platform_auth.logout(staff)
    response.delete_cookie(PLATFORM_COOKIE, path="/")
    response.delete_cookie(PLATFORM_CSRF_COOKIE, path="/")
    return {"status": "logged_out"}


@protected.get("/auth/me")
async def staff_me(staff: StaffPrincipal = Depends(require_staff)):
    st = await platform_auth.mfa_status(staff)
    return {
        "id": staff.staff_id,
        "email": staff.email,
        "second_factor": {
            "enrolled": st.enrolled,
            "required": st.required,
            "recovery_codes_left": st.recovery_codes_left,
        },
    }


class StaffBeginBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(
        default="", max_length=64
    )  # a code from the CURRENT authenticator, to replace it


@protected.post("/auth/mfa/enrol/begin", dependencies=[rate_limit("login", "RATE_LIMIT_LOGIN")])
async def staff_mfa_enrol_begin(
    body: StaffBeginBody | None = None, staff: StaffPrincipal = Depends(require_staff)
):
    """Replace one's own second factor: needs a session that showed the current one AND a code from it now."""
    try:
        return _enrolment_body(
            await platform_auth.begin_mfa_enrolment(staff, (body.code if body else "") or None)
        )
    except ConfigError as exc:
        raise _sign_in_unavailable(exc) from None
    except mfa.CodeRequired:
        raise HTTPException(
            status_code=422, detail="Enter a code from your current authenticator to replace it."
        ) from None
    except mfa.InvalidCode:
        raise HTTPException(status_code=422, detail="That code did not work") from None
    except mfa.AlreadyEnrolled:
        raise HTTPException(
            status_code=409,
            detail="A second factor is already set up. To replace it, sign in again with it first.",
        ) from None


@protected.post("/auth/mfa/enrol/confirm", dependencies=[rate_limit("login", "RATE_LIMIT_LOGIN")])
async def staff_mfa_enrol_confirm(body: StaffCode, staff: StaffPrincipal = Depends(require_staff)):
    try:
        codes = await platform_auth.confirm_mfa_enrolment(staff, body.code)
    except ConfigError as exc:
        raise _sign_in_unavailable(exc) from None
    except (mfa.InvalidCode, mfa.NothingToConfirm):
        raise HTTPException(
            status_code=422, detail="That code did not match; try the next one"
        ) from None
    except mfa.AlreadyEnrolled:
        raise HTTPException(status_code=409, detail="A second factor is already set up") from None
    return {"recovery_codes": codes}


@protected.post("/auth/mfa/recovery-codes", dependencies=[rate_limit("login", "RATE_LIMIT_LOGIN")])
async def staff_mfa_recovery_codes(body: StaffCode, staff: StaffPrincipal = Depends(require_staff)):
    try:
        codes = await platform_auth.regenerate_mfa_recovery_codes(staff, body.code)
    except ConfigError as exc:
        raise _sign_in_unavailable(exc) from None
    except mfa.InvalidCode:
        raise HTTPException(status_code=422, detail="That code did not work") from None
    return {"recovery_codes": codes}


# ------------------------------------------------------------------------------ tenants


class TenantCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str = Field(min_length=2, max_length=63)
    name: str = Field(min_length=1, max_length=200)
    owner_email: Optional[str] = Field(default=None, max_length=254)
    owner_password: Optional[str] = Field(default=None, max_length=1024)


class ReasonBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=3, max_length=500)


@protected.get("/tenants")
async def list_tenants(_: StaffPrincipal = Depends(require_staff)):
    return {"tenants": await tenants.list_tenants()}


@protected.post("/tenants", status_code=201)
async def create_tenant(body: TenantCreate, staff: StaffPrincipal = Depends(require_staff)):
    try:
        row = await tenants.create_tenant(
            body.slug, body.name, created_by=staff.actor,
            owner_email=body.owner_email, owner_password=body.owner_password,
        )  # fmt: skip
    except tenants.TenantError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except WeakPassword as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return {"tenant": row}


@protected.get("/tenants/{tenant_id}")
async def get_tenant(tenant_id: str, _: StaffPrincipal = Depends(require_staff)):
    try:
        return {"tenant": await tenants.get_tenant(tenant_id)}
    except tenants.NotFoundError:
        raise HTTPException(status_code=404, detail="No such business") from None


@protected.post("/tenants/{tenant_id}/suspend")
async def suspend(tenant_id: str, body: ReasonBody, staff: StaffPrincipal = Depends(require_staff)):
    try:
        return {
            "tenant": await tenants.suspend_tenant(tenant_id, by=staff.actor, reason=body.reason)
        }
    except tenants.NotFoundError:
        raise HTTPException(status_code=404, detail="No such business") from None
    except tenants.TenantError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@protected.post("/tenants/{tenant_id}/resume")
async def resume(tenant_id: str, staff: StaffPrincipal = Depends(require_staff)):
    try:
        return {"tenant": await tenants.resume_tenant(tenant_id, by=staff.actor)}
    except tenants.NotFoundError:
        raise HTTPException(status_code=404, detail="No such business") from None
    except tenants.TenantError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


class TerminateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=3, max_length=500)
    export_confirmed_by: str = Field(
        min_length=2, max_length=200
    )  # who confirmed the business has its export


@protected.post("/tenants/{tenant_id}/terminate")
async def terminate(
    tenant_id: str, body: TerminateBody, staff: StaffPrincipal = Depends(require_staff)
):
    """Close a business: access ends now, and its data is deleted for good after the retention period."""
    try:
        return {
            "tenant": await lifecycle.terminate_tenant(
                tenant_id,
                by=staff.actor,
                reason=body.reason,
                export_confirmed_by=body.export_confirmed_by,
            )  # fmt: skip
        }
    except tenants.NotFoundError:
        raise HTTPException(status_code=404, detail="No such business") from None
    except tenants.TenantError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@protected.post("/tenants/{tenant_id}/reinstate")
async def reinstate(
    tenant_id: str, body: ReasonBody, staff: StaffPrincipal = Depends(require_staff)
):
    try:
        return {
            "tenant": await lifecycle.reinstate_tenant(
                tenant_id, by=staff.actor, reason=body.reason
            )
        }
    except tenants.NotFoundError:
        raise HTTPException(status_code=404, detail="No such business") from None
    except tenants.TenantError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@protected.post("/tenants/{tenant_id}/delete")
async def delete_for_good(tenant_id: str, staff: StaffPrincipal = Depends(require_staff)):
    """Delete a closed business now. Refused unless it is terminated and its retention period has ended
    (the daily sweep does the same for every business that is due)."""
    try:
        return {"deleted": await lifecycle.purge_tenant(tenant_id, by=staff.actor)}
    except tenants.NotFoundError:
        raise HTTPException(status_code=404, detail="No such business") from None
    except tenants.TenantError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


# ------------------------------------------------------------------------------ usage, health


@protected.get("/usage")
async def usage(days: int = Query(1, ge=1, le=90), _: StaffPrincipal = Depends(require_staff)):
    since = datetime.now(UTC) - timedelta(days=days)
    return {"since": since, "usage": await tenants.usage(since)}


@protected.get("/metering")
async def metering_report(
    start: str = Query(
        ...,
        description="start of the period, inclusive (a date, or a date and time with an offset)",
    ),
    end: str = Query(..., description="end of the period, exclusive"),
    format: Literal["json", "csv"] = Query("json"),
    _: StaffPrincipal = Depends(require_staff),
):
    """Per-business usage for billing: counts and sums, never content. The period is [start, end) in UTC."""
    try:
        report = await metering.platform_report(start, end)
    except metering.PeriodError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if format == "csv":
        return Response(
            content=metering.to_csv(report), media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="govbid-usage.csv"',
                     "X-Report-SHA256": report["report_sha256"]},
        )  # fmt: skip
    return report


@protected.get("/health")
async def health(_: StaffPrincipal = Depends(require_staff)):
    return {"tenants": await tenants.health()}


@protected.get("/overlaps")
async def overlaps(_: StaffPrincipal = Depends(require_staff)):
    return {"overlaps": await tenants.overlaps()}


# ------------------------------------------------------------------------------ platform controls


class PlatformControlsBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    kill_switch: Optional[bool] = None
    daily_token_ceiling: Optional[int] = Field(default=None, ge=0)
    daily_spend_ceiling_usd: Optional[float] = Field(default=None, ge=0)
    unattended_release_enabled: Optional[bool] = (
        None  # OFF by default: every bid is released by a person
    )
    whatsapp_enabled: Optional[bool] = None  # OFF by default: businesses get email alerts only
    retention_days: Optional[int] = Field(
        default=None, ge=1, le=3650
    )  # before a closed business is deleted


@protected.get("/controls")
async def get_controls(_: StaffPrincipal = Depends(require_staff)):
    return {
        "controls": await get_db().fetch_one(
            "SELECT kill_switch, daily_token_ceiling, daily_spend_ceiling_usd, "
            "unattended_release_enabled, whatsapp_enabled, retention_days, updated_at, updated_by "
            "FROM platform_controls WHERE singleton"
        )
    }


@protected.put("/controls")
async def put_controls(body: PlatformControlsBody, staff: StaffPrincipal = Depends(require_staff)):
    changes = body.model_dump(exclude_none=True)
    if not changes:
        raise HTTPException(status_code=422, detail="No changes supplied")
    sets = ", ".join(f"{k} = %s" for k in changes)  # keys come from the model's fixed fields
    await get_db().execute(
        f"UPDATE platform_controls SET {sets}, updated_by = %s WHERE singleton",  # noqa: S608
        [*changes.values(), staff.actor],
    )
    return await get_controls(staff)


# ------------------------------------------------------------------------------ WhatsApp numbers


@protected.get("/whatsapp-numbers")
async def whatsapp_numbers(_: StaffPrincipal = Depends(require_staff)):
    """Every number a business has asked for, and whether it is verified (it routes nothing until it is)."""
    rows = await get_db().fetch_all(
        "SELECT w.number, w.tenant_id, t.name AS tenant_name, w.requested_by, w.requested_at, "
        "w.verified_at, w.verified_by FROM whatsapp_numbers w JOIN tenants t ON t.id = w.tenant_id "
        "ORDER BY w.requested_at DESC"
    )
    return {"numbers": rows}


@protected.post("/whatsapp-numbers/{number}/verify")
async def verify_whatsapp_number(number: str, staff: StaffPrincipal = Depends(require_staff)):
    """Say that this number really belongs to the business that asked for it (checked outside the system)."""
    row = await get_db().fetch_one(
        "UPDATE whatsapp_numbers SET verified_at = now(), verified_by = %s "
        "WHERE number = %s AND verified_at IS NULL RETURNING number, tenant_id, verified_at",
        (staff.actor, number),
    )
    if row is None:
        raise HTTPException(status_code=404, detail="No unverified request for that number")
    await audit.record(
        "tenant", staff.actor, subject="whatsapp_number_verified", about_tenant=row["tenant_id"],
        detail={"number": number},
    )  # fmt: skip
    return {"number": row}


@protected.delete("/whatsapp-numbers/{number}")
async def release_whatsapp_number(number: str, staff: StaffPrincipal = Depends(require_staff)):
    row = await get_db().fetch_one(
        "DELETE FROM whatsapp_numbers WHERE number = %s RETURNING tenant_id", (number,)
    )
    if row is None:
        raise HTTPException(status_code=404, detail="No such number")
    await audit.record(
        "tenant", staff.actor, subject="whatsapp_number_released", about_tenant=row["tenant_id"],
        detail={"number": number},
    )  # fmt: skip
    return {"released": True}


# ------------------------------------------------------------------------------ audit


@protected.get("/audit")
async def platform_audit(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    tenant_id: Optional[uuid.UUID] = Query(None),
    _: StaffPrincipal = Depends(require_staff),
):
    clauses, params = "", []
    if tenant_id:
        clauses, params = "WHERE tenant_id = %s", [tenant_id]
    rows = await get_db().fetch_all(
        f"SELECT seq, occurred_at, event_type, actor, tenant_id, subject, detail, row_hash "  # noqa: S608
        f"FROM platform_audit_log {clauses} ORDER BY seq DESC LIMIT %s OFFSET %s",
        [*params, limit, offset],
    )
    return {"events": rows, "count": len(rows)}


@protected.get("/audit/verify")
async def verify_platform_audit(_: StaffPrincipal = Depends(require_staff)):
    problems = await get_db().fetch_all("SELECT bad_seq, reason FROM platform_audit_verify()")
    return {"intact": not problems, "problems": problems}


# ------------------------------------------------------------------------------ ingestion (shared)

make_fetcher: Any = None  # a seam for tests; None = the real polite downloader


@protected.get("/ingestion/runs")
async def list_runs(
    limit: int = Query(50, ge=1, le=200), _: StaffPrincipal = Depends(require_staff)
):
    rows = await get_db().fetch_all(
        "SELECT id, feed, trigger, requested_by, status, started_at, finished_at, counts, error "
        "FROM feed_runs ORDER BY started_at DESC LIMIT %s",
        (limit,),
    )
    return {"runs": rows, "count": len(rows)}


class RunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feed: Literal["open", "new"] = "open"


@protected.post(
    "/ingestion/runs", status_code=202, dependencies=[rate_limit("ingest", "RATE_LIMIT_EXPENSIVE")]
)
async def start_run(
    request: Request, body: RunBody, staff: StaffPrincipal = Depends(require_staff)
):
    """Read the public feed now (platform work, in the background)."""
    from govbid.ingestion.fetch import PoliteFetcher
    from govbid.ingestion.runner import run_ingestion

    running = await get_db().fetch_val(
        "SELECT EXISTS (SELECT 1 FROM feed_runs WHERE feed = %s AND status = 'running')",
        (body.feed,),
    )
    if running:
        raise HTTPException(status_code=409, detail="A run of this feed is already in progress.")
    await audit.record(
        "ingestion", staff.actor, subject=body.feed, detail={"requested": True, "feed": body.feed}
    )

    async def _go() -> None:
        fetcher = (make_fetcher or PoliteFetcher)()
        try:
            with platform_scope(actor=staff.actor):
                await run_ingestion(
                    feed=body.feed, trigger="manual", requested_by=staff.actor, fetcher=fetcher
                )
        except Exception:
            logger.exception("[ingest] manual run crashed")
        finally:
            await fetcher.aclose()

    tasks: set[asyncio.Task] = request.app.state.__dict__.setdefault("ingest_tasks", set())
    task = asyncio.create_task(_go(), name=f"ingest-{body.feed}")
    tasks.add(task)
    task.add_done_callback(tasks.discard)
    return {"started": True, "feed": body.feed}


# ------------------------------------------------------------------------------ support access
# These are the only routes that read a business's own data, and only inside an active grant.


async def _granted(tenant_id: str, staff: StaffPrincipal, what: str) -> dict[str, Any]:
    try:
        tenant = await tenants.get_tenant(tenant_id)
    except tenants.NotFoundError:
        raise HTTPException(status_code=404, detail="No such business") from None
    grant = await support.active_grant(tenant["id"], staff.staff_id)
    if grant is None:
        raise HTTPException(
            status_code=403,
            detail="This business has not given the platform access to its data (no active support grant).",
        )
    await support.record_access(grant, staff_email=staff.email, what=what)
    return grant


@protected.get("/support/{tenant_id}/bids")
async def support_bids(tenant_id: str, staff: StaffPrincipal = Depends(require_staff)):
    grant = await _granted(tenant_id, staff, "list bids")
    from govbid.repo import bids

    with tenant_scope(grant["tenant_id"], actor=staff.actor):
        return {"bids": await bids.list_bids(limit=200), "support_grant": str(grant["id"])}


@protected.get("/support/{tenant_id}/audit")
async def support_audit(tenant_id: str, staff: StaffPrincipal = Depends(require_staff)):
    grant = await _granted(tenant_id, staff, "read audit log")
    with tenant_scope(grant["tenant_id"], actor=staff.actor):
        return {"events": await audit.list_events(limit=200), "support_grant": str(grant["id"])}


@protected.get("/tenants/{tenant_id}/export")
async def export_tenant(tenant_id: str, staff: StaffPrincipal = Depends(require_staff)):
    """A full export of a business's data: only with its support grant (the business can also export itself)."""
    grant = await _granted(tenant_id, staff, "export")
    bundle = await tenants.export_tenant(grant["tenant_id"])
    return bundle


router.include_router(protected, dependencies=[])
