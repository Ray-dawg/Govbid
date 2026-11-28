"""Parse a CanadaBuys open-data tender-notice CSV into validated, normalized tenders.

Source: the official files published under the Open Government Licence - Canada
(https://open.canada.ca/data/en/dataset/6abd20d4-7a1c-4b38-baa2-9525d0bb2fd2). Column meanings
and patterns come from the published data dictionary; every assumption that is NOT in that
dictionary is called out below.

Fail closed, in two layers:
  * STRUCTURE: a file that is not valid UTF-8 CSV, lacks a column we depend on, or repeats a
    column name is refused whole (``FeedFormatError``): it means the format changed or the download
    is damaged, and guessing would put wrong data into bids.
  * ROW: a row that is malformed, ambiguous or implausible is *rejected* with its reason and never
    stored as a tender. The caller decides whether too many rejections invalidate the file.

Everything in a row is untrusted text (it was typed by procurement officers and can contain
anything). It is cleaned for storage (entities decoded, tags and control characters removed) and
is never interpreted.
"""

from __future__ import annotations

import csv
import hashlib
import html
import json
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

# Closing times are published as local wall-clock values in a FIXED UTC-05:00 offset: the data
# dictionary states that "the dates/times displayed are all in UTC-0500 ... Eastern STANDARD
# time", and that during daylight saving a value of 13:00 means 2 pm in Ottawa. So the instant is
# the value plus five hours, all year round. (Dictionary entry: tenderClosingDate.)
FEED_UTC_OFFSET = timezone(timedelta(hours=-5), "UTC-05:00")

# Columns we read. A file missing any of these is refused. Other columns are kept in ``raw``.
COL_REFERENCE = "referenceNumber-numeroReference"
COL_AMENDMENT = "amendmentNumber-numeroModification"
COL_SOLICITATION = "solicitationNumber-numeroSollicitation"
COL_TITLE_EN = "title-titre-eng"
COL_TITLE_FR = "title-titre-fra"
COL_PUBLISHED = "publicationDate-datePublication"
COL_CLOSING = "tenderClosingDate-appelOffresDateCloture"
COL_AMENDMENT_DATE = "amendmentDate-dateModification"
COL_STATUS = "tenderStatus-appelOffresStatut-eng"
COL_CATEGORY = "procurementCategory-categorieApprovisionnement"
COL_NOTICE_TYPE = "noticeType-avisType-eng"
COL_METHOD = "procurementMethod-methodeApprovisionnement-eng"
COL_CRITERIA = "selectionCriteria-criteresSelection-eng"
COL_GSIN = "gsin-nibs"
COL_UNSPSC = "unspsc"
COL_ENTITY_EN = "contractingEntityName-nomEntitContractante-eng"
COL_NOTICE_URL = "noticeURL-URLavis-eng"
COL_ATTACHMENTS = "attachment-piecesJointes-eng"
COL_DESC_EN = "tenderDescription-descriptionAppelOffres-eng"
COL_DESC_FR = "tenderDescription-descriptionAppelOffres-fra"

REQUIRED_COLUMNS = frozenset(
    {
        COL_REFERENCE,
        COL_AMENDMENT,
        COL_SOLICITATION,
        COL_TITLE_EN,
        COL_TITLE_FR,
        COL_PUBLISHED,
        COL_CLOSING,
        COL_AMENDMENT_DATE,
        COL_STATUS,
        COL_CATEGORY,
        COL_NOTICE_TYPE,
        COL_METHOD,
        COL_CRITERIA,
        COL_GSIN,
        COL_UNSPSC,
        COL_ENTITY_EN,
        COL_NOTICE_URL,
        COL_ATTACHMENTS,
        COL_DESC_EN,
        COL_DESC_FR,
    }
)

STATUS_OPEN = "Open"
STATUS_EXPIRED = "Expired"
STATUS_CANCELLED = "Cancelled"
KNOWN_STATUSES = frozenset({STATUS_OPEN, STATUS_EXPIRED, STATUS_CANCELLED})

# Procurement categories defined by the data dictionary.
CATEGORY_GOODS = "GD"
CATEGORY_SERVICES = "SRV"
CATEGORY_SERVICES_RELATED_TO_GOODS = "SRVTGD"
CATEGORY_CONSTRUCTION = "CNST"
KNOWN_CATEGORIES = frozenset(
    {CATEGORY_GOODS, CATEGORY_SERVICES, CATEGORY_SERVICES_RELATED_TO_GOODS, CATEGORY_CONSTRUCTION}
)

SCOPE_IN = "in_scope"
SCOPE_OUT = "out_of_scope"
SCOPE_UNKNOWN = "unknown"

MAX_FIELD_CHARS = 200_000  # a single cell larger than this is not a tender description
MAX_ROW_REJECT_SAMPLE = 4_000  # characters of a rejected row kept as evidence

_REFERENCE_RE = re.compile(r"^[\w.:/\-]{3,200}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")
_TAG_RE = re.compile(r"<[^>]{0,2000}>")
_BREAK_RE = re.compile(r"(?i)<\s*(?:br\s*/?|/p|/div|/li|/tr)\s*>")
_ENTITY_RE = re.compile(r"&(?:#\d+|#x[0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]{1,31});")
_URL_SPLIT_RE = re.compile(r"\s*,\s*(?=https?://)|\s+")


# Columns the published dictionary defines, matched by prefix: a column the publisher adds later is
# reported (``ParsedFeed.unknown_columns``) but is not fatal, while a renamed REQUIRED column is.
_KNOWN_COLUMN_PREFIXES = (
    "title-",
    "referenceNumber-",
    "amendmentNumber-",
    "solicitationNumber-",
    "publicationDate-",
    "tenderClosingDate-",
    "amendmentDate-",
    "expectedContract",
    "tenderStatus-",
    "gsin",
    "unspsc",
    "procurementCategory-",
    "noticeType-",
    "procurementMethod-",
    "selectionCriteria-",
    "limitedTenderingReason-",
    "tradeAgreements-",
    "regionsOf",
    "contractingEntity",
    "endUserEntities",
    "contactInfo",
    "noticeURL-",
    "attachment-",
    "tenderDescription-",
)


class FeedFormatError(Exception):
    """The file as a whole cannot be trusted (not UTF-8 CSV, columns missing, ...)."""


@dataclass(frozen=True)
class Reject:
    row_number: int  # 1 = first data row
    reference_number: str | None
    reason: str
    raw: dict[str, Any]


@dataclass(frozen=True)
class Tender:
    """One notice, as published and normalized. ``raw`` is the row exactly as it came."""

    row_number: int
    reference_number: str
    amendment_number: str
    solicitation_number: str | None
    title_en: str
    title_fr: str
    description_en: str
    description_fr: str
    status: str
    published_date: date | None
    closing_at: datetime | None  # timezone-aware
    amendment_date: date | None
    categories: tuple[str, ...]
    scope_status: str
    scope_reason: str
    notice_type: str | None
    procurement_method: str | None
    selection_criteria: str | None
    entity_name: str | None
    notice_url: str | None
    attachment_urls: tuple[str, ...]
    extra: dict[str, Any]
    raw: dict[str, str] = field(repr=False)
    content_hash: str = ""

    def record(self) -> dict[str, Any]:
        """The normalized fields as JSON-safe data (what a ``tender_versions`` row stores)."""
        return {
            "reference_number": self.reference_number,
            "amendment_number": self.amendment_number,
            "solicitation_number": self.solicitation_number,
            "title_en": self.title_en,
            "title_fr": self.title_fr,
            "description_en": self.description_en,
            "description_fr": self.description_fr,
            "status": self.status,
            "published_date": self.published_date.isoformat() if self.published_date else None,
            "closing_at": self.closing_at.isoformat() if self.closing_at else None,
            "amendment_date": self.amendment_date.isoformat() if self.amendment_date else None,
            "categories": list(self.categories),
            "scope_status": self.scope_status,
            "scope_reason": self.scope_reason,
            "notice_type": self.notice_type,
            "procurement_method": self.procurement_method,
            "selection_criteria": self.selection_criteria,
            "entity_name": self.entity_name,
            "notice_url": self.notice_url,
            "attachment_urls": list(self.attachment_urls),
            "extra": self.extra,
        }


@dataclass
class ParsedFeed:
    columns: list[str]
    unknown_columns: list[str]
    row_count: int  # data rows seen in the file (accepted + rejected)
    tenders: list[Tender]
    rejects: list[Reject]

    @property
    def reject_ratio(self) -> float:
        return len(self.rejects) / self.row_count if self.row_count else 0.0


# ------------------------------------------------------------------------------ cleaning


def clean_text(value: str | None, *, keep_newlines: bool = True) -> str:
    """Plain text from a feed cell: entities decoded, tags and control characters removed."""
    if not value:
        return ""
    text = value
    for _ in range(2):  # a few cells are double-escaped (&amp;eacute;); two passes is enough
        if not _ENTITY_RE.search(text):
            break
        text = html.unescape(text)
    text = _BREAK_RE.sub("\n", text)
    text = _TAG_RE.sub(" ", text)
    text = unicodedata.normalize("NFC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ")
    text = "".join(
        ch
        for ch in text
        if ch in "\n\t" or (unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co", "Cn"))
    )
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.split("\n")]
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text if keep_newlines else re.sub(r"\s+", " ", text)


def starred_items(value: str | None) -> list[str]:
    """``'*GD\\n*SRV'`` -> ``['GD', 'SRV']`` (the dictionary's list format)."""
    items: list[str] = []
    for part in (value or "").replace("\r", "\n").split("\n"):
        item = clean_text(part.strip().lstrip("*"), keep_newlines=False)
        if item and item not in items:
            items.append(item)
    return items


def parse_date(value: str, label: str) -> date | None:
    value = value.strip()
    if not value:
        return None
    if not _DATE_RE.match(value):
        raise ValueError(f"{label} is not YYYY-MM-DD: {value[:40]!r}")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{label} is not a real date: {value!r}") from None


def parse_closing(value: str) -> datetime | None:
    value = value.strip()
    if not value:
        return None
    if not _DATETIME_RE.match(value):
        raise ValueError(f"closing date is not YYYY-MM-DDTHH:MM:SS: {value[:40]!r}")
    try:
        return datetime.fromisoformat(value).replace(tzinfo=FEED_UTC_OFFSET)
    except ValueError:
        raise ValueError(f"closing date is not a real date/time: {value!r}") from None


def split_urls(value: str) -> tuple[list[str], int]:
    """(valid https URLs in order, count of entries dropped as unusable)."""
    urls: list[str] = []
    dropped = 0
    for entry in _URL_SPLIT_RE.split(value.strip()):
        entry = entry.strip().strip(",;")
        if not entry:
            continue
        parts = urlsplit(entry)
        if parts.scheme not in ("http", "https") or not parts.netloc or parts.username:
            dropped += 1
            continue
        if entry not in urls:
            urls.append(entry)
    return urls, dropped


def classify_scope(categories: list[str]) -> tuple[str, str]:
    """The owner's scope (goods, services, goods related to services) from the feed's categories.

    Conservative on purpose: only a notice that is clearly outside scope is ``out_of_scope``.
    Anything unclear is ``unknown`` and reaches a human, never silently dropped.
    """
    cats = set(categories)
    if not cats:
        return SCOPE_UNKNOWN, "the notice publishes no procurement category"
    unrecognised = cats - KNOWN_CATEGORIES
    if unrecognised:
        return (
            SCOPE_UNKNOWN,
            f"unrecognised procurement category: {', '.join(sorted(unrecognised))}",
        )
    if cats == {CATEGORY_CONSTRUCTION}:
        return (
            SCOPE_OUT,
            "construction only (owner scope: goods, services, goods related to services)",
        )
    if CATEGORY_CONSTRUCTION in cats:
        return SCOPE_UNKNOWN, "construction combined with other categories; a human decides"
    return SCOPE_IN, "goods and/or services"


# ------------------------------------------------------------------------------ parsing


def _content_hash(raw: dict[str, str]) -> str:
    canonical = json.dumps(raw, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _opt(value: str | None, *, limit: int = 500) -> str | None:
    cleaned = clean_text(value, keep_newlines=False)
    return cleaned[:limit] if cleaned else None


def _build_tender(row_number: int, raw: dict[str, str]) -> Tender:
    """Validate one row. Raises ``ValueError`` with the reason the row cannot be used."""
    for key, value in raw.items():
        if len(value) > MAX_FIELD_CHARS:
            raise ValueError(f"column {key!r} is implausibly large ({len(value)} characters)")

    reference = raw[COL_REFERENCE].strip()
    if not _REFERENCE_RE.match(reference):
        raise ValueError(f"reference number is missing or malformed: {reference[:60]!r}")

    status = raw[COL_STATUS].strip()
    if status not in KNOWN_STATUSES:
        raise ValueError(f"unknown tender status: {status[:40]!r}")

    amendment = clean_text(raw[COL_AMENDMENT], keep_newlines=False)[:20] or "000"

    title_en = clean_text(raw[COL_TITLE_EN], keep_newlines=False)
    title_fr = clean_text(raw[COL_TITLE_FR], keep_newlines=False)
    if not title_en and not title_fr:
        raise ValueError("the notice has no title in either language")

    published = parse_date(raw[COL_PUBLISHED], "publication date")
    amendment_date = parse_date(raw[COL_AMENDMENT_DATE], "amendment date")
    closing = parse_closing(raw[COL_CLOSING])
    if status == STATUS_OPEN and closing is None:
        raise ValueError("an open tender with no closing date cannot be tracked")

    categories = starred_items(raw[COL_CATEGORY])
    scope_status, scope_reason = classify_scope(categories)

    attachments, dropped = split_urls(raw[COL_ATTACHMENTS])
    notice_urls, dropped_notice = split_urls(raw[COL_NOTICE_URL])

    extra: dict[str, Any] = {
        "gsin": starred_items(raw[COL_GSIN]),
        "unspsc": starred_items(raw[COL_UNSPSC]),
        "unspsc_description": starred_items(raw.get("unspscDescription-eng")),
        "gsin_description": starred_items(raw.get("gsinDescription-nibsDescription-eng")),
        "trade_agreements": starred_items(raw.get("tradeAgreements-accordsCommerciaux-eng")),
        "regions_of_delivery": starred_items(raw.get("regionsOfDelivery-regionsLivraison-eng")),
        "regions_of_opportunity": starred_items(
            raw.get("regionsOfOpportunity-regionAppelOffres-eng")
        ),
        "limited_tendering_reason": _opt(
            raw.get("limitedTenderingReason-raisonAppelOffresLimite-eng")
        ),
        "expected_contract_start": _opt(
            raw.get("expectedContractStartDate-dateDebutContratPrevue")
        ),
        "expected_contract_end": _opt(raw.get("expectedContractEndDate-dateFinContratPrevue")),
        "entity_name_fr": _opt(raw.get("contractingEntityName-nomEntitContractante-fra")),
        "contact_name": _opt(raw.get("contactInfoName-informationsContactNom")),
        "contact_email": _opt(raw.get("contactInfoEmail-informationsContactCourriel"), limit=320),
        "contact_phone": _opt(raw.get("contactInfoPhone-contactInfoTelephone"), limit=60),
        # Entries in the attachment/notice columns that were not usable web addresses. A human
        # must see these: a missing document is never silently ignored (Phase 4).
        "dropped_attachment_entries": dropped,
        "dropped_notice_url_entries": dropped_notice,
        "attachments_fr": split_urls(raw.get("attachment-piecesJointes-fra", ""))[0],
    }

    tender = Tender(
        row_number=row_number,
        reference_number=reference,
        amendment_number=amendment,
        solicitation_number=_opt(raw[COL_SOLICITATION], limit=300),
        title_en=title_en,
        title_fr=title_fr,
        description_en=clean_text(raw[COL_DESC_EN]),
        description_fr=clean_text(raw[COL_DESC_FR]),
        status=status,
        published_date=published,
        closing_at=closing,
        amendment_date=amendment_date,
        categories=tuple(categories),
        scope_status=scope_status,
        scope_reason=scope_reason,
        notice_type=_opt(raw[COL_NOTICE_TYPE]),
        procurement_method=_opt(raw[COL_METHOD]),
        selection_criteria=_opt(raw[COL_CRITERIA]),
        entity_name=_opt(raw[COL_ENTITY_EN]),
        notice_url=notice_urls[0] if notice_urls else None,
        attachment_urls=tuple(attachments),
        extra=extra,
        raw=raw,
        content_hash=_content_hash(raw),
    )
    return tender


def parse_feed(path: Path, *, only_references: frozenset[str] | None = None) -> ParsedFeed:
    """Parse the CSV at ``path``.

    ``only_references`` keeps just those notices (used for the large per-fiscal-year status
    files, where only tenders we already track matter); every row is still validated structurally.
    """
    csv.field_size_limit(MAX_FIELD_CHARS * 4)
    try:
        handle = path.open("r", encoding="utf-8-sig", newline="", errors="strict")
    except OSError as exc:
        raise FeedFormatError(f"cannot open the downloaded file: {exc}") from None

    tenders: list[Tender] = []
    rejects: list[Reject] = []
    seen: dict[str, int] = {}
    ambiguous: set[str] = set()
    row_count = 0
    try:
        with handle:
            reader = csv.reader(handle, strict=True)
            try:
                header = next(reader)
            except StopIteration:
                raise FeedFormatError("the file is empty") from None
            except (csv.Error, UnicodeDecodeError) as exc:
                raise FeedFormatError(f"the header cannot be read: {exc}") from None
            header = [h.strip() for h in header]
            if len(set(header)) != len(header):
                raise FeedFormatError("the header repeats a column name")
            missing = sorted(REQUIRED_COLUMNS - set(header))
            if missing:
                raise FeedFormatError(f"the file lacks required columns: {', '.join(missing)}")
            unknown = sorted(h for h in header if not h.startswith(_KNOWN_COLUMN_PREFIXES))
            width = len(header)
            index = {name: i for i, name in enumerate(header)}
            ref_i = index[COL_REFERENCE]

            while True:
                try:
                    cells = next(reader)
                except StopIteration:
                    break
                except (csv.Error, UnicodeDecodeError) as exc:
                    raise FeedFormatError(
                        f"the file is damaged near data row {row_count + 1}: {exc}"
                    ) from None
                if not cells:  # a blank line
                    continue
                row_count += 1
                ref_hint = cells[ref_i].strip()[:200] if len(cells) > ref_i else None
                if len(cells) != width:
                    rejects.append(
                        Reject(
                            row_count,
                            ref_hint,
                            f"row has {len(cells)} fields, the header has {width}",
                            {"fields": [c[:200] for c in cells[:8]]},
                        )
                    )
                    continue
                raw = dict(zip(header, cells, strict=True))
                reference = raw[COL_REFERENCE].strip()
                if reference in seen:
                    # The same notice twice in one file is ambiguous: which one is current?
                    ambiguous.add(reference)
                    rejects.append(
                        Reject(row_count, reference, "reference number appears more than once", {})
                    )
                    continue
                seen[reference] = row_count
                if only_references is not None and reference not in only_references:
                    continue
                try:
                    tenders.append(_build_tender(row_count, raw))
                except ValueError as exc:
                    rejects.append(Reject(row_count, ref_hint, str(exc), _sample(raw)))
    except UnicodeDecodeError as exc:
        raise FeedFormatError(f"the file is not valid UTF-8: {exc}") from None
    except csv.Error as exc:
        raise FeedFormatError(f"the file is not valid CSV: {exc}") from None

    if ambiguous:
        # Drop the first occurrence too: neither copy can be trusted.
        tenders = [t for t in tenders if t.reference_number not in ambiguous]
        for reference in sorted(ambiguous):
            rejects.append(
                Reject(
                    seen[reference],
                    reference,
                    "reference number appears more than once (first occurrence also refused)",
                    {},
                )
            )
    return ParsedFeed(header, unknown, row_count, tenders, rejects)


def _sample(raw: dict[str, str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    used = 0
    for key, value in raw.items():
        if not value:
            continue
        clipped = value[:300]
        used += len(clipped)
        if used > MAX_ROW_REJECT_SAMPLE:
            break
        out[key] = clipped
    return out
