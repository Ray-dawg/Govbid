"""
CanadaBuys Award Notice Scraper (B12)

Scrapes award notices from CanadaBuys (formerly BuyAndSell / MERX),
the Government of Canada's procurement portal.

Data source:
    https://canadabuys.canada.ca

Usage:
    results = await run_scraper(max_pages=100, since_date="2024-01-01")
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime
from typing import Any
from urllib.parse import urlencode, urljoin

import aiohttp
from bs4 import BeautifulSoup, Tag

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

BASE_URL = "https://canadabuys.canada.ca"
SEARCH_PATH = "/en/tender-opportunities"
AWARD_NOTICE_PATH = "/en/tender-opportunities"

# Search parameters for award notices
DEFAULT_SEARCH_PARAMS: dict[str, str] = {
    "status": "awarded",
    "page": "1",
}

DEFAULT_PAGE_SIZE = 25  # CanadaBuys default per page
DEFAULT_MAX_PAGES = 100
DEFAULT_RATE_LIMIT = 1.0  # 1 request/second - be polite to government servers

MAX_RETRIES = 3
INITIAL_BACKOFF = 2.0  # seconds


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _parse_date(value: str | None) -> str | None:
    """Parse a date string into ISO format. Returns None on failure."""
    if not value:
        return None
    cleaned = value.strip()
    for fmt in (
        "%Y-%m-%d",
        "%B %d, %Y",  # e.g. "January 15, 2024"
        "%b %d, %Y",  # e.g. "Jan 15, 2024"
        "%d %B %Y",  # e.g. "15 January 2024"
        "%Y-%m-%dT%H:%M:%S",
        "%Y/%m/%d",
        "%m/%d/%Y",
    ):
        try:
            return datetime.strptime(cleaned, fmt).date().isoformat()
        except (ValueError, AttributeError):
            continue
    # Try extracting a date with regex
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", cleaned)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    return None


def _parse_currency(value: str | None) -> float:
    """Parse a currency string to float."""
    if not value:
        return 0.0
    try:
        cleaned = re.sub(r"[^\d.]", "", value.replace(",", ""))
        return float(cleaned) if cleaned else 0.0
    except (ValueError, TypeError):
        return 0.0


def _extract_text(element: Tag | None) -> str:
    """Safely extract text from a BeautifulSoup tag."""
    if element is None:
        return ""
    return element.get_text(strip=True)


# ---------------------------------------------------------------------------
# HTML Parsing
# ---------------------------------------------------------------------------


def _parse_search_results(html: str) -> list[dict[str, str]]:
    """
    Parse a search results page and extract links + summary info for each notice.

    Returns a list of dicts with keys: url, title, solicitation_number, status.
    """
    soup = BeautifulSoup(html, "html.parser")
    results: list[dict[str, str]] = []

    # CanadaBuys lists results in article/card elements
    # Try multiple selectors to handle layout changes
    cards = (
        soup.select("article.tender-result")
        or soup.select(".search-result")
        or soup.select("div.views-row")
        or soup.select("tr.result-row")
        or soup.select("li.list-item")
    )

    if not cards:
        # Fallback: find all links that look like tender detail pages
        for link in soup.find_all("a", href=True):
            href = link["href"]
            if "/tender-notice/" in href or "/award-notice/" in href:
                results.append(
                    {
                        "url": urljoin(BASE_URL, href),
                        "title": _extract_text(link),
                        "solicitation_number": "",
                        "status": "awarded",
                    }
                )
        return results

    for card in cards:
        link_tag = card.find("a", href=True)
        if not link_tag:
            continue

        href = link_tag["href"]
        url = urljoin(BASE_URL, href) if not href.startswith("http") else href

        title = _extract_text(link_tag)

        # Try to find solicitation number in the card
        sol_num = ""
        for label_text in ("Solicitation number", "Reference number", "GCDocs"):
            label = card.find(string=re.compile(label_text, re.IGNORECASE))
            if label:
                parent = label.parent
                if parent:
                    next_el = parent.find_next_sibling()
                    if next_el:
                        sol_num = _extract_text(next_el)
                    else:
                        sol_num = _extract_text(parent).replace(label_text, "").strip(": ")
                break

        results.append(
            {
                "url": url,
                "title": title,
                "solicitation_number": sol_num,
                "status": "awarded",
            }
        )

    return results


def _parse_detail_page(html: str, url: str) -> dict[str, Any]:
    """Parse an individual award notice detail page."""
    soup = BeautifulSoup(html, "html.parser")

    def _find_field(*labels: str) -> str:
        """Find a value by looking for its label in definition lists or table rows."""
        for label in labels:
            # Try definition lists
            dt = soup.find("dt", string=re.compile(label, re.IGNORECASE))
            if dt:
                dd = dt.find_next_sibling("dd")
                if dd:
                    return _extract_text(dd)
            # Try table rows
            th = soup.find("th", string=re.compile(label, re.IGNORECASE))
            if th:
                td = th.find_next_sibling("td")
                if td:
                    return _extract_text(td)
            # Try label/value pairs in divs
            el = soup.find(string=re.compile(label, re.IGNORECASE))
            if el and el.parent:
                sibling = el.parent.find_next_sibling()
                if sibling:
                    return _extract_text(sibling)
        return ""

    title_tag = soup.find("h1") or soup.find("h2")
    title = _extract_text(title_tag) if title_tag else ""

    solicitation_number = _find_field("Solicitation number", "Reference number", "Solicitation No")
    vendor_name = _find_field("Vendor name", "Contractor", "Awarded to", "Supplier")
    department = _find_field(
        "Department", "Organization", "Contracting authority", "End user entity"
    )
    contract_value_str = _find_field(
        "Contract value", "Award value", "Total value", "Contract amount"
    )
    award_date_str = _find_field(
        "Award date", "Date awarded", "Contract award date", "Date of award"
    )
    description = _find_field("Description", "Work description", "Scope", "Description of work")
    naics_code = _find_field("NAICS", "NAICS code", "Commodity code")
    category = _find_field("Commodity type", "Category", "Goods and services category")
    period_start_str = _find_field(
        "Contract period start", "Start date", "Period of contract start"
    )
    period_end_str = _find_field(
        "Contract period end", "End date", "Delivery date", "Period of contract end"
    )

    return {
        "title": title,
        "solicitation_number": solicitation_number,
        "vendor_name": vendor_name,
        "department": department,
        "contract_value": contract_value_str,
        "award_date": award_date_str,
        "description": description,
        "naics_code": naics_code,
        "category": category,
        "period_start": period_start_str,
        "period_end": period_end_str,
        "url": url,
    }


def _normalize_record(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize a parsed detail page into the awards table schema."""
    return {
        "solicitation_number": raw.get("solicitation_number", ""),
        "title": raw.get("title", ""),
        "vendor_name": raw.get("vendor_name", ""),
        "vendor_id": None,
        "department": raw.get("department", ""),
        "category": raw.get("category") or None,
        "naics_code": raw.get("naics_code") or None,
        "award_value": _parse_currency(raw.get("contract_value")),
        "award_date": _parse_date(raw.get("award_date")) or "",
        "contract_period_start": _parse_date(raw.get("period_start")),
        "contract_period_end": _parse_date(raw.get("period_end")),
        "source": "canadabuys",
        "source_url": raw.get("url", ""),
        "description": raw.get("description", ""),
        "raw_data": raw,
    }


# ---------------------------------------------------------------------------
# Core scraping logic
# ---------------------------------------------------------------------------


async def _fetch_with_retry(
    session: aiohttp.ClientSession,
    url: str,
    *,
    max_retries: int = MAX_RETRIES,
    initial_backoff: float = INITIAL_BACKOFF,
) -> str | None:
    """Fetch a page with exponential backoff retries. Returns HTML or None."""
    backoff = initial_backoff
    for attempt in range(1, max_retries + 1):
        try:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=30)) as resp:
                if resp.status == 200:
                    return await resp.text()
                elif resp.status == 429:
                    logger.warning("Rate limited (429), backing off %.1fs", backoff)
                elif resp.status == 404:
                    logger.debug("Page not found: %s", url)
                    return None
                elif resp.status >= 500:
                    logger.warning(
                        "Server error %d, retry %d/%d", resp.status, attempt, max_retries
                    )
                else:
                    logger.error("Unexpected status %d for %s", resp.status, url)
                    return None
        except (TimeoutError, aiohttp.ClientError) as exc:
            logger.warning("Request error (attempt %d/%d): %s", attempt, max_retries, exc)

        if attempt < max_retries:
            await asyncio.sleep(backoff)
            backoff *= 2

    logger.error("All %d retries exhausted for %s", max_retries, url)
    return None


def _build_search_url(
    page: int,
    since_date: str | None = None,
    naics_code: str | None = None,
    department: str | None = None,
) -> str:
    """Build a CanadaBuys search URL with filters."""
    params = dict(DEFAULT_SEARCH_PARAMS)
    params["page"] = str(page)

    if since_date:
        params["date_from"] = since_date
    if naics_code:
        params["naics_code"] = naics_code
    if department:
        params["department"] = department

    return f"{BASE_URL}{SEARCH_PATH}?{urlencode(params)}"


async def _scrape_detail(
    session: aiohttp.ClientSession,
    notice_url: str,
    rate_delay: float,
) -> dict[str, Any] | None:
    """Scrape a single award notice detail page."""
    html = await _fetch_with_retry(session, notice_url)
    if not html:
        return None
    await asyncio.sleep(rate_delay)
    return _parse_detail_page(html, notice_url)


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


async def run_scraper(
    max_pages: int = DEFAULT_MAX_PAGES,
    since_date: str | None = None,
    rate_delay: float = DEFAULT_RATE_LIMIT,
    naics_code: str | None = None,
    department: str | None = None,
    date_range_end: str | None = None,
) -> list[dict[str, Any]]:
    """
    Scrape CanadaBuys award notices.

    Args:
        max_pages: Maximum number of search result pages to scrape.
        since_date: Only return awards on or after this date (ISO format, e.g. "2024-01-01").
        rate_delay: Minimum seconds between HTTP requests (default 1.0).
        naics_code: Filter by NAICS code (e.g. "541330").
        department: Filter by department name.
        date_range_end: Upper bound for date filtering (ISO format).

    Returns:
        List of normalized award dicts matching the awards table schema.
    """
    logger.info(
        "Starting CanadaBuys scraper (max_pages=%d, since_date=%s, naics=%s, dept=%s)",
        max_pages,
        since_date,
        naics_code,
        department,
    )
    start = time.monotonic()
    all_records: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    async with aiohttp.ClientSession(
        headers={
            "User-Agent": "GovBidAI/1.0 (procurement-research)",
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "en-CA,en;q=0.9",
        }
    ) as session:
        for page_num in range(1, max_pages + 1):
            search_url = _build_search_url(
                page=page_num,
                since_date=since_date,
                naics_code=naics_code,
                department=department,
            )
            logger.info("Fetching search page %d: %s", page_num, search_url)

            html = await _fetch_with_retry(session, search_url)
            if not html:
                logger.warning("Failed to fetch page %d, stopping", page_num)
                break

            await asyncio.sleep(rate_delay)

            notices = _parse_search_results(html)
            if not notices:
                logger.info("No more results on page %d, stopping", page_num)
                break

            logger.info("Page %d: found %d notice links", page_num, len(notices))

            for notice in notices:
                notice_url = notice["url"]
                if notice_url in seen_urls:
                    continue
                seen_urls.add(notice_url)

                raw = await _scrape_detail(session, notice_url, rate_delay)
                if not raw:
                    continue

                # Merge search-level info if detail page missed it
                if not raw.get("solicitation_number") and notice.get("solicitation_number"):
                    raw["solicitation_number"] = notice["solicitation_number"]
                if not raw.get("title") and notice.get("title"):
                    raw["title"] = notice["title"]

                normalized = _normalize_record(raw)

                # Date filtering fallback
                if (
                    since_date
                    and normalized["award_date"]
                    and normalized["award_date"] < since_date
                ):
                    continue
                if (
                    date_range_end
                    and normalized["award_date"]
                    and normalized["award_date"] > date_range_end
                ):
                    continue

                all_records.append(normalized)

            logger.info(
                "Progress: %d records collected after %d pages",
                len(all_records),
                page_num,
            )

    elapsed = time.monotonic() - start
    logger.info(
        "CanadaBuys scraper complete: %d total records in %.1f seconds",
        len(all_records),
        elapsed,
    )
    return all_records


# ---------------------------------------------------------------------------
# Standalone testing
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    async def _main() -> None:
        results = await run_scraper(max_pages=2, since_date="2024-01-01")
        print(f"\nFetched {len(results)} records")
        for r in results[:5]:
            print(
                f"  {r['solicitation_number']} | {r['vendor_name'][:40]} | "
                f"${r['award_value']:,.2f} | {r['award_date']}"
            )

    asyncio.run(_main())
