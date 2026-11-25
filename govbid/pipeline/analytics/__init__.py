"""Awards analytics, computed in SQL (one statement per rollup; no table is paged into Python)."""

from __future__ import annotations

import logging
from typing import Any

from govbid.db import Database, get_db

logger = logging.getLogger(__name__)

__all__ = ["build_buyer_profiles", "build_vendor_intelligence", "calculate_benchmarks"]


async def calculate_benchmarks(db: Database | None = None) -> dict[str, Any]:
    """Refresh the ``price_benchmarks`` materialized view and report what it contains.

    (The previous implementation tried to upsert into the view, which PostgreSQL forbids.)
    """
    db = db or get_db()
    await db.execute("SELECT refresh_price_benchmarks()")
    row = await db.fetch_one(
        "SELECT count(*)::int AS groups, coalesce(sum(sample_count), 0)::int AS line_items "
        "FROM price_benchmarks"
    )
    summary = {"groups_calculated": row["groups"], "total_line_items": row["line_items"]}
    logger.info("benchmarks refreshed: %s", summary)
    return summary


_BUYER_SQL = """
WITH base AS (
    SELECT department, naics_code, vendor_name, award_value, award_date,
           contract_period_start, contract_period_end
      FROM awards WHERE department IS NOT NULL AND department <> ''
),
agg AS (
    SELECT department,
           count(*)::int AS total_awards,
           coalesce(sum(award_value), 0) AS total_value,
           avg(award_value) AS avg_award_value,
           avg(contract_period_end - contract_period_start)
               FILTER (WHERE contract_period_end >= contract_period_start)::int
               AS avg_contract_duration_days
      FROM base GROUP BY department
),
naics AS (
    SELECT department,
           jsonb_agg(jsonb_build_object('naics_code', naics_code, 'count', n) ORDER BY n DESC) AS top
      FROM (
        SELECT department, naics_code, count(*) AS n,
               row_number() OVER (PARTITION BY department ORDER BY count(*) DESC, naics_code) AS rk
          FROM base WHERE naics_code IS NOT NULL GROUP BY department, naics_code
      ) t WHERE rk <= 5 GROUP BY department
),
vendors AS (
    SELECT department,
           jsonb_agg(jsonb_build_object('vendor_name', vendor_name, 'count', n) ORDER BY n DESC) AS top
      FROM (
        SELECT department, vendor_name, count(*) AS n,
               row_number() OVER (PARTITION BY department ORDER BY count(*) DESC, vendor_name) AS rk
          FROM base WHERE vendor_name IS NOT NULL GROUP BY department, vendor_name
      ) t WHERE rk <= 5 GROUP BY department
),
seasonal AS (
    SELECT department, jsonb_object_agg(m, n) AS pattern
      FROM (
        SELECT department, extract(month FROM award_date)::int::text AS m, count(*) AS n
          FROM base WHERE award_date IS NOT NULL GROUP BY 1, 2
      ) t GROUP BY department
)
INSERT INTO buyer_profiles
    (department, total_awards, total_value, avg_award_value, top_naics_codes, top_vendors,
     avg_contract_duration_days, seasonal_pattern)
SELECT a.department, a.total_awards, a.total_value, a.avg_award_value,
       coalesce(n.top, '[]'::jsonb), coalesce(v.top, '[]'::jsonb),
       a.avg_contract_duration_days, s.pattern
  FROM agg a
  LEFT JOIN naics n USING (department)
  LEFT JOIN vendors v USING (department)
  LEFT JOIN seasonal s USING (department)
ON CONFLICT (department) DO UPDATE SET
    total_awards = EXCLUDED.total_awards, total_value = EXCLUDED.total_value,
    avg_award_value = EXCLUDED.avg_award_value, top_naics_codes = EXCLUDED.top_naics_codes,
    top_vendors = EXCLUDED.top_vendors,
    avg_contract_duration_days = EXCLUDED.avg_contract_duration_days,
    seasonal_pattern = EXCLUDED.seasonal_pattern, last_updated = now()
"""

_VENDOR_SQL = """
WITH base AS (
    SELECT vendor_name, naics_code, department, award_value, award_date
      FROM awards WHERE vendor_name IS NOT NULL AND vendor_name <> ''
),
agg AS (
    SELECT min(vendor_name) AS vendor_name,
           count(*)::int AS total_awards,
           coalesce(sum(award_value), 0) AS total_value,
           avg(award_value) AS avg_contract_value,
           max(award_date) AS last_award_date,
           coalesce(jsonb_agg(DISTINCT naics_code) FILTER (WHERE naics_code IS NOT NULL), '[]'::jsonb)
               AS specializations,
           coalesce(jsonb_agg(DISTINCT department) FILTER (WHERE department IS NOT NULL), '[]'::jsonb)
               AS departments_served
      FROM base GROUP BY lower(vendor_name)
)
INSERT INTO vendor_intelligence
    (vendor_name, total_awards, total_value, avg_contract_value, last_award_date,
     specializations, departments_served, win_rate)
SELECT vendor_name, total_awards, total_value, avg_contract_value, last_award_date,
       specializations, departments_served, NULL
  FROM agg
ON CONFLICT ((lower(vendor_name))) DO UPDATE SET
    total_awards = EXCLUDED.total_awards, total_value = EXCLUDED.total_value,
    avg_contract_value = EXCLUDED.avg_contract_value, last_award_date = EXCLUDED.last_award_date,
    specializations = EXCLUDED.specializations, departments_served = EXCLUDED.departments_served,
    last_updated = now()
"""


async def build_buyer_profiles(db: Database | None = None) -> dict[str, Any]:
    """Recompute every department's buying profile from ``awards``."""
    db = db or get_db()
    n = await db.execute(_BUYER_SQL)
    logger.info("buyer profiles upserted: %d", n)
    return {"departments_profiled": n}


async def build_vendor_intelligence(db: Database | None = None) -> dict[str, Any]:
    """Recompute vendor aggregates. ``win_rate`` is left NULL: we only know awards, not losses."""
    db = db or get_db()
    n = await db.execute(_VENDOR_SQL)
    logger.info("vendor profiles upserted: %d", n)
    return {"vendors_profiled": n}
