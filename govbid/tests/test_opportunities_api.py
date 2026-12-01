"""Phase 9: the opportunities list the web app is built on.

One query returns each tender with how it must be submitted, the hard-stop verdict and whether it is waiting
on a person, plus the total, so a list of hundreds is cheap and can be filtered and searched.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from govbid.bidding.service import evaluate_bid
from govbid.db import Database
from govbid.models.enums import PipelineStage
from govbid.orchestrator.hitl import HITLManager
from govbid.repo import escalations

from .conftest import force_stage, make_bid, make_biddable
from .submission_helpers import classify

pytestmark = pytest.mark.asyncio


async def tender(db: Database, title: str, *, hours: float = 200, **kw):
    bid = await make_bid(
        db, title=title, closing_date=datetime.now(UTC) + timedelta(hours=hours), **kw
    )
    await make_biddable(db, bid["id"])
    return bid


async def get(client, **params):
    r = await client.get("/api/opportunities", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def titles(body) -> list[str]:
    return [o["title"] for o in body["opportunities"]]


async def test_it_needs_a_session(anon_client):
    assert (await anon_client.get("/api/opportunities")).status_code == 401


async def test_each_tender_comes_with_how_it_must_be_submitted_and_the_verdict(
    db: Database, client
):
    a = await tender(db, "Direct one")
    await classify(db, a["id"], label="DIRECT")
    b = await tender(db, "Portal one")
    await classify(db, b["id"], label="ARIBA", emails=())
    await evaluate_bid(db, b["id"])
    body = await get(client)
    by = {o["title"]: o for o in body["opportunities"]}
    assert (
        by["Direct one"]["classification"] == "DIRECT"
        and by["Direct one"]["autonomous_eligible"] is True
    )
    assert (
        by["Portal one"]["classification"] == "ARIBA"
        and by["Portal one"]["autonomous_eligible"] is False
    )
    assert by["Portal one"]["decision"] in ("NEEDS_INPUT", "NO_BID", "PROCEED")
    assert body["total"] == 2 and body["limit"] == 50 and body["offset"] == 0
    assert {
        "stage",
        "closing_date",
        "estimated_value",
        "open_items",
        "pending_approval",
        "autodrive",
    } <= set(by["Direct one"])


async def test_a_tender_nobody_has_classified_still_appears(db: Database, client):
    await tender(db, "Unclassified")
    [o] = (await get(client))["opportunities"]
    assert o["classification"] is None and o["decision"] is None and o["open_items"] == 0


async def test_filters_by_stage_label_and_verdict(db: Database, client):
    a = await tender(db, "A")
    b = await tender(db, "B")
    await classify(db, a["id"], label="DIRECT")
    await classify(db, b["id"], label="OTHER", emails=())
    await force_stage(db, b["id"], "drafting")
    assert titles(await get(client, label="DIRECT")) == ["A"]
    assert titles(await get(client, stage="drafting")) == ["B"]
    assert titles(await get(client, stage="submitted")) == []
    await evaluate_bid(db, a["id"])
    [only] = (
        await get(
            client, verdict=(await get(client, label="DIRECT"))["opportunities"][0]["decision"]
        )
    )["opportunities"]
    assert only["title"] == "A"


async def test_bad_filter_values_are_refused_not_ignored(db: Database, client):
    for params in (
        {"label": "EMAIL"},
        {"verdict": "MAYBE"},
        {"sort": "random"},
        {"stage": "nowhere"},
    ):
        assert (await client.get("/api/opportunities", params=params)).status_code == 422


async def test_search_matches_title_number_and_department_and_treats_wildcards_as_letters(
    db: Database, client
):
    await tender(db, "Cloud hosting", department="Health Canada", solicitation_number="HC-77")
    await tender(db, "100% organic catering", solicitation_number="X_1")
    await tender(db, "Plain", solicitation_number="XA1")
    assert titles(await get(client, q="cloud")) == ["Cloud hosting"]
    assert titles(await get(client, q="health")) == ["Cloud hosting"]
    assert titles(await get(client, q="hc-77")) == ["Cloud hosting"]
    assert titles(await get(client, q="100%")) == ["100% organic catering"]  # % is not "anything"
    assert titles(await get(client, q="x_1")) == [
        "100% organic catering"
    ]  # nor is _ ("XA1" must not match)
    assert (await get(client, q="'; DROP TABLE rfps; --"))["total"] == 0
    assert (await get(client))["total"] == 3  # and the table is intact


async def test_needs_you_finds_bids_with_an_open_item_or_a_pending_approval(db: Database, client):
    quiet = await tender(db, "Quiet")
    stuck = await tender(db, "Stuck")
    waiting = await tender(db, "Waiting")
    async with db.transaction() as conn:
        await escalations.raise_escalation(
            conn, rfp_id=stuck["id"], kind=escalations.HARD_STOP, reason="x", raised_by="t"
        )
    await HITLManager(db).request_approval(
        str(waiting["id"]), "qualification", "Q", {}, stage_from=PipelineStage.DISCOVERED,
        stage_to=PipelineStage.QUALIFIED,
    )  # fmt: skip
    assert quiet["id"]
    body = await get(client, needs_you=True, sort="newest")
    assert sorted(titles(body)) == ["Stuck", "Waiting"]
    by = {o["title"]: o for o in body["opportunities"]}
    assert by["Stuck"]["open_items"] == 1 and by["Waiting"]["pending_approval"] == "qualification"


async def test_closed_tenders_are_hidden_unless_asked_for(db: Database, client):
    gone = await tender(db, "Cancelled")
    await tender(db, "Open")
    await db.execute("UPDATE rfps SET status = 'cancelled' WHERE id = %s", (gone["id"],))
    assert titles(await get(client)) == ["Open"]
    assert sorted(titles(await get(client, open_only=False))) == ["Cancelled", "Open"]


async def test_sorting_and_paging_are_stable_and_report_the_total(db: Database, client):
    for i, hours in enumerate((300, 100, 200, 400, 50)):
        await tender(db, f"T{i}", hours=hours, estimated_value=1000 * (i + 1))
    assert titles(await get(client)) == ["T4", "T1", "T2", "T0", "T3"]  # soonest closing first
    assert titles(await get(client, sort="value"))[0] == "T4"  # largest value first
    page1 = await get(client, limit=2, offset=0)
    page2 = await get(client, limit=2, offset=2)
    page3 = await get(client, limit=2, offset=4)
    assert (page1["total"], page2["total"], page3["total"]) == (5, 5, 5)
    assert titles(page1) + titles(page2) + titles(page3) == ["T4", "T1", "T2", "T0", "T3"]
    assert (await client.get("/api/opportunities", params={"limit": 500})).status_code == 422
    assert (await client.get("/api/opportunities", params={"offset": -1})).status_code == 422


async def test_the_bid_detail_says_whether_autodrive_is_on_and_what_the_scope_is(
    db: Database, client
):
    bid = await tender(db, "Detail")
    d = (await client.get(f"/api/bids/{bid['id']}")).json()["bid"]
    assert d["autodrive"] is False and d["scope_status"] == "in_scope"
    assert "notice_type" in d
