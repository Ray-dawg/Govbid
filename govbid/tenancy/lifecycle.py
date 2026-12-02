"""Closing a business: terminate, reinstate, and delete for good once the retention period has ended.

    active / suspended --terminate--> terminated --(retention_days later)--> deleted
                                          |
                                          +--reinstate--> active          (until the day it is deleted)

Only platform staff do this (``routes_platform``), and the business has had its export first: terminating
needs the name of the person who confirmed the business has taken it. A terminated business is halted exactly
like a suspended one (nobody signs in, no job runs, nothing is sent) and its data is kept, untouched and
unreadable, until the day deletion is due. The retention period is a PLATFORM setting
(``platform_controls.retention_days``, 30 by default) captured when the business is terminated, so changing the
setting later never shortens or lengthens a business's own notice.

Deleting is irreversible and covers the database (every row that carries the business's id, embeddings
included, by one function that refuses to run early or twice) and the stored files. It leaves ONE thing
behind: a record in the platform's audit trail, and on the business's row, of what was deleted and when. That
record holds counts and the tip of the business's audit chain, never content.
"""

from __future__ import annotations

import logging
from typing import Any

from govbid.db import Database, get_db
from govbid.db.scope import platform_scope, tenant_scope
from govbid.documents import storage
from govbid.safety import audit
from govbid.tenancy.service import NotFoundError, TenantError, _as_uuid

logger = logging.getLogger(__name__)


async def terminate_tenant(
    tenant_id: Any,
    *,
    by: str,
    reason: str,
    export_confirmed_by: str,
    db: Database | None = None,
) -> dict[str, Any]:
    """Close a business. Its sessions end now; deletion falls due ``retention_days`` from now."""
    db = db or get_db()
    tid = _as_uuid(tenant_id)
    if not (reason or "").strip():
        raise TenantError("a reason is required to close a business")
    if not (export_confirmed_by or "").strip():
        raise TenantError(
            "say who confirmed the business has its export: closing a business ends its access "
            "and deletes its data after the retention period"
        )
    with platform_scope(actor=by):
        row = await db.fetch_one(
            """
            UPDATE tenants
               SET status = 'terminated', terminated_at = now(), terminated_by = %s,
                   terminated_reason = %s, export_confirmed_by = %s,
                   deletion_due_at = now() + make_interval(
                       days => (SELECT retention_days FROM platform_controls WHERE singleton)),
                   suspended_at = NULL, suspended_by = NULL, suspended_reason = NULL
             WHERE id = %s AND status IN ('active', 'suspended')
            RETURNING *
            """,
            (by, reason.strip(), export_confirmed_by.strip(), tid),
        )
        if row is None:
            current = await db.fetch_val("SELECT status FROM tenants WHERE id = %s", (tid,))
            if current is None:
                raise NotFoundError("no such business")
            raise TenantError(f"the business is already {current}")
        detail = {
            "reason": reason.strip(),
            "export_confirmed_by": export_confirmed_by.strip(),
            "deletion_due_at": row["deletion_due_at"].isoformat(),
        }
        await audit.record(
            "tenant", by, about_tenant=tid, subject="tenant_terminated", detail=detail, db=db
        )
    with tenant_scope(tid, actor=by):
        await db.execute("UPDATE sessions SET revoked_at = now() WHERE revoked_at IS NULL")
        # a closed business has no support access left either: every grant it gave ends now
        revoked = await db.execute(
            "UPDATE support_grants SET revoked_at = now(), revoked_by = %s WHERE revoked_at IS NULL",
            (by,),
        )
        detail["support_grants_revoked"] = revoked
        await audit.record("tenant", by, subject="tenant_terminated", detail=detail, db=db)
    return row


async def reinstate_tenant(
    tenant_id: Any, *, by: str, reason: str, db: Database | None = None
) -> dict[str, Any]:
    """Undo a termination, while the data still exists. A deleted business cannot come back."""
    db = db or get_db()
    tid = _as_uuid(tenant_id)
    if not (reason or "").strip():
        raise TenantError("a reason is required to reinstate a business")
    with platform_scope(actor=by):
        row = await db.fetch_one(
            """
            UPDATE tenants
               SET status = 'active', terminated_at = NULL, terminated_by = NULL,
                   terminated_reason = NULL, export_confirmed_by = NULL, deletion_due_at = NULL
             WHERE id = %s AND status = 'terminated'
            RETURNING *
            """,
            (tid,),
        )
        if row is None:
            current = await db.fetch_val("SELECT status FROM tenants WHERE id = %s", (tid,))
            if current is None:
                raise NotFoundError("no such business")
            if current == "deleted":
                raise TenantError("the business has been deleted; that cannot be undone")
            raise TenantError(f"the business is {current}, not terminated")
        await audit.record(
            "tenant", by, about_tenant=tid, subject="tenant_reinstated",
            detail={"reason": reason.strip()}, db=db,
        )  # fmt: skip
    with tenant_scope(tid, actor=by):
        await audit.record(
            "tenant", by, subject="tenant_reinstated", detail={"reason": reason.strip()}, db=db
        )
    return row


async def purge_tenant(tenant_id: Any, *, by: str, db: Database | None = None) -> dict[str, Any]:
    """Delete one business for good. Refuses unless it is terminated AND its retention period has ended."""
    db = db or get_db()
    tid = _as_uuid(tenant_id)
    with platform_scope(actor=by):
        row = await db.fetch_one(
            "SELECT status, deletion_due_at, deletion_due_at <= now() AS due FROM tenants WHERE id = %s",
            (tid,),
        )
        if row is None:
            raise NotFoundError("no such business")
        if row["status"] == "deleted":
            raise TenantError("the business has already been deleted")
        if row["status"] != "terminated":
            raise TenantError(
                f"only a terminated business can be deleted (this one is {row['status']})"
            )
        if not row["due"]:
            raise TenantError(
                f"deletion is not due until {row['deletion_due_at']:%Y-%m-%d %H:%M} UTC"
            )
        # files first: repeating is harmless; if the database step then fails, the next sweep finishes the job
        files = storage.delete_tenant_files(tid)
        record = await db.fetch_val(
            "SELECT purge_tenant(%s, %s, %s)",
            (tid, by, _json(files)),
        )
    logger.warning("deleted business %s: %s", tid, record)
    return record


def _json(value: dict[str, Any]) -> Any:
    from govbid.db import Jsonb

    return Jsonb(value)


async def delete_due(
    *, by: str = "system:retention", db: Database | None = None
) -> list[dict[str, Any]]:
    """The daily sweep: delete every business whose retention period has ended. One failure does not stop
    the others, and is raised as an alert for the platform to see."""
    db = db or get_db()
    done: list[dict[str, Any]] = []
    with platform_scope(actor=by):
        due = [r["t"] for r in await db.fetch_all("SELECT tenants_due_for_deletion() AS t")]
    for tid in due:
        try:
            done.append({"tenant_id": str(tid), **(await purge_tenant(tid, by=by, db=db))})
        except Exception:
            logger.exception("could not delete business %s; it will be tried again", tid)
            with platform_scope(actor=by):
                await audit.record(
                    "tenant", by, about_tenant=tid, subject="tenant_deletion_failed",
                    detail={"note": "see the server log; it will be retried at the next sweep"}, db=db,
                )  # fmt: skip
    return done
