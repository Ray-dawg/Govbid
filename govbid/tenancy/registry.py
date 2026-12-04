"""Every table, and what kind of data it holds.

This is the policy registry. ``tests/test_tenancy_isolation.py`` fails if a table exists that is not listed
here, or if a table's row-level-security policies do not match its kind: adding a tenant-owned table
without a policy is not possible without the build noticing.

Kinds:
  tenant    one tenant's data. tenant_id NOT NULL; a tenant reads and writes only its own rows.
  mixed     shared tender data AND a tenant's private rows. tenant_id NULL = shared (written only by
            platform work); otherwise one tenant's own.
  shared    public tender / reference data: every tenant reads it, only the platform writes it.
  platform  the platform's own: invisible to tenants (or readable but not writable, see ``notes``).
  system    migration bookkeeping: the application role has no access at all.
"""

from __future__ import annotations

TENANT = frozenset(
    {
        "agent_logs", "approval_queue", "audit_log", "bid_attachments", "bid_decisions",
        "bid_feedback", "bid_intel", "bid_outcomes", "bid_state", "bid_steps", "company_profile",
        "compliance_checklists", "escalations", "jobs", "kb_events", "kb_facts", "llm_usage",
        "notification_deliveries", "notifications", "price_proposals", "pricing_models",
        "proposal_sections", "rate_card", "rfp_chunks", "sessions", "submission_packages",
        "submissions", "system_controls", "templates", "user_preferences", "users",
        "whatsapp_seen", "tenant_settings", "tenant_channels", "tenant_matches", "support_grants",
        "user_mfa", "user_recovery_codes",
    }
)  # fmt: skip
MIXED = frozenset(
    {
        "rfps", "requirements", "requirement_extractions", "tender_documents", "classifications",
        "tender_preparations",
    }
)  # fmt: skip
SHARED = frozenset(
    {
        "award_line_items", "awards", "buyer_profiles", "department_reference", "feed_rejects",
        "feed_runs", "naics_reference", "tender_events", "tender_versions", "vendor_intelligence",
    }
)  # fmt: skip
PLATFORM = frozenset(
    {
        "tenants", "platform_users", "platform_sessions", "platform_audit_log",
        "platform_controls", "tender_bid_registry", "whatsapp_numbers",
        "platform_user_mfa", "platform_recovery_codes",
    }
)  # fmt: skip
SYSTEM = frozenset({"schema_migrations"})

# Views run with the caller's rights, so the tables underneath decide who sees what.
VIEWS = frozenset(
    {
        "current_bid_decisions", "current_classifications", "current_price_proposals",
        "current_submission_packages", "kb_usable_facts", "rate_card_usable",
    }
)  # fmt: skip
# Materialised views cannot carry row-level security; they hold shared data only.
MATERIALIZED = frozenset({"price_benchmarks"})

KINDS: dict[str, frozenset[str]] = {
    "tenant": TENANT,
    "mixed": MIXED,
    "shared": SHARED,
    "platform": PLATFORM,
    "system": SYSTEM,
}


def kind_of(table: str) -> str | None:
    for kind, tables in KINDS.items():
        if table in tables:
            return kind
    return None


def all_tables() -> frozenset[str]:
    return TENANT | MIXED | SHARED | PLATFORM | SYSTEM
