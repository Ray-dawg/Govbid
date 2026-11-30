"""The package a person needs to submit a tender the system will not.

A tender that is not DIRECT, has an unread document, or is in French only is handed to a human with
everything gathered so far: what the tender is, when it closes, how it says bids are submitted (with
the quotation and where it came from), every document and what became of it, and what to do next.
The system never logs in to Ariba, Canada Post Connect or any other portal; the steps below are for a
person to follow.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from govbid.classification import ARIBA, CONNECT_BRU, DIRECT, OTHER, UNKNOWN
from govbid.classification.service import current_documents, load_rfp
from govbid.db import Database
from govbid.repo.bids import as_uuid

_HOW = {
    ARIBA: [
        "Open the notice's web address and sign in to SAP Ariba with the company's own supplier account.",
        "Respond to the sourcing event there; the system never signs in to Ariba for you.",
        "Questions to the buyer also go through Ariba.",
    ],
    CONNECT_BRU: [
        "Bids go through Canada Post's epost Connect service (or to the Bid Receiving Unit named in the solicitation).",
        "Open a Connect conversation with the address the solicitation gives, well before closing, and send the bid in it.",
        "The system never signs in to epost Connect for you.",
    ],
    OTHER: [
        "Bids go through a channel other than email to a stated address: read the quoted passage below for which one.",
        "If it is a portal, register and submit there yourself; the system never signs in to a portal.",
        "If it is post, courier or hand delivery, allow for delivery time before the closing time.",
    ],
    UNKNOWN: [
        "The system could not establish how to submit. Read the documents (listed below) for the "
        "bid submission instructions and decide.",
        "Tell the system what you find with the classification form so the decision is recorded.",
    ],
    DIRECT: [
        "The tender says bids are emailed to the address quoted below. The system can prepare this bid, "
        "but it is not cleared to send one by itself until every blocker below is gone.",
    ],
}


async def build(db: Database, rfp_id: Any) -> dict[str, Any]:
    rfp = await load_rfp(db, rfp_id)
    docs = await current_documents(db, rfp)
    cls = await db.fetch_one(
        "SELECT * FROM current_classifications WHERE rfp_id = %s", (rfp["id"],)
    )
    queue = await db.fetch_all(
        "SELECT id, kind, reason, created_at, resolved_at FROM escalations "
        "WHERE rfp_id = %s ORDER BY created_at DESC LIMIT 20",
        (rfp["id"],),
    )
    extra = rfp["feed"] or {}
    closing = rfp["closing_date"]
    now = datetime.now(UTC)
    label = cls["label"] if cls else UNKNOWN
    return {
        "generated_at": now.isoformat(),
        "tender": {
            "id": str(rfp["id"]),
            "title": rfp["title"],
            "reference_number": rfp["reference_number"],
            "solicitation_number": rfp["solicitation_number"],
            "notice_type": rfp["notice_type"],
            "department": rfp["department"],
            "status": rfp["status"],
            "closing_at": closing.isoformat() if closing else None,
            "hours_to_close": round((closing - now).total_seconds() / 3600, 1) if closing else None,
            "notice_url": rfp["notice_url"],
            "contact": {
                "name": extra.get("contact_name"),
                "email": extra.get("contact_email"),
                "phone": extra.get("contact_phone"),
            },
        },
        "classification": None
        if cls is None
        else {
            "label": cls["label"],
            "method": cls["method"],
            "rationale": cls["rationale"],
            "evidence": cls["evidence"],
            "conflicts": cls["conflicts"],
            "blockers": cls["blockers"],
            "language": cls["language"],
            "documents_complete": cls["documents_complete"],
            "autonomous_eligible": cls["autonomous_eligible"],
            "decided_by": cls["decided_by"],
            "decided_at": cls["created_at"].isoformat(),
        },
        "how_to_submit": _HOW.get(label, _HOW[UNKNOWN]),
        "documents": [
            {
                "id": str(d["id"]),
                "name": d["name"],
                "member_of": str(d["parent_id"]) if d["parent_id"] else None,
                "status": d["status"],
                "reason": d["reason"],
                "language": d["language"],
                "pages": d["page_count"],
                "original_url": d["source_url"] if d["origin"] != "upload" else None,
                "stored": bool(d["storage_key"]),
                "download": f"/api/documents/{d['id']}/download" if d["storage_key"] else None,
            }
            for d in docs
        ],
        "queue": [
            {
                "id": str(q["id"]),
                "kind": q["kind"],
                "reason": q["reason"],
                "open": q["resolved_at"] is None,
                "raised_at": q["created_at"].isoformat(),
            }
            for q in queue
        ],
    }


def render_markdown(pkg: dict[str, Any]) -> str:
    t, c = pkg["tender"], pkg["classification"]
    lines = [f"# Hand-off: {t['title']}", ""]
    lines += [
        f"- **Reference:** {t['reference_number'] or 'manual upload'}"
        + (
            f"  ·  **Solicitation:** {t['solicitation_number']}" if t["solicitation_number"] else ""
        ),
        f"- **Buyer:** {t['department'] or 'not stated'}  ·  **Notice type:** {t['notice_type'] or 'not stated'}",
        f"- **Closes:** {t['closing_at'] or 'not stated'}"
        + (f" ({t['hours_to_close']} hours from now)" if t["hours_to_close"] is not None else ""),
    ]
    if t["notice_url"]:
        lines.append(f"- **Notice:** {t['notice_url']}")
    contact = t["contact"]
    if any(contact.values()):
        lines.append("- **Contact:** " + ", ".join(str(v) for v in contact.values() if v))
    lines += ["", "## How bids are submitted", ""]
    if c is None:
        lines.append("Not classified yet: prepare the tender first.")
    else:
        lines.append(f"**{c['label']}** (decided by {c['method']}): {c['rationale']}")
        for e in c["evidence"]:
            where = e["source_label"] + (f", page {e['page']}" if e.get("page") else "")
            lines.append(f"> “{e['quote']}” — {where}")
        for x in c["conflicts"]:
            lines.append(f"- note: {x}")
        if c["blockers"]:
            lines += ["", "**Why the system will not bid on this by itself:**"]
            lines += [f"- {b}" for b in c["blockers"]]
    lines += ["", "## What to do", ""]
    lines += [f"{i}. {step}" for i, step in enumerate(pkg["how_to_submit"], 1)]
    lines += ["", "## Documents", ""]
    if not pkg["documents"]:
        lines.append("The notice lists no documents.")
    for d in pkg["documents"]:
        extra = f": {d['reason']}" if d["reason"] else ""
        link = (
            f" — original: {d['original_url']}"
            if d["original_url"] and d["status"] != "parsed"
            else ""
        )
        lines.append(f"- {d['name']} — {d['status']}{extra}{link}")
    return "\n".join(lines) + "\n"


__all__ = ["as_uuid", "build", "render_markdown"]
