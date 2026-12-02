"""Phase 10 (W24): what an operator can see. Request IDs, structured logs, metrics, alert rules, a health check.

Counts and timings of the service, never any business's content: the tests plant a business's title and
confidential words and check they appear nowhere in the metrics.
"""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path

import httpx
import psycopg
import pytest
import yaml

from govbid.config import get_settings
from govbid.db import Database
from govbid.db.scope import tenant_scope
from govbid.main import JsonFormatter
from govbid.observability import accept_request_id, metrics, request_id_var

from .conftest import make_app, make_bid
from .tenancy_helpers import new_tenant, signed_in

TOKEN = "scrape-secret-value-for-tests"
ALERTS = Path(__file__).resolve().parents[2] / "ops" / "alerts.yml"


@pytest.fixture(autouse=True)
def fresh_request_counts():
    """The registry is process-wide, and every other test in the run makes requests too: count from nothing."""
    metrics.reset()


@pytest.fixture
def scraper(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("METRICS_TOKEN", TOKEN)
    get_settings.cache_clear()
    yield {"Authorization": f"Bearer {TOKEN}"}
    get_settings.cache_clear()


# ------------------------------------------------------------------------------ request ids and logs


def test_only_a_sane_caller_supplied_request_id_is_accepted():
    assert accept_request_id("abc12345-xyz.9_") == "abc12345-xyz.9_"
    for bad in (
        None,
        "",
        "short",
        "has space in it",
        "x" * 65,
        "line\nbreak-in-id",
        "<script>alert(1)</script>",
    ):
        assert accept_request_id(bad) is None


async def test_every_response_carries_a_request_id_and_a_good_one_from_the_caller_is_kept(
    anon_client: httpx.AsyncClient,
):
    a = await anon_client.get("/api/health")
    b = await anon_client.get("/api/health")
    assert (
        re.fullmatch(r"[0-9a-f]{32}", a.headers["x-request-id"])
        and a.headers["x-request-id"] != b.headers["x-request-id"]
    )
    kept = await anon_client.get(
        "/api/health", headers={"X-Request-ID": "trace-0001-from-the-proxy"}
    )
    assert kept.headers["x-request-id"] == "trace-0001-from-the-proxy"
    hostile = await anon_client.get(
        "/api/health", headers={"X-Request-ID": "bad id\nInjected: yes"}
    )
    assert "Injected" not in str(hostile.headers) and re.fullmatch(
        r"[0-9a-f]{32}", hostile.headers["x-request-id"]
    )
    refused = await anon_client.get("/api/bids")  # even a refused request has one
    assert refused.status_code == 401 and refused.headers["x-request-id"]


def test_a_log_line_is_one_valid_json_object_with_the_request_and_the_business_and_never_a_name():
    fmt = JsonFormatter()
    from govbid.db.scope import platform_scope

    record = logging.LogRecord(
        "govbid.x", logging.INFO, __file__, 1, 'said "quoted" things\nover two lines', None, None
    )
    token = request_id_var.set("req-123456789")
    try:
        plain = json.loads(fmt.format(record))
        assert plain["request_id"] == "req-123456789" and plain["message"].startswith(
            'said "quoted"'
        )
        assert "tenant_id" not in plain
        tid = "00000000-0000-4000-8000-0000000000aa"
        with tenant_scope(tid):
            line = json.loads(fmt.format(record))
        assert line["tenant_id"] == tid and set(line) == {
            "time",
            "level",
            "logger",
            "message",
            "request_id",
            "tenant_id",
        }
        with platform_scope():
            assert json.loads(fmt.format(record))["scope"] == "platform"
    finally:
        request_id_var.reset(token)
    boom = logging.LogRecord(
        "govbid.x", logging.ERROR, __file__, 1, "failed", None, (ValueError, ValueError("no"), None)
    )
    assert "exc" in json.loads(fmt.format(boom))


# ------------------------------------------------------------------------------ metrics


async def test_metrics_are_not_served_without_a_token_and_never_to_the_wrong_one(
    anon_client: httpx.AsyncClient, monkeypatch
):
    assert (
        await anon_client.get("/api/metrics")
    ).status_code == 404  # no token configured: not served at all
    monkeypatch.setenv("METRICS_TOKEN", TOKEN)
    get_settings.cache_clear()
    try:
        assert (await anon_client.get("/api/metrics")).status_code == 401
        assert (
            await anon_client.get("/api/metrics", headers={"Authorization": "Bearer nope"})
        ).status_code == 401
        assert (
            await anon_client.get("/api/metrics", headers={"Authorization": f"Bearer {TOKEN} "})
        ).status_code == 401
        ok = await anon_client.get("/api/metrics", headers={"Authorization": f"Bearer {TOKEN}"})
        assert ok.status_code == 200 and ok.headers["content-type"].startswith("text/plain")
    finally:
        get_settings.cache_clear()


async def test_metrics_count_requests_by_route_template_and_hold_nothing_of_any_business(
    anon_client: httpx.AsyncClient, scraper, db: Database
):
    t = await new_tenant("metered")
    with tenant_scope(t.id):
        bid = await make_bid(
            db, title="CONFIDENTIAL-METRIC-TITLE", solicitation_number="SOL-CONFIDENTIAL-9"
        )
    async with signed_in(t.email) as c:
        await c.get(f"/api/bids/{bid['id']}")
        await c.get(f"/api/bids/{bid['id']}")
        await c.get("/api/bids/00000000-0000-4000-8000-00000000dead")  # a miss
    text = (await anon_client.get("/api/metrics", headers=scraper)).text
    assert (
        'govbid_http_requests_total{method="GET",route="/api/bids/{bid_id}",status="200"} 2' in text
    )
    assert 'route="/api/bids/{bid_id}",status="404"' in text
    assert (
        str(bid["id"]) not in text and "CONFIDENTIAL" not in text and "owner@metered" not in text
    )  # templates, not paths
    assert "govbid_http_request_duration_seconds_bucket" in text and 'le="+Inf"' in text
    # every sample line is "name{labels} number": a scraper can read it
    for line in text.splitlines():
        if line and not line.startswith("#"):
            assert re.fullmatch(r'[a-z_]+(\{([a-z_]+="([^"\\]|\\.)*",?)*\})? [-+0-9.eE]+', line), (
                line
            )


async def test_the_service_gauges_say_what_the_platform_is_doing(
    anon_client: httpx.AsyncClient, scraper, db: Database
):
    await new_tenant("gauged")
    text = (await anon_client.get("/api/metrics", headers=scraper)).text
    for name in (
        "govbid_jobs", "govbid_open_escalations", "govbid_oldest_queued_job_age_seconds", "govbid_tenants",
        "govbid_platform_kill_switch", "govbid_platform_unattended_release_enabled",
        "govbid_platform_daily_token_ceiling", "govbid_llm_tokens_today", "govbid_llm_cost_usd_today",
        "govbid_llm_unpriced_calls_today", "govbid_last_ingestion_success_timestamp_seconds",
        "govbid_audit_chain_broken_tenants", "govbid_audit_chain_checked_timestamp_seconds",
    ):  # fmt: skip
        assert f"# TYPE {name} gauge" in text, name
    assert 'govbid_tenants{status="active"}' in text
    assert (
        "govbid_platform_kill_switch 0" in text
        and "govbid_platform_unattended_release_enabled 1" in text
    )  # the fixture's setting


async def test_a_waiting_job_makes_the_oldest_job_age_grow(
    anon_client: httpx.AsyncClient, scraper, db: Database
):
    t = await new_tenant("queued")
    with tenant_scope(t.id):
        bid = await make_bid(db)
        await db.execute(
            "INSERT INTO jobs (kind, rfp_id, status, requested_by, run_after) "
            "VALUES ('advance', %s, 'queued', 'test', now() - interval '20 minutes')",
            (bid["id"],),
        )
    text = (await anon_client.get("/api/metrics", headers=scraper)).text
    age = float(
        re.search(r"^govbid_oldest_queued_job_age_seconds ([0-9.e+]+)$", text, re.M).group(1)
    )
    assert 1100 < age < 1500  # about twenty minutes
    assert 'govbid_jobs{status="queued"} 1' in text


# ------------------------------------------------------------------------------ the daily audit check


async def test_the_daily_chain_check_counts_a_broken_chain_and_says_so_in_the_log(
    anon_client: httpx.AsyncClient, scraper, db: Database, caplog
):
    from govbid.orchestrator.scheduler import verify_audit_chains

    t = await new_tenant("tampered")
    await verify_audit_chains()
    assert (await anon_client.get("/api/metrics", headers=scraper)).text.count(
        "govbid_audit_chain_broken_tenants 0"
    ) == 1
    with psycopg.connect(db.owner_dsn, autocommit=True) as c:  # type: ignore[attr-defined]
        c.execute("ALTER TABLE audit_log DISABLE TRIGGER USER")
        c.execute(
            "UPDATE audit_log SET detail = '{\"rewritten\": true}'::jsonb WHERE tenant_id = %s",
            (t.id,),
        )
        c.execute("ALTER TABLE audit_log ENABLE TRIGGER USER")
    with caplog.at_level(logging.ERROR):
        await verify_audit_chains()
    assert any(
        "AUDIT CHAIN BROKEN" in r.getMessage() and str(t.id) in r.getMessage()
        for r in caplog.records
    )
    text = (await anon_client.get("/api/metrics", headers=scraper)).text
    assert "govbid_audit_chain_broken_tenants 1" in text
    checked = float(
        re.search(r"^govbid_audit_chain_checked_timestamp_seconds ([0-9.e+]+)$", text, re.M).group(
            1
        )
    )
    assert abs(checked - time.time()) < 60


# ------------------------------------------------------------------------------ alert rules


def exposed_names(text: str) -> set[str]:
    return set(re.findall(r"^# TYPE (govbid_[a-z_]+) ", text, re.M))


async def test_every_metric_an_alert_rule_watches_is_one_the_service_really_exposes(
    anon_client: httpx.AsyncClient, scraper, db: Database
):
    await anon_client.get("/api/health")  # so the request metrics exist
    exposed = exposed_names((await anon_client.get("/api/metrics", headers=scraper)).text)
    rules = [
        r for g in yaml.safe_load(ALERTS.read_text(encoding="utf-8"))["groups"] for r in g["rules"]
    ]
    assert len(rules) >= 10
    seen = set()
    for r in rules:
        assert (
            r["labels"]["severity"] in ("critical", "warning", "info")
            and r["annotations"]["summary"]
        ), r["alert"]
        for name in re.findall(r"govbid_[a-z_]+", r["expr"]):
            base = re.sub(r"_(bucket|sum|count)$", "", name)
            assert base in exposed or name in exposed, (
                f"{r['alert']} watches {name}, which the service does not expose"
            )
            seen.add(base)
    # the things that matter most are watched
    assert {
        "govbid_audit_chain_broken_tenants",
        "govbid_oldest_queued_job_age_seconds",
        "govbid_http_requests_total",
    } <= seen
    assert len({r["alert"] for r in rules}) == len(rules)  # no two rules with one name


# ------------------------------------------------------------------------------ health


async def test_the_health_check_reports_what_is_set_up_without_calling_out(
    anon_client: httpx.AsyncClient, db: Database
):
    r = await anon_client.get("/api/health")
    body = r.json()
    assert (
        r.status_code == 200
        and body["status"] == "healthy"
        and body["database"]
        and body["pgvector"]
    )
    assert isinstance(body["llm_configured"], bool) and isinstance(
        body["credential_key_configured"], bool
    )
    assert body["migrations_pending"] == []
    assert not any(k in body for k in ("ANTHROPIC_API_KEY", "key", "token", "password"))


async def test_the_health_check_fails_when_the_database_does(
    anon_client: httpx.AsyncClient, db: Database, monkeypatch
):
    async def boom(*a, **k):
        raise ConnectionError("database down")

    monkeypatch.setattr(db, "fetch_val", boom)
    r = await anon_client.get("/api/health")
    assert r.status_code == 503 and r.json()["status"] == "unhealthy"


def test_the_metrics_registry_keeps_a_histogram_that_adds_up():
    metrics.observe_request("GET", "/x/{id}", 200, 0.003)
    metrics.observe_request("GET", "/x/{id}", 200, 0.7)
    out = metrics.render()
    assert (
        'govbid_http_request_duration_seconds_bucket{method="GET",route="/x/{id}",le="0.005"} 1'
        in out
    )
    assert (
        'govbid_http_request_duration_seconds_bucket{method="GET",route="/x/{id}",le="1.0"} 2'
        in out
    )
    assert 'govbid_http_request_duration_seconds_count{method="GET",route="/x/{id}"} 2' in out
    assert make_app()  # (the app builds with the middleware in place)


def test_a_client_cannot_make_the_metrics_grow_without_limit():
    from govbid.observability import MAX_SERIES, Metrics

    m = Metrics()
    for i in range(50):
        m.observe_request(
            f"METHOD{i}", "/api/x", 200, 0.01
        )  # a method nobody defined, over and over
        m.observe_request("GET", "/api/x", 600 + i, 0.01)  # a status no server sends
    out = m.render()
    assert 'method="other"' in out and "METHOD1" not in out
    assert 'status="599"' in out and 'status="650"' not in out
    # and however many routes arrive, the registry stops at its cap and counts the rest together
    for i in range(MAX_SERIES + 500):
        m.observe_request("GET", f"/api/route/{i}", 200, 0.01)
    assert len(m._requests) <= MAX_SERIES + 1  # (+1: the one "overflow" series)
    assert 'route="overflow"' in m.render()
