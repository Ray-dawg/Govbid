"""Record a handful of real CanadaBuys tender attachments, and the two robots.txt files, as test fixtures.

Run once by a developer; the output is committed and the tests never touch the network.

What this does, and why it is acceptable here but not as product behaviour:

* ``canadabuys.canada.ca/robots.txt`` says ``User-agent: *`` / ``Disallow: /`` for generic clients (the
  product's own downloader honours that and fetches nothing by default). This script is a one-time,
  explicitly requested fixture build: ``--yes-i-know-robots-disallows`` is required, it reads about a
  dozen public documents that the open-data feed itself links, at the polite 5 second pace, with the
  product's identifying User-Agent, and stops on the first error.
* Only files that are linked from the open-data tender notice feed are fetched. Nothing is fetched from
  SAP Ariba, MERX or any bid portal, and nothing from sscp2pspc.ssc-spc.gc.ca (whose robots.txt also
  disallows everything; only its robots.txt is recorded).

Usage: python scripts/build_document_fixtures.py --yes-i-know-robots-disallows
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from govbid.ingestion.fetch import PoliteFetcher

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "govbid" / "tests" / "fixtures"

# (tender reference in the recorded feed fixture, URL). Chosen small, and to cover every type.
DOCUMENTS = [
    (
        "PW-21-00968074",
        "https://canadabuys.canada.ca/documents/pub/att/2021/09/13/55e7a3b26a823b3ab99d48021c90242d/to_be_completed_by_suppliers.docx",
    ),
    (
        "cb-796-1092669",
        "https://canadabuys.canada.ca/sites/default/files/webform/tender_notice/114207/npp-w0114-26-0047-en_0.pdf",
    ),
    ("cb-914-58398477", None),  # filled from the feed fixture below (the 167 KB file)
    (
        "cb-724-73806409",
        "https://canadabuys.canada.ca/sites/default/files/webform/tender_notice/114871/cfi-1-en_1.pdf",
    ),
    (
        "cb-751-84109775",
        "https://canadabuys.canada.ca/sites/default/files/webform/tender_notice/113560/t2062-260013---rfp---english---final.pdf",
    ),
]
ROBOTS = {
    "canadabuys": "https://canadabuys.canada.ca/robots.txt",
    "sscp2pspc": "https://sscp2pspc.ssc-spc.gc.ca/robots.txt",
}


def _feed_urls(reference: str, ext: str | None = None) -> list[str]:
    import csv

    csv.field_size_limit(10**9)
    path = OUT / "canadabuys" / "open_snapshot_A.csv"
    with path.open(encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            if row["referenceNumber-numeroReference"] == reference:
                raw = row["attachment-piecesJointes-eng"]
                urls = [u.strip() for u in raw.split(",") if u.strip()]
                return [u for u in urls if ext is None or u.lower().endswith("." + ext)]
    raise SystemExit(f"{reference} is not in the feed fixture")


async def main(args: argparse.Namespace) -> None:
    if not args.yes_i_know_robots_disallows:
        raise SystemExit(__doc__)
    docs_dir = OUT / "documents"
    robots_dir = OUT / "robots"
    docs_dir.mkdir(parents=True, exist_ok=True)
    robots_dir.mkdir(parents=True, exist_ok=True)

    extra = {
        "cb-914-58398477": _feed_urls("cb-914-58398477")[1],
        "cb-990-11745680": _feed_urls("cb-990-11745680")[0],
        "cb-181-76348100": _feed_urls("cb-181-76348100", "xlsx")[0],
    }
    plan = [(ref, url or extra[ref]) for ref, url in DOCUMENTS]
    plan += [
        ("cb-990-11745680", extra["cb-990-11745680"]),
        ("cb-181-76348100", extra["cb-181-76348100"]),
    ]

    previous: dict[str, dict] = {}
    if (docs_dir / "MANIFEST.json").exists():
        old = json.loads((docs_dir / "MANIFEST.json").read_text(encoding="utf-8"))
        previous = {d["url"]: d for d in old["documents"]}

    manifest: dict[str, object] = {
        "retrieved": datetime.now(UTC).isoformat(),
        "note": "One-time fixture build; see scripts/build_document_fixtures.py for the robots.txt caveat.",
        "documents": [],
        "robots": {},
    }
    fetcher = PoliteFetcher(
        allowed_hosts=frozenset({"canadabuys.canada.ca", "sscp2pspc.ssc-spc.gc.ca"}),
        max_bytes=10 * 1024 * 1024,
        accept="*/*",
    )
    try:
        for name, url in ROBOTS.items():
            if (robots_dir / f"{name}.txt").exists():
                data = (robots_dir / f"{name}.txt").read_bytes()
                manifest["robots"][name] = {"url": url, "sha256": hashlib.sha256(data).hexdigest()}  # type: ignore[index]
                continue
            async with fetcher.download(url, allow_empty=True) as dl:
                data = dl.path.read_bytes() if dl.path else b""
            (robots_dir / f"{name}.txt").write_bytes(data)
            manifest["robots"][name] = {"url": url, "sha256": hashlib.sha256(data).hexdigest()}  # type: ignore[index]
        for ref, url in plan:
            if url in previous and (docs_dir / previous[url]["file"]).exists():
                manifest["documents"].append(previous[url])  # type: ignore[union-attr]
                continue  # already recorded: do not ask the site again
            async with fetcher.download(url) as dl:
                data = dl.path.read_bytes() if dl.path else b""
                http = dl.http
            sha = hashlib.sha256(data).hexdigest()
            ext = url.rsplit(".", 1)[-1].lower()
            (docs_dir / f"{sha[:16]}.{ext}").write_bytes(data)
            manifest["documents"].append(  # type: ignore[union-attr]
                {
                    "tender_reference": ref,
                    "url": url,
                    "file": f"{sha[:16]}.{ext}",
                    "bytes": len(data),
                    "sha256": sha,
                    "content_type": http.get("content_type"),
                }
            )
            print(f"{ref}  {len(data):>9}  {url.rsplit('/', 1)[-1]}")
    finally:
        await fetcher.aclose()
    (docs_dir / "MANIFEST.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--yes-i-know-robots-disallows", action="store_true")
    asyncio.run(main(parser.parse_args()))
