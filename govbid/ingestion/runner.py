"""One entry point for "ingest the tenders now": used by the CLI, the scheduler and the API."""

from __future__ import annotations

from datetime import datetime

from govbid.config import Settings
from govbid.db import Database
from govbid.ingestion.fetch import PoliteFetcher
from govbid.ingestion.sync import ACTOR, RunSummary, reconcile_missing, run_feed


async def run_ingestion(
    *,
    feed: str = "open",
    reconcile: bool = True,
    trigger: str = "manual",
    requested_by: str = ACTOR,
    db: Database | None = None,
    fetcher: PoliteFetcher | None = None,
    now: datetime | None = None,
    settings: Settings | None = None,
) -> list[RunSummary]:
    """Fetch and apply ``feed``; after the open-tender snapshot, work out what became of tenders
    that disappeared from it. Returns one summary per feed run; failures are in the summaries."""
    if feed not in ("open", "new"):
        raise ValueError("feed must be 'open' or 'new'")
    summaries = [
        await run_feed(
            feed,
            db=db,
            fetcher=fetcher,
            trigger=trigger,
            requested_by=requested_by,
            now=now,
            settings=settings,
        )
    ]
    if reconcile and feed == "open" and summaries[0].status in ("succeeded", "unchanged"):
        summaries += await reconcile_missing(
            db=db,
            fetcher=fetcher,
            requested_by=requested_by,
            now=now,
            settings=settings,
            force=trigger != "schedule",
        )
    return summaries
