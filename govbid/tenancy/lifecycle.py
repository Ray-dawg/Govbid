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

import psycopg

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
        current = await db.fetch_val("SELECT status FROM tenants WHERE id = %s", (tid,))
    if current is None:
        raise NotFoundError("no such business")
    if current not in ("active", "suspended"):
        raise TenantError(f"the business is already {current}")
    # Access ends FIRST and the status changes LAST: if anything fails part-way the business is still active (with
    # its people signed out), never "closed" with live sessions or grants behind it. A session or grant that
    # slipped in meanwhile is inert once the status flips (a closed business's sessions are refused) and is revoked
    # again if the business is ever reinstated.
    with tenant_scope(tid, actor=by):
        await db.execute("UPDATE sessions SET revoked_at = now() WHERE revoked_at IS NULL")
        revoked = await db.execute(
            "UPDATE support_grants SET revoked_at = now(), revoked_by = %s WHERE revoked_at IS NULL",
            (by,),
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
            "support_grants_revoked": revoked,
        }
        await audit.record(
            "tenant", by, about_tenant=tid, subject="tenant_terminated", detail=detail, db=db
        )
    with tenant_scope(tid, actor=by):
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
    # nothing from before it was closed comes back with it: every session and grant is ended before it is active again
    with tenant_scope(tid, actor=by):
        await db.execute("UPDATE sessions SET revoked_at = now() WHERE revoked_at IS NULL")
        await db.execute(
            "UPDATE support_grants SET revoked_at = now(), revoked_by = %s WHERE revoked_at IS NULL",
            (by,),
        )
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
    """Delete one business for good. Refuses unless it is terminated AND its retention period has ended.

    The database goes FIRST, in one all-or-nothing function that locks the business's row and re-checks everything:
    if the business was reinstated a moment ago, or anything fails, nothing at all has been deleted, files included.
    The files go after the database has committed; if removing them fails the business is already gone from the
    database and the next sweep removes the leftovers (``remove_orphan_files``)."""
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
        files = storage.count_tenant_files(
            tid
        )  # counted now, removed after the database has committed
        try:
            record = await db.fetch_val("SELECT purge_tenant(%s, %s, %s)", (tid, by, _json(files)))
        except psycopg.errors.CheckViolation as exc:
            # reinstated, or not due after all, between the check above and the lock inside the function
            raise TenantError(str(exc)) from None
    try:
        storage.delete_tenant_files(tid)
    except Exception:
        logger.exception(
            "business %s is deleted but its files could not all be removed; the next sweep retries",
            tid,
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
        except TenantError as exc:
            # two sweeps at once, or a reinstatement in the instant: not a failure, nothing to alert on
            logger.info("business %s was not deleted this time: %s", tid, exc)
        except Exception:
            logger.exception("could not delete business %s; it will be tried again", tid)
            with platform_scope(actor=by):
                await audit.record(
                    "tenant", by, about_tenant=tid, subject="tenant_deletion_failed",
                    detail={"note": "see the server log; it will be retried at the next sweep"}, db=db,
                )  # fmt: skip
    await remove_orphan_files(
        by=by, db=db
    )  # the files of any business already deleted from the database
    return done


async def remove_orphan_files(
    *, by: str = "system:retention", db: Database | None = None
) -> list[str]:
    """Remove the stored files of every business that has been deleted from the database (a deletion whose file
    removal failed, or a crash between the two). Directories that belong to no deleted business are left alone."""
    db = db or get_db()
    removed: list[str] = []
    for tid in storage.tenant_directories():
        with platform_scope(actor=by):
            status = await db.fetch_val("SELECT status FROM tenants WHERE id = %s", (tid,))
        if status == "deleted":
            try:
                storage.delete_tenant_files(tid)
                removed.append(str(tid))
            except Exception:
                logger.exception("could not remove the leftover files of deleted business %s", tid)
    return removed
