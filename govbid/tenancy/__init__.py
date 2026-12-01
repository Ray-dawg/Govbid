"""Multi-tenancy: tenants, who is acting, and the platform's own administration.

The isolation itself is done by the database (row-level security keyed on the per-transaction tenant
setting, see ``govbid.db.scope`` and migration 019). This package holds what sits on top of it: creating,
suspending and exporting tenants, platform staff and their support access, per-tenant channels, and the
helpers that run work for each tenant in turn.
"""

from govbid.db.scope import (
    Scope,
    ScopeError,
    current_scope,
    current_tenant_id,
    no_scope,
    platform_scope,
    require_tenant_id,
    tenant_scope,
)

__all__ = [
    "Scope",
    "ScopeError",
    "current_scope",
    "current_tenant_id",
    "no_scope",
    "platform_scope",
    "require_tenant_id",
    "tenant_scope",
]
