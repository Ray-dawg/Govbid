"""
APScheduler jobs for GovBid.

Interim (Phase 0): in-process scheduler. Phase 2 replaces automatic stage driving and the
approval poller with a durable Postgres job queue; Phase 3 replaces the awards job with the
open-tender feed ingestion.
"""

from __future__ import annotations

import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler

logger = logging.getLogger(__name__)

_scheduler: AsyncIOScheduler | None = None


async def _halted() -> bool:
    """True when the kill switch is engaged: jobs that reach outside the system do not run."""
    from govbid.safety import controls

    try:
        await controls.assert_running()
        return False
    except controls.ControlsError as exc:
        logger.warning("[scheduler] skipped: %s", exc)
        return True


async def ingest_awards_recent() -> None:
    """Scrape recent contract AWARDS (historical intelligence), not open tenders."""
    if await _halted():
        return
    try:
        from govbid.services.scraper_service import ingest_awards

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
        from govbid.services.scraper_service import ingest_awards

        result = await ingest_awards(source="all", max_pages=50)
        logger.info("[scheduler] awards refresh: stored=%d", result.get("stored", 0))
    except Exception:
        logger.exception("[scheduler] refresh_award_data failed")


async def refresh_benchmarks() -> None:
    """Recompute the price_benchmarks materialized view."""
    try:
        from govbid.db import get_db

        await get_db().execute("SELECT refresh_price_benchmarks()")
        logger.info("[scheduler] price benchmarks refreshed")
    except Exception:
        logger.exception("[scheduler] refresh_benchmarks failed")


async def check_approvals() -> None:
    """Apply decided approvals to their bids."""
    try:
        from govbid.orchestrator.hitl import HITLManager

        applied = await HITLManager().apply_all_approved()
        if applied:
            logger.info("[scheduler] applied %d approval(s)", applied)
    except Exception:
        logger.exception("[scheduler] check_approvals failed")


def setup_scheduler() -> AsyncIOScheduler:
    global _scheduler
    scheduler = AsyncIOScheduler()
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
        check_approvals,
        "interval",
        seconds=5,
        id="check_approvals",
        name="Apply decided approvals",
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
