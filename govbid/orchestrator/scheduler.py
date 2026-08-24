"""
APScheduler setup for GovBid AI background jobs.

Configures recurring tasks for opportunity ingestion, data refresh,
and approval queue polling.
"""

from __future__ import annotations

import logging
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler

logger = logging.getLogger(__name__)

_scheduler: AsyncIOScheduler | None = None


# ---------------------------------------------------------------------------
# Job functions (stubs)
# ---------------------------------------------------------------------------


async def ingest_new_opportunities() -> None:
    """Scan CanadaBuys and PSPC for new procurement opportunities."""
    logger.info("[scheduler] ingest_new_opportunities — scanning for new RFPs")
    try:
        from govbid.services.scraper_service import ingest_awards

        result = await ingest_awards(source="all", max_pages=10)
        logger.info(
            "[scheduler] Ingested %d awards (stored=%d, rejected=%d)",
            result.get("scraped", 0),
            result.get("stored", 0),
            result.get("rejected", 0),
        )
    except Exception:
        logger.exception("[scheduler] ingest_new_opportunities failed")


async def refresh_award_data() -> None:
    """Pull latest contract award data for benchmarking."""
    logger.info("[scheduler] refresh_award_data — refreshing award records")
    try:
        from govbid.services.scraper_service import ingest_awards

        result = await ingest_awards(source="all", max_pages=50)
        logger.info(
            "[scheduler] Award refresh complete: stored=%d",
            result.get("stored", 0),
        )
    except Exception:
        logger.exception("[scheduler] refresh_award_data failed")


async def refresh_benchmarks() -> None:
    """Recompute pricing benchmarks from award data."""
    logger.info("[scheduler] refresh_benchmarks — recomputing benchmarks")
    try:
        from govbid.tools.supabase_tools import execute_supabase_rpc

        result = await execute_supabase_rpc(
            {"function_name": "refresh_price_benchmarks", "params": {}}
        )
        logger.info("[scheduler] Benchmarks refreshed: %s", result)
    except Exception:
        logger.exception("[scheduler] refresh_benchmarks failed")


async def check_approvals() -> None:
    """Poll the approval_queue for newly approved items and resume bids.

    Runs every few seconds to keep HITL latency low.
    """
    try:
        from govbid.orchestrator.hitl import HITLManager

        hitl = HITLManager()
        approved = await hitl.poll_approvals()
        for item in approved:
            approval_id = item.get("id")
            if approval_id:
                await hitl.resume_after_approval(approval_id)
    except Exception:
        logger.exception("[scheduler] check_approvals failed")


# ---------------------------------------------------------------------------
# Scheduler lifecycle
# ---------------------------------------------------------------------------


def setup_scheduler() -> AsyncIOScheduler:
    """Create and configure the AsyncIOScheduler with all recurring jobs.

    Returns:
        The configured (but not yet started) scheduler instance.
    """
    global _scheduler
    scheduler = AsyncIOScheduler()

    # Ingest new opportunities every 6 hours
    scheduler.add_job(
        ingest_new_opportunities,
        "interval",
        hours=6,
        id="ingest_new_opportunities",
        name="Ingest new procurement opportunities",
        replace_existing=True,
    )

    # Refresh award data every Monday at 2 AM
    scheduler.add_job(
        refresh_award_data,
        "cron",
        day_of_week="mon",
        hour=2,
        id="refresh_award_data",
        name="Refresh contract award data",
        replace_existing=True,
    )

    # Refresh benchmarks every Monday at 4 AM
    scheduler.add_job(
        refresh_benchmarks,
        "cron",
        day_of_week="mon",
        hour=4,
        id="refresh_benchmarks",
        name="Refresh pricing benchmarks",
        replace_existing=True,
    )

    # Poll approval queue every 5 seconds
    scheduler.add_job(
        check_approvals,
        "interval",
        seconds=5,
        id="check_approvals",
        name="Poll HITL approval queue",
        replace_existing=True,
    )

    _scheduler = scheduler
    logger.info("Scheduler configured with %d jobs", len(scheduler.get_jobs()))
    return scheduler


def start_scheduler() -> AsyncIOScheduler:
    """Start the scheduler. Creates it first if not already set up.

    Returns:
        The running scheduler instance.
    """
    global _scheduler
    if _scheduler is None:
        _scheduler = setup_scheduler()
    if not _scheduler.running:
        _scheduler.start()
        logger.info("Scheduler started")
    return _scheduler


def stop_scheduler() -> None:
    """Shut down the scheduler gracefully if it is running."""
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        _scheduler.shutdown(wait=False)
        logger.info("Scheduler stopped")
    _scheduler = None
