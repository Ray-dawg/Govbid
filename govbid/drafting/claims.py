"""Turn what a writer produced into text that may be shown: facts resolved, claims checked.

A writer cites a company fact as ``[[fact:<id>]]``. This module replaces the citation with the fact's own
statement, taken from the knowledge base at that moment, and only if the fact is verified, sourced and
unexpired. The writer cannot reword a claim, and cannot cite a fact that is not usable: the whole save is
refused. What the writer wrote around the citations is *prose*, and prose is checked as well:

  * ``[NEEDS INPUT: ...]`` is an explicit, blocking gap;
  * a sentence that states something about the company (a number, a credential, a past project, years of
    experience) without a citation is a blocking ``unsupported_claim``, unless the number is one the tender
    itself states;

Both are recorded as issues on the section and keep it a draft. The prose check is a backstop that
catches the obvious ways to slip a claim in; it is not a proof that prose is claim-free. The guarantee is
the first half: a company fact reaches a draft only by being rendered from a verified record.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from govbid.classification import rules as R
from govbid.db import Database
from govbid.kb.service import claim_hash

CITE = re.compile(r"\[\[\s*fact\s*:\s*([0-9a-fA-F-]{36})\s*\]\]")
NEEDS = re.compile(r"\[\s*NEEDS[ _]INPUT\s*:?\s*([^\]]*)\]", re.I)
_REF = re.compile(r"\[ref:[^\]]*\]", re.I)
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")

# something said about the company's credentials or history
_CREDENTIAL = re.compile(
    r"\biso\s?\d{4,5}\b|\bcontrolled goods\b|\bcgp\b|\bpsib\b|\bindigenous\b|\bcertified\b|\bcertification\b"
    r"|\bregistered\b|\baccredited\b|\blicen[cs]ed\b|\bsecurity clearance\b|\breliability status\b"
    r"|\btop secret\b|\bfacility security\b|\bcleared\b",
    re.I,
)
_HISTORY = re.compile(
    r"\b(?:we|our|the company|the firm|the contractor)\b[^.]{0,70}\b(?:has|have|had)\b[^.]{0,50}\b"
    r"(?:delivered|completed|managed|provided|supported|implemented|operated|built|deployed|worked|"
    r"experience|served)\b"
    r"|\bsuccessfully (?:delivered|completed|implemented|managed)\b"
    r"|\b\d+\+?\s*(?:years?|yrs)\b"
    r"|\bsince (?:19|20)\d{2}\b"
    r"|\bour (?:team|staff|employees|clients|customers|references|projects|portfolio|people)\b"
    r"[^.]{0,40}\b(?:of|include|includes|consists|consist|has|have|are)\b"
    r"|\btrack record\b|\bproven\b|\bextensive experience\b|\breferences? (?:include|available)\b",
    re.I,
)


class DraftError(ValueError):
    """A section cites something it may not. Nothing is stored."""


@dataclass
class Rendered:
    text: str
    fact_ids: list[str] = field(default_factory=list)
    snapshots: dict[str, str] = field(default_factory=dict)
    issues: list[dict[str, str]] = field(default_factory=list)

    @property
    def blocking(self) -> bool:
        return bool(self.issues)


def _numbers(text: str) -> set[str]:
    return {n.strip(",.").replace(",", "") for n in _NUMBER.findall(text)}


async def usable_facts_by_id(db: Database, ids: list[str]) -> dict[str, dict[str, Any]]:
    if not ids:
        return {}
    rows = await db.fetch_all(
        "SELECT * FROM kb_usable_facts WHERE id = ANY(%s)", ([uuid.UUID(i) for i in ids],)
    )
    return {str(r["id"]): r for r in rows}


async def render(db: Database, content: str, *, tender_text: str = "") -> Rendered:
    """Resolve citations, find gaps, check the prose. Raises :class:`DraftError` for a bad citation."""
    cited = [m.group(1).lower() for m in CITE.finditer(content)]
    try:
        for c in cited:
            uuid.UUID(c)
    except ValueError:
        raise DraftError("a fact citation is not a valid id") from None
    usable = await usable_facts_by_id(db, list(dict.fromkeys(cited)))
    missing = [c for c in dict.fromkeys(cited) if c not in usable]
    if missing:
        raise DraftError(
            "these cited facts are not verified, sourced and unexpired, so they may not appear in a "
            "draft: "
            + ", ".join(missing)
            + ". Cite only facts returned by list_company_facts, or write "
            "[NEEDS INPUT: what is missing]."
        )

    if re.search(r"\[\[\s*fact", CITE.sub("", content), re.I):
        # anything that looks like a citation but is not one must not reach a document as literal text
        raise DraftError("a fact citation is malformed; write it exactly as [[fact:<id>]]")

    snapshots = {c: claim_hash(usable[c]["statement"]) for c in usable}
    issues: list[dict[str, str]] = []
    allowed_numbers = _numbers(tender_text)
    out_parts: list[str] = []
    spans = R.sentences(content, wrapped=False)  # each line and each sentence on its own
    for a, b in spans:
        sentence = content[a:b]
        gap = NEEDS.search(sentence)
        if gap:
            issues.append(
                {
                    "code": "needs_input",
                    "detail": (gap.group(1).strip() or "information is missing"),
                    "sentence": NEEDS.sub("", sentence).strip()[:300],
                }
            )
        # A citation exempts the cited statement, never the words around it: the sentence is checked
        # with the citations taken out, and only what the cited facts themselves say counts as support.
        support = " ".join(usable[m.group(1).lower()]["statement"] for m in CITE.finditer(sentence))
        if not gap:
            problem = _unsupported(
                CITE.sub(" ", sentence), allowed_numbers | _numbers(support), support
            )
            if problem:
                issues.append(
                    {
                        "code": "unsupported_claim",
                        "detail": problem,
                        "sentence": sentence.strip()[:300],
                    }
                )
        out_parts.append(CITE.sub(lambda m: usable[m.group(1).lower()]["statement"], sentence))
    # re-join with the original separators between sentences
    text = _rejoin(content, spans, out_parts)
    return Rendered(text, list(snapshots), snapshots, issues)


def _rejoin(content: str, spans: list[tuple[int, int]], parts: list[str]) -> str:
    out: list[str] = []
    cursor = 0
    for (a, b), part in zip(spans, parts, strict=True):
        out.append(content[cursor:a])
        out.append(part)
        cursor = b
    out.append(content[cursor:])
    return "".join(out)


def _unsupported(sentence: str, allowed_numbers: set[str], support: str = "") -> str | None:
    """Why this uncited sentence reads as a claim about the company, or ``None``."""
    plain = _REF.sub(" ", sentence)
    if plain.lstrip().startswith("#") or len(plain.split()) < 4:
        return None  # a heading or a fragment
    has_ref = bool(_REF.search(sentence))
    unbacked = [
        m.group(0) for m in _CREDENTIAL.finditer(plain) if m.group(0).lower() not in support.lower()
    ]
    if unbacked and not has_ref:
        return "mentions a credential, registration or clearance without citing a verified fact"
    if _HISTORY.search(plain):
        return "states the company's experience or history without citing a verified fact"
    foreign = [
        n for n in _numbers(plain) if n not in allowed_numbers and len(n.replace(".", "")) > 1
    ]
    if foreign:
        return f"states a number ({', '.join(sorted(foreign)[:3])}) that neither the tender nor a cited fact supports"
    return None
