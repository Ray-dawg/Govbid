"""Test support for the CanadaBuys feed: recorded files, row edits, and a stand-in for the host.

The fixtures under ``fixtures/canadabuys`` are rows the official open-data feed published
(``scripts/build_feed_fixtures.py`` keeps a varied subset, byte for byte). ``FeedHost`` stands in for
``canadabuys.canada.ca`` at the HTTP boundary only: it serves those bytes with real ETag,
Content-Length and Content-MD5 headers and honours ``If-None-Match``. Everything behind it (the
fetcher, the parser, the database) is the real code.

Tests that need a notice to *change* (an amendment, a cancellation) derive it from a real row by
editing named columns with :func:`edited`; those rows are derived, not recorded, and say so.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import io
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx

from govbid.config import get_settings
from govbid.documents.fetch import DocumentFetcher
from govbid.ingestion import feed as F
from govbid.ingestion import fetch as fetch_mod
from govbid.ingestion.fetch import PoliteFetcher

FIXTURES = Path(__file__).parent / "fixtures" / "canadabuys"

OPEN_URL = fetch_mod.OPEN_URL
NEW_URL = fetch_mod.NEW_URL
STATUS_URL = fetch_mod.status_feed_url(2026)
STATUS_URL_PREVIOUS = fetch_mod.status_feed_url(2025)

Row = dict[str, str]

# Short names for the columns tests edit.
COLUMNS = {
    "ref": F.COL_REFERENCE,
    "amendment": F.COL_AMENDMENT,
    "solicitation": F.COL_SOLICITATION,
    "title": F.COL_TITLE_EN,
    "title_fr": F.COL_TITLE_FR,
    "published": F.COL_PUBLISHED,
    "closing": F.COL_CLOSING,
    "amended_on": F.COL_AMENDMENT_DATE,
    "status": F.COL_STATUS,
    "category": F.COL_CATEGORY,
    "notice_type": F.COL_NOTICE_TYPE,
    "method": F.COL_METHOD,
    "entity": F.COL_ENTITY_EN,
    "notice_url": F.COL_NOTICE_URL,
    "attachments": F.COL_ATTACHMENTS,
    "description": F.COL_DESC_EN,
    "description_fr": F.COL_DESC_FR,
    "contact_email": "contactInfoEmail-informationsContactCourriel",
}


def load(name: str) -> tuple[list[str], list[Row]]:
    text = (FIXTURES / name).read_bytes().decode("utf-8-sig")
    reader = csv.reader(io.StringIO(text, newline=""))
    header = next(reader)
    return header, [dict(zip(header, r, strict=True)) for r in reader if r]


def serialize(header: list[str], rows: list[Row]) -> bytes:
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow([row[h] for h in header])
    return b"\xef\xbb\xbf" + buf.getvalue().encode("utf-8")


def edited(row: Row, **changes: str) -> Row:
    """A copy of ``row`` with named columns replaced (see ``COLUMNS`` for the short names)."""
    out = dict(row)
    for key, value in changes.items():
        out[COLUMNS.get(key, key)] = value
    return out


def ref(row: Row) -> str:
    return row[F.COL_REFERENCE]


class FeedHost:
    """A stand-in for canadabuys.canada.ca. Register files, then hand ``fetcher()`` to the code."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.requests: list[httpx.Request] = []
        self.script: dict[str, list[Callable[[httpx.Request], httpx.Response]]] = {}

    def serve(self, url: str, header: list[str], rows: list[Row]) -> bytes:
        data = serialize(header, rows)
        self.files[url] = data
        return data

    def serve_bytes(self, url: str, data: bytes) -> None:
        self.files[url] = data

    def before(self, url: str, *responders: Callable[[httpx.Request], httpx.Response]) -> None:
        """The next requests to ``url`` are answered by these, in order, before the file is."""
        self.script.setdefault(url, []).extend(responders)

    def count(self, url: str) -> int:
        return sum(1 for r in self.requests if str(r.url) == url)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if self.script.get(url):
            return self.script[url].pop(0)(request)
        data = self.files.get(url)
        if data is None:
            return httpx.Response(404)
        etag = '"' + hashlib.sha256(data).hexdigest()[:16] + '"'
        if request.headers.get("if-none-match") == etag:
            return httpx.Response(304, headers={"ETag": etag})
        return httpx.Response(
            200,
            content=data,
            headers={
                "ETag": etag,
                "Last-Modified": "Sat, 28 Nov 2026 11:20:21 GMT",
                "Content-Length": str(len(data)),
                "Content-MD5": base64.b64encode(hashlib.md5(data).digest()).decode(),  # noqa: S324
                "Content-Type": "application/octet-stream",
            },
        )

    def fetcher(self, **kwargs: Any) -> PoliteFetcher:
        self.sleeps: list[float] = []

        async def no_sleep(seconds: float) -> None:
            self.sleeps.append(seconds)

        client = httpx.AsyncClient(
            transport=httpx.MockTransport(self._handle), follow_redirects=False
        )
        sleep: Callable[[float], Awaitable[None]] = kwargs.pop("sleep", no_sleep)
        return PoliteFetcher(client=client, settings=get_settings(), sleep=sleep, **kwargs)

    def serve_text(self, url: str, text: str, *, status: int = 200) -> None:
        """A plain-text resource (a robots.txt) or an error status for ``url``."""
        if status != 200:
            # enough answers to outlast the fetcher's retries
            self.before(url, *[lambda _r, code=status: httpx.Response(code)] * 8)
            return
        self.files[url] = text.encode("utf-8")

    def document_fetcher(self, **kwargs: Any) -> Any:
        """A ``DocumentFetcher`` whose HTTP boundary is this host (robots.txt included)."""
        self.sleeps = []

        async def no_sleep(seconds: float) -> None:
            self.sleeps.append(seconds)

        client = httpx.AsyncClient(
            transport=httpx.MockTransport(self._handle), follow_redirects=False
        )
        sleep: Callable[[float], Awaitable[None]] = kwargs.pop("sleep", no_sleep)
        return DocumentFetcher(client=client, settings=get_settings(), sleep=sleep, **kwargs)
