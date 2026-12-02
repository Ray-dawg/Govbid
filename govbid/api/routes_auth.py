"""Login, logout, and "who am I". The only unauthenticated route here is ``/auth/login``.

The web app's session is an HttpOnly cookie (script can never read it) plus a CSRF token it sends back in
a header on every change. API clients may ask for a bearer token instead (``"transport": "bearer"``), which
a browser never attaches by itself and so needs no CSRF token.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from govbid.api.deps import CSRF_COOKIE, SESSION_COOKIE, client_ip, rate_limit, require_user
from govbid.auth import service
from govbid.auth.service import InvalidCredentials, Principal
from govbid.config import get_settings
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


@router.post("/auth/login", dependencies=[rate_limit("login", "RATE_LIMIT_LOGIN")])
async def login(body: LoginRequest, request: Request, response: Response):
    try:
        token, principal, expires_at, csrf = await service.login(
            body.email, body.password, client_ip=client_ip(request)
        )
    except InvalidCredentials:
        raise HTTPException(status_code=401, detail="Invalid email or password") from None
    out = {
        "token_type": "bearer" if body.transport == "bearer" else "cookie",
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
    if body.transport == "bearer":
        out["access_token"] = token
    else:
        _set_cookies(response, token, csrf)
    return out


@router.post("/auth/logout")
async def logout(response: Response, principal: Principal = Depends(require_user)):
    await service.logout(principal)
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    return {"status": "logged_out"}


@router.get("/auth/me")
async def me(principal: Principal = Depends(require_user)):
    return {
        "id": principal.user_id,
        "email": principal.email,
        "role": principal.role,
        "can_release": await _can_release(principal),
        "tenant": await _tenant(principal),
    }
