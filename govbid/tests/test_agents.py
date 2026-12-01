"""Agent tests: the real BaseAgent loop against a scripted client and a real database."""

from __future__ import annotations

import datetime as dt
import json
import uuid
from typing import Any

import anthropic
import httpx
import psycopg
import pytest

from govbid.agents.base import BaseAgent
from govbid.agents.compliance import ComplianceAgent
from govbid.agents.copilot import CopilotAgent
from govbid.agents.ingestion import IngestionAgent
from govbid.agents.qualification import QualificationAgent
from govbid.config import ConfigError
from govbid.db import Database
from govbid.models.enums import AgentStatus
from govbid.repo import approvals
from govbid.tools.framework import ToolInputError

from .conftest import FakeAnthropic, make_bid, text_message, tool_use_message


def agent_with(script: list[Any], executors: dict[str, Any] | None = None, cls=BaseAgent, **kw):
    if cls is BaseAgent:
        agent = BaseAgent(name="copilot", tools=[], executor_map=executors or {})
    else:
        agent = cls(**kw)
    agent.client = FakeAnthropic(script)
    return agent


@pytest.fixture(autouse=True)
def _no_real_sleep(monkeypatch: pytest.MonkeyPatch):
    async def instant(_: float) -> None:
        return None

    monkeypatch.setattr("govbid.agents.base.asyncio.sleep", instant)


# ----------------------------------------------------------------------------- configuration


def test_agent_refuses_to_exist_without_llm_configuration():
    with pytest.raises(ConfigError, match="ANTHROPIC_API_KEY"):
        BaseAgent(name="copilot", tools=[], executor_map={})


def test_agent_refuses_to_exist_without_a_model_id(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    from govbid.config import get_settings

    get_settings.cache_clear()
    with pytest.raises(ConfigError, match="LLM_MODEL"):
        BaseAgent(name="copilot", tools=[], executor_map={})


def test_no_model_id_is_hard_coded_in_source():
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parents[1]
    offenders = [
        str(p.relative_to(root))
        for p in root.rglob("*.py")
        if "tests" not in p.parts
        and re.search(r"claude-(?:sonnet|opus|haiku|\d)", p.read_text("utf-8"))
    ]
    assert offenders == []


def test_prompt_is_loaded_and_missing_prompt_is_an_error(llm_env):
    agent = BaseAgent(name="copilot", tools=[], executor_map={})
    assert "CopilotAgent" in agent.system_prompt
    with pytest.raises(FileNotFoundError):
        BaseAgent(name="no_such_agent", tools=[], executor_map={})


# ----------------------------------------------------------------------------- the loop


async def test_simple_turn_returns_output_and_writes_audit_row(llm_env, db: Database):
    bid = await make_bid(db)
    agent = agent_with([text_message("Done.", tokens=150)])
    result = await agent.run(str(bid["id"]), {})
    assert result.status == AgentStatus.SUCCESS and result.output == "Done."
    assert result.tokens_used == 150
    call = agent.client.messages.calls[0]
    assert call["model"] == "test-model-id"  # from configuration, never hard-coded
    row = await db.fetch_one("SELECT * FROM agent_logs WHERE action = 'agent_run'")
    assert (row["agent_name"], row["status"], row["token_count"]) == ("copilot", "completed", 150)
    assert row["rfp_id"] == bid["id"] and row["duration_ms"] >= 0


async def test_tool_use_round_trip_with_non_json_native_results(llm_env, db: Database):
    seen: list[dict] = []

    async def lookup(args: dict) -> dict:
        seen.append(args)
        return {"id": uuid.uuid4(), "at": dt.datetime.now(dt.UTC), "n": 3}

    agent = agent_with(
        [tool_use_message("lookup", {"q": "x"}), text_message("Result after tool call.")],
        {"lookup": lookup},
    )
    result = await agent.run("", {})
    assert result.status == AgentStatus.SUCCESS and result.iterations == 1
    assert seen == [{"q": "x"}]
    sent = agent.client.messages.calls[1]["messages"][-1]["content"][0]
    assert sent["type"] == "tool_result" and json.loads(sent["content"])["n"] == 3


async def test_unknown_tool_is_reported_to_the_model(llm_env, db: Database):
    agent = agent_with([tool_use_message("nonexistent"), text_message("ok")])
    result = await agent.run("", {})
    sent = agent.client.messages.calls[1]["messages"][-1]["content"][0]["content"]
    assert result.status == AgentStatus.SUCCESS and "not available" in sent


async def test_infrastructure_failure_in_a_tool_aborts_the_run(llm_env, db: Database):
    """Fail closed: a failed read/write is never shown to the model as something to work around."""

    async def broken(_: dict) -> dict:
        raise RuntimeError("DB down")

    agent = agent_with(
        [tool_use_message("t"), text_message("carrying on regardless")], {"t": broken}
    )
    result = await agent.run("", {})
    assert result.status == AgentStatus.ERROR and "DB down" in " ".join(result.errors)
    assert len(agent.client.messages.calls) == 1  # no second model call after the failure
    row = await db.fetch_one(
        "SELECT detail FROM audit_log WHERE event_type = 'tool_call' AND detail->>'phase' = 'failed'"
    )
    assert "DB down" in row["detail"]["error"]


async def test_invalid_tool_input_is_reported_back_so_the_model_can_correct_it(
    llm_env, db: Database
):
    async def picky(_: dict) -> dict:
        raise ToolInputError("limit must be <= 50")

    agent = agent_with([tool_use_message("t"), text_message("fixed it")], {"t": picky})
    result = await agent.run("", {})
    sent = agent.client.messages.calls[1]["messages"][-1]["content"][0]["content"]
    assert result.status == AgentStatus.SUCCESS and "limit must be <= 50" in sent


async def test_transient_api_errors_are_retried(llm_env, db: Database):
    req = httpx.Request("POST", "https://api.example.invalid")
    flaky = anthropic.APIConnectionError(request=req)
    agent = agent_with([flaky, flaky, text_message("finally")])
    result = await agent.run("", {})
    assert result.status == AgentStatus.SUCCESS and result.output == "finally"
    assert len(agent.client.messages.calls) == 3


async def test_exhausted_retries_become_an_error_result_and_a_failed_audit_row(
    llm_env, db: Database
):
    req = httpx.Request("POST", "https://api.example.invalid")
    agent = agent_with([anthropic.APIConnectionError(request=req)] * 3)
    result = await agent.run("", {})
    assert result.status == AgentStatus.ERROR
    row = await db.fetch_one("SELECT * FROM agent_logs WHERE action = 'agent_run'")
    assert row["status"] == "failed" and row["error_message"]


async def test_non_retryable_api_error_fails_immediately(llm_env, db: Database):
    resp = httpx.Response(400, request=httpx.Request("POST", "https://x.invalid"))
    bad = anthropic.BadRequestError("nope", response=resp, body=None)
    agent = agent_with([bad, text_message("never reached")])
    result = await agent.run("", {})
    assert result.status == AgentStatus.ERROR and len(agent.client.messages.calls) == 1


async def test_audit_failure_is_not_silent(llm_env, db: Database, owner_db: Database):
    """A run that cannot be audited must not look like it succeeded."""
    await owner_db.execute("DROP TABLE agent_logs CASCADE")
    agent = agent_with([text_message("hi")])
    with pytest.raises(psycopg.errors.UndefinedTable):
        await agent.run("", {})


async def test_loop_stops_at_the_iteration_ceiling(llm_env, db: Database):
    calls: list[int] = []

    async def t(_: dict) -> dict:
        calls.append(1)
        return {"ok": True}

    agent = agent_with([tool_use_message("t", tool_id=f"id{i}") for i in range(30)], {"t": t})
    await agent.run("", {})
    assert len(calls) == 10


# Phase 1 closed the two known defects that used to be strict xfails here.


async def test_iteration_ceiling_is_an_error(llm_env, db: Database):
    async def t(_: dict) -> dict:
        return {}

    agent = agent_with([tool_use_message("t", tool_id=f"id{i}") for i in range(30)], {"t": t})
    result = await agent.run("", {})
    assert result.status == AgentStatus.ERROR and "ceiling" in " ".join(result.errors)


async def test_truncated_response_is_an_error(llm_env, db: Database):
    msg = text_message("half a sentence and")
    msg.stop_reason = "max_tokens"
    assert (await agent_with([msg]).run("", {})).status == AgentStatus.ERROR


@pytest.mark.parametrize("reason", ["refusal", "pause_turn", "max_tokens", None, "banana"])
async def test_any_abnormal_stop_reason_is_an_error(llm_env, db: Database, reason):
    msg = text_message("some text")
    msg.stop_reason = reason
    result = await agent_with([msg]).run("", {})
    assert result.status == AgentStatus.ERROR and "stop_reason" in " ".join(result.errors)


def test_build_input_formats_context(llm_env):
    agent = BaseAgent(name="copilot", tools=[], executor_map={})
    out = agent._build_input("rfp-1", {"note": "hello", "data": {"a": 1}, "items": [1, 2]})
    assert "RFP ID: rfp-1" in out and "note: hello" in out and '"a": 1' in out


# ----------------------------------------------------------------------------- specific agents


def test_ingestion_agent_tool_sets(llm_env):
    names = set(IngestionAgent().executor_map)
    assert {"pdf_extract", "pdf_chunk", "embed_text", "find_rfp_by_solicitation"} <= names


def test_ingestion_input_includes_pdf_or_url(llm_env):
    a = IngestionAgent()
    assert "pdf_base64: QUJD" in a._build_input("r", {"pdf_base64": "QUJD"})
    assert "scrape_url: http://x" in a._build_input("r", {"scrape_url": "http://x"})


def test_copilot_input_formats_history_and_message(llm_env):
    out = CopilotAgent()._build_input(
        "r1", {"message": "status?", "history": [{"role": "user", "content": "hi"}]}
    )
    assert "[user]: hi" in out and "User message: status?" in out and "Active RFP ID: r1" in out


QUAL = {"go_decision": True, "score": 78.5, "risk_flags": ["tight"], "rationale": "fits"}


async def test_qualification_result_comes_only_from_submit_result(llm_env, db: Database):
    bid = await make_bid(db)
    agent = agent_with([tool_use_message("submit_result", QUAL)], cls=QualificationAgent)
    result = await agent.run(str(bid["id"]), {})
    assert result.status == AgentStatus.SUCCESS
    assert result.go_decision is True and result.score == 78.5 and result.risk_flags == ["tight"]
    assert len(agent.client.messages.calls) == 1  # accepted -> the run is over
    assert "submit_result" in {t["name"] for t in agent.client.messages.calls[0]["tools"]}
    # agents no longer touch approvals; the orchestrator requests the gate from this result
    assert await approvals.list_pending(db=db) == []


async def test_invalid_submission_is_sent_back_for_correction_then_accepted(llm_env, db: Database):
    bad = {**QUAL, "score": 180}
    agent = agent_with(
        [
            tool_use_message("submit_result", bad),
            tool_use_message("submit_result", QUAL, tool_id="b"),
        ],
        cls=QualificationAgent,
    )
    result = await agent.run("", {})
    assert result.status == AgentStatus.SUCCESS and result.score == 78.5
    first_reply = agent.client.messages.calls[1]["messages"][2]["content"][0]["content"]
    assert "submit_result rejected" in first_reply and "score" in first_reply


async def test_unparseable_qualification_is_an_error_not_a_no_go(llm_env, db: Database):
    """Fail closed: prose, malformed or absent structured output stops the run. It is neither
    converted into a 'no-go' nor queued for approval."""
    bid = await make_bid(db)
    result = await agent_with([text_message("I think maybe?")], cls=QualificationAgent).run(
        str(bid["id"]), {}
    )
    assert result.status == AgentStatus.ERROR and "submit_result" in " ".join(result.errors)
    assert await approvals.list_pending(db=db) == []


async def test_qualification_prose_json_is_not_accepted(llm_env, db: Database):
    reply = "```json\n" + json.dumps(QUAL) + "\n```"
    result = await agent_with([text_message(reply)], cls=QualificationAgent).run("", {})
    assert result.status == AgentStatus.ERROR


async def test_injection_or_missing_facts_can_never_yield_a_go(llm_env, db: Database):
    for flag in ({"injection_suspected": True}, {"needs_input": ["clearance level"]}):
        result = await agent_with(
            [tool_use_message("submit_result", {**QUAL, **flag})], cls=QualificationAgent
        ).run("", {})
        assert result.status == AgentStatus.SUCCESS and result.go_decision is False


COMPLIANCE_OK = {"mandatory_met": 4, "mandatory_total": 4, "findings": [], "summary": "all met"}


async def test_compliance_pass_is_derived_from_validated_fields(llm_env, db: Database):
    bid = await make_bid(db)
    result = await agent_with(
        [tool_use_message("submit_result", COMPLIANCE_OK)], cls=ComplianceAgent
    ).run(str(bid["id"]), {})
    assert result.status == AgentStatus.SUCCESS and result.passed is True
    assert result.data["passed"] is True and result.mandatory_total == 4


async def test_compliance_with_open_findings_cannot_pass(llm_env, db: Database):
    report = {
        "mandatory_met": 3,
        "mandatory_total": 4,
        "findings": [{"requirement_id": "M4", "status": "not_met", "notes": "missing"}],
        "summary": "gap",
    }
    result = await agent_with([tool_use_message("submit_result", report)], cls=ComplianceAgent).run(
        "", {}
    )
    assert result.passed is False and len(result.findings) == 1


@pytest.mark.parametrize(
    "tweak",
    [
        {"mandatory_total": 0, "mandatory_met": 0},  # nothing to be compliant with is not a pass
        {"needs_input": ["insurance certificate"]},
        {"injection_suspected": True},
        {"findings": [{"requirement_id": "M1", "status": "partial"}]},
    ],
)
async def test_compliance_never_passes_on_weak_evidence(llm_env, db: Database, tweak):
    result = await agent_with(
        [tool_use_message("submit_result", {**COMPLIANCE_OK, **tweak})], cls=ComplianceAgent
    ).run("", {})
    assert result.status == AgentStatus.SUCCESS and result.passed is False


async def test_inconsistent_compliance_numbers_are_rejected(llm_env, db: Database):
    bad = {**COMPLIANCE_OK, "mandatory_met": 9}
    agent = agent_with(
        [tool_use_message("submit_result", bad), text_message("giving up")], cls=ComplianceAgent
    )
    result = await agent.run("", {})
    assert result.status == AgentStatus.ERROR and result.passed is False


async def test_prose_wrapped_compliance_json_must_not_pass(llm_env, db: Database):
    """Was a strict xfail (compliance failed OPEN on prose-wrapped JSON). Now an error."""
    bid = await make_bid(db)
    reply = 'Here is my review:\n{"passed": false, "findings": [{"requirement_id": "M1", "status": "not_met"}]}'
    result = await agent_with([text_message(reply)], cls=ComplianceAgent).run(str(bid["id"]), {})
    assert result.passed is not True and result.status == AgentStatus.ERROR


async def test_unparseable_compliance_output_is_an_error_not_a_pass(llm_env, db: Database):
    for reply in ("Looks fine to me!", "{}", '{"passed": true}', "[]"):
        result = await agent_with([text_message(reply)], cls=ComplianceAgent).run("", {})
        assert result.status == AgentStatus.ERROR and result.passed is False, reply


def test_copilot_has_no_write_tools(llm_env):
    """Was a strict xfail. The copilot is read-only IN CODE: every tool it holds is a read tool."""
    from govbid.tools.catalog import CATALOG

    agent = CopilotAgent()
    assert agent.executor_map and set(agent.executor_map) <= set(CATALOG)
    assert {CATALOG[n].access for n in agent.executor_map} == {"read"}
    assert set(agent.tool_access.values()) == {"read"}
    assert agent.output_model is None
