"""Download of tender attachments: two fixed hosts, robots.txt honoured, everything verified.

What this refuses, and says so instead of guessing:

  * **Any host that is not on the fixed list.** The notice's own portal (SAP Ariba, MERX, ...) is a
    third party: its documents are never fetched, whatever the URL is, and no login is ever attempted.
  * **Anything robots.txt disallows for this client.** At the time of writing both listed hosts
    publish ``User-agent: *`` / ``Disallow: /``, so by default nothing is fetched automatically and
    each document is recorded as *blocked* with the rule that blocked it. ``robots.txt`` that cannot
    be read (server error, network error) also blocks: not knowing is not permission. A missing file
    (404) means no restrictions, as RFC 9309 says.
  * **``DOCUMENT_FETCH_IGNORE_ROBOTS=true`` is the owner's decision**, not a code path anyone is
    nudged into: the result then says the override was in effect so the caller can audit each fetch.

Politeness is inherited from :class:`govbid.ingestion.fetch.PoliteFetcher` (identifying User-Agent, a
pause between requests, retry with back-off, size cap, Content-Length / Content-MD5 verification).
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote, urlsplit

import httpx

from govbid.config import Settings, get_settings
from govbid.documents.robots import Robots, product_token
from govbid.ingestion.fetch import FetchError, PoliteFetcher

# Hosts that carry tender attachments. Fixed in code on purpose: a setting could be steered.
DOCUMENT_HOSTS = frozenset({"canadabuys.canada.ca", "sscp2pspc.ssc-spc.gc.ca"})
ROBOTS_TTL_SECONDS = 24 * 3600.0

# Outcomes (they become ``tender_documents.status``)
FETCHED = "fetched"
BLOCKED = "blocked"
FAILED = "failed"
EXTERNAL = "external"


@dataclass
class Fetched:
    url: str
    status: str  # FETCHED | BLOCKED | FAILED | EXTERNAL
    reason: str = ""
    data: bytes | None = None
    name: str = ""
    content_type: str | None = None
    http: dict[str, Any] = field(default_factory=dict)
    robots_rule: str = ""
    robots_overridden: bool = False  # robots disallowed it and the owner's override fetched it


def file_name_for(url: str, content_disposition: str | None) -> str:
    """A display name for a document. Never used as a path."""
    if content_disposition:
        m = re.search(r"filename\*=(?:UTF-8'')?([^;]+)", content_disposition, re.I)
        if m:
            return unquote(m.group(1).strip().strip('"'))[:255]
        m = re.search(r'filename="?([^";]+)"?', content_disposition, re.I)
        if m:
            return m.group(1).strip()[:255]
    tail = unquote(urlsplit(url).path.rsplit("/", 1)[-1])
    return (tail or "document")[:255]


class DocumentFetcher:
    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        settings: Settings | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
        retries: int = 3,
    ) -> None:
        self._settings = settings or get_settings()
        self._clock = clock
        self._inner = PoliteFetcher(
            client=client,
            settings=self._settings,
            sleep=sleep,
            clock=clock,
            retries=retries,
            allowed_hosts=DOCUMENT_HOSTS,
            max_bytes=self._settings.DOCUMENT_MAX_BYTES,
            accept="application/pdf, application/octet-stream, */*;q=0.5",
        )
        self._robots: dict[str, tuple[float, Robots | None, str]] = {}
        self.product = product_token(self._settings.INGEST_USER_AGENT)

    @property
    def requests_made(self) -> int:
        return self._inner.requests_made

    async def aclose(self) -> None:
        await self._inner.aclose()

    # ------------------------------------------------------------------ robots

    async def _robots_for(self, host: str) -> tuple[Robots | None, str]:
        """``(rules, "")`` or ``(None, why)`` when the file could not be read (which blocks)."""
        cached = self._robots.get(host)
        if cached and self._clock() - cached[0] < ROBOTS_TTL_SECONDS:
            return cached[1], cached[2]
        url = f"https://{host}/robots.txt"
        rules: Robots | None
        why = ""
        try:
            async with self._inner.download(url, allow_empty=True) as dl:
                text = dl.path.read_bytes().decode("utf-8", "replace") if dl.path else ""
            rules = Robots.parse(text)
        except FetchError as exc:
            message = str(exc)
            if "HTTP 404" in message or "HTTP 410" in message:
                rules = Robots.parse("")  # no file: no restrictions (RFC 9309)
            else:
                rules, why = None, f"robots.txt could not be read ({message})"
        except httpx.HTTPError as exc:
            rules, why = None, f"robots.txt could not be read ({type(exc).__name__})"
        self._robots[host] = (self._clock(), rules, why)
        return rules, why

    async def may_fetch(self, url: str) -> tuple[bool, str, str]:
        """``(allowed, rule, why_not)`` for this client, from the host's robots.txt."""
        host = (urlsplit(url).hostname or "").lower()
        rules, why = await self._robots_for(host)
        if rules is None:
            return False, "", why
        decision = rules.decide(url, self.product)
        if decision.allowed:
            return True, decision.rule, ""
        return False, decision.rule, f"robots.txt on {host} disallows this client ({decision.rule})"

    # ------------------------------------------------------------------ documents

    async def fetch(self, url: str) -> Fetched:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        if parts.scheme != "https" or host not in DOCUMENT_HOSTS or parts.port not in (None, 443):
            return Fetched(
                url,
                EXTERNAL,
                f"hosted by a third party ({host or 'unknown host'}); never fetched automatically",
            )
        allowed, rule, why = await self.may_fetch(url)
        overridden = False
        if not allowed:
            if not self._settings.DOCUMENT_FETCH_IGNORE_ROBOTS:
                return Fetched(url, BLOCKED, why, robots_rule=rule)
            overridden = True
        try:
            async with self._inner.download(url) as dl:
                data = dl.path.read_bytes() if dl.path else b""
                http = dict(dl.http)
        except FetchError as exc:
            return Fetched(url, FAILED, str(exc), robots_rule=rule, robots_overridden=overridden)
        except httpx.HTTPError as exc:
            return Fetched(
                url,
                FAILED,
                f"network error: {type(exc).__name__}",
                robots_rule=rule,
                robots_overridden=overridden,
            )
        return Fetched(
            url,
            FETCHED,
            data=data,
            name=file_name_for(url, http.get("content_disposition")),
            content_type=http.get("content_type"),
            http=http,
            robots_rule=rule,
            robots_overridden=overridden,
        )
