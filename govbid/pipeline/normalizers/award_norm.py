"""
Award data normalizer for GovBid AI (B13).

Takes raw scraped data from PSPC / CanadaBuys scrapers, normalises field names
to match the ``awards`` table schema, cleans values, validates required fields,
and de-duplicates on (solicitation_number + vendor_name).

Usage:
    from govbid.pipeline.normalizers.award_norm import normalize_awards

    valid, rejected, stats = normalize_awards(raw_records)
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Any

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Department abbreviation mapping (common Canadian federal departments)
# ---------------------------------------------------------------------------

_DEPARTMENT_ALIASES: dict[str, str] = {
    # Defence
    "dnd": "Department of National Defence",
    "national defence": "Department of National Defence",
    "dept of national defence": "Department of National Defence",
    "department of national defence": "Department of National Defence",
    # PSPC
    "pspc": "Public Services and Procurement Canada",
    "pwgsc": "Public Services and Procurement Canada",
    "public works": "Public Services and Procurement Canada",
    "public services and procurement canada": "Public Services and Procurement Canada",
    # ESDC
    "esdc": "Employment and Social Development Canada",
    "employment and social development canada": "Employment and Social Development Canada",
    # SSC
    "ssc": "Shared Services Canada",
    "shared services canada": "Shared Services Canada",
    # IRCC
    "ircc": "Immigration, Refugees and Citizenship Canada",
    "immigration refugees and citizenship canada": "Immigration, Refugees and Citizenship Canada",
    # CRA
    "cra": "Canada Revenue Agency",
    "canada revenue agency": "Canada Revenue Agency",
    # TC
    "tc": "Transport Canada",
    "transport canada": "Transport Canada",
    # ECCC
    "eccc": "Environment and Climate Change Canada",
    "environment and climate change canada": "Environment and Climate Change Canada",
    # HC
    "hc": "Health Canada",
    "health canada": "Health Canada",
    # ISED
    "ised": "Innovation, Science and Economic Development Canada",
    "innovation science and economic development canada": "Innovation, Science and Economic Development Canada",
    # GAC
    "gac": "Global Affairs Canada",
    "global affairs canada": "Global Affairs Canada",
    # TBS
    "tbs": "Treasury Board of Canada Secretariat",
    "treasury board": "Treasury Board of Canada Secretariat",
    "treasury board of canada secretariat": "Treasury Board of Canada Secretariat",
    # NRCan
    "nrcan": "Natural Resources Canada",
    "natural resources canada": "Natural Resources Canada",
    # RCMP
    "rcmp": "Royal Canadian Mounted Police",
    "royal canadian mounted police": "Royal Canadian Mounted Police",
    # CSC
    "csc": "Correctional Service of Canada",
    "correctional service of canada": "Correctional Service of Canada",
    # CBSA
    "cbsa": "Canada Border Services Agency",
    "canada border services agency": "Canada Border Services Agency",
    # DFO
    "dfo": "Fisheries and Oceans Canada",
    "fisheries and oceans canada": "Fisheries and Oceans Canada",
    # ISC
    "isc": "Indigenous Services Canada",
    "indigenous services canada": "Indigenous Services Canada",
    # PHAC
    "phac": "Public Health Agency of Canada",
    "public health agency of canada": "Public Health Agency of Canada",
    # StatCan
    "statcan": "Statistics Canada",
    "statistics canada": "Statistics Canada",
    # VAC
    "vac": "Veterans Affairs Canada",
    "veterans affairs canada": "Veterans Affairs Canada",
    # PCO
    "pco": "Privy Council Office",
    "privy council office": "Privy Council Office",
}

# ---------------------------------------------------------------------------
# Field-name mapping (raw -> canonical column name)
# Covers common scraper field variations.
# ---------------------------------------------------------------------------

_FIELD_MAP: dict[str, str] = {
    # solicitation number
    "solicitation_number": "solicitation_number",
    "solicitation_no": "solicitation_number",
    "solicitation_id": "solicitation_number",
    "solicitationNumber": "solicitation_number",
    "reference_number": "solicitation_number",
    "ref_number": "solicitation_number",
    # vendor
    "vendor_name": "vendor_name",
    "vendorName": "vendor_name",
    "vendor": "vendor_name",
    "supplier": "vendor_name",
    "supplier_name": "vendor_name",
    "company_name": "vendor_name",
    # vendor_name_normalized (kept if present, otherwise generated)
    "vendor_name_normalized": "vendor_name_normalized",
    # title
    "title": "title",
    "award_title": "title",
    "contract_title": "title",
    "description_en": "title",
    # description
    "description": "description",
    "award_description": "description",
    "details": "description",
    # award value
    "award_value": "award_value",
    "contract_value": "award_value",
    "value": "award_value",
    "total_value": "award_value",
    "amount": "award_value",
    "awardValue": "award_value",
    # department
    "department": "department",
    "dept": "department",
    "organization": "department",
    "owner_org": "department",
    "ownerOrg": "department",
    # award date
    "award_date": "award_date",
    "awardDate": "award_date",
    "contract_date": "award_date",
    "date": "award_date",
    # end date
    "end_date": "end_date",
    "expiry_date": "end_date",
    "contract_end_date": "end_date",
    # NAICS
    "naics_code": "naics_code",
    "naics": "naics_code",
    "naicsCode": "naics_code",
    # GSIN / commodity
    "gsin_code": "gsin_code",
    "gsin": "gsin_code",
    "commodity_code": "gsin_code",
    # procurement strategy
    "procurement_strategy": "procurement_strategy",
    "strategy": "procurement_strategy",
    # source URL
    "source_url": "source_url",
    "url": "source_url",
    "link": "source_url",
}

# Suffixes to strip for vendor dedup matching
_VENDOR_SUFFIXES = re.compile(
    r"\s*[,.]?\s*\b("
    r"inc\.?|incorporated|ltd\.?|limited|llc|l\.l\.c\.?|"
    r"corp\.?|corporation|co\.?|company|"
    r"ltée?|enr\.?|s\.?a\.?r\.?l\.?"
    r")\s*[.]?\s*$",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Cleaning helpers
# ---------------------------------------------------------------------------


def _normalise_field_name(raw_key: str) -> str:
    """Map a raw field name to the canonical column name, or return as-is."""
    return _FIELD_MAP.get(raw_key, _FIELD_MAP.get(raw_key.lower(), raw_key))


def _clean_department(value: str | None) -> str | None:
    """Standardise a department name using known aliases."""
    if not value:
        return None
    lookup = value.strip().lower()
    return _DEPARTMENT_ALIASES.get(lookup, value.strip())


def _normalise_vendor(name: str | None) -> str | None:
    """Strip legal suffixes for dedup matching.  Returns normalised lowercase."""
    if not name:
        return None
    cleaned = _VENDOR_SUFFIXES.sub("", name.strip()).strip()
    return cleaned.lower()


_CURRENCY_NOISE = re.compile(r"\b(?:CAD|USD|CDN)\b|CA\$|US\$|\$", re.IGNORECASE)


def _clean_currency(value: Any) -> float | None:
    """Parse a currency value to a float.

    Handles strings like ``"$1,234,567.89"``, ``"CAD 500.00"``, or plain
    numbers.  Returns ``None`` on failure.
    """
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str):
        return None
    # Remove currency codes/symbols wherever they appear ("$1,234.50 CAD", "CAD 500", "CA$5")
    s = _CURRENCY_NOISE.sub("", value.strip())
    # Remove thousands separators (incl. non-breaking spaces)
    s = s.replace(",", "").replace(" ", "").replace(" ", "")
    try:
        return float(s)
    except ValueError:
        return None


_DATE_FORMATS: list[str] = [
    "%Y-%m-%d",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M:%S.%f",
    "%Y-%m-%dT%H:%M:%SZ",
    "%Y-%m-%dT%H:%M:%S.%fZ",
    "%Y-%m-%dT%H:%M:%S%z",
    "%d/%m/%Y",
    "%m/%d/%Y",
    "%d-%m-%Y",
    "%B %d, %Y",
    "%b %d, %Y",
    "%Y/%m/%d",
]


def _clean_date(value: Any) -> str | None:
    """Parse a date value to ISO 8601 (YYYY-MM-DD).  Returns None on failure."""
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
    logger.debug("Unable to parse date: %r", value)
    return None


def _validate_naics(value: Any) -> str | None:
    """Validate and return a 6-digit NAICS code, or None."""
    if value is None:
        return None
    s = str(value).strip()
    if re.fullmatch(r"\d{6}", s):
        return s
    # Try stripping leading/trailing whitespace, dashes
    stripped = re.sub(r"[^0-9]", "", s)
    if len(stripped) == 6:
        return stripped
    logger.debug("Invalid NAICS code: %r", value)
    return None


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

# Required fields that must be present and non-empty after normalisation
_REQUIRED_FIELDS = ("solicitation_number", "vendor_name", "award_value")


def normalize_awards(
    raw_records: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Normalise, validate, and deduplicate raw award records.

    Args:
        raw_records: List of dicts from a PSPC or CanadaBuys scraper.

    Returns:
        A 3-tuple of:
        - **valid_records** -- cleaned records ready for DB insertion.
        - **rejected_records** -- records that failed validation, each
          augmented with a ``_rejection_reason`` key.
        - **stats** -- summary dict with counts and rejection reasons.
    """
    valid: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    duplicates_removed = 0
    rejection_reasons: dict[str, int] = {}

    for raw in raw_records:
        # --- 1. Map field names -------------------------------------------
        record: dict[str, Any] = {}
        for key, val in raw.items():
            canonical = _normalise_field_name(key)
            record[canonical] = val

        # --- 2. Clean individual fields -----------------------------------
        record["department"] = _clean_department(record.get("department"))
        record["award_value"] = _clean_currency(record.get("award_value"))
        record["award_date"] = _clean_date(record.get("award_date"))
        record["end_date"] = _clean_date(record.get("end_date"))
        record["naics_code"] = _validate_naics(record.get("naics_code"))

        # Vendor normalisation (keep original, add normalised for matching)
        vendor_raw = record.get("vendor_name")
        if isinstance(vendor_raw, str):
            record["vendor_name"] = vendor_raw.strip()
        record["vendor_name_normalized"] = _normalise_vendor(
            record.get("vendor_name")
        )

        # Strip whitespace on string fields
        for field in ("solicitation_number", "title", "description"):
            v = record.get(field)
            if isinstance(v, str):
                record[field] = v.strip()

        # --- 3. Validate required fields ----------------------------------
        missing: list[str] = []
        for req in _REQUIRED_FIELDS:
            val = record.get(req)
            if val is None or (isinstance(val, str) and not val):
                missing.append(req)

        if missing:
            reason = f"missing required field(s): {', '.join(missing)}"
            record["_rejection_reason"] = reason
            rejected.append(record)
            rejection_reasons[reason] = rejection_reasons.get(reason, 0) + 1
            continue

        # --- 4. Deduplication by (solicitation_number, vendor_name) --------
        dedup_key = (
            str(record["solicitation_number"]).lower(),
            (record.get("vendor_name_normalized") or "").lower(),
        )
        composite = f"{dedup_key[0]}|{dedup_key[1]}"

        if composite in seen_keys:
            duplicates_removed += 1
            continue  # silently drop duplicate
        seen_keys.add(composite)

        # --- 5. Emit valid record -----------------------------------------
        # Remove internal helper keys before output
        record.pop("_rejection_reason", None)
        valid.append(record)

    stats: dict[str, Any] = {
        "total_input": len(raw_records),
        "valid": len(valid),
        "rejected": len(rejected),
        "duplicates_removed": duplicates_removed,
        "rejection_reasons": rejection_reasons,
    }

    logger.info(
        "normalize_awards complete: %d input -> %d valid, %d rejected, %d duplicates",
        stats["total_input"],
        stats["valid"],
        stats["rejected"],
        stats["duplicates_removed"],
    )
    return valid, rejected, stats


# ---------------------------------------------------------------------------
# Standalone testing
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(level=logging.DEBUG)

    sample_raw = [
        {
            "solicitation_no": "W8474-23-0001",
            "vendorName": "Acme Solutions Inc.",
            "awardValue": "$1,234,567.89",
            "dept": "DND",
            "awardDate": "2024-03-15",
            "naics": "541512",
        },
        {
            "solicitation_no": "W8474-23-0001",
            "vendor": "Acme Solutions Inc",
            "value": "CAD 1234567.89",
            "organization": "Department of National Defence",
            "date": "March 15, 2024",
            "naicsCode": "541512",
        },
        {
            "reference_number": "EN578-22-0005",
            "supplier_name": "TechCorp Ltd.",
            "amount": "500000",
            "owner_org": "SSC",
            "contract_date": "2024/01/10",
            "naics": "541519",
        },
        {
            # Missing required fields
            "title": "Incomplete Record",
            "department": "PSPC",
        },
    ]

    valid_records, rejected_records, run_stats = normalize_awards(sample_raw)

    print("\n=== Valid Records ===")
    for rec in valid_records:
        print(rec)

    print("\n=== Rejected Records ===")
    for rec in rejected_records:
        print(rec)

    print("\n=== Stats ===")
    for k, v in run_stats.items():
        print(f"  {k}: {v}")
