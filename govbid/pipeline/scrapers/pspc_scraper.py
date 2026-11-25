"""
PSPC Proactive Disclosure Scraper (B11)

Scrapes Public Services and Procurement Canada proactive disclosure data
(contracts over $10K) from the Open Canada CKAN API.

Data source:
    https://open.canada.ca/data/en/dataset/d8f85d91-7dec-4fd1-8571-77c8eebc7e02

Usage:
    results = await run_scraper(max_pages=50, since_date="2024-01-01")
"""

from __future__ import annotations

import asyncio
import re
import logging
import time
from datetime import datetime
from typing import Any

import aiohttp

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DATASET_ID = "d8f85d91-7dec-4fd1-8571-77c8eebc7e02"
API_BASE = "https://open.canada.ca/data/api/3/action"
DATASTORE_SEARCH_URL = f"{API_BASE}/datastore_search"
PACKAGE_SHOW_URL = f"{API_BASE}/package_show"

DEFAULT_PAGE_SIZE = 100
DEFAULT_MAX_PAGES = 50
DEFAULT_RATE_LIMIT = 0.5  # seconds between requests (2 req/s max)

MAX_RETRIES = 3
INITIAL_BACKOFF = 1.0  # seconds


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _parse_date(value: str | None) -> str | None:
    """Try to parse a date string into ISO format. Returns None on failure."""
    if not value:
        return None
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y/%m/%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(value.strip(), fmt).date().isoformat()
        except (ValueError, AttributeError):
            continue
    # Return as-is if it already looks like ISO
    if len(value) >= 10:
        return value[:10]
    return None


_CURRENCY_NOISE = re.compile(r"\b(?:CAD|USD|CDN)\b|CA\$|US\$|\$", re.IGNORECASE)


def _parse_float(value: Any) -> float:
    """Coerce a value to float, defaulting to 0.0."""
    if value is None:
        return 0.0
    cleaned = _CURRENCY_NOISE.sub("", str(value)).replace(",", "").replace(" ", "").strip()
    try:
        return float(cleaned)
    except (ValueError, TypeError):
        return 0.0


def _normalize_record(record: dict[str, Any], resource_id: str) -> dict[str, Any]:
    """Normalize a raw CKAN datastore record into the awards table schema."""
    # Field names vary by resource; try common variants
    solicitation = (
        record.get("contract_number")
        or record.get("reference_number")
        or record.get("contract_sequence_number")
        or ""
    )
    vendor = (
        record.get("vendor_name")
        or record.get("economic_object_code")
        or ""
    )
    department = (
        record.get("department_name_en")
        or record.get("owner_org")
        or record.get("department")
        or ""
    )
    description = (
        record.get("description_en")
        or record.get("description")
        or record.get("comments_en")
        or ""
    )
    contract_value = _parse_float(
        record.get("contract_value")
        or record.get("original_value")
        or record.get("total_value")
        or record.get("amendment_value")
    )
    award_date = _parse_date(
        record.get("contract_date")
        or record.get("contract_start_date")
        or record.get("award_date")
    )
    period_start = _parse_date(
        record.get("contract_period_start")
        or record.get("start_date")
        or record.get("contract_start_date")
    )
    period_end = _parse_date(
        record.get("contract_period_end")
        or record.get("end_date")
        or record.get("delivery_date")
    )
    category = (
        record.get("commodity_type_en")
        or record.get("commodity_type")
        or record.get("economic_object_code")
        or None
    )
    vendor_postal = record.get("vendor_postal_code") or None

    return {
        "solicitation_number": str(solicitation),
        "title": description[:200] if description else "",
        "vendor_name": str(vendor),
        "vendor_id": vendor_postal,  # use postal code as a proxy identifier
        "department": str(department),
        "category": category,
        "naics_code": None,  # PSPC disclosure doesn't include NAICS
        "award_value": contract_value,
        "award_date": award_date or "",
        "contract_period_start": period_start,
        "contract_period_end": period_end,
        "source": "pspc",
        "source_url": f"https://open.canada.ca/data/en/dataset/{DATASET_ID}",
        "description": str(description),
        "raw_data": record,
    }


# ---------------------------------------------------------------------------
# Core scraping logic
# ---------------------------------------------------------------------------


async def _fetch_with_retry(
    session: aiohttp.ClientSession,
    url: str,
    params: dict[str, Any],
    *,
    max_retries: int = MAX_RETRIES,
    initial_backoff: float = INITIAL_BACKOFF,
) -> dict[str, Any] | None:
    """Fetch a URL with exponential backoff retries."""
    backoff = initial_backoff
    for attempt in range(1, max_retries + 1):
        try:
            async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=30)) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    if data.get("success"):
                        return data["result"]
                    logger.warning("API returned success=false: %s", data.get("error"))
                    return None
                elif resp.status == 429:
                    logger.warning("Rate limited (429), backing off %.1fs", backoff)
                elif resp.status >= 500:
                    logger.warning("Server error %d, retry %d/%d", resp.status, attempt, max_retries)
                else:
                    logger.error("Unexpected status %d for %s", resp.status, url)
                    return None
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            logger.warning("Request error (attempt %d/%d): %s", attempt, max_retries, exc)

        if attempt < max_retries:
            await asyncio.sleep(backoff)
            backoff *= 2

    logger.error("All %d retries exhausted for %s", max_retries, url)
    return None


async def _discover_resource_ids(session: aiohttp.ClientSession) -> list[str]:
    """Discover datastore resource IDs for the PSPC dataset."""
    result = await _fetch_with_retry(session, PACKAGE_SHOW_URL, {"id": DATASET_ID})
    if not result:
        logger.error("Could not fetch dataset metadata")
        return []

    resource_ids: list[str] = []
    for resource in result.get("resources", []):
        if resource.get("datastore_active"):
            resource_ids.append(resource["id"])
    logger.info("Discovered %d datastore resources", len(resource_ids))
    return resource_ids


async def _scrape_resource(
    session: aiohttp.ClientSession,
    resource_id: str,
    *,
    max_pages: int,
    since_date: str | None,
    rate_delay: float,
) -> list[dict[str, Any]]:
    """Scrape all pages of a single datastore resource."""
    records: list[dict[str, Any]] = []
    offset = 0
    page = 0

    # Build optional date filter
    filters: dict[str, Any] = {}
    q = ""
    if since_date:
        # CKAN datastore_search supports SQL-like filters for some deployments
        q = f"contract_date:>={since_date}"

    while page < max_pages:
        params: dict[str, Any] = {
            "resource_id": resource_id,
            "limit": DEFAULT_PAGE_SIZE,
            "offset": offset,
        }
        if q:
            params["q"] = q
        if filters:
            params["filters"] = str(filters)

        result = await _fetch_with_retry(session, DATASTORE_SEARCH_URL, params)
        if not result:
            break

        page_records = result.get("records", [])
        if not page_records:
            logger.info("No more records at offset %d for resource %s", offset, resource_id)
            break

        for raw in page_records:
            normalized = _normalize_record(raw, resource_id)
            # Skip records before since_date if API filtering didn't work
            if since_date and normalized["award_date"] and normalized["award_date"] < since_date:
                continue
            records.append(normalized)

        total = result.get("total", 0)
        offset += DEFAULT_PAGE_SIZE
        page += 1

        logger.info(
            "Resource %s: page %d, fetched %d records (total available: %d)",
            resource_id[:8],
            page,
            len(page_records),
            total,
        )

        # Rate limiting
        await asyncio.sleep(rate_delay)

        if offset >= total:
            break

    return records


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


async def run_scraper(
    max_pages: int = DEFAULT_MAX_PAGES,
    since_date: str | None = None,
    rate_delay: float = DEFAULT_RATE_LIMIT,
) -> list[dict[str, Any]]:
    """
    Scrape PSPC proactive disclosure contracts.

    Args:
        max_pages: Maximum number of pages to fetch per resource.
        since_date: Only return contracts on or after this date (ISO format, e.g. "2024-01-01").
        rate_delay: Minimum seconds between HTTP requests (default 0.5 = 2 req/s).

    Returns:
        List of normalized award dicts matching the awards table schema.
    """
    logger.info(
        "Starting PSPC scraper (max_pages=%d, since_date=%s)",
        max_pages,
        since_date,
    )
    start = time.monotonic()
    all_records: list[dict[str, Any]] = []

    async with aiohttp.ClientSession(
        headers={"User-Agent": "GovBidAI/1.0 (procurement-research)"}
    ) as session:
        resource_ids = await _discover_resource_ids(session)
        if not resource_ids:
            logger.warning("No datastore resources found; returning empty results")
            return []

        for rid in resource_ids:
            logger.info("Scraping resource %s ...", rid)
            records = await _scrape_resource(
                session,
                rid,
                max_pages=max_pages,
                since_date=since_date,
                rate_delay=rate_delay,
            )
            all_records.extend(records)
            logger.info("Resource %s yielded %d records", rid[:8], len(records))

    elapsed = time.monotonic() - start
    logger.info(
        "PSPC scraper complete: %d total records in %.1f seconds",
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
        for r in results[:3]:
            print(
                f"  {r['solicitation_number']} | {r['vendor_name'][:40]} | "
                f"${r['award_value']:,.2f} | {r['award_date']}"
            )

    asyncio.run(_main())
