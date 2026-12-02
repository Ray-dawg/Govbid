"""Tenant administration: create, suspend, resume, export, usage and health.

Only platform staff do these (``govbid.api.routes_platform``). Creating a tenant gives it the safe starting
point the owner asked for: dry-run ON, every budget 0, no channel, an empty knowledge base, nothing
driven automatically. Suspending a tenant stops its jobs and its sends: its work is refused at the next
checkpoint, nothing of it is claimed, and the database itself refuses to start a live send or an alert for
it. Nothing here can read a tenant's bid content; an export needs the tenant's own say-so (see ``support``).
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from govbid.auth import service as auth
from govbid.auth.passwords import check_strength
from govbid.db import Database, get_db
from govbid.db.scope import platform_scope, tenant_scope
from govbid.safety import audit

_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")


class TenantError(ValueError):
    """The request cannot be done; the message says why."""


class NotFoundError(LookupError):
    pass


def _row(r: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in r.items()}


async def create_tenant(
    slug: str,
    name: str,
    *,
    created_by: str,
    owner_email: str | None = None,
    owner_password: str | None = None,
    db: Database | None = None,
) -> dict[str, Any]:
    """Create a business. Dry-run on, budgets 0, no channels, empty knowledge base, autodrive off."""
    db = db or get_db()
    slug = (slug or "").strip().lower()
    name = (name or "").strip()
    if not _SLUG.match(slug):
        raise TenantError("slug must be 2-63 characters: lower-case letters, digits and hyphens")
    if not name:
        raise TenantError("a name is required")
    if bool(owner_email) != bool(owner_password):
        raise TenantError("give both an owner email and a password, or neither")
    if owner_email:
        # Everything about the owner is checked BEFORE the business exists, so a refusal leaves nothing behind
        # (an address is one person in one business; the answer never says whose it is).
        owner_email = auth.normalise_email(owner_email)  # ValueError: not an address
        check_strength(owner_password or "")  # WeakPassword
        if await db.fetch_one("SELECT 1 FROM auth_find_user(%s)", (owner_email,)):
            raise TenantError("that email address already belongs to a user")
    with platform_scope(actor=created_by):
        exists = await db.fetch_val("SELECT 1 FROM tenants WHERE slug = %s", (slug,))
        if exists:
            raise TenantError(f"a business with the slug {slug!r} already exists")
        row = await db.fetch_one(
            "INSERT INTO tenants (slug, name, created_by) VALUES (%s, %s, %s) RETURNING *",
            (slug, name, created_by),
        )
        await audit.record(
            "tenant", created_by, subject="tenant_created", about_tenant=row["id"],
            detail={"slug": slug, "name": name}, db=db,
        )  # fmt: skip
    with tenant_scope(row["id"], actor=created_by):
        await db.execute("INSERT INTO system_controls (updated_by) VALUES (%s)", (created_by,))
        # a new business starts from now: it does not replay the tender changes that happened before it existed
        await db.execute(
            "INSERT INTO tenant_settings (updated_by, event_cursor) "
            "SELECT %s, coalesce(max(id), 0) FROM tender_events",
            (created_by,),
        )
        await audit.record(
            "tenant",
            created_by,
            subject="tenant_created",
            detail={"slug": slug, "name": name},
            db=db,
        )
        if owner_email:
            await auth.create_user(owner_email, owner_password or "", role="owner", db=db)
    return _row(row)


async def list_tenants(*, db: Database | None = None) -> list[dict[str, Any]]:
    with platform_scope():
        return await (db or get_db()).fetch_all(
            "SELECT id, slug, name, status, suspended_at, suspended_reason, terminated_at, "
            "terminated_reason, deletion_due_at, deleted_at, created_at, created_by "
            "FROM tenants ORDER BY created_at, id"
        )


async def get_tenant(tenant_id: Any, *, db: Database | None = None) -> dict[str, Any]:
    tid = _as_uuid(tenant_id)
    with platform_scope():
        row = await (db or get_db()).fetch_one("SELECT * FROM tenants WHERE id = %s", (tid,))
    if row is None:
        raise NotFoundError("no such business")
    return row


def _as_uuid(value: Any) -> uuid.UUID:
    try:
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
    except (ValueError, TypeError):
        raise NotFoundError("no such business") from None


async def _set_status(
    tenant_id: Any, status: str, *, by: str, reason: str | None, db: Database
) -> dict[str, Any]:
    tid = _as_uuid(tenant_id)
    with platform_scope(actor=by):
        if status == "suspended":
            row = await db.fetch_one(
                "UPDATE tenants SET status = 'suspended', suspended_at = now(), suspended_by = %s, "
                "suspended_reason = %s WHERE id = %s AND status = 'active' RETURNING *",
                (by, reason, tid),
            )
        else:
            row = await db.fetch_one(
                "UPDATE tenants SET status = 'active', suspended_at = NULL, suspended_by = NULL, "
                "suspended_reason = NULL WHERE id = %s AND status = 'suspended' RETURNING *",
                (tid,),
            )
        if row is None:
            current = await db.fetch_val("SELECT status FROM tenants WHERE id = %s", (tid,))
            if current is None:
                raise NotFoundError("no such business")
            raise TenantError(f"the business is already {current}")
        await audit.record(
            "tenant", by, about_tenant=tid,
            subject="tenant_suspended" if status == "suspended" else "tenant_resumed",
            detail={"reason": reason}, db=db,
        )  # fmt: skip
    with tenant_scope(tid, actor=by):
        await audit.record(
            "tenant", by,
            subject="tenant_suspended" if status == "suspended" else "tenant_resumed",
            detail={"reason": reason}, db=db,
        )  # fmt: skip
    return row


async def suspend_tenant(
    tenant_id: Any, *, by: str, reason: str, db: Database | None = None
) -> dict[str, Any]:
    if not (reason or "").strip():
        raise TenantError("a reason is required to suspend a business")
    return await _set_status(
        tenant_id, "suspended", by=by, reason=reason.strip(), db=db or get_db()
    )


async def resume_tenant(tenant_id: Any, *, by: str, db: Database | None = None) -> dict[str, Any]:
    return await _set_status(tenant_id, "active", by=by, reason=None, db=db or get_db())


# ------------------------------------------------------------------------------ usage and health


async def usage(since: datetime, *, db: Database | None = None) -> list[dict[str, Any]]:
    with platform_scope():
        return await (db or get_db()).fetch_all(
            "SELECT * FROM platform_usage_by_tenant(%s)", (since,)
        )


async def health(*, db: Database | None = None) -> list[dict[str, Any]]:
    """Counts per tenant (bids, jobs, open items, users): no content of any bid."""
    with platform_scope():
        rows = await (db or get_db()).fetch_all("SELECT * FROM platform_health_by_tenant()")
        chains = {}
        for r in rows:
            bad = await (db or get_db()).fetch_all(
                "SELECT * FROM platform_verify_tenant_audit(%s)", (r["tenant_id"],)
            )
            chains[r["tenant_id"]] = bad
    return [{**r, "audit_chain_intact": not chains[r["tenant_id"]]} for r in rows]


async def overlaps(*, db: Database | None = None) -> list[dict[str, Any]]:
    with platform_scope():
        return await (db or get_db()).fetch_all("SELECT * FROM platform_overlaps()")


# ------------------------------------------------------------------------------ export

# Columns that are secrets or credentials: never part of an export.
_NEVER_EXPORT = {
    "users": {"password_hash", "failed_attempts", "locked_until"},
    "sessions": None,  # the whole table
    "tenant_channels": {"secret_ciphertext"},
}
_EXPORT_ORDER = (
    "bid_state", "approval_queue", "bid_feedback", "bid_decisions", "proposal_sections",
    "pricing_models", "price_proposals", "compliance_checklists", "bid_attachments",
    "submission_packages", "submissions", "bid_outcomes", "bid_intel", "bid_steps", "escalations",
    "jobs", "notifications", "notification_deliveries", "kb_facts", "kb_events", "rate_card",
    "company_profile", "templates", "rfp_chunks", "users", "system_controls", "tenant_settings",
    "tenant_channels", "tenant_matches", "support_grants", "user_preferences", "llm_usage",
    "agent_logs", "audit_log",
)  # fmt: skip
_EXPORT_MIXED = (
    "rfps", "tender_documents", "requirements", "requirement_extractions", "classifications",
    "tender_preparations",
)  # fmt: skip


async def export_tenant(tenant_id: Any, *, db: Database | None = None) -> dict[str, Any]:
    """Everything a business owns, as one JSON-able document: its own rows only (shared tender data is
    public and is referenced by id). Secrets and credentials are left out. A manifest hash makes the
    bundle checkable. The caller must be allowed to read the tenant's data (its own owner, or platform
    staff holding an active support grant); this function does not decide that."""
    from govbid.tenancy import registry

    db = db or get_db()
    tid = _as_uuid(tenant_id)
    tables: dict[str, list[dict[str, Any]]] = {}
    files: list[dict[str, Any]] = []
    with tenant_scope(tid, actor="system:export"):
        tenant = await db.fetch_one("SELECT id, slug, name, status, created_at FROM tenants")
        if tenant is None:
            raise NotFoundError("no such business")
        for t in _EXPORT_ORDER + _EXPORT_MIXED:
            if t in _NEVER_EXPORT and _NEVER_EXPORT[t] is None:
                continue
            if t not in registry.TENANT and t not in registry.MIXED:
                raise RuntimeError(f"{t} is not a tenant table")
            where = "tenant_id = app_tenant()"
            rows = await db.fetch_all(f"SELECT * FROM {t} WHERE {where}")  # noqa: S608 - fixed names
            drop = _NEVER_EXPORT.get(t) or set()
            tables[t] = [{k: v for k, v in r.items() if k not in drop} for r in rows]
        for t in ("tender_documents", "bid_attachments", "submission_packages"):
            for r in tables.get(t, []):
                key = r.get("storage_key") or (r.get("manifest") or {}).get("storage_key")
                if key:
                    files.append({"table": t, "id": r["id"], "name": r.get("name"),
                                  "sha256": r.get("sha256"), "storage_key": key})  # fmt: skip
    body = json.dumps(
        {"tenant": tenant, "tables": tables, "files": files}, default=str, sort_keys=True
    )
    return {
        "exported_at": datetime.now(UTC).isoformat(),
        "tenant": json.loads(json.dumps(tenant, default=str)),
        "counts": {k: len(v) for k, v in tables.items()},
        "manifest_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
        "tables": json.loads(body)["tables"],
        "files": json.loads(body)["files"],
    }
