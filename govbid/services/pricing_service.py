"""
Pricing service for GovBid AI.

Provides pricing intelligence for Canadian government bids including
benchmark analysis, pricing model construction, CPI-based inflation
adjustment, and competitive price comparison.

All functions are async and query the Supabase ``price_benchmarks``
materialized view and ``pricing_models`` table built by Team B's migrations.
No LLM calls -- Python does the math, Claude interprets results.
"""

from __future__ import annotations

import logging
import os
import uuid
from typing import Any

from supabase import Client, create_client

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

# Cost multiplier used to estimate internal cost from the benchmark unit price.
# margin_pct = (unit_price - unit_price * COST_MULTIPLIER) / unit_price
COST_MULTIPLIER: float = float(os.getenv("COST_MULTIPLIER", "0.65"))

# Default CPI rate: Bank of Canada target (2%) + buffer for IT services
DEFAULT_CPI_RATE: float = 0.027

# ---------------------------------------------------------------------------
# Supabase client (lazy singleton)
# ---------------------------------------------------------------------------

_supabase_client: Client | None = None


def _get_supabase_client() -> Client:
    """Lazily create and return a Supabase client singleton.

    Uses ``SUPABASE_URL`` and ``SUPABASE_SERVICE_KEY`` environment variables.

    Returns:
        A configured Supabase client instance.

    Raises:
        ValueError: If required environment variables are missing.
    """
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
    logger.info("Supabase client initialized for pricing service at %s", url)
    return _supabase_client


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _interpolate_percentile(
    p25: float,
    median: float,
    p75: float,
    target_pct: float,
) -> float:
    """Linearly interpolate a value at *target_pct* given quartile anchors.

    Args:
        p25: 25th percentile value.
        median: 50th percentile value.
        p75: 75th percentile value.
        target_pct: Target percentile (0-100).

    Returns:
        Interpolated price at the requested percentile.
    """
    if target_pct <= 25:
        return p25
    elif target_pct <= 50:
        t = (target_pct - 25) / 25
        return p25 + t * (median - p25)
    elif target_pct <= 75:
        t = (target_pct - 50) / 25
        return median + t * (p75 - median)
    else:
        # Extrapolate above p75
        t = (target_pct - 75) / 25
        return p75 + t * (p75 - median)


def _estimate_percentile_position(
    value: float,
    p25: float,
    median: float,
    p75: float,
) -> float:
    """Estimate the percentile position of *value* given quartile anchors.

    Uses scipy.stats for a proper percentile-of-score calculation when
    possible, otherwise falls back to linear interpolation between known
    quartile points.

    Args:
        value: The price to position.
        p25: 25th percentile from benchmarks.
        median: 50th percentile from benchmarks.
        p75: 75th percentile from benchmarks.

    Returns:
        Estimated percentile (0-100).
    """
    try:
        from scipy import stats
        import numpy as np

        # Build a synthetic sample from the quartile anchors to approximate
        # the distribution. We create a small representative sample that
        # reproduces the known quartiles.
        synthetic = np.array([
            p25 - (median - p25),  # ~p0 estimate
            p25,
            (p25 + median) / 2,    # ~p37.5
            median,
            (median + p75) / 2,    # ~p62.5
            p75,
            p75 + (p75 - median),  # ~p100 estimate
        ])
        return float(stats.percentileofscore(synthetic, value, kind="rank"))
    except ImportError:
        # Fallback: piecewise linear interpolation
        if value <= p25:
            return 25.0 * max(value / p25, 0) if p25 > 0 else 0.0
        elif value <= median:
            return 25.0 + 25.0 * (value - p25) / max(median - p25, 1e-9)
        elif value <= p75:
            return 50.0 + 25.0 * (value - median) / max(p75 - median, 1e-9)
        else:
            overshoot = (value - p75) / max(p75 - median, 1e-9)
            return min(75.0 + 25.0 * overshoot, 100.0)


# ---------------------------------------------------------------------------
# 1. compute_benchmarks
# ---------------------------------------------------------------------------


async def compute_benchmarks(
    naics_code: str,
    labour_category: str | None = None,
) -> dict[str, Any]:
    """Query the ``price_benchmarks`` materialized view for the given NAICS code.

    Args:
        naics_code: NAICS code to filter benchmarks by.
        labour_category: Optional labour category to narrow results.

    Returns:
        Dict with structure::

            {
                "naics_code": str,
                "benchmarks": [
                    {
                        "labour_category": str,
                        "p25": float,
                        "median": float,
                        "p75": float,
                        "mean": float,
                        "sample_count": int,
                    },
                    ...
                ],
            }

        If no data is found, ``benchmarks`` is an empty list and a
        ``message`` field is included.
    """
    logger.info(
        "compute_benchmarks: naics_code=%s, labour_category=%s",
        naics_code,
        labour_category,
    )

    client = _get_supabase_client()

    query = client.table("price_benchmarks").select("*").eq("naics_code", naics_code)

    if labour_category is not None:
        query = query.eq("labour_category", labour_category)

    response = query.execute()
    rows = response.data if response.data else []

    if not rows:
        logger.warning(
            "No benchmark data found for naics_code=%s, labour_category=%s",
            naics_code,
            labour_category,
        )
        return {
            "naics_code": naics_code,
            "benchmarks": [],
            "message": (
                f"No benchmark data available for NAICS {naics_code}"
                + (f" / {labour_category}" if labour_category else "")
                + ". The materialized view may need refreshing, or there "
                "may be insufficient award history for this category."
            ),
        }

    benchmarks = [
        {
            "labour_category": row.get("labour_category", ""),
            "p25": float(row.get("p25", 0)),
            "median": float(row.get("median", 0)),
            "p75": float(row.get("p75", 0)),
            "mean": float(row.get("mean", 0)),
            "sample_count": int(row.get("sample_count", 0)),
        }
        for row in rows
    ]

    logger.info(
        "compute_benchmarks: found %d benchmark row(s) for NAICS %s",
        len(benchmarks),
        naics_code,
    )

    return {
        "naics_code": naics_code,
        "benchmarks": benchmarks,
    }


# ---------------------------------------------------------------------------
# 2. build_pricing_model
# ---------------------------------------------------------------------------


async def build_pricing_model(
    rfp_id: str,
    labour_categories: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build a complete pricing model for an RFP and persist it to Supabase.

    For each labour category, looks up benchmarks and recommends a unit price
    targeting the 55th-65th percentile (the competitive sweet spot for
    Canadian government procurement).

    Args:
        rfp_id: The RFP identifier to associate with the pricing model.
        labour_categories: List of dicts, each with keys:
            - ``category`` (str): Labour category name.
            - ``naics_code`` (str): NAICS code for benchmark lookup.
            - ``quantity`` (int): Number of resources.
            - ``hours`` (int): Hours per resource.

    Returns:
        Complete pricing model dict with line items, totals, and positioning.
    """
    logger.info(
        "build_pricing_model: rfp_id=%s, %d labour categories",
        rfp_id,
        len(labour_categories),
    )

    client = _get_supabase_client()
    model_rows: list[dict[str, Any]] = []
    line_items: list[dict[str, Any]] = []
    grand_total = 0.0

    # Target the 55th-65th percentile range; use midpoint (60th) as default
    target_percentile = 60.0

    for lc in labour_categories:
        category = lc["category"]
        naics_code = lc["naics_code"]
        quantity = int(lc["quantity"])
        hours = int(lc["hours"])

        # Look up benchmarks for this category
        bm_result = await compute_benchmarks(naics_code, labour_category=category)
        benchmarks = bm_result.get("benchmarks", [])

        if not benchmarks:
            # Fall back to NAICS-level benchmarks (any category)
            bm_result = await compute_benchmarks(naics_code)
            benchmarks = bm_result.get("benchmarks", [])

        if benchmarks:
            # Use the first matching benchmark row
            bm = benchmarks[0]
            p25 = bm["p25"]
            median = bm["median"]
            p75 = bm["p75"]
            sample_count = bm["sample_count"]

            # Recommend a unit price in the 55th-65th percentile range
            unit_price = round(
                _interpolate_percentile(p25, median, p75, target_percentile), 2
            )

            # Calculate benchmark percentile of our recommended price
            benchmark_percentile = round(
                _estimate_percentile_position(unit_price, p25, median, p75), 1
            )
        else:
            # No benchmark data available; cannot recommend a price
            logger.warning(
                "No benchmarks found for category=%s, naics=%s. "
                "Using zero unit price -- manual adjustment required.",
                category,
                naics_code,
            )
            unit_price = 0.0
            benchmark_percentile = 0.0
            p25 = median = p75 = 0.0
            sample_count = 0

        total_price = round(unit_price * quantity * hours, 2)
        grand_total += total_price

        # Margin calculation: margin = (price - cost) / price
        # where cost = price * COST_MULTIPLIER
        estimated_cost = unit_price * COST_MULTIPLIER
        margin_pct = round(
            ((unit_price - estimated_cost) / unit_price * 100)
            if unit_price > 0
            else 0.0,
            2,
        )

        row = {
            "id": str(uuid.uuid4()),
            "rfp_id": rfp_id,
            "labour_category": category,
            "unit_price": unit_price,
            "quantity": quantity * hours,  # total billable units
            "total_price": total_price,
            "benchmark_percentile": benchmark_percentile,
            "margin_pct": margin_pct,
            "notes": (
                f"Auto-generated at p{target_percentile:.0f} targeting "
                f"competitive range. Benchmark sample: {sample_count}."
            ),
        }
        model_rows.append(row)

        line_items.append(
            {
                "category": category,
                "naics_code": naics_code,
                "quantity": quantity,
                "hours": hours,
                "unit_price": unit_price,
                "total_price": total_price,
                "benchmark_percentile": benchmark_percentile,
                "margin_pct": margin_pct,
                "benchmark": {
                    "p25": p25,
                    "median": median,
                    "p75": p75,
                    "sample_count": sample_count,
                },
            }
        )

    # Persist to Supabase pricing_models table
    if model_rows:
        try:
            insert_response = client.table("pricing_models").insert(model_rows).execute()
            logger.info(
                "Stored %d pricing model rows for rfp_id=%s",
                len(insert_response.data) if insert_response.data else 0,
                rfp_id,
            )
        except Exception as exc:
            logger.error(
                "Failed to persist pricing model for rfp_id=%s: %s",
                rfp_id,
                exc,
            )
            # Continue -- return the model even if persistence fails

    # Aggregate positioning
    percentiles = [li["benchmark_percentile"] for li in line_items if li["benchmark_percentile"] > 0]
    avg_percentile = round(sum(percentiles) / len(percentiles), 1) if percentiles else 0.0

    result = {
        "rfp_id": rfp_id,
        "line_items": line_items,
        "grand_total": round(grand_total, 2),
        "avg_benchmark_percentile": avg_percentile,
        "target_percentile_range": "55-65",
        "cost_multiplier": COST_MULTIPLIER,
        "positioning": (
            "Competitive sweet spot"
            if 45 <= avg_percentile <= 70
            else "Aggressive" if avg_percentile < 45
            else "Premium"
        ),
    }

    logger.info(
        "build_pricing_model complete: rfp_id=%s, grand_total=%.2f, "
        "avg_percentile=%.1f, positioning=%s",
        rfp_id,
        grand_total,
        avg_percentile,
        result["positioning"],
    )

    return result


# ---------------------------------------------------------------------------
# 3. adjust_inflation
# ---------------------------------------------------------------------------


async def adjust_inflation(
    base_price: float,
    base_year: int,
    target_year: int,
    cpi_rate: float = DEFAULT_CPI_RATE,
) -> dict[str, Any]:
    """Apply compound CPI inflation adjustment from *base_year* to *target_year*.

    Uses a fixed annual compound rate (default 2.7% -- Bank of Canada target
    plus a buffer for IT services inflation which typically runs higher than
    headline CPI).

    Args:
        base_price: The starting price to adjust.
        base_year: The year the base price is denominated in.
        target_year: The year to adjust the price to.
        cpi_rate: Annual CPI rate as a decimal (default 0.027 = 2.7%).

    Returns:
        Dict with structure::

            {
                "base_price": float,
                "adjusted_price": float,
                "base_year": int,
                "target_year": int,
                "cpi_rate": float,
                "years": int,
                "total_adjustment_pct": float,
            }

    Raises:
        ValueError: If *base_year* > *target_year* or *base_price* < 0.
    """
    if base_price < 0:
        raise ValueError(f"base_price must be non-negative, got {base_price}")

    years = target_year - base_year

    if years < 0:
        raise ValueError(
            f"target_year ({target_year}) must be >= base_year ({base_year})."
        )

    logger.info(
        "adjust_inflation: base_price=%.2f, %d -> %d, cpi_rate=%.3f, years=%d",
        base_price,
        base_year,
        target_year,
        cpi_rate,
        years,
    )

    # Compound inflation: adjusted = base * (1 + rate)^years
    adjustment_factor = (1 + cpi_rate) ** years
    adjusted_price = round(base_price * adjustment_factor, 2)
    total_adjustment_pct = round((adjustment_factor - 1) * 100, 4)

    result = {
        "base_price": base_price,
        "adjusted_price": adjusted_price,
        "base_year": base_year,
        "target_year": target_year,
        "cpi_rate": cpi_rate,
        "years": years,
        "total_adjustment_pct": total_adjustment_pct,
    }

    logger.info(
        "adjust_inflation result: %.2f -> %.2f (%.2f%% over %d years)",
        base_price,
        adjusted_price,
        total_adjustment_pct,
        years,
    )

    return result


# ---------------------------------------------------------------------------
# 4. compare_pricing
# ---------------------------------------------------------------------------


async def compare_pricing(
    rfp_id: str,
    proposed_prices: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compare proposed prices against market benchmarks.

    For each proposed price, looks up the ``price_benchmarks`` materialized
    view and calculates competitive positioning, risk level, and
    recommendations.

    Args:
        rfp_id: The RFP identifier (for logging / traceability).
        proposed_prices: List of dicts, each with keys:
            - ``labour_category`` (str)
            - ``naics_code`` (str)
            - ``unit_price`` (float)

    Returns:
        Aggregate comparison dict with structure::

            {
                "rfp_id": str,
                "items": [
                    {
                        "labour_category": str,
                        "naics_code": str,
                        "unit_price": float,
                        "percentile_position": float,
                        "competitive_score": int,
                        "risk_level": str,
                        "recommendation": str,
                        "benchmark": { "p25": ..., "median": ..., "p75": ... },
                    },
                    ...
                ],
                "total_proposed": float,
                "avg_percentile": float,
                "overall_risk": str,
                "recommendation": str,
            }
    """
    logger.info(
        "compare_pricing: rfp_id=%s, %d proposed items",
        rfp_id,
        len(proposed_prices),
    )

    items: list[dict[str, Any]] = []
    total_proposed = 0.0
    percentile_positions: list[float] = []
    risk_levels: list[str] = []

    for pp in proposed_prices:
        labour_category = pp["labour_category"]
        naics_code = pp["naics_code"]
        unit_price = float(pp["unit_price"])
        total_proposed += unit_price

        # Look up benchmarks
        bm_result = await compute_benchmarks(naics_code, labour_category=labour_category)
        benchmarks = bm_result.get("benchmarks", [])

        if not benchmarks:
            # Try NAICS-level fallback
            bm_result = await compute_benchmarks(naics_code)
            benchmarks = bm_result.get("benchmarks", [])

        if benchmarks:
            bm = benchmarks[0]
            p25 = bm["p25"]
            median = bm["median"]
            p75 = bm["p75"]

            percentile_position = round(
                _estimate_percentile_position(unit_price, p25, median, p75), 1
            )

            # Determine risk level and recommendation based on position
            if unit_price < p25:
                risk_level = "high"
                recommendation = (
                    "Price significantly below market -- may signal quality "
                    "concerns to evaluators"
                )
                # Score: lower is worse when underbidding
                competitive_score = max(0, int(percentile_position * 1.5))
            elif unit_price <= median:
                risk_level = "medium"
                recommendation = (
                    "Competitive price but below median -- ensure margin "
                    "is sustainable"
                )
                competitive_score = min(100, int(40 + percentile_position * 0.8))
            elif unit_price <= p75:
                risk_level = "low"
                recommendation = (
                    "Strong competitive position -- sweet spot for "
                    "government pricing"
                )
                competitive_score = min(100, int(60 + (75 - percentile_position) * 0.8))
            else:
                risk_level = "high"
                recommendation = (
                    "Above most competitors -- justify with quality "
                    "differentiators"
                )
                competitive_score = max(0, int(100 - (percentile_position - 75) * 2))

            benchmark_data = {"p25": p25, "median": median, "p75": p75}
        else:
            # No benchmark data
            percentile_position = 50.0  # Unknown, assume middle
            risk_level = "medium"
            recommendation = (
                "No benchmark data available for this category -- "
                "manual market research recommended"
            )
            competitive_score = 50
            benchmark_data = {"p25": None, "median": None, "p75": None}

        percentile_positions.append(percentile_position)
        risk_levels.append(risk_level)

        items.append(
            {
                "labour_category": labour_category,
                "naics_code": naics_code,
                "unit_price": unit_price,
                "percentile_position": percentile_position,
                "competitive_score": competitive_score,
                "risk_level": risk_level,
                "recommendation": recommendation,
                "benchmark": benchmark_data,
            }
        )

    # Aggregate metrics
    avg_percentile = (
        round(sum(percentile_positions) / len(percentile_positions), 1)
        if percentile_positions
        else 0.0
    )

    # Overall risk: high if any item is high, otherwise medium if any medium
    high_count = risk_levels.count("high")
    medium_count = risk_levels.count("medium")

    if high_count > 0:
        overall_risk = "high"
    elif medium_count > len(risk_levels) / 2:
        overall_risk = "medium"
    else:
        overall_risk = "low"

    # Overall recommendation
    if overall_risk == "high" and avg_percentile < 30:
        overall_recommendation = (
            "Overall pricing is aggressively low. Review cost estimates to "
            "ensure contract viability and avoid quality perception issues."
        )
    elif overall_risk == "high" and avg_percentile > 70:
        overall_recommendation = (
            "Overall pricing is above market. Strengthen technical proposal "
            "or reduce rates to improve competitive positioning."
        )
    elif overall_risk == "low":
        overall_recommendation = (
            "Pricing is well-positioned within the competitive range. "
            "Strong chance of favourable price evaluation."
        )
    else:
        overall_recommendation = (
            "Pricing is generally competitive but some line items may need "
            "adjustment. Review individual recommendations."
        )

    result = {
        "rfp_id": rfp_id,
        "items": items,
        "total_proposed": round(total_proposed, 2),
        "avg_percentile": avg_percentile,
        "overall_risk": overall_risk,
        "recommendation": overall_recommendation,
    }

    logger.info(
        "compare_pricing complete: rfp_id=%s, total=%.2f, "
        "avg_pct=%.1f, risk=%s",
        rfp_id,
        total_proposed,
        avg_percentile,
        overall_risk,
    )

    return result
