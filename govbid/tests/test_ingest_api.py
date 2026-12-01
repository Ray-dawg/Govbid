"""The ingestion API, the scheduler job, and the rule that a tender that is no longer open is never
worked on - all against a real database, with only the HTTP boundary to canadabuys.canada.ca faked.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from govbid.db import Database
from govbid.db.scope import platform_scope
from govbid.ingestion import fetch as fetch_mod
from govbid.orchestrator import driver, scheduler
from govbid.orchestrator.engine import BidOrchestrator, Outcome
from govbid.safety import audit, controls

from .conftest import make_bid, make_eligible, shared_execute
from .feeds import OPEN_URL, FeedHost, edited, load
from .test_ingest_sync import HEADER, NOW, SNAPSHOT, host_for, ingest


async def wait_for_run(
    db: Database, *, feed: str = "open", timeout: float = 30.0
) -> dict[str, Any]:
    """A manual run happens in a background task; wait for its row to leave 'running'."""
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        row = await db.fetch_one(
            "SELECT * FROM feed_runs WHERE feed = %s AND status <> 'running' "
            "ORDER BY started_at DESC LIMIT 1",
            (feed,),
        )
        if row:
            return row
        await asyncio.sleep(0.1)
    raise AssertionError("the run did not finish")


@pytest.fixture
def host(monkeypatch: pytest.MonkeyPatch) -> FeedHost:
    import govbid.api.routes_platform as routes

    h = host_for()
    monkeypatch.setattr(routes, "make_fetcher", lambda: h.fetcher())
    return h


# ------------------------------------------------------------------------------ API


async def test_every_ingestion_route_needs_a_session(anon_client: httpx.AsyncClient):
    for method, path in [
        ("GET", "/api/ingestion/runs"),
        ("GET", "/api/ingestion/runs/00000000-0000-0000-0000-000000000000"),
        ("POST", "/api/platform/ingestion/runs"),
        ("GET", "/api/tenders"),
        ("GET", "/api/tenders/00000000-0000-0000-0000-000000000000/history"),
    ]:
        r = await anon_client.request(method, path)
        assert r.status_code == 401, (method, path)


async def test_a_manual_run_is_started_in_the_background_audited_and_listed(
    client: httpx.AsyncClient, db: Database, host: FeedHost, platform_client: httpx.AsyncClient
):
    r = await platform_client.post("/api/platform/ingestion/runs", json={"feed": "open"})
    assert r.status_code == 202 and r.json() == {"started": True, "feed": "open"}
    run = await wait_for_run(db)
    assert run["status"] == "succeeded" and run["trigger"] == "manual"
    assert run["requested_by"] == "staff:staff@platform.example.test"  # platform staff started it

    listing = (await client.get("/api/ingestion/runs")).json()
    assert listing["count"] >= 1 and listing["runs"][0]["id"] == str(run["id"])
    assert listing["runs"][0]["sha256"]
    detail = (await client.get(f"/api/ingestion/runs/{run['id']}")).json()
    assert detail["run"]["counts"]["new"] == len(SNAPSHOT) and detail["rejects"] == []

    # the request is on the PLATFORM's audit trail, naming the staff member; a business's trail has none of it
    with platform_scope():
        platform_events = await db.fetch_all(
            "SELECT actor, detail FROM platform_audit_log WHERE event_type = 'ingestion' ORDER BY seq"
        )
    assert any(
        e["detail"].get("requested") and e["actor"] == "staff:staff@platform.example.test"
        for e in platform_events
    )
    assert not [e for e in await audit.list_events(event_type="ingestion", db=db)]


async def test_a_second_manual_run_while_one_is_running_is_refused(
    client: httpx.AsyncClient, db: Database, host: FeedHost, platform_client: httpx.AsyncClient
):
    await shared_execute(
        db,
        "INSERT INTO feed_runs (feed, url, trigger, requested_by) VALUES ('open', %s, 'cli', 'x')",
        (OPEN_URL,),
    )
    r = await platform_client.post("/api/platform/ingestion/runs", json={"feed": "open"})
    assert r.status_code == 409 and host.requests == []


async def test_only_the_two_open_data_feeds_can_be_requested(
    client: httpx.AsyncClient, platform_client: httpx.AsyncClient
):
    for body in (
        {"feed": "status_2026_2027"},
        {"feed": "https://evil.example/x.csv"},
        {"url": "x"},
    ):
        assert (
            await platform_client.post("/api/platform/ingestion/runs", json=body)
        ).status_code == 422


async def test_run_listing_validates_its_filters_and_unknown_runs_are_404(
    client: httpx.AsyncClient,
):
    assert (await client.get("/api/ingestion/runs?feed=nope")).status_code == 422
    assert (await client.get("/api/ingestion/runs?status=exploded")).status_code == 422
    assert (await client.get("/api/ingestion/runs/not-a-uuid")).status_code == 404
    assert (
        await client.get("/api/ingestion/runs/00000000-0000-0000-0000-000000000000")
    ).status_code == 404


async def test_a_refused_file_shows_up_as_a_failed_run_with_its_reason(
    client: httpx.AsyncClient,
    db: Database,
    monkeypatch: pytest.MonkeyPatch,
    platform_client: httpx.AsyncClient,
):
    import govbid.api.routes_platform as routes

    bad = FeedHost()
    bad.serve_bytes(OPEN_URL, b"<html>maintenance</html>")
    monkeypatch.setattr(routes, "make_fetcher", lambda: bad.fetcher())
    assert (await platform_client.post("/api/platform/ingestion/runs", json={})).status_code == 202
    run = await wait_for_run(db)
    assert run["status"] == "failed" and "required columns" in run["error"]
    assert (await client.get("/api/tenders")).json()["count"] == 0


async def test_tenders_can_be_filtered_and_searched_safely(client: httpx.AsyncClient, db: Database):
    await ingest(db, host_for(), reconcile=False)
    everything = (await client.get("/api/tenders?limit=200")).json()
    assert everything["count"] == len(SNAPSHOT)
    out = (await client.get("/api/tenders?scope=out_of_scope&limit=200")).json()
    assert out["count"] > 0 and {t["scope_status"] for t in out["tenders"]} == {"out_of_scope"}
    assert all(t["stage"] is None for t in out["tenders"])  # construction never became a bid
    ins = (await client.get("/api/tenders?scope=in_scope&limit=200")).json()
    assert ins["count"] + out["count"] == len(SNAPSHOT)
    assert {t["stage"] for t in ins["tenders"]} == {"discovered"}

    word = SNAPSHOT[0]["title-titre-eng"].split()[0]
    found = (await client.get("/api/tenders", params={"q": word})).json()
    assert any(
        SNAPSHOT[0]["referenceNumber-numeroReference"] == t["reference_number"]
        for t in found["tenders"]
    )
    # a wildcard is searched for literally, not interpreted
    assert (await client.get("/api/tenders", params={"q": "%%"})).json()["count"] == 0
    assert (await client.get("/api/tenders?scope=whatever")).status_code == 422
    assert (await client.get("/api/tenders?limit=0")).status_code == 422


async def test_a_tenders_history_lists_every_version_and_event_in_order(
    client: httpx.AsyncClient, db: Database
):
    target = next(
        r for r in SNAPSHOT if "CNST" not in r["procurementCategory-categorieApprovisionnement"]
    )
    index = SNAPSHOT.index(target)
    await ingest(db, host_for(), reconcile=False)
    rows = list(SNAPSHOT)
    rows[index] = edited(target, amendment="042", closing="2027-03-01T14:00:00")
    await ingest(db, host_for(rows), reconcile=False)

    tender_id = await db.fetch_val(
        "SELECT id FROM rfps WHERE reference_number = %s",
        (target["referenceNumber-numeroReference"],),
    )
    body = (await client.get(f"/api/tenders/{tender_id}/history")).json()
    assert [e["kind"] for e in body["events"]] == ["new", "amended", "closing_date_changed"]
    assert [v["amendment_number"] for v in body["versions"]][-1] == "042"
    assert (
        body["versions"][0]["record"]["closing_at"] != body["versions"][1]["record"]["closing_at"]
    )
    assert body["tender"]["amendment_number"] == "042"
    assert (await client.get("/api/tenders/not-a-uuid/history")).status_code == 404
    manual = await make_bid(db)  # a bid that did not come from the feed has no tender history
    assert (await client.get(f"/api/tenders/{manual['id']}/history")).status_code == 404


async def test_text_from_a_notice_comes_back_as_data_not_markup(
    client: httpx.AsyncClient, db: Database
):
    nasty = edited(
        SNAPSHOT[0],
        ref="T-XSS-1",
        title="<img src=x onerror=alert(1)> Laptops",
        description="<script>steal()</script>Supply of laptops",
    )
    await ingest(db, host_for([nasty, *SNAPSHOT[1:]]), reconcile=False)
    body = (await client.get("/api/tenders", params={"q": "Laptops"})).json()
    [t] = body["tenders"]
    assert t["title"] == "Laptops"  # the whole tag, attributes included, is gone; the words stay
    assert (await db.fetch_one("SELECT description FROM rfps WHERE reference_number = 'T-XSS-1'"))[
        "description"
    ] == "steal() Supply of laptops"


# ------------------------------------------------------------------------ scheduler


def test_the_tender_job_is_scheduled_only_when_ingestion_is_enabled(
    monkeypatch: pytest.MonkeyPatch,
):
    from govbid.config import get_settings

    scheduler._scheduler = None
    assert "ingest_open_tenders" not in {j.id for j in scheduler.setup_scheduler().get_jobs()}
    monkeypatch.setenv("INGEST_ENABLED", "true")
    monkeypatch.setenv("INGEST_INTERVAL_MINUTES", "45")
    get_settings.cache_clear()
    jobs = {j.id: j for j in scheduler.setup_scheduler().get_jobs()}
    assert jobs["ingest_open_tenders"].trigger.interval.total_seconds() == 45 * 60
    # turning tender ingestion on does not switch on the legacy awards-page scrapers
    assert not {"ingest_awards_recent", "refresh_award_data"} & set(jobs)
    monkeypatch.setenv("AWARDS_SCRAPE_ENABLED", "true")
    get_settings.cache_clear()
    assert {"ingest_awards_recent", "refresh_award_data"} <= {
        j.id for j in scheduler.setup_scheduler().get_jobs()
    }
    scheduler._scheduler = None


async def test_the_scheduled_job_runs_the_feed_but_not_while_the_platform_kill_switch_is_on(
    db: Database, monkeypatch: pytest.MonkeyPatch
):
    """Reading the shared feed is the PLATFORM's work, so the platform's switch stops it. A business's own
    switch halts that business's work, not everyone's tender data."""
    h = host_for()
    monkeypatch.setattr(fetch_mod, "PoliteFetcher", lambda: h.fetcher())

    async def platform_switch(on: bool) -> None:
        with platform_scope():
            await db.execute("UPDATE platform_controls SET kill_switch = %s", (on,))

    await controls.update_controls(
        {"kill_switch": True}, updated_by="test", db=db
    )  # a business's own
    await platform_switch(True)
    await scheduler.ingest_open_tenders()
    assert h.requests == [] and await db.fetch_val("SELECT count(*) FROM rfps") == 0

    await platform_switch(False)
    await scheduler.ingest_open_tenders()
    assert await db.fetch_val("SELECT count(*) FROM rfps WHERE tenant_id IS NULL") == len(SNAPSHOT)
    run = await db.fetch_one("SELECT trigger, requested_by FROM feed_runs WHERE feed = 'open'")
    assert run["trigger"] == "schedule" and run["requested_by"] == "system:ingestion"


async def test_an_operator_can_still_read_the_feed_manually_while_the_kill_switch_is_on(
    client: httpx.AsyncClient, db: Database, host: FeedHost, platform_client: httpx.AsyncClient
):
    """The kill switch stops autonomous action. Reading public notices at the operator's request
    is neither autonomous nor spending, and cancellations matter most while things are paused."""
    await controls.update_controls({"kill_switch": True}, updated_by="test", db=db)
    assert (await platform_client.post("/api/platform/ingestion/runs", json={})).status_code == 202
    assert (await wait_for_run(db))["status"] == "succeeded"


# -------------------------------------------- a tender that is not open is never driven


async def drivable_bid(db: Database, **overrides: Any) -> Any:
    bid = await make_bid(db, **overrides)
    await make_eligible(db, bid["id"])
    await db.execute("UPDATE bid_state SET autodrive = true WHERE rfp_id = %s", (bid["id"],))
    return bid["id"]


async def test_the_guard_is_what_stops_driving_not_something_else(db: Database):
    rfp_id = await drivable_bid(db)  # an ordinary bid, opted in
    assert await driver.continue_driving(rfp_id) is not None


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("status = 'cancelled'", "cancelled"),
        ("status = 'closed'", "closed"),
        ("closing_date = now() - interval '1 minute'", "closing time has passed"),
    ],
)
async def test_a_cancelled_closed_or_past_tender_is_never_driven(
    db: Database, client: httpx.AsyncClient, change: str, reason: str
):
    rfp_id = await drivable_bid(db)
    await db.execute(f"UPDATE rfps SET {change} WHERE id = %s", (rfp_id,))  # noqa: S608

    assert await driver.continue_driving(rfp_id) is None
    assert await driver.sweep(db=db) == []
    outcome = await BidOrchestrator().run_stage(str(rfp_id))
    assert outcome.outcome is Outcome.IDLE and reason in outcome.reason
    assert await db.fetch_val("SELECT count(*) FROM jobs") == 0

    r = await client.post(f"/api/bids/{rfp_id}/advance")
    assert r.status_code == 409 and reason in r.json()["detail"]
    r = await client.put(f"/api/bids/{rfp_id}/autodrive", json={"enabled": True})
    assert r.status_code == 409


async def test_a_tender_closing_in_the_future_is_still_driven(db: Database):
    future = datetime(2099, 1, 1, tzinfo=UTC)
    rfp_id = await drivable_bid(db, closing_date=future)
    assert await driver.continue_driving(rfp_id) is not None


def test_the_suite_cannot_reach_the_real_network():
    with pytest.raises(AssertionError, match="real HTTP client"):
        asyncio.run(_open_real_client())


async def _open_real_client() -> None:
    fetcher = fetch_mod.PoliteFetcher()
    async with fetcher.download(OPEN_URL):
        pass


def test_the_recorded_header_matches_the_required_columns():
    from govbid.ingestion.feed import REQUIRED_COLUMNS

    header, _ = load("open_snapshot_A.csv")
    assert set(header) >= REQUIRED_COLUMNS and header == HEADER
    assert NOW.tzinfo is UTC
