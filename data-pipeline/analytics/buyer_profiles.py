"""
Buyer profile aggregator for GovBid AI (B15).

Queries awards grouped by department and calculates aggregate metrics
including total awards, spend, top NAICS codes, top vendors, average
contract duration, and seasonal patterns.  Results are upserted into the
``buyer_profiles`` table in Supabase.

Usage:
    from data_pipeline.analytics.buyer_profiles import build_buyer_profiles

    await build_buyer_profiles()
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections import Counter
from datetime import date, datetime
from typing import Any

import pandas as pd
from supabase import Client, create_client

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Supabase client (lazy singleton)
# ---------------------------------------------------------------------------

_supabase_client: Client | None = None


def _get_client() -> Client:
    """Lazily create and return a Supabase client singleton."""
    global _supabase_client
    if _supabase_client is not None:
        return _supabase_client

    url = os.getenv("SUPABASE_URL")
    key = os.getenv("SUPABASE_SERVICE_KEY")
    if not url or not key:
        raise ValueError(
            "SUPABASE_URL and SUPABASE_SERVICE_KEY environment variables must be set."
        )
    _supabase_client = create_client(url, key)
    logger.info("Supabase client initialised for %s", url)
    return _supabase_client


# ---------------------------------------------------------------------------
# Fetch all awards
# ---------------------------------------------------------------------------

_PAGE_SIZE = 1000


def _fetch_all_awards(client: Client) -> list[dict[str, Any]]:
    """Fetch all awards from Supabase with pagination."""
    all_rows: list[dict[str, Any]] = []
    offset = 0
    while True:
        response = (
            client.table("awards")
            .select("*")
            .limit(_PAGE_SIZE)
            .offset(offset)
            .execute()
        )
        rows = response.data or []
        all_rows.extend(rows)
        if len(rows) < _PAGE_SIZE:
            break
        offset += _PAGE_SIZE
    logger.info("Fetched %d total awards", len(all_rows))
    return all_rows


# ---------------------------------------------------------------------------
# Aggregation helpers
# ---------------------------------------------------------------------------


def _safe_parse_date(val: Any) -> date | None:
    """Try to parse a date from a string or datetime."""
    if val is None:
        return None
    if isinstance(val, date):
        return val
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, str):
        for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%SZ"):
            try:
                return datetime.strptime(val, fmt).date()
            except ValueError:
                continue
    return None


def _compute_profile(dept: str, awards: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute a buyer profile dict for a single department."""
    total_awards = len(awards)
    values = [a.get("award_value") for a in awards if a.get("award_value") is not None]
    total_value = sum(values) if values else 0.0
    avg_value = total_value / len(values) if values else 0.0

    # Top NAICS codes
    naics_counter: Counter[str] = Counter()
    for a in awards:
        nc = a.get("naics_code")
        if nc:
            naics_counter[nc] += 1
    top_naics = [code for code, _ in naics_counter.most_common(10)]

    # Top vendors
    vendor_counter: Counter[str] = Counter()
    for a in awards:
        vn = a.get("vendor_name")
        if vn:
            vendor_counter[vn] += 1
    top_vendors = [name for name, _ in vendor_counter.most_common(10)]

    # Average contract duration (days)
    durations: list[float] = []
    for a in awards:
        start = _safe_parse_date(a.get("award_date"))
        end = _safe_parse_date(a.get("end_date"))
        if start and end and end >= start:
            durations.append((end - start).days)
    avg_duration_days = sum(durations) / len(durations) if durations else None

    # Seasonal patterns: count awards per quarter
    quarter_counter: Counter[str] = Counter()
    for a in awards:
        d = _safe_parse_date(a.get("award_date"))
        if d:
            q = (d.month - 1) // 3 + 1
            quarter_counter[f"Q{q}"] += 1
    # Sort by count descending
    seasonal_patterns = dict(quarter_counter.most_common())

    return {
        "department": dept,
        "total_awards": total_awards,
        "total_value": round(total_value, 2),
        "avg_award_value": round(avg_value, 2),
        "top_naics_codes": top_naics,
        "top_vendors": top_vendors,
        "avg_contract_duration_days": (
            round(avg_duration_days, 1) if avg_duration_days is not None else None
        ),
        "seasonal_patterns": seasonal_patterns,
        "updated_at": datetime.utcnow().isoformat(),
    }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


async def build_buyer_profiles() -> dict[str, Any]:
    """Build and upsert buyer profiles for all departments.

    Returns:
        Summary dict with ``departments_processed`` and ``total_awards``.
    """
    client = _get_client()
    all_awards = _fetch_all_awards(client)

    if not all_awards:
        logger.info("No awards found. Nothing to aggregate.")
        return {"departments_processed": 0, "total_awards": 0}

    # Group by department
    dept_groups: dict[str, list[dict[str, Any]]] = {}
    for a in all_awards:
        dept = a.get("department") or "Unknown"
        dept_groups.setdefault(dept, []).append(a)

    profiles: list[dict[str, Any]] = []
    for dept, awards in dept_groups.items():
        profile = _compute_profile(dept, awards)
        profiles.append(profile)
        logger.info(
            "Profile for %s: %d awards, $%.2f total",
            dept,
            profile["total_awards"],
            profile["total_value"],
        )

    # Upsert into buyer_profiles
    try:
        client.table("buyer_profiles").upsert(
            profiles, on_conflict="department"
        ).execute()
        logger.info("Upserted %d buyer profiles", len(profiles))
    except Exception as exc:
        logger.error("Failed to upsert buyer profiles: %s", exc)
        raise

    summary = {
        "departments_processed": len(profiles),
        "total_awards": len(all_awards),
    }
    logger.info("build_buyer_profiles complete: %s", summary)
    return summary


# ---------------------------------------------------------------------------
# Standalone entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    result = asyncio.run(build_buyer_profiles())
    print(f"Result: {result}")
