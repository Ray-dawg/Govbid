"""Build the recorded CanadaBuys fixtures from files downloaded from the official open-data feed.

Public data only (Open Government Licence - Canada). Usage:

    python scripts/build_feed_fixtures.py <dir-with-open.csv-new.csv-fy.csv> <output-dir> [fy-label]

The downloaded files stay OUTSIDE the repository; this script keeps a deterministic, varied subset
so the tests run against real notices (real quirks included) without a 6 MB file per snapshot.
Nothing is rewritten: every kept row is byte-for-byte what the feed published. A MANIFEST records
where each file came from and its checksum.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

csv.field_size_limit(10**9)

REF = "referenceNumber-numeroReference"
CATEGORY = "procurementCategory-categorieApprovisionnement"
NOTICE_TYPE = "noticeType-avisType-eng"
STATUS = "tenderStatus-appelOffresStatut-eng"
DESC = "tenderDescription-descriptionAppelOffres-eng"
ATTACH = "attachment-piecesJointes-eng"
NOTICE_URL = "noticeURL-URLavis-eng"


def read(path: Path) -> tuple[list[str], list[dict[str, str]], bytes]:
    raw = path.read_bytes()
    reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""))
    header = next(reader)
    return header, [dict(zip(header, r, strict=True)) for r in reader if r], raw


def write(path: Path, header: list[str], rows: list[dict[str, str]]) -> None:
    buf = io.StringIO(newline="")
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(header)
    for r in rows:
        w.writerow([r[h] for h in header])
    path.write_bytes(b"\xef\xbb\xbf" + buf.getvalue().encode("utf-8"))


def prefix(ref: str) -> str:
    m = re.match(r"[A-Za-z]+", ref)
    return m.group(0) if m else "?"


def pick_open(rows: list[dict[str, str]], target: int) -> list[dict[str, str]]:
    """Cover every combination of source prefix, notice type and category set once, then every
    amendment number, then the awkward cases, then fill with an even stride."""
    chosen: dict[str, dict[str, str]] = {}

    def add(row: dict[str, str]) -> None:
        chosen.setdefault(row[REF], row)

    combos: dict[tuple, dict[str, str]] = {}
    for r in rows:
        key = (prefix(r[REF]), r[NOTICE_TYPE], tuple(sorted(r[CATEGORY].replace("*", "").split())))
        combos.setdefault(key, r)
    for key in sorted(combos):
        add(combos[key])
    seen_amend: dict[str, dict[str, str]] = {}
    for r in rows:
        seen_amend.setdefault(r["amendmentNumber-numeroModification"], r)
    for key in sorted(seen_amend):
        add(seen_amend[key])
    awkward = [
        next((r for r in rows if not r[DESC].strip()), None),
        next((r for r in rows if "&" in r[DESC] and re.search(r"&[a-z]+;", r[DESC])), None),
        max(rows, key=lambda r: len(r[DESC])),
        next((r for r in rows if not r["solicitationNumber-numeroSollicitation"].isascii()), None),
        next((r for r in rows if "," in r[ATTACH]), None),
        next((r for r in rows if "ariba" in r[NOTICE_URL]), None),
        next((r for r in rows if "merx" in r[NOTICE_URL]), None),
        next((r for r in rows if "sscp2pspc" in r[ATTACH]), None),
        next(
            (
                r
                for r in rows
                if r["procurementMethod-methodeApprovisionnement-eng"] == "Non-competitive"
            ),
            None,
        ),
    ]
    for r in awkward:
        if r is not None:
            add(r)
    stride = max(1, len(rows) // max(1, target - len(chosen)))
    for r in rows[::stride]:
        if len(chosen) >= target:
            break
        add(r)
    order = {r[REF]: i for i, r in enumerate(rows)}
    return sorted(chosen.values(), key=lambda r: order[r[REF]])


def main() -> None:
    src, out = Path(sys.argv[1]), Path(sys.argv[2])
    label = sys.argv[3] if len(sys.argv) > 3 else "A"
    out.mkdir(parents=True, exist_ok=True)
    manifest = {"license": "Open Government Licence - Canada", "files": {}}

    header, rows, raw = read(src / "open.csv")
    kept = pick_open(rows, 60)
    name = f"open_snapshot_{label}.csv"
    write(out / name, header, kept)
    manifest["files"][name] = {
        "source": "https://canadabuys.canada.ca/opendata/pub/openTenderNotice-ouvertAvisAppelOffres.csv",
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "source_rows": len(rows),
        "kept_rows": len(kept),
    }

    header, rows, raw = read(src / "new.csv")
    write(out / f"new_{label}.csv", header, rows)
    manifest["files"][f"new_{label}.csv"] = {
        "source": "https://canadabuys.canada.ca/opendata/pub/newTenderNotice-nouvelAvisAppelOffres.csv",
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "source_rows": len(rows),
        "kept_rows": len(rows),
    }

    if (src / "fy.csv").exists():
        header, rows, raw = read(src / "fy.csv")
        by_status: dict[str, list[dict[str, str]]] = defaultdict(list)
        for r in rows:
            by_status[r[STATUS]].append(r)
        kept = by_status["Cancelled"][:14] + by_status["Expired"][:6]
        name = "status_2026_2027.csv"
        write(out / name, header, kept)
        manifest["files"][name] = {
            "source": "https://canadabuys.canada.ca/opendata/pub/2026-2027-TenderNotice-AvisAppelOffres.csv",
            "source_sha256": hashlib.sha256(raw).hexdigest(),
            "source_rows": len(rows),
            "kept_rows": len(kept),
        }

    (out / "MANIFEST.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    for n, meta in manifest["files"].items():
        print(n, meta["kept_rows"], "rows of", meta["source_rows"])


if __name__ == "__main__":
    main()
