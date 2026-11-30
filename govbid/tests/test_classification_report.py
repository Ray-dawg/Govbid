"""The classifier against real, hand-labelled tenders: the exit criterion for classification.

Two sets of real notices from the CanadaBuys open-tender feed (rows byte for byte): a development set
the rules were tuned against, and a blind holdout labelled before the classifier ever saw it. The
property that must hold is absolute: not one tender a person did not call DIRECT may be called DIRECT.
"""

from __future__ import annotations

import json

import pytest

from govbid.classification import DIRECT, LABELS, THIRD_PARTY, UNKNOWN
from govbid.classification import report as rep
from govbid.ingestion.feed import parse_feed

pytestmark = pytest.mark.parametrize("which", ["development", "holdout"])


def test_the_sets_are_real_rows_with_labels(which: str):
    labels_file, rows_file = rep.SETS[which]
    labels = json.loads((rep.FIXTURES / labels_file).read_text(encoding="utf-8"))["labels"]
    parsed = parse_feed(rep.FIXTURES / rows_file)
    assert not parsed.rejects
    assert [t.reference_number for t in parsed.tenders] == [i["reference"] for i in labels]
    assert len({i["reference"] for i in labels}) == len(labels)  # no tender counted twice
    assert all(i["truth"] in LABELS and i["basis"].strip() for i in labels)
    assert len(labels) >= 30  # the brief asks for at least 30 real tenders


def test_the_development_set_covers_every_class_and_the_holdout_every_class_that_occurs(which: str):
    labels_file, _ = rep.SETS[which]
    labels = json.loads((rep.FIXTURES / labels_file).read_text(encoding="utf-8"))["labels"]
    seen = {i["truth"] for i in labels}
    if which == "development":
        assert seen == set(LABELS)
    else:
        assert {DIRECT, UNKNOWN} <= seen and seen & set(THIRD_PARTY)


def test_no_tender_is_called_direct_that_a_person_did_not_call_direct(which: str):
    result = rep.evaluate(which)
    assert result["false_direct"] == [], [r["reference"] for r in result["false_direct"]]
    # ...and in particular no third-party or unknown tender slips through
    for label in (*THIRD_PARTY, UNKNOWN):
        assert result["matrix"][(label, DIRECT)] == 0


def test_every_label_other_than_unknown_carries_a_quotation_from_the_notice(which: str):
    labels_file, rows_file = rep.SETS[which]
    parsed = parse_feed(rep.FIXTURES / rows_file)
    for t in parsed.tenders:
        d = rep.predict(t)
        if d.label != UNKNOWN:
            assert d.evidence, t.reference_number
            haystack = " ".join([t.description_en, t.description_fr, t.notice_url or ""])
            for e in d.evidence:
                assert e.quote.rstrip("…").strip()[:40] in haystack, (t.reference_number, e.quote)


def test_precision_floor(which: str):
    stats = rep.evaluate(which)["stats"]
    assert stats[DIRECT]["precision"] == 1.0
    for label in THIRD_PARTY:
        precision = stats[label]["precision"]
        assert precision is None or precision >= 0.9, (label, precision)


def test_the_two_addresses_miss_is_the_only_direct_the_rules_decline(which: str):
    """A bid-by-email notice naming two addresses goes to a person on purpose, and says so."""
    result = rep.evaluate(which)
    declined = [r for r in result["rows"] if r["truth"] == DIRECT and r["predicted"] != DIRECT]
    assert all(r["designed_miss"] for r in declined), declined


def test_the_committed_report_is_current(which: str):
    # one assertion for both parametrizations is enough; they share the file
    if which == "holdout":
        return
    assert rep.REPORT.read_text(encoding="utf-8") == rep.render(), (
        "the classification report is stale: run `python -m govbid.classification.report --write` "
        "and read what changed"
    )
