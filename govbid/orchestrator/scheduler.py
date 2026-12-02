"""
APScheduler jobs for GovBid.

In-process scheduler for periodic jobs. Stage driving and applying approvals are NOT here: they
belong to the durable job queue and its worker (``govbid.orchestrator.worker``). Open-tender
ingestion (Phase 3) runs here when ``INGEST_ENABLED`` is set; the historical awards jobs remain.
"""

from __future__ import annotations

import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler

logger = logging.getLogger(__name__)

_scheduler: AsyncIOScheduler | None = None


async def _halted() -> bool:
    """True when the PLATFORM kill switch is engaged: platform jobs (ingestion, reading tenders) that reach
    outside the system do not run. A tenant's own kill switch halts that tenant's work, not the platform's."""
    from govbid.db import get_db
    from govbid.db.scope import platform_scope

    with platform_scope(actor="system:scheduler"):
        row = await get_db().fetch_one("SELECT kill_switch FROM platform_controls WHERE singleton")
    if row is None or row["kill_switch"]:
        logger.warning("[scheduler] skipped: the platform kill switch is engaged")
        return True
    return False


async def ingest_open_tenders() -> None:
    """Read the CanadaBuys open-tender feed. Skipped while the kill switch is on."""
    if await _halted():
        return
    try:
        from govbid.ingestion.fetch import PoliteFetcher
        from govbid.ingestion.runner import run_ingestion

        fetcher = PoliteFetcher()
        try:
            summaries = await run_ingestion(feed="open", trigger="schedule", fetcher=fetcher)
        finally:
            await fetcher.aclose()
        for s in summaries:
            logger.info(
                "[scheduler] tenders %s: %s %s", s.feed, s.status, s.counts or s.error or ""
            )
    except Exception:
        logger.exception("[scheduler] ingest_open_tenders failed")


async def prepare_tenders() -> None:
    """Download, read and classify a few tenders that need it. Skipped while the kill switch is on."""
    if await _halted():
        return
    try:
        from govbid.config import get_settings
        from govbid.documents.fetch import DocumentFetcher
        from govbid.documents.prepare import prepare_due

        fetcher = DocumentFetcher()
        try:
            results = await prepare_due(limit=get_settings().PREPARE_BATCH_SIZE, fetcher=fetcher)
        finally:
            await fetcher.aclose()
        for r in results:
            logger.info("[scheduler] prepared %s: %s %s", r.rfp_id, r.status, r.label or r.note)
    except Exception:
        logger.exception("[scheduler] prepare_tenders failed")


async def ingest_awards_recent() -> None:
    """Scrape recent contract AWARDS (historical intelligence), not open tenders."""
    if await _halted():
        return
    try:
        from govbid.db.scope import platform_scope
        from govbid.services.scraper_service import ingest_awards

        with platform_scope(actor="system:scheduler"):
            result = await ingest_awards(source="all", max_pages=10)
        logger.info(
            "[scheduler] awards: scraped=%d stored=%d rejected=%d errors=%d",
            result.get("scraped", 0),
            result.get("stored", 0),
            result.get("rejected", 0),
            len(result.get("errors", [])),
        )
    except Exception:
        logger.exception("[scheduler] ingest_awards_recent failed")


async def refresh_award_data() -> None:
    """Deeper weekly awards refresh."""
    if await _halted():
        return
    try:
        from govbid.db.scope import platform_scope
        from govbid.services.scraper_service import ingest_awards

        with platform_scope(actor="system:scheduler"):
            result = await ingest_awards(source="all", max_pages=50)
        logger.info("[scheduler] awards refresh: stored=%d", result.get("stored", 0))
    except Exception:
        logger.exception("[scheduler] refresh_award_data failed")


async def refresh_benchmarks() -> None:
    """Recompute the price_benchmarks materialized view (public award data, platform work)."""
    try:
        from govbid.db import get_db
        from govbid.db.scope import platform_scope

        with platform_scope(actor="system:scheduler"):
            await get_db().execute("SELECT refresh_price_benchmarks()")
        logger.info("[scheduler] price benchmarks refreshed")
    except Exception:
        logger.exception("[scheduler] refresh_benchmarks failed")


async def delete_closed_businesses() -> None:
    """Delete, for good, every closed business whose retention period has ended. Not stopped by the kill
    switch: it sends and spends nothing, and a retention promise is kept either way."""
    try:
        from govbid.tenancy import lifecycle

        done = await lifecycle.delete_due()
        if done:
            logger.warning("[scheduler] deleted %d closed business(es)", len(done))
    except Exception:
        logger.exception("[scheduler] delete_closed_businesses failed")


async def verify_audit_chains() -> None:
    """Check every business's audit chain and the platform's. A broken one is logged as an error, counted in the
    metrics (govbid_audit_chain_broken_tenants) and raised as an alert: someone changed history."""
    import time

    from govbid.observability import set_gauge

    try:
        from govbid.db import get_db
        from govbid.db.scope import platform_scope

        db = get_db()
        broken: list[str] = []
        with platform_scope(actor="system:scheduler"):
            for r in await db.fetch_all("SELECT id FROM tenants WHERE status <> 'deleted'"):
                if await db.fetch_all("SELECT * FROM platform_verify_tenant_audit(%s)", (r["id"],)):
                    broken.append(str(r["id"]))
            platform_bad = await db.fetch_all("SELECT * FROM platform_audit_verify()")
        set_gauge(
            "govbid_audit_chain_broken_tenants", float(len(broken) + (1 if platform_bad else 0))
        )
        set_gauge("govbid_audit_chain_checked_timestamp_seconds", time.time())
        for tid in broken:
            logger.error("AUDIT CHAIN BROKEN for business %s", tid)
        if platform_bad:
            logger.error("AUDIT CHAIN BROKEN for the platform's own log: %s", platform_bad[0])
    except Exception:
        logger.exception("[scheduler] verify_audit_chains failed")


def setup_scheduler() -> AsyncIOScheduler:
    global _scheduler
    from govbid.config import get_settings

    scheduler = AsyncIOScheduler()
    if get_settings().PREPARE_ENABLED:
        scheduler.add_job(
            prepare_tenders,
            "interval",
            minutes=get_settings().PREPARE_INTERVAL_MINUTES,
            id="prepare_tenders",
            name="Prepare tenders: documents and classification",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
    if get_settings().INGEST_ENABLED:
        scheduler.add_job(
            ingest_open_tenders,
            "interval",
            minutes=get_settings().INGEST_INTERVAL_MINUTES,
            id="ingest_open_tenders",
            name="Ingest CanadaBuys open tenders",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
    if get_settings().AWARDS_SCRAPE_ENABLED:
        scheduler.add_job(
            ingest_awards_recent,
            "interval",
            hours=6,
            id="ingest_awards_recent",
            name="Ingest recent contract awards",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.add_job(
            refresh_award_data,
            "cron",
            day_of_week="mon",
            hour=2,
            id="refresh_award_data",
            name="Refresh contract award data",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
    scheduler.add_job(
        refresh_benchmarks,
        "cron",
        day_of_week="mon",
        hour=4,
        id="refresh_benchmarks",
        name="Refresh pricing benchmarks",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        verify_audit_chains,
        "cron",
        hour=4,
        minute=15,
        id="verify_audit_chains",
        name="Verify every audit chain",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        delete_closed_businesses,
        "cron",
        hour=3,
        minute=30,
        id="delete_closed_businesses",
        name="Delete closed businesses whose retention period has ended",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    _scheduler = scheduler
    logger.info("Scheduler configured with %d jobs", len(scheduler.get_jobs()))
    return scheduler


def start_scheduler() -> AsyncIOScheduler:
    global _scheduler
    if _scheduler is None:
        _scheduler = setup_scheduler()
    if not _scheduler.running:
        _scheduler.start()
        logger.info("Scheduler started")
    return _scheduler


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        _scheduler.shutdown(wait=False)
        logger.info("Scheduler stopped")
    _scheduler = None
