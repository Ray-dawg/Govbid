"""
Scraper service for GovBid AI.

Wraps the data-pipeline scrapers (CanadaBuys, PSPC) and normalizer for use
by agents.  Provides an end-to-end ingest pipeline (scrape -> normalize ->
store) and a query interface for the ``awards`` table.

All functions are async with graceful error handling and fallback logic
when the data-pipeline package is unavailable.

Called directly as Python imports by tool executor functions (no HTTP).
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Lazy Supabase singleton (mirrors pattern from supabase_tools.py)
# ---------------------------------------------------------------------------

_supabase_client: Any | None = None


def _get_supabase() -> Any:
    """Return a lazily-initialised Supabase client using env vars."""
    global _supabase_client
    if _supabase_client is None:
        from supabase import create_client

        url = os.environ.get("SUPABASE_URL")
        key = os.environ.get("SUPABASE_SERVICE_KEY") or os.environ.get(
            "SUPABASE_ANON_KEY"
        )
        if not url or not key:
            raise EnvironmentError(
                "SUPABASE_URL and SUPABASE_SERVICE_KEY (or SUPABASE_ANON_KEY) "
                "must be set in environment variables."
            )
        _supabase_client = create_client(url, key)
        logger.info("Supabase client initialised for %s", url)
    return _supabase_client


# ---------------------------------------------------------------------------
# Helper: ISO timestamp
# ---------------------------------------------------------------------------


def _iso_now() -> str:
    """Return current UTC time as ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# 1. scrape_canadabuys
# ---------------------------------------------------------------------------


async def scrape_canadabuys(
    max_pages: int = 100,
    since_date: str | None = None,
    naics_code: str | None = None,
) -> dict[str, Any]:
    """Scrape award notices from CanadaBuys (canadabuys.canada.ca).

    Attempts to delegate to the ``data_pipeline.scrapers.canadabuys``
    module.  If that import fails (e.g. data-pipeline is not on the
    Python path), falls back to a basic aiohttp scraper.

    Args:
        max_pages: Maximum search-result pages to scrape.
        since_date: Only return awards on or after this ISO date (YYYY-MM-DD).
        naics_code: Optional NAICS code filter.

    Returns:
        Dict with keys ``records`` (list[dict]), ``count`` (int), and
        ``source`` ("canadabuys").  On error, includes ``error`` (str)
        with ``records`` as empty list and ``count`` as 0.
    """
    logger.info(
        "scrape_canadabuys called (max_pages=%d, since_date=%s, naics=%s)",
        max_pages,
        since_date,
        naics_code,
    )

    try:
        # --- Primary path: delegate to data-pipeline scraper ---------------
        try:
            from data_pipeline.scrapers.canadabuys import run_scraper

            records = await run_scraper(
                max_pages=max_pages,
                since_date=since_date,
                naics_code=naics_code,
            )
            logger.info(
                "CanadaBuys data-pipeline scraper returned %d records",
                len(records),
            )
            return {
                "records": records,
                "count": len(records),
                "source": "canadabuys",
            }

        except ImportError:
            logger.warning(
                "data_pipeline.scrapers.canadabuys not available — "
                "falling back to built-in aiohttp scraper"
            )

        # --- Fallback: basic aiohttp + BeautifulSoup scraper ---------------
        import aiohttp
        from bs4 import BeautifulSoup
        from urllib.parse import urlencode, urljoin

        BASE_URL = "https://canadabuys.canada.ca"
        SEARCH_PATH = "/en/tender-opportunities"
        records: list[dict[str, Any]] = []
        seen_urls: set[str] = set()

        async with aiohttp.ClientSession(
            headers={
                "User-Agent": "GovBidAI/1.0 (procurement-research)",
                "Accept": "text/html,application/xhtml+xml",
                "Accept-Language": "en-CA,en;q=0.9",
            }
        ) as session:
            for page_num in range(1, max_pages + 1):
                params: dict[str, str] = {
                    "status": "awarded",
                    "page": str(page_num),
                }
                if since_date:
                    params["date_from"] = since_date
                if naics_code:
                    params["naics_code"] = naics_code

                url = f"{BASE_URL}{SEARCH_PATH}?{urlencode(params)}"
                logger.debug("Fetching fallback CanadaBuys page %d", page_num)

                try:
                    async with session.get(
                        url, timeout=aiohttp.ClientTimeout(total=30)
                    ) as resp:
                        if resp.status != 200:
                            logger.warning(
                                "CanadaBuys returned status %d on page %d",
                                resp.status,
                                page_num,
                            )
                            break
                        html = await resp.text()
                except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                    logger.warning("Request failed on page %d: %s", page_num, exc)
                    break

                soup = BeautifulSoup(html, "html.parser")
                links = soup.find_all("a", href=True)
                page_found = 0

                for link in links:
                    href = link["href"]
                    if "/tender-notice/" not in href and "/award-notice/" not in href:
                        continue
                    detail_url = urljoin(BASE_URL, href)
                    if detail_url in seen_urls:
                        continue
                    seen_urls.add(detail_url)

                    title = link.get_text(strip=True)
                    records.append(
                        {
                            "solicitation_number": "",
                            "title": title,
                            "vendor_name": "",
                            "department": "",
                            "award_value": 0.0,
                            "award_date": "",
                            "source": "canadabuys",
                            "source_url": detail_url,
                            "description": "",
                            "raw_data": {"title": title, "url": detail_url},
                        }
                    )
                    page_found += 1

                if page_found == 0:
                    logger.info("No more results on page %d — stopping", page_num)
                    break

                # Rate-limit: 1 request per second
                await asyncio.sleep(1.0)

        logger.info("Fallback CanadaBuys scraper returned %d records", len(records))
        return {
            "records": records,
            "count": len(records),
            "source": "canadabuys",
        }

    except Exception as exc:
        logger.exception("scrape_canadabuys failed")
        return {
            "error": str(exc),
            "records": [],
            "count": 0,
            "source": "canadabuys",
        }


# ---------------------------------------------------------------------------
# 2. scrape_pspc_awards
# ---------------------------------------------------------------------------


async def scrape_pspc_awards(
    max_pages: int = 50,
    since_date: str | None = None,
) -> dict[str, Any]:
    """Scrape contract awards from PSPC Proactive Disclosure.

    Attempts to delegate to the ``data_pipeline.scrapers.pspc_scraper``
    module.  Falls back to a basic CKAN API scraper if unavailable.

    Args:
        max_pages: Maximum pages to fetch per datastore resource.
        since_date: Only return awards on or after this ISO date (YYYY-MM-DD).

    Returns:
        Dict with keys ``records``, ``count``, ``source`` ("pspc").
        On error, includes ``error`` with empty results.
    """
    logger.info(
        "scrape_pspc_awards called (max_pages=%d, since_date=%s)",
        max_pages,
        since_date,
    )

    try:
        # --- Primary path: delegate to data-pipeline scraper ---------------
        try:
            from data_pipeline.scrapers.pspc_scraper import run_scraper

            records = await run_scraper(
                max_pages=max_pages,
                since_date=since_date,
            )
            logger.info(
                "PSPC data-pipeline scraper returned %d records", len(records)
            )
            return {
                "records": records,
                "count": len(records),
                "source": "pspc",
            }

        except ImportError:
            logger.warning(
                "data_pipeline.scrapers.pspc_scraper not available — "
                "falling back to built-in CKAN API scraper"
            )

        # --- Fallback: basic CKAN API scraper ------------------------------
        import aiohttp

        DATASET_ID = "d8f85d91-7dec-4fd1-8571-77c8eebc7e02"
        API_BASE = "https://open.canada.ca/data/api/3/action"
        DATASTORE_URL = f"{API_BASE}/datastore_search"
        PACKAGE_URL = f"{API_BASE}/package_show"
        PAGE_SIZE = 100

        records: list[dict[str, Any]] = []

        async with aiohttp.ClientSession(
            headers={"User-Agent": "GovBidAI/1.0 (procurement-research)"}
        ) as session:
            # Discover resource IDs
            resource_ids: list[str] = []
            try:
                async with session.get(
                    PACKAGE_URL,
                    params={"id": DATASET_ID},
                    timeout=aiohttp.ClientTimeout(total=30),
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        if data.get("success"):
                            for res in data["result"].get("resources", []):
                                if res.get("datastore_active"):
                                    resource_ids.append(res["id"])
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                logger.warning("Failed to discover PSPC resources: %s", exc)

            if not resource_ids:
                logger.warning("No PSPC datastore resources found")
                return {"records": [], "count": 0, "source": "pspc"}

            # Scrape each resource
            for rid in resource_ids:
                offset = 0
                for page in range(max_pages):
                    params: dict[str, Any] = {
                        "resource_id": rid,
                        "limit": PAGE_SIZE,
                        "offset": offset,
                    }
                    if since_date:
                        params["q"] = f"contract_date:>={since_date}"

                    try:
                        async with session.get(
                            DATASTORE_URL,
                            params=params,
                            timeout=aiohttp.ClientTimeout(total=30),
                        ) as resp:
                            if resp.status != 200:
                                break
                            data = await resp.json()
                            if not data.get("success"):
                                break
                            result = data["result"]
                    except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                        logger.warning("PSPC API request failed: %s", exc)
                        break

                    page_records = result.get("records", [])
                    if not page_records:
                        break

                    for raw in page_records:
                        solicitation = (
                            raw.get("contract_number")
                            or raw.get("reference_number")
                            or ""
                        )
                        vendor = raw.get("vendor_name") or ""
                        department = (
                            raw.get("department_name_en")
                            or raw.get("owner_org")
                            or ""
                        )
                        description = (
                            raw.get("description_en")
                            or raw.get("description")
                            or ""
                        )
                        value_raw = (
                            raw.get("contract_value")
                            or raw.get("original_value")
                            or "0"
                        )
                        try:
                            award_value = float(
                                str(value_raw).replace(",", "").replace("$", "").strip()
                            )
                        except (ValueError, TypeError):
                            award_value = 0.0

                        award_date_raw = (
                            raw.get("contract_date")
                            or raw.get("contract_start_date")
                            or ""
                        )
                        award_date = str(award_date_raw).strip()[:10]

                        if since_date and award_date and award_date < since_date:
                            continue

                        records.append(
                            {
                                "solicitation_number": str(solicitation),
                                "title": str(description)[:200],
                                "vendor_name": str(vendor),
                                "vendor_id": raw.get("vendor_postal_code"),
                                "department": str(department),
                                "category": raw.get("commodity_type_en"),
                                "naics_code": None,
                                "award_value": award_value,
                                "award_date": award_date,
                                "contract_period_start": str(
                                    raw.get("contract_period_start") or ""
                                )[:10]
                                or None,
                                "contract_period_end": str(
                                    raw.get("contract_period_end") or ""
                                )[:10]
                                or None,
                                "source": "pspc",
                                "source_url": f"https://open.canada.ca/data/en/dataset/{DATASET_ID}",
                                "description": str(description),
                                "raw_data": raw,
                            }
                        )

                    total = result.get("total", 0)
                    offset += PAGE_SIZE
                    if offset >= total:
                        break

                    await asyncio.sleep(0.5)

        logger.info("Fallback PSPC scraper returned %d records", len(records))
        return {
            "records": records,
            "count": len(records),
            "source": "pspc",
        }

    except Exception as exc:
        logger.exception("scrape_pspc_awards failed")
        return {
            "error": str(exc),
            "records": [],
            "count": 0,
            "source": "pspc",
        }


# ---------------------------------------------------------------------------
# 3. normalize_award
# ---------------------------------------------------------------------------

# Required fields for inline fallback validation
_REQUIRED_FIELDS = ("solicitation_number", "vendor_name", "award_value")

# Vendor legal suffixes for inline normalization
_VENDOR_SUFFIX_RE = re.compile(
    r"\s*[,.]?\s*\b("
    r"inc\.?|incorporated|ltd\.?|limited|llc|l\.l\.c\.?|"
    r"corp\.?|corporation|co\.?|company|"
    r"ltée?|enr\.?|s\.?a\.?r\.?l\.?"
    r")\s*[.]?\s*$",
    re.IGNORECASE,
)

_DATE_FORMATS = [
    "%Y-%m-%d",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M:%SZ",
    "%Y/%m/%d",
    "%B %d, %Y",
    "%b %d, %Y",
    "%d/%m/%Y",
    "%m/%d/%Y",
]


def _inline_clean_date(value: Any) -> str | None:
    """Parse a date value to YYYY-MM-DD.  Returns None on failure."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s:
        return None
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return None


async def normalize_award(raw_records: list[dict[str, Any]]) -> dict[str, Any]:
    """Normalize raw scraped records into the canonical awards schema.

    Attempts to delegate to ``data_pipeline.normalizers.award_norm``.
    Falls back to basic inline normalization if the import fails.

    Args:
        raw_records: List of raw dicts from any scraper.

    Returns:
        Dict with keys:
        - ``valid``: list of cleaned records ready for DB insertion.
        - ``rejected``: list of records that failed validation.
        - ``stats``: summary dict with ``total_input``, ``valid_count``,
          ``rejected_count``, and ``duplicates_removed``.
    """
    logger.info("normalize_award called with %d records", len(raw_records))

    try:
        # --- Primary path: delegate to data-pipeline normalizer ------------
        try:
            from data_pipeline.normalizers.award_norm import normalize_awards

            valid, rejected, stats = normalize_awards(raw_records)
            logger.info(
                "data-pipeline normalizer: %d valid, %d rejected",
                len(valid),
                len(rejected),
            )
            return {
                "valid": valid,
                "rejected": rejected,
                "stats": {
                    "total_input": stats.get("total_input", len(raw_records)),
                    "valid_count": stats.get("valid", len(valid)),
                    "rejected_count": stats.get("rejected", len(rejected)),
                    "duplicates_removed": stats.get("duplicates_removed", 0),
                },
            }

        except ImportError:
            logger.warning(
                "data_pipeline.normalizers.award_norm not available — "
                "using inline normalization"
            )

        # --- Fallback: inline normalization --------------------------------
        valid: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        seen_keys: set[str] = set()
        duplicates_removed = 0

        for raw in raw_records:
            record = dict(raw)

            # Strip whitespace on string fields
            for key in list(record.keys()):
                if isinstance(record[key], str):
                    record[key] = record[key].strip()

            # Parse dates
            for date_field in ("award_date", "contract_period_start", "contract_period_end"):
                if date_field in record:
                    record[date_field] = _inline_clean_date(record[date_field]) or record.get(date_field)

            # Parse award_value
            val = record.get("award_value")
            if isinstance(val, str):
                cleaned = re.sub(r"[^\d.]", "", val.replace(",", ""))
                try:
                    record["award_value"] = float(cleaned) if cleaned else 0.0
                except ValueError:
                    record["award_value"] = 0.0

            # Vendor normalization
            vendor = record.get("vendor_name") or ""
            record["vendor_name_normalized"] = (
                _VENDOR_SUFFIX_RE.sub("", vendor).strip().lower()
            )

            # Validate required fields
            missing = [
                f
                for f in _REQUIRED_FIELDS
                if not record.get(f)
                and not (f == "award_value" and record.get(f) == 0.0)
            ]
            # award_value of 0 is technically present
            if "award_value" in missing and record.get("award_value") is not None:
                missing.remove("award_value")

            if missing:
                record["_rejection_reason"] = (
                    f"missing required field(s): {', '.join(missing)}"
                )
                rejected.append(record)
                continue

            # Deduplication
            dedup_key = (
                f"{str(record.get('solicitation_number', '')).lower()}"
                f"|{record.get('vendor_name_normalized', '')}"
            )
            if dedup_key in seen_keys:
                duplicates_removed += 1
                continue
            seen_keys.add(dedup_key)

            record.pop("_rejection_reason", None)
            valid.append(record)

        logger.info(
            "Inline normalization: %d valid, %d rejected, %d duplicates",
            len(valid),
            len(rejected),
            duplicates_removed,
        )
        return {
            "valid": valid,
            "rejected": rejected,
            "stats": {
                "total_input": len(raw_records),
                "valid_count": len(valid),
                "rejected_count": len(rejected),
                "duplicates_removed": duplicates_removed,
            },
        }

    except Exception as exc:
        logger.exception("normalize_award failed")
        return {
            "valid": [],
            "rejected": raw_records,
            "stats": {
                "total_input": len(raw_records),
                "valid_count": 0,
                "rejected_count": len(raw_records),
                "duplicates_removed": 0,
            },
        }


# ---------------------------------------------------------------------------
# 4. ingest_awards
# ---------------------------------------------------------------------------


async def ingest_awards(
    source: str = "all",
    max_pages: int = 50,
    since_date: str | None = None,
) -> dict[str, Any]:
    """End-to-end pipeline: scrape, normalize, and store awards in Supabase.

    Orchestrates the full ingestion flow:
      1. Scrape records from the specified source(s).
      2. Normalize and validate the raw records.
      3. Build the ``content`` field for future embedding.
      4. Upsert valid records into the ``awards`` table.

    Args:
        source: Which source to scrape — ``"all"``, ``"pspc"``, or
            ``"canadabuys"``.
        max_pages: Maximum pages to scrape per source.
        since_date: Only include awards on or after this ISO date.

    Returns:
        Dict with keys ``source``, ``scraped``, ``normalized``, ``stored``,
        ``rejected``, and ``errors`` (list of error strings).
    """
    logger.info(
        "ingest_awards called (source=%s, max_pages=%d, since_date=%s)",
        source,
        max_pages,
        since_date,
    )

    errors: list[str] = []
    all_raw_records: list[dict[str, Any]] = []

    # --- Step 1: Scrape ----------------------------------------------------
    if source in ("all", "canadabuys"):
        cb_result = await scrape_canadabuys(
            max_pages=max_pages, since_date=since_date
        )
        if cb_result.get("error"):
            errors.append(f"canadabuys scrape error: {cb_result['error']}")
        all_raw_records.extend(cb_result.get("records", []))

    if source in ("all", "pspc"):
        pspc_result = await scrape_pspc_awards(
            max_pages=max_pages, since_date=since_date
        )
        if pspc_result.get("error"):
            errors.append(f"pspc scrape error: {pspc_result['error']}")
        all_raw_records.extend(pspc_result.get("records", []))

    scraped_count = len(all_raw_records)
    logger.info("Total scraped records: %d", scraped_count)

    if scraped_count == 0:
        return {
            "source": source,
            "scraped": 0,
            "normalized": 0,
            "stored": 0,
            "rejected": 0,
            "errors": errors or ["No records scraped from any source."],
        }

    # --- Step 2: Normalize -------------------------------------------------
    norm_result = await normalize_award(all_raw_records)
    valid_records = norm_result.get("valid", [])
    rejected_records = norm_result.get("rejected", [])
    normalized_count = len(valid_records)
    rejected_count = len(rejected_records)

    logger.info(
        "Normalization: %d valid, %d rejected", normalized_count, rejected_count
    )

    if normalized_count == 0:
        return {
            "source": source,
            "scraped": scraped_count,
            "normalized": 0,
            "stored": 0,
            "rejected": rejected_count,
            "errors": errors or ["All records were rejected during normalization."],
        }

    # --- Step 3: Build content field for embeddings ------------------------
    for record in valid_records:
        title = record.get("title") or ""
        department = record.get("department") or ""
        vendor_name = record.get("vendor_name") or ""
        naics_code = record.get("naics_code") or ""
        description = record.get("description") or ""
        record["content"] = (
            f"{title} | {department} | {vendor_name} | {naics_code} | {description}"
        )

    # --- Step 4: Upsert into Supabase -------------------------------------
    stored_count = 0
    try:
        client = _get_supabase()

        # Prepare records for upsert — keep only columns that match the
        # awards table schema and remove internal helper keys.
        _AWARDS_COLUMNS = {
            "solicitation_number",
            "title",
            "vendor_name",
            "vendor_id",
            "department",
            "category",
            "naics_code",
            "award_value",
            "award_date",
            "contract_period_start",
            "contract_period_end",
            "source",
            "source_url",
            "description",
            "raw_data",
            "content",
        }

        db_records: list[dict[str, Any]] = []
        for record in valid_records:
            db_record = {
                k: v for k, v in record.items() if k in _AWARDS_COLUMNS
            }
            # Ensure raw_data is JSON-serialisable
            if "raw_data" in db_record and not isinstance(
                db_record["raw_data"], (dict, list)
            ):
                db_record["raw_data"] = {"value": str(db_record["raw_data"])}
            db_records.append(db_record)

        # Upsert in batches of 500 to avoid payload limits
        BATCH_SIZE = 500
        for i in range(0, len(db_records), BATCH_SIZE):
            batch = db_records[i : i + BATCH_SIZE]
            try:
                response = (
                    client.table("awards")
                    .upsert(batch, on_conflict="solicitation_number")
                    .execute()
                )
                batch_stored = len(response.data) if response.data else len(batch)
                stored_count += batch_stored
                logger.info(
                    "Upserted batch %d-%d: %d records",
                    i,
                    i + len(batch),
                    batch_stored,
                )
            except Exception as exc:
                error_msg = f"Upsert batch {i}-{i + len(batch)} failed: {exc}"
                logger.error(error_msg)
                errors.append(error_msg)

    except Exception as exc:
        error_msg = f"Supabase storage failed: {exc}"
        logger.exception(error_msg)
        errors.append(error_msg)

    logger.info(
        "ingest_awards complete: scraped=%d, normalized=%d, stored=%d, rejected=%d",
        scraped_count,
        normalized_count,
        stored_count,
        rejected_count,
    )

    return {
        "source": source,
        "scraped": scraped_count,
        "normalized": normalized_count,
        "stored": stored_count,
        "rejected": rejected_count,
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# 5. get_latest_awards
# ---------------------------------------------------------------------------


async def get_latest_awards(
    department: str | None = None,
    naics_code: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """Query the latest awards from Supabase with optional filters.

    Args:
        department: Filter by department name (case-insensitive ``ilike``).
        naics_code: Filter by NAICS code (exact match).
        limit: Maximum number of records to return (default 50).

    Returns:
        Dict with keys ``awards`` (list[dict]) and ``count`` (int).
        On error, includes ``error`` (str) with empty results.
    """
    logger.info(
        "get_latest_awards called (department=%s, naics=%s, limit=%d)",
        department,
        naics_code,
        limit,
    )

    try:
        client = _get_supabase()
        query = client.table("awards").select("*")

        if department:
            query = query.ilike("department", f"%{department}%")
        if naics_code:
            query = query.eq("naics_code", naics_code)

        query = query.order("award_date", desc=True).limit(limit)
        response = query.execute()

        awards = response.data or []
        logger.info("get_latest_awards returned %d records", len(awards))
        return {
            "awards": awards,
            "count": len(awards),
        }

    except Exception as exc:
        logger.exception("get_latest_awards failed")
        return {
            "error": str(exc),
            "awards": [],
            "count": 0,
        }
