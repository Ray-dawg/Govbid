"""Data validation: integrity checks and embedding audits, all in SQL."""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from typing import Any

from govbid.config import EMBEDDING_DIMENSIONS
from govbid.db import Database, get_db

logger = logging.getLogger(__name__)

__all__ = ["run_integrity_checks", "audit_embeddings", "CheckResult"]

EMBEDDING_TABLES = ("rfps", "awards", "templates", "rfp_chunks")


@dataclass
class CheckResult:
    name: str
    passed: bool
    detail: str
    offenders: list[Any] = field(default_factory=list)


async def _offenders(db: Database, name: str, sql: str, detail: str) -> CheckResult:
    rows = await db.fetch_all(sql)
    ids = [str(next(iter(r.values()))) for r in rows[:50]]
    return CheckResult(name, not rows, detail if rows else "ok", ids)


async def run_integrity_checks(db: Database | None = None) -> dict[str, Any]:
    """Cross-table invariants the application relies on. ``passed`` is False if any fail."""
    db = db or get_db()
    checks = [
        await _offenders(
            db,
            "rfp_without_bid_state",
            "SELECT r.id FROM rfps r LEFT JOIN bid_state b ON b.rfp_id = r.id WHERE b.id IS NULL",
            "rfps with no bid_state row can never be advanced",
        ),
        await _offenders(
            db,
            "submitted_without_submission_approval",
            """
            SELECT b.rfp_id FROM bid_state b
             WHERE b.current_stage = 'submitted' AND NOT EXISTS (
                   SELECT 1 FROM approval_queue a
                    WHERE a.rfp_id = b.rfp_id AND a.checkpoint_type = 'submission'
                      AND a.status = 'approved')
            """,
            "bids marked submitted without an approved submission gate",
        ),
        await _offenders(
            db,
            "approved_but_unapplied",
            """
            SELECT id FROM approval_queue
             WHERE status = 'approved' AND applied_at IS NULL
               AND decided_at < now() - interval '10 minutes'
            """,
            "approved approvals not applied for >10 minutes (poller stalled?)",
        ),
        await _offenders(
            db,
            "pending_approval_for_moved_bid",
            """
            SELECT a.id FROM approval_queue a JOIN bid_state b ON b.rfp_id = a.rfp_id
             WHERE a.status = 'pending' AND a.stage_from IS NOT NULL
               AND b.current_stage <> a.stage_from
            """,
            "pending approvals whose bid is no longer at the gated stage",
        ),
        await _offenders(
            db,
            "duplicate_awards",
            """
            SELECT min(id::text) FROM awards
             WHERE solicitation_number IS NOT NULL
             GROUP BY lower(solicitation_number), lower(vendor_name), award_date, award_value
            HAVING count(*) > 1
            """,
            "awards duplicated on solicitation + vendor + date + value",
        ),
    ]
    for table in EMBEDDING_TABLES:
        n = await db.fetch_val(f'SELECT count(*)::int FROM "{table}" WHERE embedding IS NULL')
        checks.append(CheckResult(f"embedding_gaps_{table}", True, f"{n} row(s) not yet embedded"))
    result = {"passed": all(c.passed for c in checks), "checks": [asdict(c) for c in checks]}
    logger.info("integrity checks passed=%s", result["passed"])
    return result


async def audit_embeddings(db: Database | None = None) -> dict[str, Any]:
    """Counts, dimension and degenerate-vector checks per embedded table."""
    db = db or get_db()
    tables: dict[str, Any] = {}
    ok = True
    for table in EMBEDDING_TABLES:
        row = await db.fetch_one(
            f"""
            SELECT count(*)::int AS total,
                   count(embedding)::int AS embedded,
                   count(*) FILTER (WHERE embedding IS NOT NULL
                                    AND vector_dims(embedding) <> %s)::int AS wrong_dims,
                   count(*) FILTER (WHERE embedding IS NOT NULL
                                    AND vector_norm(embedding) = 0)::int AS zero_vectors
              FROM "{table}"
            """,
            (EMBEDDING_DIMENSIONS,),
        )
        row["healthy"] = row["wrong_dims"] == 0 and row["zero_vectors"] == 0
        ok = ok and row["healthy"]
        tables[table] = row
    return {"healthy": ok, "tables": tables}
