"""
Pricing benchmark calculator for GovBid AI (B17).

Queries ``award_line_items`` joined with ``awards``, groups by
(naics_code, labour_category), and calculates pricing percentiles
(p25, p50/median, p75) plus mean and sample count using scipy.stats.
Results are upserted into the ``price_benchmarks`` table, and the
materialized view is refreshed via a Supabase RPC call.

Usage:
    from data_pipeline.analytics.benchmarks import calculate_benchmarks

    await calculate_benchmarks()
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime
from typing import Any

import numpy as np
from scipy import stats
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
# Data fetching
# ---------------------------------------------------------------------------

_PAGE_SIZE = 1000


def _fetch_line_items_with_awards(client: Client) -> list[dict[str, Any]]:
    """Fetch award_line_items joined with awards to get naics_code.

    Uses Supabase's foreign-key join syntax:
        ``award_line_items(*, awards(naics_code))``

    Falls back to fetching separately and joining in Python if the
    join syntax is unavailable.
    """
    all_rows: list[dict[str, Any]] = []

    # Try joined query first
    try:
        offset = 0
        while True:
            response = (
                client.table("award_line_items")
                .select("*, awards(naics_code)")
                .limit(_PAGE_SIZE)
                .offset(offset)
                .execute()
            )
            rows = response.data or []
            # Flatten the join: pull naics_code from nested awards dict
            for row in rows:
                award_info = row.pop("awards", None)
                if isinstance(award_info, dict):
                    row.setdefault("naics_code", award_info.get("naics_code"))
            all_rows.extend(rows)
            if len(rows) < _PAGE_SIZE:
                break
            offset += _PAGE_SIZE
        logger.info(
            "Fetched %d line items via joined query", len(all_rows)
        )
        return all_rows
    except Exception as exc:
        logger.warning("Joined query failed (%s), falling back to manual join", exc)

    # Fallback: fetch line items and awards separately
    line_items: list[dict[str, Any]] = []
    offset = 0
    while True:
        response = (
            client.table("award_line_items")
            .select("*")
            .limit(_PAGE_SIZE)
            .offset(offset)
            .execute()
        )
        rows = response.data or []
        line_items.extend(rows)
        if len(rows) < _PAGE_SIZE:
            break
        offset += _PAGE_SIZE

    # Fetch awards for naics_code mapping
    awards_map: dict[str, str] = {}
    offset = 0
    while True:
        response = (
            client.table("awards")
            .select("id, naics_code")
            .limit(_PAGE_SIZE)
            .offset(offset)
            .execute()
        )
        rows = response.data or []
        for row in rows:
            aid = row.get("id")
            nc = row.get("naics_code")
            if aid and nc:
                awards_map[str(aid)] = nc
        if len(rows) < _PAGE_SIZE:
            break
        offset += _PAGE_SIZE

    # Join
    for li in line_items:
        award_id = str(li.get("award_id", ""))
        li.setdefault("naics_code", awards_map.get(award_id))

    logger.info("Fetched %d line items via manual join", len(line_items))
    return line_items


# ---------------------------------------------------------------------------
# Benchmark calculation
# ---------------------------------------------------------------------------


def _calculate_group_stats(values: list[float]) -> dict[str, Any]:
    """Calculate percentile stats for a list of numeric values."""
    arr = np.array(values, dtype=np.float64)
    return {
        "p25": round(float(np.percentile(arr, 25)), 2),
        "median": round(float(np.median(arr)), 2),
        "p75": round(float(np.percentile(arr, 75)), 2),
        "mean": round(float(np.mean(arr)), 2),
        "sample_count": len(values),
    }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


async def calculate_benchmarks(
    min_sample_size: int = 3,
) -> dict[str, Any]:
    """Calculate pricing benchmarks and upsert results.

    Groups ``award_line_items`` by ``(naics_code, labour_category)`` and
    computes p25, median, p75, mean, and sample_count for the ``unit_price``
    (or ``rate``) column.  Groups with fewer than *min_sample_size* data
    points are excluded.

    After upserting, calls the ``refresh_price_benchmarks`` RPC to refresh
    the materialized view.

    Args:
        min_sample_size: Minimum number of data points for a group to be
            included.  Defaults to 3.

    Returns:
        Summary dict with ``groups_calculated``, ``total_line_items``, and
        ``groups_skipped``.
    """
    client = _get_client()
    line_items = _fetch_line_items_with_awards(client)

    if not line_items:
        logger.info("No line items found. Nothing to benchmark.")
        return {"groups_calculated": 0, "total_line_items": 0, "groups_skipped": 0}

    # Group by (naics_code, labour_category)
    groups: dict[tuple[str, str], list[float]] = {}
    skipped_no_key = 0

    for li in line_items:
        naics = li.get("naics_code")
        labour_cat = li.get("labour_category") or li.get("category") or "General"
        price = li.get("unit_price") or li.get("rate") or li.get("price")

        if not naics:
            skipped_no_key += 1
            continue

        if price is None:
            continue

        try:
            price_val = float(price)
        except (ValueError, TypeError):
            continue

        if price_val <= 0:
            continue

        key = (str(naics), str(labour_cat))
        groups.setdefault(key, []).append(price_val)

    # Calculate stats per group
    benchmarks: list[dict[str, Any]] = []
    groups_skipped = 0

    for (naics_code, labour_category), values in groups.items():
        if len(values) < min_sample_size:
            groups_skipped += 1
            continue

        group_stats = _calculate_group_stats(values)
        benchmark = {
            "naics_code": naics_code,
            "labour_category": labour_category,
            **group_stats,
            "updated_at": datetime.utcnow().isoformat(),
        }
        benchmarks.append(benchmark)

    logger.info(
        "Calculated benchmarks for %d groups (%d skipped for low sample size, "
        "%d skipped for missing NAICS)",
        len(benchmarks),
        groups_skipped,
        skipped_no_key,
    )

    # Upsert benchmarks
    if benchmarks:
        batch_size = 200
        for i in range(0, len(benchmarks), batch_size):
            batch = benchmarks[i : i + batch_size]
            try:
                client.table("price_benchmarks").upsert(
                    batch, on_conflict="naics_code,labour_category"
                ).execute()
            except Exception as exc:
                logger.error("Failed to upsert benchmarks batch %d: %s", i // batch_size + 1, exc)
                raise
        logger.info("Upserted %d benchmark records", len(benchmarks))

    # Refresh materialized view via RPC
    try:
        client.rpc("refresh_price_benchmarks", {}).execute()
        logger.info("Refreshed price_benchmarks materialized view")
    except Exception as exc:
        logger.warning(
            "Could not refresh materialized view (RPC may not exist): %s", exc
        )

    summary = {
        "groups_calculated": len(benchmarks),
        "total_line_items": len(line_items),
        "groups_skipped": groups_skipped + skipped_no_key,
    }
    logger.info("calculate_benchmarks complete: %s", summary)
    return summary


# ---------------------------------------------------------------------------
# Standalone entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    result = asyncio.run(calculate_benchmarks())
    print(f"Result: {result}")
