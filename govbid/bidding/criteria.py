"""Mandatory (M) and rated (R) criteria, read out of tender documents by rules.

Government of Canada solicitations number their criteria ``M1``, ``M2`` ... and ``R1``, ``R2`` ... (also
``MT``/``RT``). The real documents recorded for the tests use exactly that, in running text and in
table rows (``M1 | The vendor must ...``). A criterion is its identifier plus the lines that follow it
until the next identifier or a blank line. The quotation is that exact span.

This is deliberately the boring half of requirement extraction: it finds what is numbered. What is not
numbered (a clause that says "the Bidder must hold ...") is the model stage's job, and every item it
returns must quote the document word for word (``extractor``).
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any

from govbid.classification import rules as R

_ID = re.compile(
    r"(?im)^[ \t]*(?:\|[ \t]*)?(?P<id>(?:MT|RT|M|R)\d{1,3}(?:\.\d{1,2})?)\b[ \t]*(?:[|:.\-–][ \t]*)?(?P<rest>.*)$"
)
_POINTS = re.compile(r"(\d{1,3})\s*(?:points?|pts?)\b", re.I)
_MAX_LEN = 900


@dataclass
class Criterion:
    criterion_id: str
    requirement_type: str  # mandatory | rated
    text: str
    quote: str
    source_id: str
    source_label: str
    page: int | None
    weight: float | None = None
    category: str = "technical"

    def as_json(self) -> dict[str, Any]:
        return asdict(self)


_CATEGORY = (
    ("security", re.compile(r"security|clearance|reliability status|secret", re.I)),
    (
        "certification",
        re.compile(r"\biso\b|certif|licen[cs]|accredit|registered|registration", re.I),
    ),
    ("insurance", re.compile(r"insurance|liability", re.I)),
    ("form", re.compile(r"\bform\b|declaration|template", re.I)),
    ("financial", re.compile(r"\bprices?\b|pricing|\bcosts?\b|\brates?\b|financial", re.I)),
    ("eligibility", re.compile(r"eligib|canadian|business number|indigenous|resident", re.I)),
)


def category_of(text: str) -> str:
    for name, rx in _CATEGORY:
        if rx.search(text):
            return name
    return "technical"


def extract_criteria(source: R.Source) -> list[Criterion]:
    text = source.text
    matches = list(_ID.finditer(text))
    out: list[Criterion] = []
    seen: set[tuple[str, str]] = set()
    for i, m in enumerate(matches):
        rest = m.group("rest").strip()
        if len(rest) < 12 or re.match(r"^[.\s]{3,}", rest) or re.search(r"\.{4,}\s*\d+\s*$", rest):
            continue  # a table-of-contents line or a stray identifier
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        # stop at a blank line: the next paragraph is not part of this criterion
        blank = text.find("\n\n", m.end(), end)
        if blank != -1:
            end = blank
        end = min(end, m.start() + _MAX_LEN)
        span = text[m.start() : end].rstrip()
        body = " ".join(span.split())
        ident = m.group("id").upper()
        key = (ident, body[:80])
        if key in seen:
            continue
        seen.add(key)
        points = _POINTS.search(body)
        kind = "mandatory" if ident.startswith("M") else "rated"
        out.append(
            Criterion(
                ident,
                kind,
                body,
                span,
                source.id,
                source.label,
                R._page_of(text, m.start()),
                float(points.group(1)) if points and kind == "rated" else None,
                category_of(body),
            )
        )
    return out


def extract_all(sources: list[R.Source]) -> list[Criterion]:
    out: list[Criterion] = []
    for s in sources:
        out.extend(extract_criteria(s))
    return out
