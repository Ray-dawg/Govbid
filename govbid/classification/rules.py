"""Rules first: find what a tender SAYS about how a bid is submitted, quote it, and decide.

The principle is that a label needs a quotation. Every piece of evidence is a verbatim span of a
named source (a feed field or a stored document, with page and offsets) and the decision table below
is plain code a reviewer can read. Nothing is inferred from what is *absent*; absence is UNKNOWN.

Decision table (``decide``):

  * Only third-party evidence, all pointing at one label                -> that label.
  * Third-party evidence of several kinds                               -> the label of the feed's own
    notice URL if it is one of them, else UNKNOWN (a human reads the conflict).
  * DIRECT needs ALL of: a sentence that tells bidders to submit the bid by email, naming exactly ONE
    address; from text that was not OCR'd; no third-party mention anywhere in any source, not even a
    negated one ("we are NOT accepting bids via Ariba"); no stated alternative channel (post, courier,
    hand, fax, portal); and every document read. Anything less is UNKNOWN, with the candidate kept.
  * No statement found                                                   -> UNKNOWN.

The negation handling is deliberately small and one-sided: a negated mention of a third-party
platform BLOCKS a DIRECT decision but never creates a third-party label, and a negated physical
channel ("paper bids will not be accepted") is simply ignored. Every heuristic here errs toward
UNKNOWN, because UNKNOWN costs a person a minute and a wrong DIRECT costs a bid sent to the wrong place.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass, field
from typing import Any
from urllib.parse import urlsplit

from govbid.classification import ARIBA, CONNECT_BRU, DIRECT, OTHER, THIRD_PARTY, UNKNOWN

RULES_VERSION = "2026.1"

# ------------------------------------------------------------------------------ data


@dataclass(frozen=True)
class Source:
    """A piece of text we can quote from."""

    id: str  # "feed:description_en", "feed:notice_url", "doc:<uuid>"
    label: str  # shown to people: "Tender description (English)", "RFP.pdf"
    text: str
    ocr: bool = False  # the text came from OCR: accents lost, characters may be misread
    wrapped: bool = False  # PDF/OCR text: a single newline is a line wrap, not a boundary


@dataclass
class Evidence:
    label: str  # DIRECT / ARIBA / CONNECT_BRU / OTHER
    rule: str
    source_id: str
    source_label: str
    quote: str
    start: int = 0
    end: int = 0
    page: int | None = None
    ocr: bool = False
    negated: bool = False
    emails: list[str] = field(default_factory=list)  # every address the instruction names
    note: str = ""

    def as_json(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Decision:
    label: str
    rationale: str
    evidence: list[Evidence] = field(default_factory=list)  # what supports the label
    conflicts: list[str] = field(default_factory=list)
    mentions: list[Evidence] = field(default_factory=list)  # negated / ignored, kept for the human
    needs_llm: bool = False  # nothing was said about submission at all


# ------------------------------------------------------------------------------ text helpers


def _fold_char(ch: str) -> str:
    """One character in, one character out: lower-case, accents removed."""
    base = unicodedata.normalize("NFD", ch)[:1] or ch
    low = base.lower()
    return low if len(low) == 1 else base


def fold(text: str) -> str:
    """Same length as ``text`` so offsets carry over; lower-case with accents removed."""
    return "".join(_fold_char(c) for c in text)


_SENTENCE_END_LINES = re.compile(r"(?<=[.!?])\s+(?=\S)|\n|\f|\s{3,}")
_SENTENCE_END_WRAPPED = re.compile(r"(?<=[.!?])\s+(?=\S)|\n\s*\n|\f|\s{3,}")


def sentences(text: str, *, wrapped: bool = False) -> list[tuple[int, int]]:
    """Spans of sentences. In wrapped text (PDF, OCR) a single newline is a line wrap."""
    spans: list[tuple[int, int]] = []
    start = 0
    for m in (_SENTENCE_END_WRAPPED if wrapped else _SENTENCE_END_LINES).finditer(text):
        if m.start() > start:
            spans.append((start, m.start()))
        start = m.end()
    if start < len(text):
        spans.append((start, len(text)))
    return spans


def _page_of(text: str, offset: int) -> int | None:
    return text.count("\f", 0, offset) + 1 if "\f" in text else None


# ------------------------------------------------------------------------------ vocabulary
# All patterns run on folded text (lower-case, no accents), so French accents never matter.

_EMAIL = re.compile(r"[a-z0-9][a-z0-9._%+\-]*@[a-z0-9\-]+(?:\.[a-z0-9\-]+)+")
_BID = r"\b(?:bids?|bidders?|tenders?|proposals?|proponents?|offers?|offerors?|quotations?|quotes?|submissions?|responses?|arrangements?|soumissions?|offres?|propositions?|reponses?)\b"
_VERB = r"(?:submit\w*|send\w*|sent|transmit\w*|deliver\w*|forward\w*|e-?mail\w*|return\w*|provid\w*|soumet\w*|soumis\w*|transmet\w*|transmis\w*|envo\w*|present\w*|livr\w*|achemin\w*)"
_QUESTION = re.compile(
    r"\b(?:questions?|enquir\w*|inquir\w*|clarifications?|renseignements?|demandes? de)\b"
)
# "Bids must be submitted ..." / "submit your offers ..." : the instruction itself, as opposed to a
# sentence that merely mentions bids and an address.
_INSTRUCTION = re.compile(
    rf"{_BID}\W+(?:\w+\W+){{0,6}}?(?:must|shall|should|may|are to|is to|are required to|will be|"
    rf"can be|doivent|devront|peuvent|doit|devra|sont a)\W+(?:\w+\W+){{0,3}}?{_VERB}"
    rf"|{_VERB}\W+(?:\w+\W+){{0,4}}?{_BID}"
    rf"|(?:only|sole|unique)\W+(?:\w+\W+){{0,2}}?(?:acceptable|valid|correct|designated|official|"
    rf"accepte|autorise)\W+(?:e-?mail|courriel)\W+address"
    rf"|(?:seule|unique)\W+adresse\W+(?:\w+\W+){{0,2}}?(?:acceptable|valide)"
)
_NEGATION = re.compile(
    r"\b(?:not|never|cannot|can not|won't|isn't|aren't|no longer|neither|nor|n'est pas|ne sont pas|"
    r"ne sera pas|ne seront pas|ne peut pas|ne peuvent pas|pas accept\w*|non accept\w*|"
    r"ne pas)\b"
)
# A clause break that starts a new instruction, so a negation earlier in the sentence stops there.
_CLAUSE_BREAK = re.compile(
    r";|,\s*(?=(?:you|bidders?|suppliers?|proponents?|vendors?|offerors?|please|instead|but|"
    r"vous|veuillez|les soumissionnaires)\b)|\bbut\b|\bhowever\b|\bmais\b"
)

_ARIBA = re.compile(r"\bariba\b")
_CONNECT = re.compile(
    r"\be-?post\s*connect\b|\bcanada\s+post(?:\s+corporation)?(?:\s*\(cpc\))?\s*(?:e-?post\s*)?connect\b"
    r"|\bcpc\s+connect\b|\bconnexion\s+postel\b|\bpostes?\s+canada\W+(?:service\W+)?connexion\b"
)
_BRU = re.compile(
    r"\bbid\s+receiving\s+unit\b|\(bru\)|\bunite\s+de\s+reception\s+des\s+soumissions\b"
)
_MERX = re.compile(r"\bmerx\b")
_PORTAL_NAMED = re.compile(
    r"\b(?:bonfire|jaggaer|bidnet|biddingo|bidsandtenders|bids\s*&\s*tenders|ionwave|periscope|"
    r"euna\s+procurement|ontariotenders|tendersontario|sasktenders|bc\s+bid)\b"
)
_PORTAL_GENERIC = re.compile(
    r"\be-?portal\b|\be-?tendering\s+(?:portal|system|site|service|platform)\b|\bsupplier\s+portal\b"
    r"|\b(?:bidding|tendering|procurement)\s+(?:portal|platform)\b"
    r"|\belectronic\s+bidding\s+(?:system|portal)\b|\bplateforme\s+(?:de\s+)?(?:soumission|appels?)\b"
)
# Only verbs that mean putting a bid INTO the system. "soumissionnaire" (bidder) is not one, which
# is how "it is the bidder's job to watch the notice on CanadaBuys" briefly read as a submission channel.
_PUT_IN = r"\b(?:submit\w*|upload\w*|transmit\w*|soumet\w*|soumis(?!sion)\w*|transmis(?!sion)\w*|televers\w*)"
_CANADABUYS_SUBMIT = re.compile(
    rf"{_PUT_IN}\W+(?:\w+\W+){{0,10}}?(?:through|via|on|using|in|par|sur|au moyen de)\W+(?:the\W+|le\W+)?"
    r"canadabuys\b"
)
_PHYSICAL = re.compile(
    r"\bhand[- ]?deliver\w*|\bby\s+hand\b|\bin\s+person\b|\bcourier\b|\bmessenger\b|\bsealed\s+(?:envelope|bid)\w*"
    r"|\bpaper\s+(?:copy|copies|bids?|format)\b|\bhard[- ]?cop(?:y|ies)\b|(?<![\w-])mailed\b|\bby\s+mail\b"
    r"|\bregular\s+mail\b|\bpostal\b|\bfacsimile\b|\bfax\b|\bfaxed\b|\btelecopi\w*|\blivraison\s+en\s+main\b"
    r"|\benveloppe\s+scellee\b|\bcopie\s+papier\b|\bpar\s+la\s+poste\b|\bpar\s+telecopieur\b"
)
_EMAIL_WORD = re.compile(r"\be-?mail\w*|\bcourriel\w*|\belectronic\s+mail\b")
# Sentences about something that is not the bid: a site visit, enquiries, a briefing, security.
_NOT_A_BID_INSTRUCTION = re.compile(
    r"\b(?:site\s+visits?|visits?|meetings?|register\w*|attend\w*|briefings?|webinars?|industry\s+day|"
    r"conferences?|sessions?|questions?|enquir\w*|inquir\w*|clarifications?|invoices?|payments?|"
    r"complain\w*|protests?|debrief\w*|feedback|non-disclosure|clearance|insurance|renseignements?|"
    r"visite|reunion|inscri\w+|invitation)\b"
)
# ...unless the sentence is plainly an instruction to submit the bid itself.
_EXPLICIT_BID_SUBMISSION = re.compile(
    r"\b(?:bids?|tenders?|proposals?|offers?|soumissions?|offres?|propositions?)\W+(?:\w+\W+){0,5}?"
    r"(?:must|shall|should|doivent|devront)\W+(?:\w+\W+){0,3}?(?:submit\w*|sent|send|transmit\w*|"
    r"deliver\w*|soumis\w*|envoy\w*|transmis\w*|presente\w*)"
)
# How far an email address may be from the instruction it belongs to, in characters.
_NEAR_AFTER = 220
_NEAR_BEFORE = 140


# ------------------------------------------------------------------------------ evidence


def _clause_has_negation(sentence_folded: str, at: int, to: int) -> bool:
    """Is the term at ``sentence_folded[at:to]`` negated within its own clause?"""
    clause_start = 0
    clause_end = len(sentence_folded)
    for m in _CLAUSE_BREAK.finditer(sentence_folded):
        if m.end() <= at:
            clause_start = m.end()
        elif m.start() >= to:
            clause_end = m.start()
            break
    clause = sentence_folded[clause_start:clause_end]
    if _NEGATION.search(clause):
        return True
    # "... will not be accepted" often follows the term in the same sentence, across a comma
    tail = sentence_folded[to : min(to + 60, clause_end)]
    return bool(
        re.search(r"\b(?:will not|shall not|not be|n'est pas|ne sera pas|ne seront pas)\b", tail)
    )


def _quote(text: str, a: int, b: int, limit: int = 420) -> tuple[str, int, int]:
    """The span ``text[a:b]`` trimmed to a readable quotation."""
    quote = text[a:b].strip()
    if len(quote) > limit:
        quote = quote[: limit - 1].rstrip() + "…"
    return quote, a, b


def extract(source: Source) -> list[Evidence]:
    """Every statement in ``source`` that bears on how a bid is submitted."""
    text = source.text
    low = fold(text)
    found: list[Evidence] = []
    spans = sentences(text, wrapped=source.wrapped)

    def add(
        label: str,
        rule: str,
        a: int,
        b: int,
        *,
        negated: bool = False,
        emails: list[str] | None = None,
        note: str = "",
    ) -> None:
        quote, qa, qb = _quote(text, a, b)
        found.append(
            Evidence(
                label,
                rule,
                source.id,
                source.label,
                quote,
                qa,
                qb,
                _page_of(text, qa),
                source.ocr,
                negated,
                emails or [],
                note,
            )
        )

    for i, (a, b) in enumerate(spans):
        sent = low[a:b]
        nxt = spans[i + 1] if i + 1 < len(spans) else None
        for rx, label, rule in (
            (_ARIBA, ARIBA, "ariba"),
            (_CONNECT, CONNECT_BRU, "epost_connect"),
            (_MERX, OTHER, "merx"),
            (_PORTAL_NAMED, OTHER, "named_portal"),
            (_PORTAL_GENERIC, OTHER, "portal"),
        ):
            for m in rx.finditer(sent):
                add(label, rule, a, b, negated=_clause_has_negation(sent, m.start(), m.end()))
                break  # one piece of evidence per rule per sentence is enough
        m = _CANADABUYS_SUBMIT.search(sent)
        if m and not _ARIBA.search(sent):  # "CanadaBuys (SAP Ariba)" is the Ariba system
            add(
                OTHER,
                "submit_on_canadabuys",
                a,
                b,
                negated=_clause_has_negation(sent, m.start(), m.end()),
            )

        # An email address in this sentence, or, when the sentence ends in ":" or points at an
        # address without giving one, in the next sentence.
        window_end = b
        addr_search = low[a:b]
        if nxt and (
            sent.rstrip().endswith(":") or (_EMAIL_WORD.search(sent) and not _EMAIL.search(sent))
        ):
            window_end = nxt[1]
            addr_search = low[a : nxt[1]]
        address = _EMAIL.search(addr_search)

        bru = _BRU.search(sent)
        if bru and not address:
            add(
                CONNECT_BRU,
                "bid_receiving_unit",
                a,
                b,
                negated=_clause_has_negation(sent, bru.start(), bru.end()),
            )

        if _PHYSICAL.search(sent) and re.search(_BID, sent) and re.search(_VERB, sent):
            pm = _PHYSICAL.search(sent)
            assert pm is not None
            add(
                OTHER,
                "physical_delivery",
                a,
                b,
                negated=_clause_has_negation(sent, pm.start(), pm.end()),
            )

        # Words inside an address ("DSGBids-Offres@...") must never read as part of an instruction.
        masked = _EMAIL.sub(lambda m: "x" * len(m.group()), sent)
        instruction = _INSTRUCTION.search(masked)
        # An instruction about something other than the bid (a site visit, enquiries, a briefing)
        # that happens to carry an address is not a bid submission instruction.
        elsewhere = bool(
            _NOT_A_BID_INSTRUCTION.search(masked)
        ) and not _EXPLICIT_BID_SUBMISSION.search(masked)
        # The address must sit next to the instruction. In an unpunctuated run of text an
        # instruction and an unrelated contact address can share one "sentence".
        near_addresses = []
        if instruction and not elsewhere:
            for found_addr in _EMAIL.finditer(addr_search):
                if (
                    found_addr.start() - instruction.end() <= _NEAR_AFTER
                    and instruction.start() - found_addr.end() <= _NEAR_BEFORE
                ):
                    near_addresses.append(found_addr)
        if near_addresses and instruction:
            emails = sorted({text[a + m.start() : a + m.end()].lower() for m in near_addresses})
            negated = _clause_has_negation(
                masked, instruction.start(), max(instruction.end(), near_addresses[-1].end())
            )
            rule = "email_address" if (bru or "submitted to" in sent) else "email_instruction"
            local_a = a + max(0, min(instruction.start(), near_addresses[0].start()) - 80)
            local_b = min(window_end, a + max(instruction.end(), near_addresses[-1].end()) + 60)
            add(DIRECT, rule, local_a, local_b, negated=negated, emails=emails)
        elif address is None and _EMAIL_WORD.search(sent) and instruction and not elsewhere:
            em = _EMAIL_WORD.search(sent)
            assert em is not None
            add(
                DIRECT,
                "email_without_address",
                a,
                b,
                negated=_clause_has_negation(sent, em.start(), em.end()),
                note="email is mentioned as the method but no address is given",
            )
    return found


def url_evidence(url: str | None, source_id: str, source_label: str) -> list[Evidence]:
    """The notice's own URL says where the tender lives: Ariba and MERX are third parties."""
    if not url:
        return []
    host = (urlsplit(url).hostname or "").lower()
    if not host:
        return []
    if host == "ariba.com" or host.endswith(".ariba.com"):
        return [Evidence(ARIBA, "notice_url", source_id, source_label, url, 0, len(url))]
    if host == "merx.com" or host.endswith(".merx.com"):
        return [Evidence(OTHER, "notice_url", source_id, source_label, url, 0, len(url))]
    if host == "canadabuys.canada.ca":
        return []
    return [
        Evidence(
            OTHER,
            "notice_url_external",
            source_id,
            source_label,
            url,
            0,
            len(url),
            note=f"the notice is hosted outside CanadaBuys ({host})",
        )
    ]


# ------------------------------------------------------------------------------ decision


def _first(evidence: list[Evidence], n: int = 3) -> list[Evidence]:
    seen: set[tuple[str, str]] = set()
    out: list[Evidence] = []
    for e in evidence:
        key = (e.label, e.quote)
        if key in seen:
            continue
        seen.add(key)
        out.append(e)
        if len(out) == n:
            break
    return out


def decide(
    evidence: list[Evidence],
    *,
    documents_complete: bool,
    notice_label: str | None = None,
) -> Decision:
    """Turn evidence into one label. ``notice_label`` is the label the notice URL alone implies."""
    positive = [e for e in evidence if not e.negated]
    negated = [e for e in evidence if e.negated]
    third = [e for e in positive if e.label in THIRD_PARTY]
    direct_all = [e for e in positive if e.label == DIRECT]
    direct = [e for e in direct_all if e.rule != "email_without_address"]
    # OCR cannot decide where an email goes: accents are lost and characters get misread.
    ocr_direct = [e for e in direct if e.ocr]
    direct = [e for e in direct if not e.ocr]
    mentions = [e for e in negated if e.label in THIRD_PARTY] + ocr_direct

    third_labels = {e.label for e in third}

    # ---- only third-party evidence (a stray "by email" with no address does not undo it)
    if third and not direct and not ocr_direct:
        if direct_all and all(e.rule == "physical_delivery" for e in third):
            return Decision(
                UNKNOWN,
                "The tender mentions post/courier/fax and also email as ways to submit, without "
                "saying which is required: " + _summary(third + direct_all),
                _first(third + direct_all, 4),
                conflicts=["physical delivery and email are both mentioned"],
                mentions=mentions,
            )
        if len(third_labels) == 1:
            label = next(iter(third_labels))
            return Decision(
                label,
                f"The tender states a {label} submission: " + _summary(third),
                _first(third),
                mentions=mentions,
            )
        if notice_label in third_labels:
            return Decision(
                notice_label,
                f"The notice's own page is a {notice_label} page; other channels are also mentioned: "
                + _summary(third),
                _first([e for e in third if e.label == notice_label] + third),
                conflicts=[f"also mentions {x}" for x in sorted(third_labels - {notice_label})],
                mentions=mentions,
            )
        return Decision(
            UNKNOWN,
            "The tender mentions several different third-party channels and none is clearly the "
            "one to use: " + _summary(third),
            _first(third, 4),
            conflicts=[f"mentions {x}" for x in sorted(third_labels)],
            mentions=mentions,
        )

    # ---- a direct statement, possibly alongside others
    if direct:
        addresses = sorted({x for e in direct for x in e.emails})
        problems: list[str] = []
        if third:
            problems.append(
                "it also names a third-party channel (" + ", ".join(sorted(third_labels)) + ")"
            )
        negated_third = [e for e in negated if e.label in THIRD_PARTY]
        if negated_third:
            problems.append(
                "it mentions a third-party platform, even if only to say it is not used "
                f"({_summary(negated_third)})"
            )
        if len(addresses) != 1:
            problems.append(
                f"it names {len(addresses)} different addresses ({', '.join(addresses)})"
            )
        if not documents_complete:
            problems.append(
                "not every tender document could be read, so the method cannot be confirmed"
            )
        if problems:
            return Decision(
                UNKNOWN,
                "An email submission is stated ("
                + _summary(direct)
                + ") but "
                + "; ".join(problems)
                + ".",
                _first(direct + third),
                conflicts=problems,
                mentions=mentions,
            )
        return Decision(
            DIRECT,
            f"The tender tells bidders to submit by email to {addresses[0]}: " + _summary(direct),
            _first(direct),
            mentions=mentions,
        )

    # ---- nothing decisive
    if direct_all or ocr_direct:
        why = (
            "email is named as the method but no address is given"
            if direct_all
            else "the only email instruction comes from scanned (OCR) text, which cannot be trusted for an address"
        )
        return Decision(
            UNKNOWN,
            f"A submission method is hinted at, but {why}.",
            _first(direct_all + ocr_direct),
            mentions=mentions,
        )
    if negated:
        return Decision(
            UNKNOWN,
            "The tender mentions a submission channel only to rule it out, and states no other method.",
            [],
            mentions=mentions,
        )
    return Decision(
        UNKNOWN,
        "No statement about how to submit a bid was found in the notice or the documents read.",
        [],
        needs_llm=True,
    )


def _summary(evidence: list[Evidence]) -> str:
    parts = []
    for e in _first(evidence, 2):
        where = e.source_label + (f", page {e.page}" if e.page else "")
        parts.append(f"“{e.quote[:200]}” ({where})")
    return " / ".join(parts)
