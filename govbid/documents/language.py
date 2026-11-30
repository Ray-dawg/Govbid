"""English / French detection from function words.

Tender documents are English, French, or both (a bilingual pair in one file is common). A function
word count is enough to tell them apart and needs no model: "the, of, and, shall" against "le, la,
des, et, doit". OCR text is accent-poor, so accents are folded before counting.

The answer is one of ``en`` / ``fr`` / ``bilingual`` / ``unknown``; ``unknown`` (too little text, or
no signal) is never treated as English.
"""

from __future__ import annotations

import re
import unicodedata

_EN = frozenset(
    "the of and to in for be is are shall must will with by on that this as or from at an "
    "bid bidder contract proposal offer supplier work services requirements".split()
)
_FR = frozenset(
    "le la les des du de et en un une pour est sont doit doivent avec par sur que qui au aux "
    "soumission soumissionnaire contrat offre fournisseur travaux services exigences".split()
)
# Words that are the same in both languages tell us nothing.
_SHARED = frozenset({"services", "contrat"})
_WORD = re.compile(r"[a-z']+")
_MIN_WORDS = 25
_DOMINANT = 0.72  # a language with at least this share of the signal is "the" language


def _fold(text: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", text.lower()) if unicodedata.category(c) != "Mn"
    )


def counts(text: str) -> tuple[int, int, int]:
    """``(english hits, french hits, words)``."""
    words = _WORD.findall(_fold(text))
    en = sum(1 for w in words if w in _EN and w not in _SHARED)
    fr = sum(1 for w in words if w in _FR and w not in _SHARED)
    return en, fr, len(words)


def detect(text: str) -> str:
    en, fr, words = counts(text)
    if words < _MIN_WORDS or en + fr < 6:
        return "unknown"
    share_en = en / (en + fr)
    if share_en >= _DOMINANT:
        return "en"
    if share_en <= 1 - _DOMINANT:
        return "fr"
    return "bilingual"


def combine(languages: list[str]) -> str:
    """The language of a tender from the languages of its parts (descriptions and documents)."""
    known = {x for x in languages if x != "unknown"}
    if not known:
        return "unknown"
    if "bilingual" in known or {"en", "fr"} <= known:
        return "bilingual"
    return known.pop()
