"""Who is asking, as far as the database is concerned.

Every database transaction GovBid opens begins by telling PostgreSQL two things, from this module and
nowhere else:

  * ``app.tenant_id``  the one tenant the work belongs to (or nothing);
  * ``app.platform``   whether this is platform work (shared tender data, platform administration).

Row-level security policies read those two settings. A transaction that says neither sees no tenant
data at all, so a forgotten scope fails closed (it returns nothing) rather than open.

The scope lives in a context variable. It is set only by trusted code: the authentication dependency
(from the session's own tenant), the worker (from the job's own tenant), and the platform entry points.
It is NEVER read from a request body, a query string, a header or a model's output, and no agent tool
takes a tenant as an argument.

A scope can be one of three things in production, and never more than one at a time:

  * a tenant scope            ``tenant_scope(tenant_id)``     the tenant's own rows and the shared tender data
  * a platform scope          ``platform_scope()``            shared data and platform administration;
                                                              it sees NO tenant-owned row
  * no scope                  (the default)                   sees only the shared, world-readable data

The one place where both are on at once is :func:`ambient_scope_for_tests`, a process-wide default that
only the test suite sets.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Iterator
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any


class ScopeError(RuntimeError):
    """The code asked for something no scope allows. Fail closed."""


@dataclass(frozen=True)
class Scope:
    tenant_id: uuid.UUID | None = None
    platform: bool = False
    # Who is acting, for audit lines written by the database (kept out of the SQL parameters).
    actor: str = ""

    def __post_init__(self) -> None:
        # The tenant is rendered into a SET LOCAL statement, so it must BE a UUID, whatever the caller held.
        if self.tenant_id is not None and not isinstance(self.tenant_id, uuid.UUID):
            object.__setattr__(self, "tenant_id", as_tenant_id(self.tenant_id))

    @property
    def kind(self) -> str:
        if self.tenant_id is not None and self.platform:
            return "tenant+platform"
        if self.tenant_id is not None:
            return "tenant"
        if self.platform:
            return "platform"
        return "none"

    def settings(self) -> tuple[str, str]:
        """The two values handed to the database for this transaction."""
        return (str(self.tenant_id) if self.tenant_id else "", "on" if self.platform else "")


NO_SCOPE = Scope()
_scope: ContextVar[Scope | None] = ContextVar("govbid_scope", default=None)
_ambient: Scope = NO_SCOPE  # set by the test suite only; production never sets it


def as_tenant_id(value: Any) -> uuid.UUID:
    try:
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        raise ScopeError(f"not a tenant id: {value!r}") from None


def current_scope() -> Scope:
    s = _scope.get()
    return s if s is not None else _ambient


def current_tenant_id() -> uuid.UUID | None:
    return current_scope().tenant_id


def require_tenant_id() -> uuid.UUID:
    """The tenant the running code works for. Raises if there is none: tenant work needs a tenant."""
    tid = current_scope().tenant_id
    if tid is None:
        raise ScopeError("this needs a tenant, and none is set")
    return tid


@contextlib.contextmanager
def tenant_scope(tenant_id: Any, *, actor: str = "") -> Iterator[Scope]:
    """Work for one tenant. Shared tender data is readable; platform data is not."""
    s = Scope(tenant_id=as_tenant_id(tenant_id), platform=False, actor=actor)
    token = _scope.set(s)
    try:
        yield s
    finally:
        _leave(token)


@contextlib.contextmanager
def platform_scope(*, actor: str = "platform") -> Iterator[Scope]:
    """Platform work: it may write shared tender data and administer tenants, and sees no tenant row."""
    s = Scope(tenant_id=None, platform=True, actor=actor)
    token = _scope.set(s)
    try:
        yield s
    finally:
        _leave(token)


@contextlib.contextmanager
def no_scope() -> Iterator[Scope]:
    token = _scope.set(NO_SCOPE)
    try:
        yield NO_SCOPE
    finally:
        _leave(token)


def _leave(token: Any) -> None:
    try:
        _scope.reset(token)
    except (
        ValueError
    ):  # reset from another context (a framework ran the exit elsewhere): clear instead
        _scope.set(None)


def set_ambient_scope_for_tests(scope: Scope | None) -> None:
    """Process-wide default used when no scope has been entered. ONLY the test suite calls this."""
    global _ambient
    _ambient = scope if scope is not None else NO_SCOPE
