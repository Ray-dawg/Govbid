"""Command line: ``python -m govbid.documents prepare [--bid ID | --due N] [--force]`` and ``status``.

``prepare`` downloads (where robots.txt allows), reads and classifies tenders. It spends nothing and
sends nothing; the language-model stage runs only if ``CLASSIFY_LLM_ENABLED`` is on.
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from govbid.config import get_settings
from govbid.db import close_db, get_db, open_db
from govbid.documents.fetch import DocumentFetcher
from govbid.documents.prepare import due, prepare_tender


async def _main(args: argparse.Namespace) -> int:
    settings = get_settings()
    await open_db(settings.require_database_url())
    try:
        db = get_db()
        if args.command == "status":
            rows = await db.fetch_all(
                "SELECT c.label, c.autonomous_eligible, count(*) AS n "
                "FROM current_classifications c GROUP BY 1, 2 ORDER BY 1, 2"
            )
            for r in rows:
                print(f"{r['label']:<12} eligible={r['autonomous_eligible']!s:<5} {r['n']}")
            print("due:", len(await due(1000, db=db)))
            return 0
        ids = [args.bid] if args.bid else await due(args.due, db=db)
        fetcher = DocumentFetcher()
        try:
            for rid in ids:
                result = await prepare_tender(rid, db=db, fetcher=fetcher, force=args.force)
                print(
                    f"{result.rfp_id} {result.status:<7} {result.label or '-':<12} "
                    f"eligible={result.eligible} queue={result.queue_kind or '-'}  {result.note[:100]}"
                )
        finally:
            await fetcher.aclose()
        return 0
    finally:
        await close_db()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m govbid.documents")
    sub = parser.add_subparsers(dest="command", required=True)
    prep = sub.add_parser("prepare", help="download, read and classify tenders")
    prep.add_argument("--bid", help="one tender id")
    prep.add_argument("--due", type=int, default=10, help="how many due tenders (default 10)")
    prep.add_argument("--force", action="store_true", help="re-read documents already stored")
    sub.add_parser("status", help="classification counts and how many tenders are due")
    sys.exit(asyncio.run(_main(parser.parse_args())))


if __name__ == "__main__":
    main()
