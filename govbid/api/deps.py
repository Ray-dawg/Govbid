"""Shared FastAPI dependencies: authentication, roles, client address, rate limits.

Authentication is applied to whole routers in ``govbid.main`` (default-closed): a new route is
protected unless its module is explicitly listed as public. ``require_user`` is also usable
directly on a single route to obtain the :class:`Principal`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from limits import parse
from limits.storage import MemoryStorage
from limits.strategies import MovingWindowRateLimiter

from govbid.auth.service import Principal, TenantSuspended, principal_for_token, token_hash
from govbid.config import get_settings
from govbid.db.scope import tenant_scope

_bearer = HTTPBearer(auto_error=False, description="Session token from POST /api/auth/login")

SESSION_COOKIE = "govbid_session"
CSRF_COOKIE = "govbid_csrf"
CSRF_HEADER = "x-csrf-token"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# A viewer may read; the one thing it may POST is signing itself out.
_VIEWER_MAY = frozenset({("POST", "/api/auth/logout")})

_UNAUTHENTICATED = HTTPException(
    status_code=401,
    detail="Authentication required",
    headers={"WWW-Authenticate": "Bearer"},
)


async def require_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> AsyncIterator[Principal]:
    """Authenticate the request and run it FOR THE SESSION'S TENANT.

    The session is a bearer token (API clients) or an HttpOnly cookie (the web app). A cookie is sent by
    the browser on its own, so a request that changes anything and arrives by cookie must also carry the
    CSRF token that was handed out with the session. The tenant is the session's; nothing in the request
    can name a different one. A viewer can read and nothing more.
    """
    via_cookie = False
    if credentials is not None and credentials.scheme.lower() == "bearer":
        token = credentials.credentials
    else:
        token = request.cookies.get(SESSION_COOKIE, "")
        via_cookie = bool(token)
    if not token:
        raise _UNAUTHENTICATED
    try:
        principal = await principal_for_token(token)
    except TenantSuspended:
        raise HTTPException(
            status_code=403,
            detail="This business is not active (suspended or closed). Contact the platform operator.",
        ) from None
    if principal is None:
        raise _UNAUTHENTICATED

    unsafe = request.method not in SAFE_METHODS
    if unsafe and via_cookie:
        sent = request.headers.get(CSRF_HEADER, "")
        if not sent or not principal.csrf_hash or token_hash(sent) != principal.csrf_hash:
            raise HTTPException(status_code=403, detail="CSRF check failed")
    if (
        unsafe
        and principal.role == "viewer"
        and (request.method, request.url.path) not in _VIEWER_MAY
    ):
        raise HTTPException(status_code=403, detail="A viewer can read but not change anything")

    request.state.principal = principal
    with tenant_scope(principal.tenant_id, actor=principal.actor):
        yield principal


async def require_approver(principal: Principal = Depends(require_user)) -> Principal:
    if not principal.at_least("approver"):
        raise HTTPException(status_code=403, detail="Approver role required")
    return principal


async def require_owner(principal: Principal = Depends(require_user)) -> Principal:
    if not principal.at_least("owner"):
        raise HTTPException(status_code=403, detail="Owner role required")
    return principal


# Kept under its old name for the routes that were written for the single administrator: the single
# administrator of a business is its owner.
require_admin = require_owner


# ---------------------------------------------------------------------------
# Client address and rate limiting
# ---------------------------------------------------------------------------


def client_ip(request: Request) -> str:
    """The caller's address. ``X-Forwarded-For`` is honoured only for the configured number of
    trusted proxies, so by default a client cannot choose its own rate-limit bucket."""
    hops = get_settings().TRUSTED_PROXY_HOPS
    if hops > 0:
        parts = [
            p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()
        ]
        if len(parts) >= hops:
            return parts[-hops]
    return request.client.host if request.client else "unknown"


class RateLimiter:
    """A moving-window limiter held per application instance (in memory).

    One process = one limiter. Behind several workers each enforces its own window; a shared
    store (Redis) is the Phase 10 hardening item, and is recorded as such.
    """

    def __init__(self) -> None:
        self._strategy = MovingWindowRateLimiter(MemoryStorage())
        self._parsed: dict[str, object] = {}

    def allow(self, limit: str, scope: str, key: str) -> bool:
        item = self._parsed.setdefault(limit, parse(limit))
        return self._strategy.hit(item, scope, key)  # type: ignore[arg-type]


def rate_limit(scope: str, setting: str):
    """Dependency: ``Depends(rate_limit("login", "RATE_LIMIT_LOGIN"))``."""

    async def _check(request: Request) -> None:
        limiter: RateLimiter = request.app.state.rate_limiter
        if not limiter.allow(getattr(get_settings(), setting), scope, client_ip(request)):
            raise HTTPException(
                status_code=429,
                detail="Too many requests",
                headers={"Retry-After": "60"},
            )

    return Depends(_check)
