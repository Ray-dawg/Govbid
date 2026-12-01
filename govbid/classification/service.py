"""Classify a tender and keep the human queue honest.

Reads the notice and every stored document, runs the rules (then, only if the rules found no statement
at all and it is switched on, the verified model stage), writes an append-only ``classifications`` row,
and makes sure a tender the system will not bid on by itself has exactly one open item in the human
queue saying why.

Who does what (Phase 9M): the DECISION about a shared tender (what the notice and its documents say) is
platform work and is stored once for every tenant (``classifications`` with no tenant). The human queue
(``escalations``), a person's own classification and the model's second opinion belong to a tenant and
only run inside its scope. A private tender (one a tenant uploaded) is entirely that tenant's.

Eligibility for the autonomous path is computed here and nowhere else:

    DIRECT  and  every document read  and  not French-only  and  an ordinary request for proposal

and the database independently refuses an eligible row that is not DIRECT, has an unread document, or
has a blocker. Anything else is a person's.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from govbid.classification import ARIBA, CONNECT_BRU, DIRECT, LABELS, OTHER, THIRD_PARTY, UNKNOWN
from govbid.classification import rules as R
from govbid.config import Settings, get_settings
from govbid.db import Database, Jsonb
from govbid.db.scope import current_scope
from govbid.documents import language
from govbid.documents.service import Completeness, completeness, digest_of
from govbid.repo import escalations as esc
from govbid.repo.bids import as_uuid
from govbid.repo.errors import NotFound
from govbid.safety import audit

logger = logging.getLogger(__name__)

ACTOR = "system:prepare"

# Notice types an unattended bid may follow. Everything else (information requests, advance award
# notices, supply arrangements, standing offers, invitations to qualify, directed contracts, and a
# notice that states no type at all) is a person's decision. Compared lower-case.
BIDDABLE_NOTICE_TYPES = frozenset({"request for proposal"})

# Escalation kinds this module raises and may close again when the facts change.
QUEUE_KINDS = (
    esc.THIRD_PARTY_SUBMISSION,
    esc.CLASSIFICATION_UNKNOWN,
    esc.DOCUMENTS_INCOMPLETE,
    esc.FRENCH_ONLY,
    esc.NOT_AUTONOMOUS,
)


@dataclass
class Outcome:
    classification: dict[str, Any]
    created: (
        bool  # a new classifications row was written (False: the same facts were already decided)
    )
    completeness: Completeness
    queue_kind: str | None


# ------------------------------------------------------------------------------ loading


async def load_rfp(db: Database, rfp_id: Any) -> dict[str, Any]:
    row = await db.fetch_one(
        "SELECT id, title, solicitation_number, reference_number, notice_type, notice_url, "
        "attachment_urls, feed, description, content_hash, scope_status, status, closing_date, "
        "estimated_value, "
        "department, source, tenant_id FROM rfps WHERE id = %s",
        (as_uuid(rfp_id),),
    )
    if row is None:
        raise NotFound(f"bid {rfp_id} not found")
    return row


async def _descriptions(db: Database, rfp: dict[str, Any]) -> tuple[str, str]:
    """English and French description of the CURRENT version (the feed stores both)."""
    version = await db.fetch_one(
        "SELECT record FROM tender_versions WHERE rfp_id = %s ORDER BY id DESC LIMIT 1",
        (rfp["id"],),
    )
    if version:
        rec = version["record"] or {}
        return rec.get("description_en") or "", rec.get("description_fr") or ""
    return rfp["description"] or "", ""


async def current_documents(db: Database, rfp: dict[str, Any]) -> list[dict[str, Any]]:
    """The documents of the current version: listed attachments, uploads, and their members."""
    rows = await db.fetch_all(
        "SELECT * FROM tender_documents WHERE rfp_id = %s ORDER BY created_at, id", (rfp["id"],)
    )
    listed = set(rfp["attachment_urls"] or [])
    keep: list[dict[str, Any]] = []
    for r in rows:
        if r["parent_id"] is None and (r["origin"] == "upload" or r["source_url"] in listed):
            keep.append(r)
    top_ids = {r["id"] for r in keep}
    # members, one level at a time (an archive inside an archive is a member of a member)
    changed = True
    while changed:
        changed = False
        for r in rows:
            if r["parent_id"] in top_ids and r["id"] not in top_ids:
                keep.append(r)
                top_ids.add(r["id"])
                changed = True
    return keep


def build_sources(
    rfp: dict[str, Any], desc_en: str, desc_fr: str, docs: list[dict[str, Any]]
) -> tuple[list[R.Source], list[R.Evidence]]:
    sources: list[R.Source] = []
    if desc_en.strip():
        sources.append(R.Source("feed:description_en", "Tender description (English)", desc_en))
    if desc_fr.strip():
        sources.append(R.Source("feed:description_fr", "Tender description (French)", desc_fr))
    for d in docs:
        if d["text"]:
            ocr = (d["parse_method"] or "") in ("pdf_ocr", "pdf_mixed", "image_ocr") or bool(
                d["ocr_pages"]
            )
            wrapped = (d["parse_method"] or "").startswith("pdf") or ocr
            sources.append(R.Source(f"doc:{d['id']}", d["name"], d["text"], ocr, wrapped))
    url = R.url_evidence(rfp["notice_url"], "feed:notice_url", "Notice web address")
    return sources, url


def eligibility_blockers(
    rfp: dict[str, Any], label: str, documents: Completeness, lang: str
) -> list[str]:
    blockers: list[str] = []
    if label != DIRECT:
        blockers.append(
            "the submission method is not established as an email to a stated address"
            if label == UNKNOWN
            else f"bids are submitted through {label}, which only a person may use"
        )
    if not documents.complete:
        blockers.append(f"documents: {documents.note}")
    if lang == "fr":
        blockers.append("the tender is in French only; drafting is in English")
    if rfp["reference_number"]:  # a notice from the feed; a manual upload has no notice type
        kind = (rfp["notice_type"] or "").strip().lower()
        if kind not in BIDDABLE_NOTICE_TYPES:
            blockers.append(
                f"the notice type is {rfp['notice_type']!r}, not an ordinary request for proposal"
                if kind
                else "the notice states no type, so it cannot be treated as an ordinary request for proposal"
            )
    if rfp["scope_status"] == "out_of_scope":
        blockers.append("the tender is outside the owner's scope")
    return blockers


def primary_queue_kind(
    label: str, blockers: list[str], documents: Completeness, lang: str
) -> str | None:
    """Which single human-queue item says why this tender is not the system's to bid on."""
    if not blockers:
        return None
    if label in THIRD_PARTY:
        return esc.THIRD_PARTY_SUBMISSION
    if label == UNKNOWN:
        return esc.CLASSIFICATION_UNKNOWN
    if not documents.complete:
        return esc.DOCUMENTS_INCOMPLETE
    if lang == "fr":
        return esc.FRENCH_ONLY
    return esc.NOT_AUTONOMOUS


# ------------------------------------------------------------------------------ the decision


async def classify(
    db: Database,
    rfp_id: Any,
    *,
    settings: Settings | None = None,
    llm: Any = None,
    decided_by: str = ACTOR,
) -> Outcome:
    """Decide how this tender is submitted, store it, and sync the human queue."""
    settings = settings or get_settings()
    rfp = await load_rfp(db, rfp_id)
    desc_en, desc_fr = await _descriptions(db, rfp)
    docs = await current_documents(db, rfp)
    done = await completeness(db, rfp)
    sources, url_ev = build_sources(rfp, desc_en, desc_fr, docs)

    evidence: list[R.Evidence] = list(url_ev)
    for s in sources:
        evidence.extend(R.extract(s))
    notice_label = url_ev[0].label if url_ev else None

    langs = [language.detect(desc_en) if desc_en.strip() else "unknown"]
    langs.append(language.detect(desc_fr) if desc_fr.strip() else "unknown")
    langs += [d["language"] or "unknown" for d in docs if d["text"]]
    lang = language.combine(langs)

    decision = R.decide(evidence, documents_complete=done.complete, notice_label=notice_label)
    method = "rules"
    note_llm = ""
    # The model stage is paid for by a tenant: it never runs as platform work (there is nobody to bill).
    if (
        decision.needs_llm
        and settings.CLASSIFY_LLM_ENABLED
        and current_scope().tenant_id is not None
    ):
        from govbid.classification import llm as llm_stage

        verdict = await llm_stage.second_opinion(rfp, sources, settings=settings, agent=llm)
        if verdict.accepted is not None:
            decision, method = verdict.accepted, "llm"
        else:
            note_llm = f" (the model stage did not decide: {verdict.reason})"

    blockers = eligibility_blockers(rfp, decision.label, done, lang)
    eligible = decision.label == DIRECT and not blockers

    digest = digest_of(docs)
    previous = await db.fetch_one(
        "SELECT * FROM current_classifications WHERE rfp_id = %s", (rfp["id"],)
    )
    record = {
        "content_hash": rfp["content_hash"],
        "docs_digest": digest,
        "label": decision.label,
        "method": method,
        "rules_version": R.RULES_VERSION,
        "rationale": (decision.rationale + note_llm)[:4000],
        "evidence": [e.as_json() for e in decision.evidence],
        "conflicts": decision.conflicts + [f"ignored: {e.quote[:200]}" for e in decision.mentions],
        "blockers": blockers,
        "documents_complete": done.complete,
        "language": lang,
        "autonomous_eligible": eligible,
    }
    created = False
    row = previous
    if (
        previous is not None
        and _same_facts(previous, record)
        and (not note_llm or previous["rationale"] == record["rationale"])
    ):
        created = False
    elif (
        previous is not None
        and previous["method"] == "human"
        and previous["content_hash"] == record["content_hash"]
        and previous["docs_digest"] == digest
    ):
        row = previous  # a person decided on exactly these facts: do not overwrite them
    else:
        row = await _insert(db, rfp["id"], record, decided_by)
        created = True
        await audit.record(
            "classification",
            decided_by,
            rfp_id=rfp["id"],
            subject=str(row["id"]),
            detail={
                "label": record["label"],
                "method": method,
                "eligible": eligible,
                "blockers": blockers,
                "documents": done.note,
            },
        )

    assert row is not None
    # The human queue is a tenant's own: platform work decides, a tenant's scope settles its queue.
    kind = (
        await sync_queue(db, rfp, row, done, lang)
        if current_scope().tenant_id is not None
        else None
    )
    return Outcome(row, created, done, kind)


def _same_facts(previous: dict[str, Any], record: dict[str, Any]) -> bool:
    keys = (
        "content_hash",
        "docs_digest",
        "label",
        "method",
        "rules_version",
        "autonomous_eligible",
    )
    return (
        all(previous[k] == record[k] for k in keys) and previous["blockers"] == record["blockers"]
    )


async def _insert(
    db: Database, rfp_id: Any, record: dict[str, Any], decided_by: str
) -> dict[str, Any]:
    row = await db.fetch_one(
        """
        INSERT INTO classifications (rfp_id, content_hash, docs_digest, label, method, rules_version,
            rationale, evidence, conflicts, blockers, documents_complete, language,
            autonomous_eligible, decided_by)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (
            as_uuid(rfp_id),
            record["content_hash"],
            record["docs_digest"],
            record["label"],
            record["method"],
            record["rules_version"],
            record["rationale"],
            Jsonb(record["evidence"]),
            Jsonb(record["conflicts"]),
            Jsonb(record["blockers"]),
            record["documents_complete"],
            record["language"],
            record["autonomous_eligible"],
            decided_by,
        ),
    )
    assert row is not None
    return row


# ------------------------------------------------------------------------------ the human queue


async def sync_queue(
    db: Database,
    rfp: dict[str, Any],
    cls: dict[str, Any],
    done: Completeness,
    lang: str,
) -> str | None:
    """One open human-queue item while the tender is not the system's to bid on; none otherwise.

    Closes only items this module raised (never one a person or another part of the system opened),
    and only because the facts it was raised for have changed. Both directions are audited.
    """
    kind = primary_queue_kind(cls["label"], list(cls["blockers"]), done, lang)
    if not cls["autonomous_eligible"]:
        # Whatever the operator switched on earlier, a tender that is not the system's to bid on
        # stops being driven the moment that is known.
        stopped = await db.execute(
            "UPDATE bid_state SET autodrive = false WHERE rfp_id = %s AND autodrive", (rfp["id"],)
        )
        if stopped:
            await audit.record(
                "decision",
                ACTOR,
                rfp_id=rfp["id"],
                subject="autodrive",
                detail={"enabled": False, "reason": "not eligible for the autonomous path"},
            )
    async with db.transaction() as conn:
        cur = await conn.execute(
            "SELECT id, kind FROM escalations WHERE rfp_id = %s AND resolved_at IS NULL "
            "AND raised_by = %s AND kind = ANY(%s)",
            (rfp["id"], ACTOR, list(QUEUE_KINDS)),
        )
        for old in await cur.fetchall():
            if old["kind"] == kind:
                continue
            await conn.execute(
                "UPDATE escalations SET resolved_at = now(), resolved_by = %s, resolution = %s "
                "WHERE id = %s AND resolved_at IS NULL",
                (
                    ACTOR,
                    "Closed automatically: the tender was prepared again and the reason for this "
                    "item no longer applies" + ("." if kind is None else f" (now: {kind})."),
                    old["id"],
                ),
            )
            await audit.record(
                "escalation",
                ACTOR,
                rfp_id=rfp["id"],
                subject=str(old["id"]),
                detail={"resolved": True, "kind": old["kind"], "automatic": True, "now": kind},
                conn=conn,
            )
        if kind is not None:
            await esc.raise_escalation(
                conn,
                rfp_id=rfp["id"],
                kind=kind,
                reason=_reason(cls, done),
                raised_by=ACTOR,
                detail={
                    "classification_id": str(cls["id"]),
                    "label": cls["label"],
                    "blockers": list(cls["blockers"]),
                },
            )
    return kind


def _reason(cls: dict[str, Any], done: Completeness) -> str:
    label = cls["label"]
    if label in (ARIBA, CONNECT_BRU, OTHER):
        return f"Bids for this tender are submitted through {label}; a person must submit it. {cls['rationale']}"
    if label == UNKNOWN:
        return f"The submission method could not be established. {cls['rationale']}"
    return "; ".join(cls["blockers"])[:1800] or cls["rationale"]


# ------------------------------------------------------------------------------ a person decides


async def human_classification(
    db: Database, rfp_id: Any, label: str, reason: str, *, decided_by: str
) -> dict[str, Any]:
    """A person states how this tender is submitted. It stands until the tender or its documents
    change. It can make a tender eligible only through the same checks as everything else."""
    if label not in LABELS:
        raise ValueError(f"label must be one of {', '.join(LABELS)}")
    if not reason.strip():
        raise ValueError("a classification by a person needs a reason")
    rfp = await load_rfp(db, rfp_id)
    docs = await current_documents(db, rfp)
    done = await completeness(db, rfp)
    desc_en, desc_fr = await _descriptions(db, rfp)
    langs = [language.detect(desc_en) if desc_en.strip() else "unknown"]
    langs.append(language.detect(desc_fr) if desc_fr.strip() else "unknown")
    langs += [d["language"] or "unknown" for d in docs if d["text"]]
    lang = language.combine(langs)
    blockers = eligibility_blockers(rfp, label, done, lang)
    evidence = (
        []
        if label == UNKNOWN
        else [
            R.Evidence(
                label,
                "human",
                "human",
                decided_by,
                reason.strip()[:1000],
                note="stated by a person",
            ).as_json()
        ]
    )
    record = {
        "content_hash": rfp["content_hash"],
        "docs_digest": digest_of(docs),
        "label": label,
        "method": "human",
        "rules_version": R.RULES_VERSION,
        "rationale": reason.strip()[:4000],
        "evidence": evidence,
        "conflicts": [],
        "blockers": blockers,
        "documents_complete": done.complete,
        "language": lang,
        "autonomous_eligible": label == DIRECT and not blockers,
    }
    row = await _insert(db, rfp["id"], record, decided_by)
    await audit.record(
        "classification",
        decided_by,
        rfp_id=rfp["id"],
        subject=str(row["id"]),
        detail={
            "label": label,
            "method": "human",
            "eligible": row["autonomous_eligible"],
            "reason": reason[:500],
        },
    )
    await sync_queue(db, rfp, row, done, lang)
    return row
