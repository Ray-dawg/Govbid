"""Awards ingestion and analytics on real PostgreSQL (scrapers replaced by in-memory fakes)."""

from __future__ import annotations

from typing import Any

import pytest
import pytest_asyncio

from govbid.db import Database
from govbid.pipeline.analytics import build_buyer_profiles, build_vendor_intelligence
from govbid.services import scraper_service
from govbid.services.scraper_service import award_dedupe_key, get_latest_awards, ingest_awards


@pytest_asyncio.fixture(autouse=True)
async def _as_platform(db):
    """Awards, price benchmarks and the scrapers are SHARED data: platform work, not any business's."""
    from govbid.db.scope import Scope, current_scope, set_ambient_scope_for_tests

    before = current_scope()
    set_ambient_scope_for_tests(Scope(platform=True, actor="test-platform"))
    yield
    set_ambient_scope_for_tests(before)


def award(**kw: Any) -> dict[str, Any]:
    base = {
        "solicitation_number": "EN578-24-0001",
        "title": "Cloud migration",
        "vendor_name": "Acme Consulting Inc.",
        "department": "Shared Services Canada",
        "award_value": "$1,250,000.00 CAD",
        "award_date": "2024-03-15",
        "naics_code": "541512",
        "source": "pspc",
        "description": "Migrate workloads",
        "raw_data": {"k": "v"},
    }
    base.update(kw)
    return base


@pytest.fixture
def fake_sources(monkeypatch: pytest.MonkeyPatch):
    state: dict[str, list[dict]] = {"canadabuys": [], "pspc": []}

    async def cb(**_: Any) -> dict:
        return {
            "records": state["canadabuys"],
            "count": len(state["canadabuys"]),
            "source": "canadabuys",
        }

    async def pspc(**_: Any) -> dict:
        return {"records": state["pspc"], "count": len(state["pspc"]), "source": "pspc"}

    monkeypatch.setattr(scraper_service, "scrape_canadabuys", cb)
    monkeypatch.setattr(scraper_service, "scrape_pspc_awards", pspc)
    return state


async def test_ingest_normalizes_and_stores(db: Database, fake_sources):
    fake_sources["pspc"] = [award()]
    out = await ingest_awards(source="pspc")
    assert (out["scraped"], out["normalized"], out["stored"], out["rejected"]) == (1, 1, 1, 0)
    assert out["errors"] == []
    row = await db.fetch_one("SELECT * FROM awards")
    assert row["award_value"] == 1250000.0  # "$1,250,000.00 CAD" parsed
    assert row["vendor_name"] == "Acme Consulting Inc." and row["dedupe_key"]
    assert row["content"].startswith("Cloud migration |")


async def test_reingesting_the_same_award_does_not_duplicate_it(db: Database, fake_sources):
    """Regression: the upsert targeted a non-unique column, so storing failed outright."""
    fake_sources["pspc"] = [award()]
    await ingest_awards(source="pspc")
    fake_sources["pspc"] = [award(title="Cloud migration (corrected title)")]
    out = await ingest_awards(source="pspc")
    assert out["stored"] == 1 and out["errors"] == []
    rows = await db.fetch_all("SELECT title FROM awards")
    assert [r["title"] for r in rows] == ["Cloud migration (corrected title)"]


async def test_distinct_awards_under_one_solicitation_are_both_kept(db: Database, fake_sources):
    fake_sources["pspc"] = [award(), award(vendor_name="Other Corp")]
    await ingest_awards(source="pspc")
    assert await db.fetch_val("SELECT count(*) FROM awards") == 2


async def test_invalid_records_are_rejected_not_stored(db: Database, fake_sources):
    fake_sources["pspc"] = [
        award(),
        award(solicitation_number="", vendor_name="X"),
        award(award_value="n/a"),
    ]
    out = await ingest_awards(source="pspc")
    assert out["stored"] == 1 and out["rejected"] == 2
    assert await db.fetch_val("SELECT count(*) FROM awards") == 1


async def test_nothing_scraped_is_reported_not_silently_ok(db: Database, fake_sources):
    out = await ingest_awards(source="all")
    assert out["stored"] == 0 and out["errors"]


async def test_storage_failure_is_reported_and_stores_nothing(
    db: Database, owner_db: Database, fake_sources
):
    fake_sources["pspc"] = [award()]
    await owner_db.execute("ALTER TABLE awards ADD CONSTRAINT never CHECK (false) NOT VALID")
    out = await ingest_awards(source="pspc")
    assert out["stored"] == 0 and out["errors"] and "failed" in out["errors"][0]


def test_dedupe_key_is_stable_and_case_insensitive():
    a = award_dedupe_key(
        {
            "source": "pspc",
            "solicitation_number": "ABC",
            "vendor_name": "Acme  Inc",
            "award_date": "2024-01-01",
            "award_value": 5,
        }
    )
    b = award_dedupe_key(
        {
            "source": "PSPC",
            "solicitation_number": "abc",
            "vendor_name": "acme inc",
            "award_date": "2024-01-01",
            "award_value": 5.0,
        }
    )
    c = award_dedupe_key(
        {
            "source": "pspc",
            "solicitation_number": "abc",
            "vendor_name": "acme inc",
            "award_date": "2024-01-01",
            "award_value": 6,
        }
    )
    assert a == b != c


async def test_get_latest_awards_filters_and_orders(db: Database, fake_sources):
    fake_sources["pspc"] = [
        award(solicitation_number="A", award_date="2023-01-01"),
        award(
            solicitation_number="B",
            award_date="2024-06-01",
            department="Department of National Defence",
        ),
    ]
    await ingest_awards(source="pspc")
    out = await get_latest_awards()
    assert [a["solicitation_number"] for a in out["awards"]] == ["B", "A"]
    assert (await get_latest_awards(department="defence"))["count"] == 1
    assert (await get_latest_awards(naics_code="000000"))["count"] == 0


# ----------------------------------------------------------------------------- analytics


async def test_buyer_profiles_and_vendor_intelligence_aggregate_in_sql(db: Database, fake_sources):
    fake_sources["pspc"] = [
        award(solicitation_number="A", award_value=100, award_date="2024-01-10"),
        award(
            solicitation_number="B",
            award_value=300,
            award_date="2024-01-20",
            vendor_name="Other Corp",
            naics_code="541511",
        ),
        award(
            solicitation_number="C",
            award_value=200,
            award_date="2024-02-02",
            department="Health Canada",
        ),
    ]
    await ingest_awards(source="pspc")

    assert (await build_buyer_profiles(db))["departments_profiled"] == 2
    ssc = await db.fetch_one(
        "SELECT * FROM buyer_profiles WHERE department = 'Shared Services Canada'"
    )
    assert (
        ssc["total_awards"] == 2 and ssc["total_value"] == 400.0 and ssc["avg_award_value"] == 200.0
    )
    assert {n["naics_code"] for n in ssc["top_naics_codes"]} == {"541512", "541511"}
    assert ssc["seasonal_pattern"] == {"1": 2}

    out = await build_vendor_intelligence(db)
    assert out["vendors_profiled"] == 2
    acme = await db.fetch_one("SELECT * FROM vendor_intelligence WHERE vendor_name ILIKE 'acme%'")
    assert (
        acme["total_awards"] == 2 and acme["win_rate"] is None
    )  # losses are unknown: no invented rate
    assert set(acme["departments_served"]) == {"Shared Services Canada", "Health Canada"}

    # re-running updates in place, never duplicates
    await build_buyer_profiles(db)
    await build_vendor_intelligence(db)
    assert await db.fetch_val("SELECT count(*) FROM buyer_profiles") == 2
    assert await db.fetch_val("SELECT count(*) FROM vendor_intelligence") == 2
