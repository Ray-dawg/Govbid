"""Login, logout, and "who am I". The unauthenticated routes here are ``/auth/login`` and the three that finish a
sign-in with a second factor (``/auth/mfa/verify`` and ``/auth/mfa/challenge/enrol/*``); every one of them needs the
sealed challenge ``/auth/login`` hands out after a correct password, and does nothing without it.

The web app's session is an HttpOnly cookie (script can never read it) plus a CSRF token it sends back in
a header on every change. API clients may ask for a bearer token instead (``"transport": "bearer"``), which
a browser never attaches by itself and so needs no CSRF token.

Second factor: a person who has one, or must have one (an owner, anyone with the release permission), gets no
session from the password. ``/auth/login`` answers ``{"mfa": {"kind", "challenge", "expires_in"}}`` and sets no
cookie; ``kind`` is "verify" (show a code or a recovery code) or "enrol" (set one up first). The session exists
only after that second step. See :mod:`govbid.auth.mfa`.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from govbid.api.deps import CSRF_COOKIE, SESSION_COOKIE, client_ip, rate_limit, require_user
from govbid.auth import mfa, service
from govbid.auth.service import InvalidCredentials, MfaRequired, Principal
from govbid.config import ConfigError, get_settings
from govbid.db import get_db

router = APIRouter()


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=1024)
    transport: Literal["cookie", "bearer"] = "cookie"


def _set_cookies(response: Response, token: str, csrf: str) -> None:
    s = get_settings()
    age = s.SESSION_TTL_HOURS * 3600
    response.set_cookie(
        SESSION_COOKIE, token, max_age=age, httponly=True, secure=s.SESSION_COOKIE_SECURE,
        samesite="strict", path="/",
    )  # fmt: skip
    # Readable by the page on purpose: it is the proof the request came from our own page.
    response.set_cookie(
        CSRF_COOKIE, csrf, max_age=age, httponly=False, secure=s.SESSION_COOKIE_SECURE,
        samesite="strict", path="/",
    )  # fmt: skip


async def _tenant(principal: Principal) -> dict:
    from govbid.db.scope import tenant_scope

    with tenant_scope(principal.tenant_id):
        row = await get_db().fetch_one("SELECT id, slug, name, status FROM tenants")
    return row or {}


async def _can_release(principal: Principal) -> bool:
    from govbid.db.scope import tenant_scope

    with tenant_scope(principal.tenant_id):
        return await service.may_release(principal)


async def _session_body(
    principal: Principal, expires_at, csrf: str, token: str, transport: str, response: Response
) -> dict[str, Any]:
    """What a finished sign-in answers: the session (as a cookie, or a bearer token) and who the person is."""
    out: dict[str, Any] = {
        "token_type": "bearer" if transport == "bearer" else "cookie",
        "expires_at": expires_at,
        "csrf_token": csrf,
        "user": {
            "id": principal.user_id,
            "email": principal.email,
            "role": principal.role,
            "can_release": await _can_release(principal),
        },
        "tenant": await _tenant(principal),
    }
    if transport == "bearer":
        out["access_token"] = token
    else:
        _set_cookies(response, token, csrf)
    return out


def _refuse(exc: Exception) -> HTTPException:
    """The route's one answer to anything wrong with a sign-in step: the person learns nothing about which part."""
    if isinstance(exc, ConfigError):
        return HTTPException(
            status_code=503,
            detail=f"Sign-in is not available: {exc}",
        )
    return HTTPException(status_code=401, detail="Invalid email or password")


@router.post("/auth/login", dependencies=[rate_limit("login", "RATE_LIMIT_LOGIN")])
async def login(body: LoginRequest, request: Request, response: Response):
    try:
        token, principal, expires_at, csrf = await service.login(
            body.email, body.password, client_ip=client_ip(request), transport=body.transport
        )
    except MfaRequired as step:
        # no session, no cookie: only the challenge for the next step
        return {
            "mfa": {"kind": step.kind, "challenge": step.challenge, "expires_in": step.expires_in}
        }
    except ConfigError as exc:
        raise _refuse(exc) from None
    except InvalidCredentials:
        raise _refuse(InvalidCredentials()) from None
    return await _session_body(principal, expires_at, csrf, token, body.transport, response)


# ------------------------------------------------------------------------------ the second step of a sign-in


class ChallengeCode(BaseModel):
    model_config = ConfigDict(extra="forbid")

    challenge: str = Field(min_length=20, max_length=4000)
    code: str = Field(min_length=1, max_length=64)


class ChallengeOnly(BaseModel):
    model_config = ConfigDict(extra="forbid")

    challenge: str = Field(min_length=20, max_length=4000)


def _enrolment_body(e: mfa.Enrolment) -> dict[str, Any]:
    # the secret is shown now and never again
    return {"secret": e.secret, "uri": e.uri, "issuer": e.issuer, "account": e.account}


@router.post("/auth/mfa/verify", dependencies=[rate_limit("login", "RATE_LIMIT_LOGIN")])
async def mfa_verify(body: ChallengeCode, request: Request, response: Response):
    """The second step for a person who has a factor: a code from their authenticator, or a recovery code."""
    try:
        token, principal, expires_at, csrf, verified, transport = await service.complete_mfa_login(
            body.challenge, body.code, client_ip=client_ip(request)
        )
    except ConfigError as exc:
        raise _refuse(exc) from None
    except InvalidCredentials:
        raise HTTPException(status_code=401, detail="That code did not work") from None
    out = await _session_body(principal, expires_at, csrf, token, transport, response)
    out["second_factor"] = {
        "method": verified.method,
        "recovery_codes_left": verified.recovery_codes_left,
    }
    return out


@router.post(
    "/auth/mfa/challenge/enrol/begin", dependencies=[rate_limit("login", "RATE_LIMIT_LOGIN")]
)
async def mfa_challenge_enrol_begin(body: ChallengeOnly, request: Request):
    """A person who must have a factor and has none: a new secret to put in their authenticator."""
    try:
        who, _, _ = await service.enrolment_for_challenge(
            body.challenge, client_ip=client_ip(request)
        )
        return _enrolment_body(await mfa.begin(who, replace=False))
    except ConfigError as exc:
        raise _refuse(exc) from None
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
async def mfa_challenge_enrol_confirm(body: ChallengeCode, request: Request, response: Response):
    """Show a code from the new secret: the factor is set up, the recovery codes are shown once, and the person is in."""
    try:
        (
            token,
            principal,
            expires_at,
            csrf,
            codes,
            transport,
        ) = await service.complete_enrolment_login(
            body.challenge, body.code, client_ip=client_ip(request)
        )
    except ConfigError as exc:
        raise _refuse(exc) from None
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
    out = await _session_body(principal, expires_at, csrf, token, transport, response)
    out["recovery_codes"] = codes
    return out


# ------------------------------------------------------------------------------ signed in


@router.post("/auth/logout")
async def logout(response: Response, principal: Principal = Depends(require_user)):
    await service.logout(principal)
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    return {"status": "logged_out"}


@router.get("/auth/me")
async def me(principal: Principal = Depends(require_user)):
    st = await service.mfa_status(principal)
    return {
        "id": principal.user_id,
        "email": principal.email,
        "role": principal.role,
        "can_release": await _can_release(principal),
        "second_factor": {
            "enrolled": st.enrolled,
            "required": st.required,
            "recovery_codes_left": st.recovery_codes_left,
        },
        "tenant": await _tenant(principal),
    }


class CodeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=64)


class BeginBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # a code from the CURRENT authenticator: needed only to replace one that is already set up
    code: str = Field(default="", max_length=64)


@router.post("/auth/mfa/enrol/begin", dependencies=[rate_limit("login", "RATE_LIMIT_LOGIN")])
async def mfa_enrol_begin(
    body: BeginBody | None = None, principal: Principal = Depends(require_user)
):
    """Set up (or replace) one's own second factor. Replacing needs a session that showed the current one AND a code
    from it now: a stolen session cannot swap in its own device."""
    try:
        return _enrolment_body(
            await service.begin_mfa_enrolment(principal, (body.code if body else "") or None)
        )
    except ConfigError as exc:
        raise _refuse(exc) from None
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


@router.post("/auth/mfa/enrol/confirm", dependencies=[rate_limit("login", "RATE_LIMIT_LOGIN")])
async def mfa_enrol_confirm(body: CodeBody, principal: Principal = Depends(require_user)):
    try:
        codes = await service.confirm_mfa_enrolment(principal, body.code)
    except ConfigError as exc:
        raise _refuse(exc) from None
    except (mfa.InvalidCode, mfa.NothingToConfirm):
        raise HTTPException(
            status_code=422, detail="That code did not match; try the next one"
        ) from None
    except mfa.AlreadyEnrolled:
        raise HTTPException(status_code=409, detail="A second factor is already set up") from None
    return {"recovery_codes": codes}


@router.post("/auth/mfa/recovery-codes", dependencies=[rate_limit("login", "RATE_LIMIT_LOGIN")])
async def mfa_recovery_codes(body: CodeBody, principal: Principal = Depends(require_user)):
    """New recovery codes (the old ones stop working). Needs a current code from the authenticator."""
    try:
        codes = await service.regenerate_mfa_recovery_codes(principal, body.code)
    except ConfigError as exc:
        raise _refuse(exc) from None
    except mfa.InvalidCode:
        raise HTTPException(status_code=422, detail="That code did not work") from None
    return {"recovery_codes": codes}
