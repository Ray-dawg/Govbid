"""Support grants: how platform staff may look at a tenant's data.

By default platform staff have NO access to a tenant's bid content: not through the API and not through the
database role (the platform scope sees no tenant row). A tenant's owner can grant access for a limited time
and for a stated reason. While a grant is active, a staff member may open a READ-ONLY support session
for that tenant; a grant that has expired or been revoked gives nothing, and each use is written to the
tenant's audit trail and to the platform's, naming the staff member.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from govbid.config import get_settings
from govbid.db import Database, get_db
from govbid.db.scope import platform_scope, require_tenant_id, tenant_scope
from govbid.safety import audit


class GrantError(ValueError):
    pass


# ----------------------------------------------------------------- the tenant's side (owner)


async def create_grant(
    *, reason: str, hours: int, granted_by: str, staff_id: Any = None, db: Database | None = None
) -> dict[str, Any]:
    """Let platform staff look at THIS tenant's data for ``hours`` hours (read-only)."""
    db = db or get_db()
    if not (reason or "").strip():
        raise GrantError("a reason is required")
    cap = get_settings().SUPPORT_GRANT_MAX_HOURS
    if not isinstance(hours, int) or isinstance(hours, bool) or not 1 <= hours <= cap:
        raise GrantError(f"hours must be a whole number from 1 to {cap}")
    require_tenant_id()
    row = await db.fetch_one(
        "INSERT INTO support_grants (staff_id, reason, granted_by, created_at, expires_at) "
        "VALUES (%s, %s, %s, now(), now() + make_interval(hours => %s)) RETURNING *",
        (staff_id, reason.strip(), granted_by, hours),
    )
    assert row is not None
    await audit.record(
        "support", granted_by, subject="grant_created",
        detail={"grant_id": str(row["id"]), "hours": hours, "reason": reason.strip()[:500]}, db=db,
    )  # fmt: skip
    return row


async def list_grants(*, db: Database | None = None) -> list[dict[str, Any]]:
    return await (db or get_db()).fetch_all(
        "SELECT *, (revoked_at IS NULL AND expires_at > now()) AS active FROM support_grants "
        "ORDER BY created_at DESC"
    )


async def revoke_grant(grant_id: Any, *, by: str, db: Database | None = None) -> bool:
    db = db or get_db()
    n = await db.execute(
        "UPDATE support_grants SET revoked_at = now(), revoked_by = %s "
        "WHERE id = %s AND revoked_at IS NULL",
        (by, grant_id),
    )
    if n:
        await audit.record(
            "support", by, subject="grant_revoked", detail={"grant_id": str(grant_id)}, db=db
        )
    return bool(n)


# ----------------------------------------------------------------- the platform's side (staff)


async def active_grant(
    tenant_id: Any, staff_id: Any, *, db: Database | None = None
) -> dict[str, Any] | None:
    """The grant that lets this staff member look at this tenant right now, if there is one."""
    tid = tenant_id if isinstance(tenant_id, uuid.UUID) else uuid.UUID(str(tenant_id))
    with platform_scope():
        return await (db or get_db()).fetch_one(
            "SELECT g.* FROM support_grants g JOIN tenants t ON t.id = g.tenant_id "
            "WHERE g.tenant_id = %s AND g.revoked_at IS NULL AND g.expires_at > now() "
            "AND t.status = 'active' AND (g.staff_id IS NULL OR g.staff_id = %s) "
            "ORDER BY g.expires_at DESC LIMIT 1",
            (tid, staff_id),
        )


async def record_access(
    grant: dict[str, Any], *, staff_email: str, what: str, db: Database | None = None
) -> None:
    """Write one support access to BOTH audit trails (the tenant can see who looked, and at what)."""
    db = db or get_db()
    actor = f"staff:{staff_email}"
    detail = {"grant_id": str(grant["id"]), "what": what}
    with platform_scope(actor=actor):
        await audit.record(
            "support",
            actor,
            subject="support_access",
            detail=detail,
            about_tenant=grant["tenant_id"],
            db=db,
        )
    with tenant_scope(grant["tenant_id"], actor=actor):
        await audit.record("support", actor, subject="support_access", detail=detail, db=db)


def grant_window(grant: dict[str, Any]) -> timedelta:
    return grant["expires_at"] - grant["created_at"]
