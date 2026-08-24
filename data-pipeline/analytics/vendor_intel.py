"""
Vendor intelligence aggregator for GovBid AI (B16).

Queries awards grouped by vendor and calculates per-vendor metrics:
total awards, total value, win rate (if bid count available),
specialisations (top NAICS codes), departments served, average contract
value, and last award date.  Results are upserted into the
``vendor_intelligence`` table.

Usage:
    from data_pipeline.analytics.vendor_intel import build_vendor_intelligence

    await build_vendor_intelligence()
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections import Counter
from datetime import datetime
from typing import Any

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
# Fetch helpers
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
    logger.info("Fetched %d total awards for vendor intel", len(all_rows))
    return all_rows


def _fetch_bid_counts(client: Client) -> dict[str, int]:
    """Attempt to fetch per-vendor bid counts from a ``bids`` table.

    Returns a mapping of vendor_name -> total bids.  If the table does
    not exist or the query fails, returns an empty dict (win_rate will
    not be calculated).
    """
    try:
        all_rows: list[dict[str, Any]] = []
        offset = 0
        while True:
            response = (
                client.table("bids")
                .select("vendor_name")
                .limit(_PAGE_SIZE)
                .offset(offset)
                .execute()
            )
            rows = response.data or []
            all_rows.extend(rows)
            if len(rows) < _PAGE_SIZE:
                break
            offset += _PAGE_SIZE

        counts: dict[str, int] = {}
        for row in all_rows:
            vn = row.get("vendor_name")
            if vn:
                counts[vn] = counts.get(vn, 0) + 1
        logger.info("Fetched bid counts for %d vendors", len(counts))
        return counts
    except Exception as exc:
        logger.warning("Could not fetch bid counts (table may not exist): %s", exc)
        return {}


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------


def _compute_vendor_profile(
    vendor: str,
    awards: list[dict[str, Any]],
    bid_counts: dict[str, int],
) -> dict[str, Any]:
    """Compute intelligence profile for a single vendor."""
    total_awards = len(awards)
    values = [a.get("award_value") for a in awards if a.get("award_value") is not None]
    total_value = sum(values) if values else 0.0
    avg_value = total_value / len(values) if values else 0.0

    # Win rate
    bid_count = bid_counts.get(vendor)
    win_rate: float | None = None
    if bid_count and bid_count > 0:
        win_rate = round(total_awards / bid_count, 4)

    # Specialisations (top NAICS codes)
    naics_counter: Counter[str] = Counter()
    for a in awards:
        nc = a.get("naics_code")
        if nc:
            naics_counter[nc] += 1
    specializations = [code for code, _ in naics_counter.most_common(10)]

    # Departments served
    dept_set: set[str] = set()
    for a in awards:
        dept = a.get("department")
        if dept:
            dept_set.add(dept)
    departments_served = sorted(dept_set)

    # Last award date
    award_dates: list[str] = []
    for a in awards:
        d = a.get("award_date")
        if d:
            award_dates.append(str(d))
    award_dates.sort(reverse=True)
    last_award_date = award_dates[0] if award_dates else None

    return {
        "vendor_name": vendor,
        "total_awards": total_awards,
        "total_value": round(total_value, 2),
        "avg_contract_value": round(avg_value, 2),
        "win_rate": win_rate,
        "specializations": specializations,
        "departments_served": departments_served,
        "last_award_date": last_award_date,
        "updated_at": datetime.utcnow().isoformat(),
    }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


async def build_vendor_intelligence() -> dict[str, Any]:
    """Build and upsert vendor intelligence profiles for all vendors.

    Returns:
        Summary dict with ``vendors_processed`` and ``total_awards``.
    """
    client = _get_client()
    all_awards = _fetch_all_awards(client)

    if not all_awards:
        logger.info("No awards found. Nothing to aggregate.")
        return {"vendors_processed": 0, "total_awards": 0}

    bid_counts = _fetch_bid_counts(client)

    # Group by vendor_name
    vendor_groups: dict[str, list[dict[str, Any]]] = {}
    for a in all_awards:
        vendor = a.get("vendor_name") or "Unknown"
        vendor_groups.setdefault(vendor, []).append(a)

    profiles: list[dict[str, Any]] = []
    for vendor, awards in vendor_groups.items():
        profile = _compute_vendor_profile(vendor, awards, bid_counts)
        profiles.append(profile)
        logger.debug(
            "Vendor %s: %d awards, $%.2f total, win_rate=%s",
            vendor,
            profile["total_awards"],
            profile["total_value"],
            profile["win_rate"],
        )

    # Upsert in batches to avoid payload size limits
    batch_size = 200
    for i in range(0, len(profiles), batch_size):
        batch = profiles[i : i + batch_size]
        try:
            client.table("vendor_intelligence").upsert(
                batch, on_conflict="vendor_name"
            ).execute()
        except Exception as exc:
            logger.error(
                "Failed to upsert vendor intelligence batch %d: %s",
                i // batch_size + 1,
                exc,
            )
            raise

    logger.info("Upserted %d vendor intelligence profiles", len(profiles))

    summary = {
        "vendors_processed": len(profiles),
        "total_awards": len(all_awards),
    }
    logger.info("build_vendor_intelligence complete: %s", summary)
    return summary


# ---------------------------------------------------------------------------
# Standalone entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    result = asyncio.run(build_vendor_intelligence())
    print(f"Result: {result}")
