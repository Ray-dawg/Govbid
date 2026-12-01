"""Kill switch, global dry-run, unattended value cap, token/spend budgets, outbound chokepoint."""

from __future__ import annotations

import datetime as dt
from typing import Any

import httpx
import pytest

from govbid.agents.base import BaseAgent
from govbid.config import get_settings
from govbid.db import Database
from govbid.models.enums import AgentStatus
from govbid.orchestrator.engine import BidOrchestrator
from govbid.orchestrator.hitl import HITLManager
from govbid.repo import approvals
from govbid.safety import controls
from govbid.services import outbound

from .conftest import FakeAnthropic, make_bid, text_message, tool_use_message


def agent_with(script: list[Any], executors: dict[str, Any] | None = None) -> BaseAgent:
    agent = BaseAgent(name="copilot", tools=[], executor_map=executors or {})
    agent.client = FakeAnthropic(script)
    return agent


async def set_controls(db: Database, **changes: Any) -> None:
    await controls.update_controls(changes, updated_by="test", db=db)


# ----------------------------------------------------------------------------- shipped defaults


@pytest.mark.default_controls
async def test_shipped_defaults_are_the_restrictive_ones(db: Database):
    c = await controls.get_controls(db=db)
    assert c.kill_switch is False
    assert c.dry_run is True  # nothing real happens until an operator turns this off
    assert c.unattended_value_cap == 0  # owner default: no unattended action at all
    assert c.autonomous_channels == ()  # owner default: no autonomous channels
    assert (c.daily_token_budget, c.per_bid_token_budget) == (0, 0)
    assert (c.daily_spend_budget_usd, c.per_bid_spend_budget_usd) == (0, 0)


@pytest.mark.default_controls
async def test_with_default_budgets_no_model_call_is_ever_made(llm_env, db: Database):
    agent = agent_with([text_message("should never be requested")])
    result = await agent.run("", {})
    assert result.status == AgentStatus.ERROR and "BudgetExceeded" in " ".join(result.errors)
    assert agent.client.messages.calls == []  # fail closed BEFORE spending anything


# ----------------------------------------------------------------------------- kill switch


async def test_kill_switch_stops_a_run_before_any_model_call(llm_env, db: Database):
    await set_controls(db, kill_switch=True)
    agent = agent_with([text_message("nope")])
    result = await agent.run("", {})
    assert result.status == AgentStatus.ERROR and "KillSwitchEngaged" in " ".join(result.errors)
    assert agent.client.messages.calls == []


async def test_kill_switch_pulled_mid_run_stops_the_next_step(llm_env, db: Database):
    ran: list[str] = []

    async def pull_the_switch(_: dict) -> dict:
        ran.append("first")
        await set_controls(db, kill_switch=True)
        return {}

    async def second(_: dict) -> dict:
        ran.append("second")
        return {}

    agent = agent_with(
        [tool_use_message("a"), tool_use_message("b", tool_id="b"), text_message("done")],
        {"a": pull_the_switch, "b": second},
    )
    result = await agent.run("", {})
    assert result.status == AgentStatus.ERROR and ran == ["first"]
    assert len(agent.client.messages.calls) == 1  # the follow-up model call was refused


async def test_kill_switch_stops_the_orchestrator_and_the_approval_applier(db: Database):
    bid = await make_bid(db)
    aid, _ = await approvals.request(
        rfp_id=bid["id"], checkpoint_type="qualification", requested_by="t", context={},
        stage_from="discovered", stage_to="qualified", db=db,
    )  # fmt: skip
    digest = (await approvals.get(aid, db=db))["artifact_hash"]
    await approvals.decide(aid, status="approved", decided_by="ray", artifact_hash=digest, db=db)

    await set_controls(db, kill_switch=True)
    result = await BidOrchestrator().advance_bid(bid["id"])
    assert result.status == AgentStatus.ERROR and "kill switch" in " ".join(result.errors)
    assert await HITLManager(db).apply_next_approved() is None
    assert (await approvals.get(aid, db=db))["applied_at"] is None  # not consumed

    await set_controls(db, kill_switch=False)
    assert (await HITLManager(db).apply_next_approved())["advanced"] is True


async def test_kill_switch_halts_scheduled_jobs_that_reach_outside(db: Database, monkeypatch):
    from govbid.orchestrator import scheduler

    called: list[str] = []

    async def boom(**_: Any) -> dict:
        called.append("scraped")
        return {}

    from govbid.db.scope import platform_scope

    async def platform_switch(on: bool) -> None:
        with (
            platform_scope()
        ):  # scraping public award pages is the PLATFORM's work: its switch stops it
            await db.execute("UPDATE platform_controls SET kill_switch = %s", (on,))

    monkeypatch.setattr("govbid.services.scraper_service.ingest_awards", boom)
    await set_controls(
        db, kill_switch=True
    )  # a business's own switch does not stop the platform...
    await platform_switch(True)
    await scheduler.ingest_awards_recent()
    await scheduler.refresh_award_data()
    assert called == []
    await platform_switch(False)  # ...and with the platform's off, the job runs
    await scheduler.ingest_awards_recent()
    assert called == ["scraped"]


async def test_a_missing_controls_row_counts_as_the_kill_switch(db: Database, owner_db: Database):
    async with owner_db.transaction() as conn:
        await conn.execute(
            "ALTER TABLE system_controls DISABLE TRIGGER trg_system_controls_no_delete"
        )
        await conn.execute("DELETE FROM system_controls")
    with pytest.raises(controls.KillSwitchEngaged):
        await controls.get_controls(db=db)


async def test_controls_row_is_a_protected_singleton(db: Database, tenant_one):
    """One controls row PER TENANT: it cannot be deleted, duplicated, or written for another tenant."""
    import uuid

    import psycopg

    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        await db.execute("DELETE FROM system_controls")
    with pytest.raises(psycopg.errors.UniqueViolation):
        await db.execute("INSERT INTO system_controls (tenant_id) VALUES (%s)", (tenant_one.id,))
    with pytest.raises(
        psycopg.errors.InsufficientPrivilege
    ):  # another business's row: refused by row security
        await db.execute("INSERT INTO system_controls (tenant_id) VALUES (%s)", (uuid.uuid4(),))


# ----------------------------------------------------------------------------- budgets


async def test_daily_token_budget_stops_the_run_between_calls(llm_env, db: Database):
    await set_controls(db, daily_token_budget=100)

    async def t(_: dict) -> dict:
        return {}

    first = tool_use_message("t")
    first.usage.input_tokens, first.usage.output_tokens = 90, 60  # 150 > 100 once recorded
    agent = agent_with([first, text_message("never")], {"t": t})
    result = await agent.run("", {})
    assert result.status == AgentStatus.ERROR and "daily token budget" in " ".join(result.errors)
    assert len(agent.client.messages.calls) == 1
    assert await db.fetch_val("SELECT sum(input_tokens + output_tokens) FROM llm_usage") == 150


async def test_per_bid_budget_is_isolated_per_bid(llm_env, db: Database):
    await set_controls(db, per_bid_token_budget=50)
    a, b = await make_bid(db), await make_bid(db)
    spend = text_message("x", tokens=80)
    spend.stop_reason = "end_turn"
    assert (await agent_with([spend]).run(str(a["id"]), {})).status == AgentStatus.SUCCESS
    blocked = agent_with([text_message("x")])
    assert (await blocked.run(str(a["id"]), {})).status == AgentStatus.ERROR
    assert blocked.client.messages.calls == []
    assert (
        await agent_with([text_message("x", tokens=10)]).run(str(b["id"]), {})
    ).status == AgentStatus.SUCCESS


async def test_every_model_call_lands_in_the_usage_ledger_and_the_audit_log(llm_env, db: Database):
    bid = await make_bid(db)
    await agent_with([text_message("hi", tokens=30)]).run(str(bid["id"]), {})
    row = await db.fetch_one("SELECT * FROM llm_usage")
    assert (row["agent_name"], row["model"], row["input_tokens"], row["output_tokens"]) == (
        "copilot", "test-model-id", 15, 15,
    )  # fmt: skip
    assert row["rfp_id"] == bid["id"] and row["cost_usd"] is None  # no prices configured
    ev = await db.fetch_one("SELECT * FROM audit_log WHERE event_type = 'llm_call'")
    assert ev["actor"] == "agent:copilot" and ev["detail"]["stop_reason"] == "end_turn"


async def test_spend_budget_needs_prices_and_is_enforced_when_priced(
    llm_env, db: Database, monkeypatch: pytest.MonkeyPatch
):
    await set_controls(db, daily_spend_budget_usd=1.0)
    refused = agent_with([text_message("x")])
    r = await refused.run("", {})
    assert r.status == AgentStatus.ERROR and "not configured" in " ".join(
        r.errors
    )  # cannot measure

    monkeypatch.setenv("LLM_INPUT_USD_PER_MTOK", "1000000")  # $1 per token: absurd on purpose
    monkeypatch.setenv("LLM_OUTPUT_USD_PER_MTOK", "1000000")
    get_settings.cache_clear()
    first = agent_with([text_message("x", tokens=2)])  # 1 in + 1 out = $2
    assert (await first.run("", {})).status == AgentStatus.SUCCESS
    again = agent_with([text_message("y")])
    r = await again.run("", {})
    assert r.status == AgentStatus.ERROR and "daily spend budget" in " ".join(r.errors)
    assert again.client.messages.calls == []


async def test_yesterdays_usage_does_not_count_toward_todays_budget(llm_env, db: Database):
    await set_controls(db, daily_token_budget=100)
    yesterday = dt.datetime.now(dt.UTC) - dt.timedelta(days=2)
    await db.execute(
        "INSERT INTO llm_usage (occurred_at, agent_name, model, input_tokens, output_tokens) "
        "VALUES (%s, 'copilot', 'm', 5000, 5000)",
        (yesterday,),
    )
    assert (await controls.usage_today(db=db))["tokens"] == 0
    assert (
        await agent_with([text_message("ok", tokens=10)]).run("", {})
    ).status == AgentStatus.SUCCESS


# ----------------------------------------------------------------------------- dry-run and value cap


async def test_unattended_action_is_allowed_only_when_everything_lines_up(db: Database):
    c = await controls.get_controls(db=db)
    assert (
        controls.unattended_allowed(c, "email", 1000) is False
    )  # defaults: dry-run, cap 0, no channel

    await set_controls(
        db, dry_run=False, autonomous_channels=["email"], unattended_value_cap=50_000
    )
    c = await controls.get_controls(db=db)
    assert controls.unattended_allowed(c, "email", 50_000) is True  # at the cap
    assert controls.unattended_allowed(c, "email", 50_000.01) is False  # over the cap
    assert controls.unattended_allowed(c, "email", None) is False  # unknown value is never "under"
    assert controls.unattended_allowed(c, "ariba", 10) is False  # channel not enabled
    for off in (
        {"dry_run": True},
        {"kill_switch": True},
        {"unattended_value_cap": 0},
        {"autonomous_channels": []},
    ):
        await set_controls(db, **off)
        assert controls.unattended_allowed(await controls.get_controls(db=db), "email", 10) is False
        await set_controls(
            db,
            dry_run=False,
            kill_switch=False,
            unattended_value_cap=50_000,
            autonomous_channels=["email"],
        )


async def test_assert_live_allowed_refuses_in_dry_run_and_when_killed(db: Database):
    with pytest.raises(controls.DryRunActive):
        controls.assert_live_allowed(await controls.get_controls(db=db), "send")
    await set_controls(db, dry_run=False)
    controls.assert_live_allowed(await controls.get_controls(db=db), "send")
    await set_controls(db, kill_switch=True)
    with pytest.raises(controls.KillSwitchEngaged):
        controls.assert_live_allowed(await controls.get_controls(db=db), "send")


async def test_outbound_whatsapp_in_dry_run_sends_nothing_and_is_audited(db: Database, monkeypatch):
    sent: list[str] = []

    async def fake_send(**kw: Any) -> dict:
        sent.append(kw["text"])
        return {}

    monkeypatch.setattr("govbid.services.whatsapp_service.send_text_message", fake_send)
    out = await outbound.send_whatsapp_text("15551234567", "hello operator")
    assert out == {"sent": False, "dry_run": True} and sent == []
    ev = await db.fetch_one("SELECT * FROM audit_log WHERE event_type = 'outbound'")
    assert ev["detail"]["would_send"] is True and ev["detail"]["to"] == "…4567"
    assert "15551234567" not in str(ev["detail"])  # the number itself is not stored


async def test_outbound_whatsapp_when_live_audits_first_then_sends(db: Database, monkeypatch):
    sent: list[dict] = []

    async def fake_send(**kw: Any) -> dict:
        sent.append(kw)
        return {}

    monkeypatch.setattr("govbid.services.whatsapp_service.send_text_message", fake_send)
    await set_controls(db, dry_run=False)
    assert (await outbound.send_whatsapp_text("15551234567", "hi"))["sent"] is True
    assert sent[0]["to"] == "15551234567" and sent[0]["text"] == "hi"
    assert await db.fetch_val("SELECT count(*) FROM audit_log WHERE event_type = 'outbound'") == 1

    await set_controls(db, kill_switch=True)
    with pytest.raises(controls.KillSwitchEngaged):
        await outbound.send_whatsapp_text("15551234567", "again")
    assert len(sent) == 1


async def test_a_failed_audit_write_prevents_the_send(
    db: Database, owner_db: Database, monkeypatch
):
    sent: list[Any] = []

    async def fake_send(**kw: Any) -> dict:
        sent.append(kw)
        return {}

    monkeypatch.setattr("govbid.services.whatsapp_service.send_text_message", fake_send)
    await set_controls(db, dry_run=False)
    await owner_db.execute("DROP TABLE audit_log CASCADE")
    with pytest.raises(Exception, match="audit_log"):
        await outbound.send_whatsapp_text("15551234567", "hi")
    assert sent == []


# ----------------------------------------------------------------------------- the admin API


async def test_controls_api_roundtrip_is_audited_by_the_database(
    client: httpx.AsyncClient, db: Database
):
    r = await client.get("/api/controls")
    assert r.status_code == 200 and r.json()["controls"]["dry_run"] is True

    r = await client.put("/api/controls", json={"kill_switch": True, "daily_token_budget": 123})
    assert r.status_code == 200 and r.json()["controls"]["kill_switch"] is True
    assert r.json()["controls"]["updated_by"] == "user:operator@example.test"
    ev = await db.fetch_all(
        "SELECT * FROM audit_log WHERE event_type = 'control_change' ORDER BY seq"
    )
    last = ev[-1]
    assert last["actor"] == "user:operator@example.test"
    assert (
        last["detail"]["old"]["kill_switch"] is False
        and last["detail"]["new"]["kill_switch"] is True
    )


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"kill_switch": "yes"},
        {"daily_token_budget": -1},
        {"unattended_value_cap": -5},
        {"nonsense": True},
        {"updated_by": "someone-else"},
        {"autonomous_channels": [""]},
    ],
)
async def test_controls_api_rejects_invalid_changes(client: httpx.AsyncClient, body):
    assert (await client.put("/api/controls", json=body)).status_code == 422


async def test_update_controls_validates_types_strictly(db: Database):
    with pytest.raises(ValueError):
        await controls.update_controls({"kill_switch": 1}, updated_by="t", db=db)
    with pytest.raises(ValueError):
        await controls.update_controls({"daily_token_budget": True}, updated_by="t", db=db)
    with pytest.raises(ValueError):
        await controls.update_controls({"singleton": False}, updated_by="t", db=db)
    with pytest.raises(ValueError):
        await controls.update_controls({}, updated_by="t", db=db)
