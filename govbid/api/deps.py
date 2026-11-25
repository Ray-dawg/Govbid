"""Shared FastAPI dependencies: authentication, roles, client address, rate limits.

Authentication is applied to whole routers in ``govbid.main`` (default-closed): a new route is
protected unless its module is explicitly listed as public. ``require_user`` is also usable
directly on a single route to obtain the :class:`Principal`.
"""

from __future__ import annotations

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from limits import parse
from limits.storage import MemoryStorage
from limits.strategies import MovingWindowRateLimiter

from govbid.auth.service import Principal, principal_for_token
from govbid.config import get_settings

_bearer = HTTPBearer(auto_error=False, description="Session token from POST /api/auth/login")

_UNAUTHENTICATED = HTTPException(
    status_code=401,
    detail="Authentication required",
    headers={"WWW-Authenticate": "Bearer"},
)


async def require_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> Principal:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _UNAUTHENTICATED
    principal = await principal_for_token(credentials.credentials)
    if principal is None:
        raise _UNAUTHENTICATED
    request.state.principal = principal
    return principal


async def require_admin(principal: Principal = Depends(require_user)) -> Principal:
    if principal.role != "admin":
        raise HTTPException(status_code=403, detail="Administrator role required")
    return principal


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
