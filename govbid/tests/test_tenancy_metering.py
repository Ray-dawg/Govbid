"""Phase 10: per-business usage metering that a bill can be made from.

The numbers are checked against the raw rows read as the table owner (so the report cannot agree with itself and
be wrong), the period is half-open so nothing is billed twice or skipped, a call with no price is flagged and
never counted as free, and a business can read only its own.
"""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import psycopg
import pytest

from govbid.db import Database
from govbid.db.scope import tenant_scope
from govbid.tenancy import metering

from .conftest import make_bid
from .tenancy_helpers import body, new_tenant, signed_in

T0 = datetime(2026, 3, 1, tzinfo=UTC)
T1 = datetime(2026, 4, 1, tzinfo=UTC)
T2 = datetime(2026, 5, 1, tzinfo=UTC)


def usage_row(
    conn,
    tenant,
    when,
    model="claude-x",
    tin=100,
    tout=50,
    cost: str | None = "0.0100",
    agent="writer",
):
    conn.execute(
        "INSERT INTO llm_usage (tenant_id, occurred_at, agent_name, model, input_tokens, output_tokens, cost_usd) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (tenant, when, agent, model, tin, tout, cost),
    )


@pytest.fixture
async def world(db: Database):
    a, b = (
        await new_tenant("meter-a", "Meter A Ltd."),
        await new_tenant("meter-b", '=HYPERLINK("x") Co'),
    )
    with psycopg.connect(db.owner_dsn, autocommit=True) as c:  # type: ignore[attr-defined]
        usage_row(c, a.id, T0, tin=100, tout=50, cost="0.0100")  # the very first instant: IN
        usage_row(
            c, a.id, T0 + timedelta(days=3), model="claude-y", tin=200, tout=80, cost="0.0300"
        )
        usage_row(c, a.id, T0 + timedelta(days=9), tin=10, tout=5, cost=None)  # no price
        usage_row(
            c, a.id, T1, tin=1000, tout=1000, cost="9.0000"
        )  # the very first instant of April: OUT of March
        usage_row(c, b.id, T0 + timedelta(days=1), tin=7, tout=3, cost="0.0020")
        usage_row(
            c, b.id, T0 - timedelta(seconds=1), tin=999, tout=999, cost="9.9999"
        )  # just before: OUT
    with tenant_scope(a.id):
        a.bid = await make_bid(db, title="A's CONFIDENTIAL TITLE")
    return a, b


def line(report, tenant):
    return next(b for b in report["businesses"] if b["tenant_id"] == str(tenant.id))


async def test_the_numbers_are_the_raw_rows_added_up_and_the_period_is_half_open(
    world, db: Database
):
    a, b = world
    r = await metering.platform_report(T0, T1)
    la, lb = line(r, a), line(r, b)
    assert (la["model_calls"], la["input_tokens"], la["output_tokens"]) == (3, 310, 135)
    assert Decimal(la["cost_usd"]) == Decimal("0.0400")  # the two priced calls
    assert (lb["model_calls"], lb["input_tokens"], lb["output_tokens"]) == (
        1,
        7,
        3,
    )  # the row a second early is out
    assert {m["model"]: m["calls"] for m in la["by_model"]} == {"claude-x": 2, "claude-y": 1}
    # read the raw rows independently, as the table owner
    with psycopg.connect(db.owner_dsn) as c:  # type: ignore[attr-defined]
        raw = c.execute(
            "SELECT count(*), sum(input_tokens), sum(output_tokens), sum(cost_usd) FROM llm_usage "
            "WHERE tenant_id = %s AND occurred_at >= %s AND occurred_at < %s",
            (a.id, T0, T1),
        ).fetchone()
    assert (la["model_calls"], la["input_tokens"], la["output_tokens"], Decimal(la["cost_usd"])) == (
        raw[0], raw[1], raw[2], raw[3],
    )  # fmt: skip


async def test_adjacent_periods_split_the_usage_exactly_with_nothing_twice_and_nothing_missed(
    world,
):
    a, _ = world
    whole = await metering.platform_report(T0 - timedelta(days=1), T2)
    march = await metering.platform_report(T0 - timedelta(days=1), T1)
    april = await metering.platform_report(T1, T2)
    for key in ("model_calls", "input_tokens", "output_tokens"):
        assert whole["totals"][key] == march["totals"][key] + april["totals"][key], key
    assert Decimal(whole["totals"]["cost_usd"]) == Decimal(march["totals"]["cost_usd"]) + Decimal(
        april["totals"]["cost_usd"]
    )
    assert line(april, a)["model_calls"] == 1  # the instant the month turned belongs to April


async def test_a_call_with_no_price_is_flagged_and_never_counted_as_free(world):
    a, b = world
    r = await metering.platform_report(T0, T1)
    la, lb = line(r, a), line(r, b)
    assert (
        la["unpriced_calls"] == 1 and la["complete"] is False
    )  # cost_usd is a floor, and the report says so
    assert lb["unpriced_calls"] == 0 and lb["complete"] is True
    assert r["totals"]["complete"] is False and r["totals"]["unpriced_calls"] == 1
    assert [m for m in la["by_model"] if m["model"] == "claude-x"][0]["unpriced_calls"] == 1


async def test_the_platform_report_is_exactly_the_sum_of_the_businesses_and_each_can_read_its_own(
    world, db
):
    a, b = world
    plat = await metering.platform_report(T0, T1)
    for key in ("model_calls", "input_tokens", "output_tokens", "unpriced_calls"):
        assert plat["totals"][key] == sum(x[key] for x in plat["businesses"])
    for t in (a, b):
        mine = await metering.tenant_report(t.id, T0, T1)
        assert mine["scope"] == "business" and len(mine["businesses"]) == 1
        theirs = line(plat, t)
        for key in (
            "model_calls",
            "input_tokens",
            "output_tokens",
            "cost_usd",
            "unpriced_calls",
            "complete",
        ):
            assert mine["businesses"][0][key] == theirs[key], (t.slug, key)


async def test_a_business_sees_only_its_own_usage_through_the_api(world):
    a, b = world
    async with signed_in(a.email) as c:
        r = body(
            await c.get("/api/tenant/usage", params={"start": "2026-03-01", "end": "2026-04-01"})
        )
        assert [x["tenant_id"] for x in r["businesses"]] == [str(a.id)]
        assert "Meter A" in r["businesses"][0]["name"] and "HYPERLINK" not in str(r)
        assert (
            await c.get(
                "/api/platform/metering", params={"start": "2026-03-01", "end": "2026-04-01"}
            )
        ).status_code in (401, 403, 404)
    async with signed_in(b.email) as c:
        r = body(
            await c.get("/api/tenant/usage", params={"start": "2026-03-01", "end": "2026-04-01"})
        )
        assert r["businesses"][0]["model_calls"] == 1


async def test_the_same_period_gives_the_same_fingerprint_and_any_change_changes_it(
    world, db: Database
):
    a, _ = world
    one = await metering.platform_report(T0, T1)
    two = await metering.platform_report(
        "2026-03-01", "2026-04-01"
    )  # the same period, written as dates
    assert one["report_sha256"] == two["report_sha256"] and one == two
    with psycopg.connect(db.owner_dsn, autocommit=True) as c:  # type: ignore[attr-defined]
        usage_row(c, a.id, T0 + timedelta(days=2), tin=1, tout=1, cost="0.0001")
    three = await metering.platform_report(T0, T1)
    assert three["report_sha256"] != one["report_sha256"]


async def test_the_report_holds_counts_and_sums_and_nothing_a_business_wrote(world):
    a, _ = world
    text = str(await metering.platform_report(T0, T1))
    assert "CONFIDENTIAL" not in text
    # activity is counted: A started one bid in this run's real time, which is not in March 2026
    now = datetime.now(UTC)
    r = await metering.platform_report(now - timedelta(days=1), now + timedelta(days=1))
    assert line(r, a)["bids_started"] == 1 and line(r, a)["active_users"] == 1
    assert "CONFIDENTIAL" not in str(r)


@pytest.mark.parametrize(
    ("start", "end", "why"),
    [
        ("2026-04-01", "2026-03-01", "end after"),
        ("2026-03-01", "2026-03-01", "end after"),
        ("2026-03-01T10:00:00", "2026-03-02", "no offset"),
        ("yesterday", "2026-03-02", "not a date"),
        ("2024-01-01", "2026-01-01", "longer than"),
    ],
)
async def test_a_period_that_cannot_be_billed_from_is_refused_in_words(start, end, why, world):
    with pytest.raises(metering.PeriodError, match=why):
        await metering.platform_report(start, end)
    async with signed_in("owner@meter-a.example.test") as c:
        r = await c.get("/api/tenant/usage", params={"start": start, "end": end})
        assert r.status_code == 422 and why in r.json()["detail"]


async def test_the_csv_has_one_row_per_business_and_cannot_run_a_formula(
    world, platform_client: httpx.AsyncClient
):
    a, b = world
    r = await platform_client.get(
        "/api/platform/metering",
        params={"start": "2026-03-01", "end": "2026-04-01", "format": "csv"},
    )
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert (
        "attachment" in r.headers["content-disposition"] and len(r.headers["x-report-sha256"]) == 64
    )
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert tuple(rows[0]) == metering.CSV_COLUMNS
    by = {x["tenant_id"]: x for x in rows}
    assert by[str(a.id)]["model_calls"] == "3" and by[str(a.id)]["complete"] == "False"
    assert by[str(b.id)]["name"].startswith(
        "'="
    )  # a spreadsheet shows text, it does not evaluate it
    assert by[str(a.id)]["period_start"].startswith("2026-03-01")
    j = body(
        await platform_client.get(
            "/api/platform/metering", params={"start": "2026-03-01", "end": "2026-04-01"}
        )
    )
    assert j["report_sha256"] == r.headers["x-report-sha256"]  # the same report either way


async def test_a_closed_business_is_still_reported_until_it_is_deleted(world, db: Database):
    a, _ = world
    from govbid.tenancy import lifecycle

    await lifecycle.terminate_tenant(a.id, by="staff:x", reason="left", export_confirmed_by="o")
    now = datetime.now(UTC)
    assert line(await metering.platform_report(now - timedelta(days=1), now + timedelta(days=1)), a)
