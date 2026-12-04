"""GET /health: a health check that can actually fail."""

from __future__ import annotations

import asyncio
import hmac
import logging
import time
from datetime import UTC, datetime

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from govbid.config import get_settings
from govbid.db import get_db
from govbid.observability import exposition, gauge, metrics

logger = logging.getLogger(__name__)
router = APIRouter()

_START_TIME = time.monotonic()
_VERSION = "0.1.0"
HEALTH_DATABASE_TIMEOUT_SECONDS = 3.0  # under the container probe's own 4-second timeout


@router.get("/health")
async def health_check():
    """Database reachability, pgvector, and migration state. 503 when the database is unusable."""
    from govbid.db.migrate import discover

    body: dict = {
        "version": _VERSION,
        "uptime_seconds": round(time.monotonic() - _START_TIME, 2),
        "timestamp": datetime.now(UTC).isoformat(),
        "database": False,
        "pgvector": False,
        "migrations_pending": None,
        # Whether the things a bid needs are set up. Reported, never tested by calling out: a health check that
        # spent money or reached a mail server would be a way to make the service do either on demand.
        "llm_configured": bool(get_settings().ANTHROPIC_API_KEY),
        "credential_key_configured": bool(get_settings().CREDENTIAL_ENCRYPTION_KEY.strip()),
    }

    async def probe() -> None:
        db = get_db()
        await db.fetch_val("SELECT 1")
        body["database"] = True
        body["pgvector"] = bool(
            await db.fetch_val("SELECT 1 FROM pg_extension WHERE extname = 'vector'")
        )
        applied = {
            r["version"] for r in await db.fetch_all("SELECT applied_migrations() AS version")
        }
        body["migrations_pending"] = sorted(
            m.version for m in discover() if m.version not in applied
        )

    try:
        # Bounded: with the database gone the connection pool waits for a connection for up to half a minute, and a
        # health check that hangs is a health check that does not answer. A database that does not answer in this
        # long is, for the purpose of "can this instance serve", down.
        await asyncio.wait_for(probe(), timeout=HEALTH_DATABASE_TIMEOUT_SECONDS)
    except Exception:
        logger.exception("health check failed")
        body["status"] = "unhealthy"
        return JSONResponse(status_code=503, content=body)

    ok = body["pgvector"] and not body["migrations_pending"]
    body["status"] = "healthy" if ok else "degraded"
    return JSONResponse(status_code=200 if ok else 503, content=body)


@router.get("/metrics")
async def prometheus_metrics(request: Request):
    """Counts and timings of the service in the Prometheus text format, for whoever holds METRICS_TOKEN.

    Never any business's content: request counts by route template, job and escalation counts, model tokens
    and cost, the platform's switches, how stale ingestion is. With no token configured it is not served at all.
    """
    token = get_settings().METRICS_TOKEN
    if not token:
        return JSONResponse(status_code=404, content={"detail": "Not Found"})
    presented = request.headers.get("authorization", "")
    if not hmac.compare_digest(presented.encode(), f"Bearer {token}".encode()):
        return JSONResponse(
            status_code=401,
            content={"detail": "Not authenticated"},
            headers={"WWW-Authenticate": "Bearer"},
        )
    return PlainTextResponse(
        metrics.render(await _service_gauges()),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


async def _service_gauges() -> str:
    from govbid.db.scope import platform_scope
    from govbid.safety.controls import day_start

    db = get_db()
    with platform_scope(actor="system:metrics"):
        health = await db.fetch_all("SELECT * FROM platform_health_by_tenant()")
        tenants = await db.fetch_all("SELECT status, count(*) AS n FROM tenants GROUP BY status")
        platform = await db.fetch_one(
            "SELECT kill_switch, unattended_release_enabled, whatsapp_enabled, daily_token_ceiling FROM platform_controls"
        )
        usage = await db.fetch_all("SELECT * FROM platform_usage_by_tenant(%s)", (day_start(),))
        ingestion = await db.fetch_val(
            "SELECT extract(epoch FROM max(finished_at)) FROM feed_runs WHERE status IN ('succeeded', 'unchanged')"
        )
        oldest = await db.fetch_val("SELECT platform_oldest_queued_job_seconds()")
    out = [
        exposition(
            "govbid_jobs", "gauge", "Jobs by state, over every business.",
            [({"status": k}, float(sum(r[f"{k}_jobs"] for r in health))) for k in ("queued", "running", "failed")],
        ),
        exposition("govbid_open_escalations", "gauge", "Items waiting for a person, over every business.",
                   [({}, float(sum(r["open_escalations"] for r in health)))]),
        exposition("govbid_oldest_queued_job_age_seconds", "gauge",
                   "How long the oldest runnable job has waited: it grows when no worker is taking jobs.",
                   [({}, float(oldest or 0))]),
        exposition("govbid_tenants", "gauge", "Businesses by status.",
                   [({"status": r["status"]}, float(r["n"])) for r in tenants]),
        exposition("govbid_platform_kill_switch", "gauge", "1 when the platform kill switch is on.",
                   [({}, 1.0 if (platform or {}).get("kill_switch", True) else 0.0)]),
        exposition("govbid_platform_unattended_release_enabled", "gauge", "1 when the platform allows release without a person.",
                   [({}, 1.0 if (platform or {}).get("unattended_release_enabled") else 0.0)]),
        exposition("govbid_platform_daily_token_ceiling", "gauge", "The platform's daily model-token ceiling (0 = nothing may be spent).",
                   [({}, float((platform or {}).get("daily_token_ceiling") or 0))]),
        exposition("govbid_llm_tokens_today", "gauge", "Model tokens used today, over every business.",
                   [({}, float(sum((r["input_tokens"] or 0) + (r["output_tokens"] or 0) for r in usage)))]),
        exposition("govbid_llm_cost_usd_today", "gauge", "Priced model cost today in USD, over every business.",
                   [({}, float(sum(r["cost_usd"] or 0 for r in usage)))]),
        exposition("govbid_llm_unpriced_calls_today", "gauge", "Model calls today with no price (their cost is not in the total).",
                   [({}, float(sum(1 for r in usage if r["unpriced"])))]),
        exposition("govbid_last_ingestion_success_timestamp_seconds", "gauge",
                   "When the tender feed last ran without failing (0 = never).", [({}, float(ingestion or 0))]),
        exposition("govbid_audit_chain_broken_tenants", "gauge",
                   "Businesses whose audit chain failed its last daily verification.",
                   [({}, gauge("govbid_audit_chain_broken_tenants"))]),
        exposition("govbid_audit_chain_checked_timestamp_seconds", "gauge",
                   "When the audit chains were last verified (0 = not yet since start-up).",
                   [({}, gauge("govbid_audit_chain_checked_timestamp_seconds"))]),
    ]  # fmt: skip
    return "".join(out)
