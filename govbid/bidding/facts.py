"""Facts a tender states, each with the words it was read from.

Same principle as the classifier: a fact needs a quotation, absence is not a fact, and the heuristics
err toward the side that costs a person a minute rather than a wrong bid. So a security requirement is
found generously (anything that is not clearly negated), a set-aside is found strictly (only a plain
statement that THIS tender is reserved), and "there are no security requirements" is a fact of its own
that can only reduce, never create, a stop.

Kinds:
  security     value {"status": "required" | "none", "levels": [...]}
  set_aside    value {"reserved_for": "indigenous", "conditional": bool}
  certification value {"name": "iso 9001" | "controlled goods"}
  value        value {"amount": float}            the highest amount a value sentence states
  insurance    value {"amount": float | None}
  form         value {"name": "Integrity Declaration Form"}
  validity     value {"days": int}
  page_limit   value {"pages": int}
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any

from govbid.classification import rules as R

SECURITY = "security"
SET_ASIDE = "set_aside"
CERTIFICATION = "certification"
VALUE = "value"
INSURANCE = "insurance"
FORM = "form"
VALIDITY = "validity"
PAGE_LIMIT = "page_limit"


@dataclass
class Fact:
    kind: str
    value: dict[str, Any]
    quote: str
    source_id: str
    source_label: str
    page: int | None = None
    ocr: bool = False
    note: str = ""

    def as_json(self) -> dict[str, Any]:
        return asdict(self)


# ------------------------------------------------------------------------------ security

_SEC_TERM = re.compile(
    r"security (?:requirements?|clearances?|screening|status|level)|reliability status|reliability (?:level|check|clearance)"
    r"|facility security|designated organi[sz]ation screening|\bfsc\b|\bdos\b|top secret|\bsecret\b"
    r"|personnel security|cote de fiabilite|habilitation de securite|exigences? (?:relatives? )?a la securite"
)
_SEC_NONE = re.compile(
    r"\bno (?:\w+ ){0,2}security (?:requirements?|clearances?)|there (?:is|are) no (?:\w+ ){0,3}security"
    r"|security requirements? (?:is|are) not applicable|no (?:facility |personnel )?(?:security )?clearance"
    r" (?:is |are )?(?:required|necessary)|aucune? (?:\w+ ){0,2}exigences? (?:\w+ ){0,3}securite"
    r"|(?:security|clearance)[^.:]{0,40}(?:required|requirement|level)[^.:]{0,40}:\s*"
    r"(?:none\b|no\b|non\b|aucun\w*|n/a|not applicable\b)"
)
_SEC_CUE = re.compile(
    r"\brequired\b|\brequirements?\s*:|\brequires?\b|must (?:hold|have|possess|obtain|be|maintain)"
    r"|shall (?:hold|have|possess|obtain|maintain)|includes? (?:\w+ ){0,2}security requirements?"
    r"|security requirements? (?:will be|is|are)\b|clearance level|is subject to"
    r"|with the following security|\bstatus\s*:|\bclearance\s*:|doit (?:detenir|posseder)|\bexige(?:e|es|ee|ees)?\b|\brequise?s?\b"
)
_SEC_LEVEL = {
    "reliability": re.compile(r"reliability|fiabilite"),
    "secret": re.compile(r"(?<!top )\bsecret\b"),
    "top_secret": re.compile(r"top secret|tres secret"),
    "fsc": re.compile(r"facility security|\bfsc\b"),
    "dos": re.compile(r"designated organi[sz]ation screening|\bdos\b"),
}

# ------------------------------------------------------------------------------ set-aside

_SET_ASIDE = re.compile(
    r"\b(?:is|are|will be|has been|have been)\s+(?:being\s+)?(?:set[- ]aside|reserved)\b[^.;]{0,100}"
    r"\b(?:indigenous|psib|aboriginal|autochtones?)\b"
    r"|\b(?:set[- ]aside|reserved)\s+(?:under|for|to)\b[^.;]{0,60}\b(?:indigenous|psib|aboriginal|autochtones?)\b"
)
_THIS_TENDER = re.compile(
    r"\b(?:this|the)\s+(?:procurement|solicitation|requirement|contract|rfp|rfsa|bid|opportunity|tender|project)\b(?!\s+strateg)"
    r"|\bcette\s+(?:invitation|demande|acquisition)\b"
)
_CONDITIONAL = re.compile(
    r"\bif\b|\bwhere\b|\bwhen\b|\bmay\b|\bcan\b|\bcould\b|\bcertain\b|\bsome\b|\bpotential\w*\b"
    r"|\bin such cases\b|\bshould\b|\bsi\b|\bpeut\b|\bstream\b|\bseparate\b|\bportion\b|\bcomponent\b|\bconditional\w*"
)

# ------------------------------------------------------------------------------ certifications

_ISO = re.compile(r"\biso\s?(\d{4,5})(?::\d{4})?")
_CONTROLLED = re.compile(r"controlled goods (?:program(?:me)?|registration|certificate)|\bcgp\b")
_CERT_CUE = re.compile(
    r"\bmust\b|\bshall\b|\brequired\b|\brequires?\b|\bregistered\b|\bcertified\b|\bcertification\b|\bhold\b"
    r"|\bcompliant\b|\baccredited\b"
)
_CERT_SOFT = re.compile(r"\bmay\b|\bmight\b|\bcould\b|\bpotential\w*|\bpossibly\b|\bpeut\b")

# ------------------------------------------------------------------------------ money, forms, validity

_MONEY = re.compile(
    r"\$\s?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?(?:\s?(million|m\b|thousand|k\b))?", re.I
)
_VALUE_WORD = re.compile(
    r"estimated|expected|maximum|approximate|contract value|offer value|project value|total value"
    r"|budget|ceiling|up to|valeur|montant|value of"
)
# Amounts below this are unit prices and fees, not the value of a contract.
_MIN_CONTRACT_VALUE = 1_000.0
_INSURANCE_WORD = re.compile(r"insurance|liability|assurance|bond")
_FORM = re.compile(
    r"\b((?:integrity|offer submission|offeror declaration|bid submission|declaration|certification|"
    r"submission|offer|bid|proposal|financial|pricing|sub-?contractor|conflict of interest)\s+"
    r"(?:\w+\s+){0,2}form)\b",
    re.I,
)
_PAGE_LIMIT = re.compile(
    r"(?:maximum|max\.?|not (?:to )?exceed|no more than|limited to|limit of|up to|at most)\s+(?:of\s+)?"
    r"(\d{1,3})\s+(?:single[- ]sided\s+|double[- ]sided\s+|letter[- ]size\s+)?pages?"
    r"|(\d{1,3})[- ]pages?\s+(?:maximum|max|limit)"
)
_VALIDITY = re.compile(
    r"(?:bid|offer|proposal|tender)s?\s+(?:validity|(?:must|shall) (?:remain|be) (?:valid|open|irrevocable))"
    r"[^.]{0,60}?(\d{2,3})\s*(?:calendar\s+)?days|valid for (?:a period of )?(\d{2,3})\s*(?:calendar\s+)?days"
    r"|irrevocable for (\d{2,3})\s*days"
)


def _amounts(sentence: str) -> list[float]:
    out: list[float] = []
    for m in _MONEY.finditer(sentence):
        whole = float(m.group(1).replace(",", ""))
        if m.group(2):
            whole += float(f"0.{m.group(2)}")
        unit = (m.group(3) or "").lower()
        if unit in ("million", "m"):
            whole *= 1_000_000
        elif unit in ("thousand", "k"):
            whole *= 1_000
        out.append(whole)
    return out


def extract_facts(source: R.Source) -> list[Fact]:
    """Every fact in ``source``. One source at a time; ``decide`` combines them."""
    text = source.text
    low = R.fold(text)
    facts: list[Fact] = []

    def add(kind: str, value: dict[str, Any], a: int, b: int, note: str = "") -> None:
        quote, qa, _ = R._quote(text, a, b)
        facts.append(
            Fact(
                kind, value, quote, source.id, source.label, R._page_of(text, qa), source.ocr, note
            )
        )

    spans = R.sentences(text, wrapped=source.wrapped)
    merged: list[tuple[int, int]] = []
    i = 0
    while i < len(spans):
        a, b = spans[i]
        # A short heading ("Security Requirement:") is read together with the line that answers it.
        if text[a:b].rstrip().endswith(":") and b - a < 45 and i + 1 < len(spans):
            b = spans[i + 1][1]
            i += 1
        merged.append((a, b))
        i += 1

    for a, b in merged:
        sent = low[a:b]
        if len(sent.strip()) < 6:
            continue

        # ---- security
        if _SEC_TERM.search(sent):
            none = _SEC_NONE.search(sent)
            if none:
                add(SECURITY, {"status": "none", "levels": []}, a, b)
            else:
                cue = _SEC_CUE.search(sent)
                term = _SEC_TERM.search(sent)
                assert term is not None
                if cue and not R._clause_has_negation(sent, term.start(), term.end()):
                    levels = [name for name, rx in _SEC_LEVEL.items() if rx.search(sent)]
                    add(SECURITY, {"status": "required", "levels": levels}, a, b)

        # ---- set-aside
        m = _SET_ASIDE.search(sent)
        if m and not R._clause_has_negation(sent, m.start(), m.end()):
            conditional = bool(_CONDITIONAL.search(sent[: m.end()])) or not _THIS_TENDER.search(
                sent[: m.end()]
            )
            add(SET_ASIDE, {"reserved_for": "indigenous", "conditional": conditional}, a, b)

        # ---- certifications (definite wording only: "may be subject to" is not a requirement)
        if _CERT_CUE.search(sent) and not _CERT_SOFT.search(sent):
            for iso in _ISO.finditer(sent):
                if not R._clause_has_negation(sent, iso.start(), iso.end()):
                    add(CERTIFICATION, {"name": f"iso {iso.group(1)}"}, a, b)
            cg = _CONTROLLED.search(sent)
            if cg and not R._clause_has_negation(sent, cg.start(), cg.end()):
                add(CERTIFICATION, {"name": "controlled goods"}, a, b)

        # ---- money
        amounts = _amounts(sent)
        if amounts:
            if _INSURANCE_WORD.search(sent):
                add(INSURANCE, {"amount": max(amounts)}, a, b)
            elif _VALUE_WORD.search(sent) and max(amounts) >= _MIN_CONTRACT_VALUE:
                add(VALUE, {"amount": max(amounts)}, a, b)
        elif _INSURANCE_WORD.search(sent) and re.search(
            r"commercial general liability|professional liability|insurance requirements?", sent
        ):
            add(INSURANCE, {"amount": None}, a, b)

        # ---- forms and bid validity
        for fm in _FORM.finditer(text[a:b]):
            add(FORM, {"name": " ".join(fm.group(1).split()).title()}, a, b)
            break
        pl = _PAGE_LIMIT.search(sent)
        if pl:  # the pattern itself carries "not exceed": a negation check would undo it
            add(PAGE_LIMIT, {"pages": int(next(g for g in pl.groups() if g))}, a, b)
        v = _VALIDITY.search(sent)
        if v:
            days = next(int(g) for g in v.groups() if g)
            add(VALIDITY, {"days": days}, a, b)
    return facts


def extract_all(sources: list[R.Source]) -> list[Fact]:
    out: list[Fact] = []
    for s in sources:
        out.extend(extract_facts(s))
    return out
