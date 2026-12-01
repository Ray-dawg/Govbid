"""Run work for each tenant in turn, each under its own scope.

The worker's sweeps, the scheduler's jobs and the reactions to a tender change are all "for every tenant do
this": here is the one place that enumerates tenants (a platform read of the ``tenants`` table) and enters a
tenant scope for each. One tenant's failure is logged and reported; it never stops the others and never
runs under another tenant's scope.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from govbid.db import Database, get_db
from govbid.db.scope import platform_scope, tenant_scope

logger = logging.getLogger(__name__)
T = TypeVar("T")


async def tenant_ids(*, active_only: bool = True, db: Database | None = None) -> list[uuid.UUID]:
    with platform_scope(actor="system:fanout"):
        rows = await (db or get_db()).fetch_all(
            "SELECT id FROM tenants"
            + (" WHERE status = 'active'" if active_only else "")
            + " ORDER BY created_at, id"
        )
    return [r["id"] for r in rows]


async def tenants_with_runnable_jobs(*, db: Database | None = None) -> list[uuid.UUID]:
    with platform_scope(actor="system:dispatcher"):
        rows = await (db or get_db()).fetch_all("SELECT tenants_with_runnable_jobs() AS id")
    return [r["id"] for r in rows]


async def for_each_tenant(
    fn: Callable[[], Awaitable[T]],
    *,
    actor: str = "system:worker",
    active_only: bool = True,
    db: Database | None = None,
) -> dict[uuid.UUID, T | BaseException]:
    """Call ``fn`` once per tenant, inside that tenant's scope. Returns each tenant's result or error."""
    results: dict[uuid.UUID, Any] = {}
    for tid in await tenant_ids(active_only=active_only, db=db):
        with tenant_scope(tid, actor=actor):
            try:
                results[tid] = await fn()
            except Exception as exc:  # noqa: BLE001 - one tenant must not stop the others
                logger.exception("work for tenant %s failed", tid)
                results[tid] = exc
    return results
