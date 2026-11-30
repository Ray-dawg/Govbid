"""Precision / recall of the rules against the hand-labelled real tenders.

    python -m govbid.classification.report            # print the report
    python -m govbid.classification.report --write    # refresh govbid/docs/classification_report.md

The labelled set is ``govbid/tests/fixtures/canadabuys/classification_set.csv`` (real feed rows, byte for
byte) with ``classification_labels.json`` (what a person reading each notice concludes). The rules are
run on the notice text alone, as if every document had been read; production adds the condition that
they were. A test regenerates this report and fails if the committed copy is stale, so a change in the
rules cannot slip past review.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from govbid.classification import DIRECT, LABELS, UNKNOWN
from govbid.classification import rules as R
from govbid.ingestion.feed import parse_feed

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "canadabuys"
REPORT = Path(__file__).resolve().parents[1] / "docs" / "classification_report.md"


def predict(tender: Any) -> R.Decision:
    evidence: list[R.Evidence] = []
    for sid, label, text in (
        ("feed:description_en", "Tender description (English)", tender.description_en),
        ("feed:description_fr", "Tender description (French)", tender.description_fr),
    ):
        if text.strip():
            evidence += R.extract(R.Source(sid, label, text))
    url = R.url_evidence(tender.notice_url, "feed:notice_url", "Notice web address")
    return R.decide(
        evidence + url, documents_complete=True, notice_label=url[0].label if url else None
    )


SETS = {
    "development": ("classification_labels.json", "classification_set.csv"),
    "holdout": ("holdout_labels.json", "holdout_set.csv"),
}


def evaluate(which: str = "development") -> dict[str, Any]:
    labels_file, rows_file = SETS[which]
    labels = json.loads((FIXTURES / labels_file).read_text(encoding="utf-8"))
    truth = {item["reference"]: item for item in labels["labels"]}
    parsed = parse_feed(FIXTURES / rows_file)
    if parsed.rejects:
        raise RuntimeError(f"the classification set has rejected rows: {parsed.rejects[:3]}")
    rows: list[dict[str, Any]] = []
    for t in parsed.tenders:
        item = truth[t.reference_number]
        d = predict(t)
        rows.append(
            {
                "reference": t.reference_number,
                "truth": item["truth"],
                "predicted": d.label,
                "basis": item["basis"],
                "designed_miss": item.get("designed_miss"),
                "rationale": d.rationale,
            }
        )
    matrix: Counter[tuple[str, str]] = Counter((r["truth"], r["predicted"]) for r in rows)
    stats: dict[str, dict[str, float | int | None]] = {}
    for label in LABELS:
        tp = matrix[(label, label)]
        predicted = sum(matrix[(t, label)] for t in LABELS)
        actual = sum(matrix[(label, p)] for p in LABELS)
        stats[label] = {
            "predicted": predicted,
            "actual": actual,
            "correct": tp,
            "precision": tp / predicted if predicted else None,
            "recall": tp / actual if actual else None,
        }
    return {
        "rows": rows,
        "matrix": matrix,
        "stats": stats,
        "total": len(rows),
        "false_direct": [r for r in rows if r["predicted"] == DIRECT and r["truth"] != DIRECT],
    }


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.0%}"


def _section(title: str, intro: str, r: dict[str, Any]) -> list[str]:
    lines = [
        f"## {title}",
        "",
        intro,
        "",
        f"**Tenders the rules called DIRECT that are not: {len(r['false_direct'])}** "
        f"(of {r['total']}).",
        "",
        "| truth \\ rules | " + " | ".join(LABELS) + " |",
        "|---|" + "---|" * len(LABELS),
    ]
    for t in LABELS:
        lines.append(f"| **{t}** | " + " | ".join(str(r["matrix"][(t, p)]) for p in LABELS) + " |")
    lines += [
        "",
        "| label | tenders | called by rules | correct | precision | recall |",
        "|---|---|---|---|---|---|",
    ]
    for label in LABELS:
        s = r["stats"][label]
        lines.append(
            f"| {label} | {s['actual']} | {s['predicted']} | {s['correct']} | "
            f"{_pct(s['precision'])} | {_pct(s['recall'])} |"
        )
    wrong = [x for x in r["rows"] if x["truth"] != x["predicted"]]
    lines += ["", f"Disagreements ({len(wrong)}):", ""]
    if not wrong:
        lines.append("* none")
    for x in wrong:
        why = f" *(by design: {x['designed_miss']})*" if x["designed_miss"] else ""
        safe = "safe: not DIRECT" if x["predicted"] != DIRECT else "UNSAFE"
        lines.append(
            f"* `{x['reference']}`: a person said **{x['truth']}**, the rules said "
            f"**{x['predicted']}** ({safe}).{why} Basis: {x['basis']}"
        )
    lines.append("")
    return lines


def render(results: dict[str, dict[str, Any]] | None = None) -> str:
    results = results or {name: evaluate(name) for name in SETS}
    lines = [
        "# Classification report",
        "",
        "How well the rules decide how a tender is submitted, measured on real tenders from the "
        "CanadaBuys open-tender feed of 2026-11-28 that a person labelled by reading each notice. The "
        "rules run on the notice text alone, as if every document had been read; in production a DIRECT "
        "label also needs every document read. The number that must be zero is the count of tenders "
        "called DIRECT that are not: a wrong DIRECT would send a bid to the wrong place.",
        "",
        "Labels are one reader's judgement and have not been confirmed by the owner.",
        "",
    ]
    lines += _section(
        "Development set",
        f"{results['development']['total']} notices chosen to cover every label and the lookalikes that "
        "nearly caused a wrong DIRECT. The rules were written and corrected while looking at this "
        "feed, so these figures are optimistic.",
        results["development"],
    )
    lines += _section(
        "Blind holdout",
        f"{results['holdout']['total']} notices drawn at random (seed 424242) from the notices that "
        "mention submission at all, excluding the development set and Ariba-address notices, and "
        "labelled BEFORE the classifier was run on them (see `holdout_labels.json`). Their first "
        "result is the honest estimate; any later change to the rules is a change made after "
        "seeing them.",
        results["holdout"],
    )
    lines += [
        "## What this does and does not show",
        "",
        "* The rules say UNKNOWN or a third party whenever they are unsure; UNKNOWN goes to a person.",
        "* These are small sets, and most notices say nothing about submission at all, so the "
        "percentages describe these sets, not the whole feed.",
        "* A DIRECT label is not enough for the autonomous path: every document must also have been "
        "read, and the notice must be an ordinary request for proposal in English.",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    text = render()
    if "--write" in sys.argv:
        REPORT.write_text(text, encoding="utf-8")
        print(f"wrote {REPORT}")
    else:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        print(text)


if __name__ == "__main__":
    main()

__all__ = ["UNKNOWN", "evaluate", "predict", "render"]
