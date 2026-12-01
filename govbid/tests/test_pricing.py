"""Pricing service and tools on real PostgreSQL (benchmarks come from the real materialized view)."""

from __future__ import annotations

import uuid

import psycopg
import pytest

from govbid.db import Database
from govbid.pipeline.analytics import calculate_benchmarks
from govbid.services.pricing_service import (
    adjust_inflation,
    build_pricing_model,
    compare_pricing,
    compute_benchmarks,
)
from govbid.tools.pricing_tools import execute_adjust_inflation, execute_pricing_benchmarks

from .conftest import make_bid

PRICES = [100.0, 120.0, 150.0, 180.0, 200.0]  # p25=120, median=150, p75=180


@pytest.fixture
async def benchmarks(db: Database) -> None:
    from govbid.db.scope import platform_scope

    with platform_scope():  # award data is public and shared: written by platform work only
        award_id = await db.fetch_val(
            "INSERT INTO awards (title, naics_code, dedupe_key) VALUES ('seed', '541512', 'k') RETURNING id"
        )
        for price in PRICES:
            await db.execute(
                "INSERT INTO award_line_items (award_id, labour_category, unit_price, quantity) "
                "VALUES (%s, 'Senior Developer', %s, 1)",
                (award_id, price),
            )
        await db.execute("SELECT refresh_price_benchmarks()")


async def test_benchmark_view_percentiles(db: Database, benchmarks):
    out = await compute_benchmarks("541512")
    [bm] = out["benchmarks"]
    assert (bm["labour_category"], bm["p25"], bm["median"], bm["p75"]) == (
        "Senior Developer",
        120.0,
        150.0,
        180.0,
    )
    assert bm["mean"] == 150.0 and bm["sample_count"] == 5 and "message" not in out


async def test_benchmarks_filter_by_labour_category_and_report_absence(db: Database, benchmarks):
    assert (await compute_benchmarks("541512", "Senior Developer"))["benchmarks"]
    none = await compute_benchmarks("541512", "Astronaut")
    assert none["benchmarks"] == [] and "No benchmark data" in none["message"]
    assert (await compute_benchmarks("999999"))["benchmarks"] == []


async def test_calculate_benchmarks_job_refreshes_the_view(db: Database, as_platform):
    assert await calculate_benchmarks(db) == {"groups_calculated": 0, "total_line_items": 0}
    award_id = await db.fetch_val(
        "INSERT INTO awards (title, naics_code, dedupe_key) VALUES ('s', '541511', 'k2') RETURNING id"
    )
    await db.execute(
        "INSERT INTO award_line_items (award_id, labour_category, unit_price) VALUES (%s,'Analyst',90)",
        (award_id,),
    )
    assert await calculate_benchmarks(db) == {"groups_calculated": 1, "total_line_items": 1}


async def test_build_pricing_model_persists_and_prices_inside_the_benchmark_band(
    db: Database, benchmarks
):
    bid = await make_bid(db)
    spec = [{"category": "Senior Developer", "naics_code": "541512", "quantity": 2, "hours": 1000}]
    result = await build_pricing_model(str(bid["id"]), spec)

    [item] = result["line_items"]
    assert 150.0 <= item["unit_price"] <= 180.0
    assert item["total_price"] == round(item["unit_price"] * 2000, 2)
    assert result["grand_total"] == item["total_price"]
    assert item["margin_pct"] == 35.0  # interim COST_MULTIPLIER=0.65 (removed in Phase 6)
    assert result["positioning"] in {"Competitive sweet spot", "Aggressive", "Premium"}

    [row] = await db.fetch_all("SELECT * FROM pricing_models")
    assert row["rfp_id"] == bid["id"] and row["quantity"] == 2000
    assert row["unit_price"] == item["unit_price"]


async def test_cost_multiplier_comes_from_configuration(db: Database, benchmarks, monkeypatch):
    from govbid.config import get_settings

    monkeypatch.setenv("COST_MULTIPLIER", "0.5")
    get_settings.cache_clear()
    bid = await make_bid(db)
    out = await build_pricing_model(
        str(bid["id"]),
        [{"category": "Senior Developer", "naics_code": "541512", "quantity": 1, "hours": 10}],
    )
    assert out["line_items"][0]["margin_pct"] == 50.0 and out["cost_multiplier"] == 0.5


async def test_pricing_persistence_failure_raises_and_stores_nothing(db: Database, benchmarks):
    """Regression: the old code logged the failure and returned a model that was never saved."""
    spec = [{"category": "Senior Developer", "naics_code": "541512", "quantity": 1, "hours": 10}]
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        await build_pricing_model(str(uuid.uuid4()), spec)  # no such rfp -> FK violation
    assert await db.fetch_val("SELECT count(*) FROM pricing_models") == 0


async def test_inflation_adjustment():
    r = await adjust_inflation(100.0, 2020, 2025, cpi_rate=0.027)
    assert r["adjusted_price"] == round(100.0 * 1.027**5, 2) and r["years"] == 5
    same = await adjust_inflation(250.0, 2025, 2025)
    assert same["adjusted_price"] == 250.0 and same["total_adjustment_pct"] == 0.0
    with pytest.raises(ValueError):
        await adjust_inflation(100.0, 2025, 2020)
    with pytest.raises(ValueError):
        await adjust_inflation(-1.0, 2020, 2025)


@pytest.mark.parametrize(("price", "risk"), [(160.0, "low"), (90.0, "high")])
async def test_compare_pricing_risk_levels(db: Database, benchmarks, price: float, risk: str):
    out = await compare_pricing(
        "rfp-ignored",
        [{"labour_category": "Senior Developer", "naics_code": "541512", "unit_price": price}],
    )
    [item] = out["items"]
    assert item["risk_level"] == risk and item["benchmark"]["p25"] == 120.0
    assert "overall_risk" in out


async def test_pricing_tools_wrap_the_service(db: Database, benchmarks):
    out = await execute_pricing_benchmarks({"naics_code": "541512"})
    assert out["benchmarks"][0]["median"] == 150.0
    inf = await execute_adjust_inflation(
        {"base_price": 100, "base_year": 2020, "target_year": 2021}
    )
    assert inf["adjusted_price"] == 102.7
