"""``python -m govbid.ingestion run [--feed open|new] [--no-reconcile]`` / ``status``."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from govbid.config import get_settings


async def _run(args: argparse.Namespace) -> int:
    from govbid.db import close_db, get_db, open_db
    from govbid.ingestion.fetch import PoliteFetcher
    from govbid.ingestion.runner import run_ingestion
    from govbid.main import configure_logging

    configure_logging()
    settings = get_settings()
    await open_db(settings.require_database_url(), min_size=1, max_size=4)
    try:
        if args.command == "status":
            rows = await get_db().fetch_all(
                "SELECT feed, status, trigger, started_at, finished_at, counts, error "
                "FROM feed_runs ORDER BY started_at DESC LIMIT %s",
                (args.limit,),
            )
            print(json.dumps(rows, indent=2, default=str))
            return 0
        fetcher = PoliteFetcher(settings=settings)
        try:
            summaries = await run_ingestion(
                feed=args.feed,
                reconcile=not args.no_reconcile,
                trigger="cli",
                requested_by="cli",
                fetcher=fetcher,
            )
        finally:
            await fetcher.aclose()
        for s in summaries:
            print(
                json.dumps(
                    {"feed": s.feed, "status": s.status, "counts": s.counts, "error": s.error}
                )
            )
        return 1 if any(s.status == "failed" for s in summaries) else 0
    finally:
        await close_db()


def main() -> None:  # pragma: no cover - process entry point
    parser = argparse.ArgumentParser(prog="python -m govbid.ingestion")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="fetch the CanadaBuys open-tender feed and apply it")
    run.add_argument("--feed", choices=["open", "new"], default="open")
    run.add_argument(
        "--no-reconcile", action="store_true", help="skip the cancelled/expired lookup"
    )
    status = sub.add_parser("status", help="show recent feed runs")
    status.add_argument("--limit", type=int, default=10)
    sys.exit(asyncio.run(_run(parser.parse_args())))


if __name__ == "__main__":  # pragma: no cover
    main()
