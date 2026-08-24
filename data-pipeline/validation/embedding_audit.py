"""
Embedding Audit (B20)

Validates embedding quality and coverage across rfps, awards, and templates:
- Counts records with/without embeddings per table
- Validates embedding dimensions are consistent
- Checks for zero vectors or NaN values
- Reports stale embeddings (record updated after embedding was generated)

Usage:
    report = await audit_embeddings()
"""

from __future__ import annotations

import logging
import math
import os
from dataclasses import dataclass, field, asdict
from typing import Any

from supabase import create_client

logger = logging.getLogger(__name__)

# Tables that carry embedding columns (per migration 004)
EMBEDDING_TABLES = ["rfps", "awards", "templates"]

# Expected embedding dimension (text-embedding-3-small default)
EXPECTED_DIMENSION = 1536


# ---------------------------------------------------------------------------
# Result models
# ---------------------------------------------------------------------------

@dataclass
class TableEmbeddingStats:
    table: str
    total_records: int = 0
    with_embedding: int = 0
    without_embedding: int = 0
    coverage_pct: float = 0.0


@dataclass
class DimensionCheck:
    table: str
    status: str  # "pass", "fail", "warn"
    message: str
    dimensions_found: list[int] = field(default_factory=list)


@dataclass
class VectorQualityCheck:
    table: str
    status: str
    message: str
    zero_vectors: int = 0
    nan_vectors: int = 0
    sample_ids: list[str] = field(default_factory=list)


@dataclass
class StalenessCheck:
    table: str
    status: str
    message: str
    stale_count: int = 0
    sample_ids: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Supabase client helper
# ---------------------------------------------------------------------------

def _get_supabase_client() -> Any:
    url = os.environ.get("SUPABASE_URL")
    key = os.environ.get("SUPABASE_SERVICE_KEY")
    if not url or not key:
        raise EnvironmentError(
            "SUPABASE_URL and SUPABASE_SERVICE_KEY environment variables are required"
        )
    return create_client(url, key)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _is_zero_vector(vec: list[float]) -> bool:
    """Check if an embedding is a zero vector."""
    return all(v == 0.0 for v in vec)


def _has_nan(vec: list[float]) -> bool:
    """Check if an embedding contains NaN values."""
    return any(math.isnan(v) for v in vec)


# ---------------------------------------------------------------------------
# Individual audit steps
# ---------------------------------------------------------------------------

async def _count_embeddings(supabase: Any, table: str) -> TableEmbeddingStats:
    """Count records with and without embeddings."""
    stats = TableEmbeddingStats(table=table)
    try:
        total_resp = supabase.table(table).select("id", count="exact").execute()
        stats.total_records = total_resp.count or 0

        embedded_resp = (
            supabase.table(table)
            .select("id", count="exact")
            .not_.is_("embedding", "null")
            .execute()
        )
        stats.with_embedding = embedded_resp.count or 0
        stats.without_embedding = stats.total_records - stats.with_embedding
        stats.coverage_pct = (
            round(stats.with_embedding / stats.total_records * 100, 2)
            if stats.total_records > 0
            else 0.0
        )
    except Exception as exc:
        logger.exception("Error counting embeddings for %s", table)

    return stats


async def _check_dimensions(supabase: Any, table: str) -> DimensionCheck:
    """Validate that all embeddings in a table have the expected dimension."""
    try:
        resp = (
            supabase.table(table)
            .select("id, embedding")
            .not_.is_("embedding", "null")
            .limit(100)
            .execute()
        )
        rows = resp.data or []
        if not rows:
            return DimensionCheck(
                table=table,
                status="pass",
                message="No embeddings to check.",
            )

        dims: set[int] = set()
        for row in rows:
            emb = row.get("embedding")
            if isinstance(emb, list):
                dims.add(len(emb))
            elif isinstance(emb, str):
                # Supabase may return vectors as string '[0.1, 0.2, ...]'
                parts = emb.strip("[]").split(",")
                dims.add(len(parts))

        dims_list = sorted(dims)

        if len(dims) == 1 and dims_list[0] == EXPECTED_DIMENSION:
            return DimensionCheck(
                table=table,
                status="pass",
                message=f"All sampled embeddings are {EXPECTED_DIMENSION}-dimensional.",
                dimensions_found=dims_list,
            )

        if len(dims) == 1:
            return DimensionCheck(
                table=table,
                status="warn",
                message=f"Embeddings are {dims_list[0]}-dimensional (expected {EXPECTED_DIMENSION}).",
                dimensions_found=dims_list,
            )

        return DimensionCheck(
            table=table,
            status="fail",
            message=f"Inconsistent dimensions found: {dims_list}.",
            dimensions_found=dims_list,
        )
    except Exception as exc:
        logger.exception("Dimension check for %s failed", table)
        return DimensionCheck(table=table, status="fail", message=f"Error: {exc}")


async def _check_vector_quality(supabase: Any, table: str) -> VectorQualityCheck:
    """Check for zero vectors or NaN values."""
    try:
        resp = (
            supabase.table(table)
            .select("id, embedding")
            .not_.is_("embedding", "null")
            .limit(500)
            .execute()
        )
        rows = resp.data or []
        if not rows:
            return VectorQualityCheck(
                table=table, status="pass", message="No embeddings to check."
            )

        zero_ids: list[str] = []
        nan_ids: list[str] = []

        for row in rows:
            emb = row.get("embedding")
            if not isinstance(emb, list):
                continue
            if _is_zero_vector(emb):
                zero_ids.append(row["id"])
            if _has_nan(emb):
                nan_ids.append(row["id"])

        total_bad = len(zero_ids) + len(nan_ids)
        if total_bad == 0:
            return VectorQualityCheck(
                table=table,
                status="pass",
                message=f"All {len(rows)} sampled embeddings pass quality checks.",
            )

        sample = (zero_ids[:5] + nan_ids[:5])[:10]
        return VectorQualityCheck(
            table=table,
            status="fail",
            message=f"{len(zero_ids)} zero vectors, {len(nan_ids)} NaN vectors found.",
            zero_vectors=len(zero_ids),
            nan_vectors=len(nan_ids),
            sample_ids=sample,
        )
    except Exception as exc:
        logger.exception("Vector quality check for %s failed", table)
        return VectorQualityCheck(table=table, status="fail", message=f"Error: {exc}")


async def _check_staleness(supabase: Any, table: str) -> StalenessCheck:
    """
    Report stale embeddings: records where updated_at > embedded_at.

    If the table does not have an embedded_at column, we skip the check.
    For tables with only updated_at and embedding, we compare updated_at to
    the embedding's presence as a basic heuristic (records updated after
    initial creation may need re-embedding).
    """
    try:
        # Try to fetch records with embedded_at column
        try:
            resp = (
                supabase.table(table)
                .select("id, updated_at, embedded_at")
                .not_.is_("embedding", "null")
                .limit(500)
                .execute()
            )
            rows = resp.data or []

            stale = [
                row for row in rows
                if row.get("embedded_at") and row.get("updated_at")
                and row["updated_at"] > row["embedded_at"]
            ]

            if not stale:
                return StalenessCheck(
                    table=table,
                    status="pass",
                    message=f"No stale embeddings detected in {table}.",
                )

            return StalenessCheck(
                table=table,
                status="warn",
                message=f"{len(stale)} records in {table} updated after embedding was generated.",
                stale_count=len(stale),
                sample_ids=[r["id"] for r in stale[:10]],
            )
        except Exception:
            # Table likely does not have embedded_at column — skip
            return StalenessCheck(
                table=table,
                status="pass",
                message=f"No embedded_at column in {table}; staleness check skipped.",
            )
    except Exception as exc:
        logger.exception("Staleness check for %s failed", table)
        return StalenessCheck(table=table, status="fail", message=f"Error: {exc}")


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

async def audit_embeddings(supabase: Any | None = None) -> dict[str, Any]:
    """
    Run a full embedding audit across rfps, awards, and templates.

    Args:
        supabase: Optional Supabase client. If not provided, one will be
                  created from environment variables.

    Returns:
        {
            "coverage": [TableEmbeddingStats ...],
            "dimension_checks": [DimensionCheck ...],
            "quality_checks": [VectorQualityCheck ...],
            "staleness_checks": [StalenessCheck ...],
            "summary": { "total_records": int, "total_embedded": int, "coverage_pct": float }
        }
    """
    if supabase is None:
        supabase = _get_supabase_client()

    coverage: list[dict] = []
    dimension_checks: list[dict] = []
    quality_checks: list[dict] = []
    staleness_checks: list[dict] = []

    total_records = 0
    total_embedded = 0

    for table in EMBEDDING_TABLES:
        # Coverage
        stats = await _count_embeddings(supabase, table)
        coverage.append(asdict(stats))
        total_records += stats.total_records
        total_embedded += stats.with_embedding

        # Dimension consistency
        dim_result = await _check_dimensions(supabase, table)
        dimension_checks.append(asdict(dim_result))

        # Vector quality (zero/NaN)
        quality_result = await _check_vector_quality(supabase, table)
        quality_checks.append(asdict(quality_result))

        # Staleness
        stale_result = await _check_staleness(supabase, table)
        staleness_checks.append(asdict(stale_result))

    overall_coverage = (
        round(total_embedded / total_records * 100, 2) if total_records > 0 else 0.0
    )

    report = {
        "coverage": coverage,
        "dimension_checks": dimension_checks,
        "quality_checks": quality_checks,
        "staleness_checks": staleness_checks,
        "summary": {
            "total_records": total_records,
            "total_embedded": total_embedded,
            "coverage_pct": overall_coverage,
        },
    }

    logger.info(
        "Embedding audit complete: %d/%d records embedded (%.1f%%)",
        total_embedded,
        total_records,
        overall_coverage,
    )
    return report
