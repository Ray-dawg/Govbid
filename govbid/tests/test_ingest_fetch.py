"""The polite, verified downloader, against a stand-in for canadabuys.canada.ca.

Only the network is replaced (an httpx transport that serves the recorded bytes with real ETag,
Content-Length and Content-MD5 headers); the fetcher itself is the real one.
"""

from __future__ import annotations

import base64
import hashlib

import httpx
import pytest

from govbid.ingestion import fetch as fetch_mod
from govbid.ingestion.fetch import FetchError, PoliteFetcher

from .feeds import OPEN_URL, FeedHost, load


@pytest.fixture
def host() -> FeedHost:
    h = FeedHost()
    header, rows = load("open_snapshot_A.csv")
    h.serve(OPEN_URL, header, rows)
    return h


async def test_a_verified_download_lands_in_a_private_file_that_is_removed_afterwards(host):
    fetcher = host.fetcher()
    async with fetcher.download(OPEN_URL) as dl:
        assert dl.path is not None and dl.path.exists() and not dl.not_modified
        data = dl.path.read_bytes()
        assert data == host.files[OPEN_URL]
        assert dl.http["sha256"] == hashlib.sha256(data).hexdigest()
        assert dl.http["verified_md5"] is True and dl.http["bytes"] == len(data)
        kept = dl.path
    assert not kept.exists()


async def test_requests_identify_themselves_and_ask_for_no_compression(host):
    async with host.fetcher().download(OPEN_URL):
        pass
    req = host.requests[0]
    assert req.headers["user-agent"].startswith("GovBid-ingest/")
    assert req.headers["accept-encoding"] == "identity"


async def test_an_unchanged_file_costs_a_header_not_a_download(host):
    async with host.fetcher().download(OPEN_URL) as first:
        etag = first.http["etag"]
    async with host.fetcher().download(OPEN_URL, etag=etag) as second:
        assert second.not_modified and second.path is None
    assert host.requests[-1].headers["if-none-match"] == etag


async def test_requests_are_spaced_by_the_configured_interval(host, monkeypatch):
    monkeypatch.setenv("INGEST_MIN_REQUEST_INTERVAL_SECONDS", "7")
    from govbid.config import get_settings

    get_settings.cache_clear()
    now = [100.0]
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)
        now[0] += seconds

    fetcher = PoliteFetcher(
        client=httpx.AsyncClient(transport=httpx.MockTransport(host._handle)),
        settings=get_settings(),
        sleep=sleep,
        clock=lambda: now[0],
    )
    async with fetcher.download(OPEN_URL):
        pass
    assert slept == []  # nothing to wait for before the first request
    now[0] += 2.0  # two seconds pass, then a second request is wanted
    async with fetcher.download(OPEN_URL):
        pass
    assert slept == [pytest.approx(5.0)]  # the remaining 5 of 7 seconds


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://canadabuys.canada.ca/opendata/pub/x.csv",  # not https
        "https://evil.example/opendata/pub/x.csv",  # another host
        "https://canadabuys.canada.ca.evil.example/x.csv",  # look-alike host
        "https://canadabuys.canada.ca:8443/x.csv",  # another port
        "file:///etc/passwd",
    ],
)
async def test_only_the_official_https_host_can_be_fetched(host, bad_url):
    with pytest.raises(FetchError, match="only https"):
        async with host.fetcher().download(bad_url):
            pass
    assert host.requests == []


async def test_a_redirect_off_the_official_host_is_refused(host):
    host.before(
        OPEN_URL, lambda r: httpx.Response(302, headers={"Location": "https://evil.example/f.csv"})
    )
    with pytest.raises(FetchError, match="only https"):
        async with host.fetcher().download(OPEN_URL):
            pass
    assert len(host.requests) == 1


async def test_a_redirect_that_stays_on_the_host_is_followed(host):
    host.before(
        OPEN_URL,
        lambda r: httpx.Response(
            301, headers={"Location": "https://canadabuys.canada.ca/opendata/pub/other.csv"}
        ),
    )
    other = "https://canadabuys.canada.ca/opendata/pub/other.csv"
    host.files[other] = host.files[OPEN_URL]
    async with host.fetcher().download(OPEN_URL) as dl:
        assert dl.path is not None


async def test_a_truncated_download_is_retried_then_succeeds(host):
    data = host.files[OPEN_URL]

    def truncated(request: httpx.Request) -> httpx.Response:
        # The server promises the full length but the body stops early.
        return httpx.Response(
            200,
            content=data[: len(data) // 2],
            headers={"Content-Length": str(len(data) // 2 + 1)},
        )

    host.before(OPEN_URL, truncated)
    fetcher = host.fetcher()
    async with fetcher.download(OPEN_URL) as dl:
        assert dl.path is not None and dl.path.read_bytes() == data
    assert host.count(OPEN_URL) == 2


async def test_a_body_that_does_not_match_content_md5_is_never_accepted(host):
    data = host.files[OPEN_URL]
    wrong_md5 = base64.b64encode(hashlib.md5(b"something else").digest()).decode()  # noqa: S324

    def corrupt(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=data,
            headers={"Content-Length": str(len(data)), "Content-MD5": wrong_md5},
        )

    host.before(OPEN_URL, corrupt, corrupt, corrupt, corrupt)
    with pytest.raises(FetchError, match="gave up"):
        async with host.fetcher().download(OPEN_URL):
            pass
    assert host.count(OPEN_URL) == 4


async def test_busy_server_responses_are_retried_and_retry_after_is_honoured(host):
    host.before(
        OPEN_URL,
        lambda r: httpx.Response(429, headers={"Retry-After": "17"}),
        lambda r: httpx.Response(503),
    )
    fetcher = host.fetcher()
    async with fetcher.download(OPEN_URL) as dl:
        assert dl.path is not None
    assert 17.0 in host.sleeps  # waited as the server asked
    assert host.count(OPEN_URL) == 3


async def test_a_server_that_never_recovers_is_given_up_on(host):
    host.before(OPEN_URL, *[lambda r: httpx.Response(503)] * 10)
    with pytest.raises(FetchError, match="gave up after 4 attempts"):
        async with host.fetcher().download(OPEN_URL):
            pass
    assert host.count(OPEN_URL) == 4


async def test_a_missing_file_is_a_failure_not_an_empty_feed(host):
    with pytest.raises(FetchError, match="HTTP 404"):
        async with host.fetcher().download(fetch_mod.status_feed_url(1999)):
            pass
    assert host.count(fetch_mod.status_feed_url(1999)) == 1  # a 404 is final, not retried


async def test_an_empty_body_is_refused(host):
    host.before(OPEN_URL, lambda r: httpx.Response(200, content=b""))
    with pytest.raises(FetchError, match="empty"):
        async with host.fetcher().download(OPEN_URL):
            pass


async def test_a_download_over_the_size_cap_is_stopped(host, monkeypatch):
    monkeypatch.setenv("INGEST_MAX_BYTES", "2048")
    from govbid.config import get_settings

    get_settings.cache_clear()
    with pytest.raises(FetchError, match="limit"):
        async with host.fetcher().download(OPEN_URL):
            pass


def test_the_fiscal_year_runs_april_to_march():
    from datetime import date

    assert fetch_mod.fiscal_year_start(date(2026, 4, 1)) == 2026
    assert fetch_mod.fiscal_year_start(date(2027, 3, 31)) == 2026
    assert fetch_mod.fiscal_year_start(date(2026, 3, 31)) == 2025
    assert fetch_mod.status_feed_url(2026).endswith("/2026-2027-TenderNotice-AvisAppelOffres.csv")
    assert fetch_mod.status_feed_name(2026) == "status_2026_2027"
