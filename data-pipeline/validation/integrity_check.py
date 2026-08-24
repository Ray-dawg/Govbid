"""
Data Integrity Validation (B20)

Checks foreign key integrity, detects orphaned records, validates embedding
coverage, identifies duplicate awards, and verifies bid_state / approval_queue
consistency across the GovBid Supabase schema.

Usage:
    report = await run_integrity_checks()
    print(report["passed"], "passed,", report["failed"], "failed")
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field, asdict
from typing import Any

from supabase import create_client, AsyncClient

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Valid domain values (must match CHECK constraints in SQL migrations)
# ---------------------------------------------------------------------------

VALID_STAGES = frozenset(
    ["discovered", "qualified", "decomposition", "drafting", "review", "ready", "submitted"]
)

# Stage ordering for approval_queue consistency check
STAGE_ORDER = {stage: idx for idx, stage in enumerate([
    "discovered", "qualified", "decomposition", "drafting", "review", "ready", "submitted"
])}

CHECKPOINT_TO_MIN_STAGE: dict[str, str] = {
    "qualification": "qualified",
    "compliance": "review",
    "submission": "submitted",
}


# ---------------------------------------------------------------------------
# Check result model
# ---------------------------------------------------------------------------

@dataclass
class CheckResult:
    name: str
    status: str  # "pass", "fail", "warn"
    message: str
    affected_record_count: int = 0
    sample_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# Supabase client helper
# ---------------------------------------------------------------------------

def _get_supabase_client() -> Any:
    """Create a Supabase client from environment variables."""
    url = os.environ.get("SUPABASE_URL")
    key = os.environ.get("SUPABASE_SERVICE_KEY")
    if not url or not key:
        raise EnvironmentError(
            "SUPABASE_URL and SUPABASE_SERVICE_KEY environment variables are required"
        )
    return create_client(url, key)


# ---------------------------------------------------------------------------
# Individual checks
# ---------------------------------------------------------------------------

async def _check_fk_integrity(
    supabase: Any,
    child_table: str,
    fk_column: str,
    parent_table: str,
) -> CheckResult:
    """Check that all FK references in child_table.fk_column point to existing parent rows."""
    name = f"fk_{child_table}_{fk_column}_to_{parent_table}"
    try:
        # Fetch all distinct FK values from child
        child_resp = (
            supabase.table(child_table)
            .select(f"id, {fk_column}")
            .not_.is_(fk_column, "null")
            .execute()
        )
        child_rows = child_resp.data or []
        if not child_rows:
            return CheckResult(name=name, status="pass", message="No child records to validate.")

        # Fetch all parent IDs
        parent_resp = supabase.table(parent_table).select("id").execute()
        parent_ids = {row["id"] for row in (parent_resp.data or [])}

        # Find orphans
        orphans = [row for row in child_rows if row[fk_column] not in parent_ids]

        if not orphans:
            return CheckResult(
                name=name,
                status="pass",
                message=f"All {len(child_rows)} {child_table}.{fk_column} references are valid.",
            )

        sample = [row["id"] for row in orphans[:10]]
        return CheckResult(
            name=name,
            status="fail",
            message=(
                f"{len(orphans)} orphaned records in {child_table}: "
                f"{fk_column} references non-existent {parent_table} rows."
            ),
            affected_record_count=len(orphans),
            sample_ids=sample,
        )
    except Exception as exc:
        logger.exception("FK check %s failed", name)
        return CheckResult(name=name, status="fail", message=f"Check error: {exc}")


async def _check_embedding_gaps(supabase: Any, table: str) -> CheckResult:
    """Find records where embedding IS NULL."""
    name = f"embedding_gaps_{table}"
    try:
        # Count total
        total_resp = supabase.table(table).select("id", count="exact").execute()
        total_count = total_resp.count or 0

        # Count with embedding
        embedded_resp = (
            supabase.table(table)
            .select("id", count="exact")
            .not_.is_("embedding", "null")
            .execute()
        )
        embedded_count = embedded_resp.count or 0

        gap = total_count - embedded_count

        if gap == 0:
            return CheckResult(
                name=name,
                status="pass",
                message=f"All {total_count} {table} records have embeddings.",
            )

        # Get sample of un-embedded records
        sample_resp = (
            supabase.table(table)
            .select("id")
            .is_("embedding", "null")
            .limit(10)
            .execute()
        )
        sample = [row["id"] for row in (sample_resp.data or [])]

        status = "warn" if gap < total_count else "fail"
        return CheckResult(
            name=name,
            status=status,
            message=f"{gap}/{total_count} {table} records missing embeddings.",
            affected_record_count=gap,
            sample_ids=sample,
        )
    except Exception as exc:
        logger.exception("Embedding gap check for %s failed", table)
        return CheckResult(name=name, status="fail", message=f"Check error: {exc}")


async def _check_duplicate_awards(supabase: Any) -> CheckResult:
    """Detect duplicate awards by (solicitation_number, vendor_name)."""
    name = "duplicate_awards"
    try:
        resp = supabase.table("awards").select("id, solicitation_number, vendor_name").execute()
        rows = resp.data or []

        seen: dict[tuple[str, str], list[str]] = {}
        for row in rows:
            key = (row.get("solicitation_number") or "", row.get("vendor_name") or "")
            if key == ("", ""):
                continue
            seen.setdefault(key, []).append(row["id"])

        duplicates = {k: ids for k, ids in seen.items() if len(ids) > 1}

        if not duplicates:
            return CheckResult(
                name=name,
                status="pass",
                message=f"No duplicate awards found among {len(rows)} records.",
            )

        dup_count = sum(len(ids) for ids in duplicates.values())
        sample = []
        for ids in duplicates.values():
            sample.extend(ids[:3])
            if len(sample) >= 10:
                break

        return CheckResult(
            name=name,
            status="warn",
            message=f"{len(duplicates)} duplicate (solicitation_number, vendor_name) groups ({dup_count} records).",
            affected_record_count=dup_count,
            sample_ids=sample[:10],
        )
    except Exception as exc:
        logger.exception("Duplicate awards check failed")
        return CheckResult(name=name, status="fail", message=f"Check error: {exc}")


async def _check_bid_state_consistency(supabase: Any) -> CheckResult:
    """
    Verify bid_state consistency:
    - Every rfp should have exactly one bid_state row.
    - Stage values must be valid.
    """
    name = "bid_state_consistency"
    try:
        # All RFPs
        rfp_resp = supabase.table("rfps").select("id").execute()
        rfp_ids = {row["id"] for row in (rfp_resp.data or [])}

        # All bid_state rows
        bs_resp = supabase.table("bid_state").select("id, rfp_id, current_stage").execute()
        bs_rows = bs_resp.data or []

        issues: list[str] = []
        sample_ids: list[str] = []

        # Check for RFPs without bid_state
        bs_rfp_ids = {row["rfp_id"] for row in bs_rows}
        missing = rfp_ids - bs_rfp_ids
        if missing:
            issues.append(f"{len(missing)} RFPs have no bid_state row")
            sample_ids.extend(list(missing)[:5])

        # Check for bid_state rows referencing non-existent RFPs (already covered by FK check
        # but included here for completeness)
        orphan_bs = [row for row in bs_rows if row["rfp_id"] not in rfp_ids]
        if orphan_bs:
            issues.append(f"{len(orphan_bs)} bid_state rows reference non-existent RFPs")
            sample_ids.extend([r["id"] for r in orphan_bs[:5]])

        # Check for duplicate bid_state per rfp
        rfp_bs_count: dict[str, int] = {}
        for row in bs_rows:
            rfp_bs_count[row["rfp_id"]] = rfp_bs_count.get(row["rfp_id"], 0) + 1
        dupes = {k: v for k, v in rfp_bs_count.items() if v > 1}
        if dupes:
            issues.append(f"{len(dupes)} RFPs have multiple bid_state rows")
            sample_ids.extend(list(dupes.keys())[:5])

        # Check for invalid stage values
        invalid_stage = [row for row in bs_rows if row["current_stage"] not in VALID_STAGES]
        if invalid_stage:
            issues.append(f"{len(invalid_stage)} bid_state rows have invalid stage values")
            sample_ids.extend([r["id"] for r in invalid_stage[:5]])

        total_issues = len(missing) + len(orphan_bs) + len(dupes) + len(invalid_stage)

        if not issues:
            return CheckResult(
                name=name,
                status="pass",
                message=f"All {len(rfp_ids)} RFPs have valid bid_state entries.",
            )

        return CheckResult(
            name=name,
            status="fail",
            message="; ".join(issues),
            affected_record_count=total_issues,
            sample_ids=sample_ids[:10],
        )
    except Exception as exc:
        logger.exception("bid_state consistency check failed")
        return CheckResult(name=name, status="fail", message=f"Check error: {exc}")


async def _check_approval_queue_consistency(supabase: Any) -> CheckResult:
    """
    Check that there are no pending approvals for bids that have already
    advanced past the checkpoint's stage.

    Checkpoint stages:
        qualification -> bid must not be past "qualified"
        compliance    -> bid must not be past "review"
        submission    -> bid must not be past "submitted"
    """
    name = "approval_queue_consistency"
    try:
        # Pending approvals
        aq_resp = (
            supabase.table("approval_queue")
            .select("id, rfp_id, checkpoint_type")
            .eq("status", "pending")
            .execute()
        )
        pending = aq_resp.data or []
        if not pending:
            return CheckResult(
                name=name,
                status="pass",
                message="No pending approvals to validate.",
            )

        # Current bid states
        bs_resp = supabase.table("bid_state").select("rfp_id, current_stage").execute()
        stage_map = {row["rfp_id"]: row["current_stage"] for row in (bs_resp.data or [])}

        inconsistent: list[str] = []
        for item in pending:
            rfp_id = item["rfp_id"]
            checkpoint = item["checkpoint_type"]
            current_stage = stage_map.get(rfp_id)
            if not current_stage:
                continue

            min_stage = CHECKPOINT_TO_MIN_STAGE.get(checkpoint)
            if not min_stage:
                continue

            # If the bid has already advanced past the checkpoint stage, the
            # pending approval is stale.
            if STAGE_ORDER.get(current_stage, 0) > STAGE_ORDER.get(min_stage, 0):
                inconsistent.append(item["id"])

        if not inconsistent:
            return CheckResult(
                name=name,
                status="pass",
                message=f"All {len(pending)} pending approvals are consistent with bid stages.",
            )

        return CheckResult(
            name=name,
            status="warn",
            message=(
                f"{len(inconsistent)} pending approvals are stale "
                f"(bid has advanced past the checkpoint stage)."
            ),
            affected_record_count=len(inconsistent),
            sample_ids=inconsistent[:10],
        )
    except Exception as exc:
        logger.exception("Approval queue consistency check failed")
        return CheckResult(name=name, status="fail", message=f"Check error: {exc}")


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

async def run_integrity_checks(supabase: Any | None = None) -> dict[str, Any]:
    """
    Run all data integrity checks and return a structured report.

    Args:
        supabase: Optional Supabase client. If not provided, one will be
                  created from SUPABASE_URL / SUPABASE_SERVICE_KEY env vars.

    Returns:
        {
            "checks": [... CheckResult dicts ...],
            "passed": int,
            "failed": int,
            "warnings": int,
        }
    """
    if supabase is None:
        supabase = _get_supabase_client()

    checks: list[CheckResult] = []

    # ----- FK integrity -----
    fk_pairs = [
        ("requirements", "rfp_id", "rfps"),
        ("proposal_sections", "rfp_id", "rfps"),
        ("pricing_models", "rfp_id", "rfps"),
        ("compliance_checklists", "rfp_id", "rfps"),
        ("bid_state", "rfp_id", "rfps"),
        ("award_line_items", "award_id", "awards"),
        ("compliance_checklists", "requirement_id", "requirements"),
    ]
    for child, fk, parent in fk_pairs:
        result = await _check_fk_integrity(supabase, child, fk, parent)
        checks.append(result)

    # ----- Embedding gaps -----
    for table in ("rfps", "awards", "templates"):
        result = await _check_embedding_gaps(supabase, table)
        checks.append(result)

    # ----- Duplicate awards -----
    checks.append(await _check_duplicate_awards(supabase))

    # ----- bid_state consistency -----
    checks.append(await _check_bid_state_consistency(supabase))

    # ----- approval_queue consistency -----
    checks.append(await _check_approval_queue_consistency(supabase))

    # ----- Aggregate -----
    passed = sum(1 for c in checks if c.status == "pass")
    failed = sum(1 for c in checks if c.status == "fail")
    warnings = sum(1 for c in checks if c.status == "warn")

    report = {
        "checks": [c.to_dict() for c in checks],
        "passed": passed,
        "failed": failed,
        "warnings": warnings,
    }

    logger.info(
        "Integrity checks complete: %d passed, %d failed, %d warnings",
        passed, failed, warnings,
    )
    return report
