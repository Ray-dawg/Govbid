"""Write classification_set.csv: the real feed rows that govbid/tests/fixtures/canadabuys/classification_labels.json
labels, copied byte for byte from a downloaded copy of the official open-tender file.

    python scripts/build_classification_set.py <path-to-openTenderNotice-ouvertAvisAppelOffres.csv>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from build_feed_fixtures import REF, read, write  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "govbid" / "tests" / "fixtures" / "canadabuys"


def main() -> None:
    header, rows, _raw = read(Path(sys.argv[1]))
    by_ref = {r[REF]: r for r in rows}
    for labels_file, out_file in (
        ("classification_labels.json", "classification_set.csv"),
        ("holdout_labels.json", "holdout_set.csv"),
    ):
        labels = json.loads((OUT / labels_file).read_text(encoding="utf-8"))["labels"]
        wanted = [item["reference"] for item in labels]
        missing = [ref for ref in wanted if ref not in by_ref]
        if missing:
            raise SystemExit(f"not in the feed copy: {missing}")
        write(OUT / out_file, header, [by_ref[ref] for ref in wanted])
        print(f"wrote {len(wanted)} rows to {out_file}")


if __name__ == "__main__":
    main()
