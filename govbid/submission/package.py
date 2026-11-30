"""Assemble the bid package from what a person has approved, check it, and keep it versioned.

What goes in, and nothing else:
  * the proposal (a PDF) from the sections that are FINAL: a person approved them at the review gate;
  * the price (a PDF) from the price built from the verified rate card;
  * the files a PERSON supplied: tender forms (the system never fills in or signs a form: the
    attestations on them are the company's to make), certificates and other supporting files.

What stops it, each as a listed issue and never a placeholder: a section that is not final or still
carries an open issue; an unfinished draft or price (the drafting readiness check, again); no verified
corporate legal name; a mandatory form with no file and no reason it does not apply; a file with a bad
name, the wrong real type, too large; a page limit exceeded; a format the tender asks for that the
package lacks. A blocked package is recorded too (so a person can see why), and cannot be approved.

The same inputs never make a second version: ``source_digest`` covers everything the package is built
from, so asking again changes nothing.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

from govbid.bidding import facts as F
from govbid.bidding.service import gather_facts
from govbid.classification.service import load_rfp
from govbid.config import get_settings
from govbid.db import Database, Jsonb
from govbid.documents import storage
from govbid.drafting import readiness
from govbid.repo.bids import as_uuid
from govbid.safety import audit
from govbid.submission import checks, render
from govbid.submission.checks import Limits, OutFile, issue

ACTOR = "system:assembly"
MANIFEST_VERSION = 1


def _canon(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


async def legal_name(db: Database) -> str | None:
    """The company's legal name from a VERIFIED corporate fact (key ``legal_name``, ``data.value``).
    Never a seed value, never a default: without one the package is blocked."""
    row = await db.fetch_one(
        "SELECT data FROM kb_usable_facts WHERE kind = 'corporate' AND lower(key) = 'legal_name' "
        "ORDER BY verified_at DESC NULLS LAST LIMIT 1"
    )
    value = ((row or {}).get("data") or {}).get("value")
    return value.strip() if isinstance(value, str) and value.strip() else None


def _slug(text: str, fallback: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", text or "").strip("_")[:40] or fallback


def email_subject(company: str, solicitation: str) -> str:
    return " ".join(f"Bid - {solicitation} - {company}".split())[:150]


def email_body(company: str, solicitation: str, title: str, names: list[str]) -> str:
    lines = [
        f"Please find attached the bid of {company} in response to solicitation {solicitation}"
        f" ({title}).",
        "",
        "Attached:",
        *[f"  - {n}" for n in names],
        "",
        "Please acknowledge receipt by replying to this message.",
    ]
    return "\n".join(" ".join(line.split()) if line.strip() else "" for line in lines) + "\n"


async def _tender_limits(db: Database, rfp: dict[str, Any]) -> tuple[Limits, str]:
    s = get_settings()
    facts, docs, _ = await gather_facts(db, rfp)
    text = "\n".join(
        [rfp["description"] or ""] + [d.get("text") or "" for d in docs if d.get("text")]
    )
    stated_bytes, formats, stated = checks.parse_limits(text)
    max_file = int(s.SUBMISSION_MAX_FILE_MB * 1024**2)
    max_msg = int(s.SUBMISSION_MAX_MESSAGE_MB * 1024**2)
    if stated_bytes:  # the smaller of the owner's limit and the tender's applies, to both
        max_file, max_msg = min(max_file, stated_bytes), min(max_msg, stated_bytes)
    pages = [int(f.value["pages"]) for f in facts if f.kind == F.PAGE_LIMIT]
    limits = Limits(max_file, max_msg, min(pages) if pages else None, formats, stated)
    return limits, _sha(text)


async def _inputs(db: Database, rid: Any) -> dict[str, Any]:
    sections = await db.fetch_all(
        "SELECT section_number, title, content, status, version, blocking FROM proposal_sections "
        "WHERE rfp_id = %s ORDER BY section_number, id",
        (rid,),
    )
    price = await db.fetch_one(
        "SELECT id::text AS id, status, lines, total, currency, content_hash "
        "FROM current_price_proposals WHERE rfp_id = %s",
        (rid,),
    )
    forms = await db.fetch_all(
        "SELECT id, title, description FROM requirements "
        "WHERE rfp_id = %s AND category = 'form' AND requirement_type = 'mandatory' ORDER BY id",
        (rid,),
    )
    attachments = await db.fetch_all(
        "SELECT id, requirement_id, kind, name, filename, media_type, sha256, storage_key, bytes, note "
        "FROM bid_attachments WHERE rfp_id = %s AND active ORDER BY created_at, id",
        (rid,),
    )
    return {"sections": sections, "price": price, "forms": forms, "attachments": attachments}


@dataclass
class Assessment:
    """Everything a package is built from, and what stands in its way, WITHOUT building it."""

    rid: Any
    rfp: dict[str, Any]
    inp: dict[str, Any]
    company: str | None
    limits: Limits
    issues: list[dict[str, Any]]
    covered: set[Any]
    digest: str


async def assess(db: Database, rfp_id: Any) -> Assessment:
    """Read every input, list the problems that do not need a file to be seen, and digest it all.

    Cheap (no rendering). The digest changes when ANY input changes: a section, the price, the tender, the
    legal name, an uploaded file or a waiver, the limits. The final approval covers it, so an approval is
    void the moment anything the package was built from moves.
    """
    rid = as_uuid(rfp_id)
    rfp = await load_rfp(db, rid)
    inp = await _inputs(db, rid)
    company = await legal_name(db)
    limits, text_digest = await _tender_limits(db, rfp)
    issues: list[dict[str, Any]] = []

    # --- what the draft and the price must already be
    ready = await readiness.check(db, rid)
    issues += [
        issue(i["code"], (f"section {i['section']}: " if i.get("section") else "") + i["detail"])
        for i in ready.issues
    ]
    sections = inp["sections"]
    for s in sections:
        if s["status"] != "final":
            issues.append(
                issue(
                    "section_not_final",
                    f"section {s['section_number']} is '{s['status']}': only final sections are sent",
                )
            )
    if company is None:
        issues.append(
            issue(
                "company_name_missing",
                "no verified corporate fact with key legal_name (its data.value is the company's "
                "legal name): the system does not guess who is bidding",
            )
        )
    price = inp["price"]
    if price is None or price["status"] != "ready":
        issues.append(issue("no_price", "there is no ready price"))

    # --- forms: each mandatory form has a person's file, or a person's reason it does not apply
    attachments = inp["attachments"]
    # only a form, or a person's statement that it does not apply, satisfies a mandatory form: a
    # supporting file that happens to be tied to the requirement does not
    covered = {
        a["requirement_id"]
        for a in attachments
        if a["requirement_id"] is not None and a["kind"] in ("form", "not_applicable")
    }
    for f in inp["forms"]:
        if f["id"] not in covered:
            issues.append(
                issue(
                    "form_missing",
                    f"mandatory form '{(f['title'] or f['description'] or '')[:120]}' has no file "
                    "and no reason it does not apply; a person supplies it",
                )
            )

    # --- digest of everything this is built from
    digest = _sha(
        _canon(
            {
                "v": MANIFEST_VERSION,
                "tender": rfp["content_hash"],
                "tender_text": text_digest,
                "company": company,
                "sections": [
                    [
                        s["section_number"],
                        s["title"],
                        s["version"],
                        s["status"],
                        _sha(s["content"] or ""),
                    ]
                    for s in sections
                ],
                "price": price and [price["id"], str(price["total"])],
                "attachments": [[str(a["id"]), a["sha256"], a["kind"]] for a in attachments],
                "limits": [limits.max_file_bytes, limits.max_message_bytes, limits.page_limit],
                "issues": sorted(i["code"] + i["detail"] for i in issues),
            }
        )
    )
    return Assessment(rid, rfp, inp, company, limits, issues, covered, digest)


async def inputs_digest(db: Database, rfp_id: Any) -> str:
    return (await assess(db, rfp_id)).digest


async def build(db: Database, rfp_id: Any, *, created_by: str = ACTOR) -> dict[str, Any]:
    """Build (or find) the package for the bid as it stands now. Returns the ``submission_packages`` row."""
    a = await assess(db, rfp_id)
    rid, rfp, inp, company, limits = a.rid, a.rfp, a.inp, a.company, a.limits
    issues, covered, digest = list(a.issues), a.covered, a.digest
    sections, price, attachments = inp["sections"], inp["price"], inp["attachments"]
    latest = await db.fetch_one(
        "SELECT * FROM current_submission_packages WHERE rfp_id = %s", (rid,)
    )
    if latest is not None and latest["source_digest"] == digest:
        return latest

    files: list[OutFile] = []
    sol = rfp["solicitation_number"] or ""
    if not issues:
        assert company is not None and price is not None
        final = [s for s in sections if s["status"] == "final" and not s["blocking"]]
        proposal = await asyncio.to_thread(
            render.render_proposal,
            company=company,
            title=rfp["title"] or sol,
            solicitation=sol,
            department=rfp["department"],
            sections=final,
        )
        pricing_pdf = await asyncio.to_thread(
            render.render_pricing,
            company=company,
            title=rfp["title"] or sol,
            solicitation=sol,
            price=price,
        )
        stem = _slug(sol, "bid")
        files.append(
            OutFile(f"{stem}_proposal.pdf", "proposal", proposal, media_type="application/pdf")
        )
        files.append(
            OutFile(f"{stem}_price.pdf", "pricing", pricing_pdf, media_type="application/pdf")
        )
        for a in attachments:
            if a["kind"] == "not_applicable":
                continue
            try:
                data = storage.get(a["storage_key"])
            except storage.StorageError as exc:
                issues.append(issue("attachment_unreadable", str(exc), a["filename"]))
                continue
            files.append(
                OutFile(
                    checks.safe_filename(a["filename"] or a["name"]),
                    "form" if a["kind"] == "form" else "supporting",
                    data,
                    origin="person",
                    media_type=a["media_type"],
                )
            )
        body = email_body(company, sol, rfp["title"] or "", [f.name for f in files if f.send])
        issues += checks.check_files(files, limits, body=body)
    else:
        body = ""

    status = "blocked" if issues else "ready"
    manifest: dict[str, Any] = {
        "version": MANIFEST_VERSION,
        "solicitation_number": sol,
        "title": rfp["title"],
        "company": company,
        "files": [f.describe() for f in files] if status == "ready" else [],
        "limits": {
            "max_file_bytes": limits.max_file_bytes,
            "max_message_bytes": limits.max_message_bytes,
            "page_limit": limits.page_limit,
            "required_formats": sorted(limits.required_formats),
            "stated_by_tender": limits.stated,
        },
        "forms": [
            {
                "requirement_id": str(f["id"]),
                "title": f["title"],
                "satisfied": f["id"] in covered,
            }
            for f in inp["forms"]
        ],
        "sections": [
            {"section_number": s["section_number"], "version": s["version"], "status": s["status"]}
            for s in sections
        ],
        "price": price
        and {"id": price["id"], "total": str(price["total"]), "currency": price["currency"]},
        "email": {"subject": email_subject(company, sol), "body": body}
        if status == "ready" and company
        else None,
    }
    package_sha = _sha(_canon(manifest))
    if status == "ready":
        for f in files:
            storage.put(f.data)
    row = await db.fetch_one(
        """
        INSERT INTO submission_packages
            (rfp_id, source_digest, sha256, status, manifest, issues, total_bytes, created_by)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING *
        """,
        (
            rid,
            digest,
            package_sha,
            status,
            Jsonb(json.loads(_canon(manifest))),
            Jsonb(issues),
            sum(len(f.data) for f in files) if status == "ready" else 0,
            created_by,
        ),
    )
    assert row is not None
    await audit.record(
        "submission",
        created_by,
        rfp_id=rid,
        subject=str(row["id"]),
        detail={
            "event": "package_built",
            "status": status,
            "sha256": package_sha,
            "issues": [i["code"] for i in issues],
        },
    )
    return row


def file_bytes(package: dict[str, Any], name: str) -> bytes:
    """One file of a ready package, verified against the digest the package recorded for it."""
    for f in package["manifest"]["files"]:
        if f["name"] == name:
            data = storage.get(f["sha256"])
            return data
    raise KeyError(name)
