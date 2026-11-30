"""Polite, verified download of the official CanadaBuys open-data files.

What "polite" and "verified" mean here:
  * One host only. The feed URLs are constants (not settings) and every redirect must stay on
    https://canadabuys.canada.ca, so no configuration or response can steer the fetcher elsewhere.
  * A fixed pause between requests, an identifying User-Agent, conditional requests (``If-None-Match``
    / ``If-Modified-Since``) so an unchanged file costs a header, and retry with back-off that honours
    ``Retry-After``.
  * The download is streamed to a private temporary file under a size cap and checked against the
    server's own ``Content-Length`` and ``Content-MD5`` when it sends them. A file that does not match
    is a failure, never a feed: a truncated download must not look like "most tenders vanished".
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import os
import tempfile
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from govbid.config import Settings, get_settings

logger = logging.getLogger(__name__)

ALLOWED_HOST = "canadabuys.canada.ca"
_BASE = f"https://{ALLOWED_HOST}/opendata/pub/"

OPEN_URL = _BASE + "openTenderNotice-ouvertAvisAppelOffres.csv"
NEW_URL = _BASE + "newTenderNotice-nouvelAvisAppelOffres.csv"
FEED_URLS = {"open": OPEN_URL, "new": NEW_URL}

_MAX_REDIRECTS = 3
_MAX_RETRY_AFTER = 300.0
_RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})


def fiscal_year_start(day: date) -> int:
    """The federal fiscal year runs 1 April to 31 March; 2026-04-01..2027-03-31 is ``2026``."""
    return day.year if day.month >= 4 else day.year - 1


def status_feed_name(start_year: int) -> str:
    return f"status_{start_year}_{start_year + 1}"


def status_feed_url(start_year: int) -> str:
    """The per-fiscal-year file of Expired and Cancelled notices."""
    return f"{_BASE}{start_year}-{start_year + 1}-TenderNotice-AvisAppelOffres.csv"


class FetchError(Exception):
    """The file could not be obtained or did not verify. Nothing was applied."""


def _check_url(url: str, hosts: frozenset[str] = frozenset({ALLOWED_HOST})) -> None:
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in hosts or parts.port not in (None, 443):
        raise FetchError(
            f"refusing to fetch {url!r}: only https://{', '.join(sorted(hosts))} is allowed"
        )


@dataclass
class Download:
    """A verified file on disk (``path`` is ``None`` when the server said it is unchanged)."""

    url: str
    not_modified: bool
    path: Path | None
    http: dict[str, Any] = field(default_factory=dict)


class PoliteFetcher:
    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        settings: Settings | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
        retries: int = 3,
        allowed_hosts: frozenset[str] | None = None,
        max_bytes: int | None = None,
        accept: str = "text/csv, application/octet-stream;q=0.9",
    ) -> None:
        self._hosts = allowed_hosts or frozenset({ALLOWED_HOST})
        self._max_bytes = max_bytes
        self._accept = accept
        self._allow_empty = False
        self._settings = settings or get_settings()
        self._client = client
        self._owns_client = client is None
        self._sleep = sleep
        self._clock = clock
        self._retries = retries
        self._last_request: float | None = None
        self.requests_made = 0

    async def aclose(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self._settings.INGEST_TIMEOUT_SECONDS),
                follow_redirects=False,
            )
        return self._client

    async def _pace(self) -> None:
        """Wait so that two requests are never closer than the configured interval."""
        gap = self._settings.INGEST_MIN_REQUEST_INTERVAL_SECONDS
        if self._last_request is not None:
            wait = gap - (self._clock() - self._last_request)
            if wait > 0:
                await self._sleep(wait)
        self._last_request = self._clock()

    def _headers(self, etag: str | None, last_modified: str | None) -> dict[str, str]:
        headers = {
            "User-Agent": self._settings.INGEST_USER_AGENT,
            "Accept": self._accept,
            # No transfer compression: the byte count and MD5 the server reports are then exactly
            # the bytes we hash.
            "Accept-Encoding": "identity",
        }
        if etag:
            headers["If-None-Match"] = etag
        elif last_modified:
            headers["If-Modified-Since"] = last_modified
        return headers

    @asynccontextmanager
    async def download(
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        allow_empty: bool = False,
    ) -> AsyncIterator[Download]:
        """Fetch ``url`` into a private temporary file that is deleted on exit."""
        _check_url(url, self._hosts)
        self._allow_empty = allow_empty
        with tempfile.TemporaryDirectory(prefix="govbid-feed-") as tmp:
            result = await self._download(url, Path(tmp), etag, last_modified)
            yield result

    async def _download(
        self, url: str, workdir: Path, etag: str | None, last_modified: str | None
    ) -> Download:
        last_error = "no attempt was made"
        for attempt in range(self._retries + 1):
            if attempt:
                await self._sleep(min(5.0 * 2 ** (attempt - 1), 60.0))
            try:
                return await self._attempt(url, workdir, etag, last_modified)
            except _Retry as exc:
                last_error = str(exc)
                if exc.wait:
                    await self._sleep(min(exc.wait, _MAX_RETRY_AFTER))
                logger.warning(
                    "[ingest] %s (attempt %d of %d)", exc, attempt + 1, self._retries + 1
                )
            except httpx.TransportError as exc:
                last_error = f"network error: {type(exc).__name__}"
                logger.warning("[ingest] %s (attempt %d)", last_error, attempt + 1)
        raise FetchError(f"{url}: gave up after {self._retries + 1} attempts ({last_error})")

    async def _attempt(
        self, url: str, workdir: Path, etag: str | None, last_modified: str | None
    ) -> Download:
        current = url
        for _hop in range(_MAX_REDIRECTS + 1):
            _check_url(current, self._hosts)
            await self._pace()
            self.requests_made += 1
            request = self._http().build_request(
                "GET", current, headers=self._headers(etag, last_modified)
            )
            response = await self._http().send(request, stream=True)
            try:
                if response.status_code in (301, 302, 303, 307, 308):
                    location = response.headers.get("location")
                    if not location:
                        raise FetchError(f"{current}: redirect without a Location header")
                    current = urljoin(current, location)
                    continue
                if response.status_code == 304:
                    return Download(url, True, None, _http_meta(response))
                if response.status_code in _RETRY_STATUSES:
                    raise _Retry(f"{current}: HTTP {response.status_code}", _retry_after(response))
                if response.status_code != 200:
                    raise FetchError(f"{current}: HTTP {response.status_code}")
                return await self._save(response, url, workdir)
            finally:
                await response.aclose()
        raise FetchError(f"{url}: too many redirects")

    async def _save(self, response: httpx.Response, url: str, workdir: Path) -> Download:
        cap = self._max_bytes or self._settings.INGEST_MAX_BYTES
        declared = response.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > cap:
            raise FetchError(f"{url}: the file is {declared} bytes, over the {cap}-byte limit")

        sha = hashlib.sha256()
        md5 = hashlib.md5(usedforsecurity=False)
        size = 0
        fd, name = tempfile.mkstemp(
            dir=workdir, suffix=".csv"
        )  # created 0600; new name per attempt
        target = Path(name)
        with os.fdopen(fd, "wb") as out:
            # With ``Accept-Encoding: identity`` these are the wire bytes. If a server compresses anyway,
            # the Content-Length / Content-MD5 checks below fail and the download is refused.
            async for chunk in response.aiter_bytes():
                size += len(chunk)
                if size > cap:
                    raise FetchError(f"{url}: the download exceeded the {cap}-byte limit")
                sha.update(chunk)
                md5.update(chunk)
                out.write(chunk)

        if declared and declared.isdigit() and int(declared) != size:
            raise _Retry(f"{url}: got {size} bytes but Content-Length says {declared}", 0)
        want_md5 = response.headers.get("content-md5")
        if want_md5:
            got_md5 = base64.b64encode(md5.digest()).decode("ascii")
            if got_md5 != want_md5.strip():
                raise _Retry(f"{url}: the download does not match the server's Content-MD5", 0)
        if size == 0 and not self._allow_empty:
            raise FetchError(f"{url}: the server sent an empty file")

        meta = _http_meta(response)
        meta.update({"sha256": sha.hexdigest(), "bytes": size, "verified_md5": bool(want_md5)})
        return Download(url, False, target, meta)


class _Retry(Exception):
    def __init__(self, message: str, wait: float | None) -> None:
        super().__init__(message)
        self.wait = wait or 0.0


def _retry_after(response: httpx.Response) -> float:
    value = response.headers.get("retry-after", "")
    try:
        return max(0.0, float(value))
    except ValueError:
        return 0.0


def _http_meta(response: httpx.Response) -> dict[str, Any]:
    keep = (
        "etag",
        "last-modified",
        "content-md5",
        "content-length",
        "content-type",
        "content-disposition",
    )
    meta: dict[str, Any] = {k.replace("-", "_"): response.headers.get(k) for k in keep}
    meta["status_code"] = response.status_code
    return meta
