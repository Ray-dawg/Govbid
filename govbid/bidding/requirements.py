"""Extract a tender's requirements and store them with their evidence.

Rows written here (origin ``rules`` or ``model``) always carry the verbatim quotation they came from and
the document and page it was in; the database refuses them otherwise. Every extraction is recorded in
``requirement_extractions`` with whether it is COMPLETE: every document read, and (when the model stage
is on) every window processed with every item verified. Anything less is INCOMPLETE and says why.

Extraction is a pure function of the tender: it reads the notice and its documents and nothing about any
company. The rules part of a SHARED tender is therefore stored once, as platform work, and is every
tenant's to read. The model stage costs money and belongs to the tenant that asked for it: its items are
that tenant's own rows, and are never visible to another.
"""

from __future__ import annotations

import logging
from typing import Any

from govbid.bidding import criteria as C
from govbid.bidding import extractor as X
from govbid.bidding import facts as F
from govbid.bidding.service import gather_facts
from govbid.classification import rules as R
from govbid.classification.service import build_sources, current_documents, load_rfp
from govbid.config import Settings, get_settings
from govbid.db import Database
from govbid.db.scope import current_scope, platform_scope
from govbid.documents.service import completeness, digest_of
from govbid.repo.bids import as_uuid
from govbid.safety import audit

logger = logging.getLogger(__name__)

ACTOR = "system:requirements"

_FACT_ROWS = {
    F.CERTIFICATION: ("mandatory", "certification"),
    F.FORM: ("mandatory", "form"),
    F.INSURANCE: ("informational", "insurance"),
    F.VALIDITY: ("informational", "other"),
}


def _doc_id(source_id: str) -> Any:
    if source_id.startswith("doc:"):
        try:
            return as_uuid(source_id[4:])
        except Exception:
            return None
    return None


def _fact_row(f: F.Fact) -> dict[str, Any] | None:
    if f.kind == F.SECURITY:
        if f.value["status"] != "required":
            return None
        levels = ", ".join(f.value["levels"]) or "level not stated"
        return _row("mandatory", "security", f"Security requirement ({levels})", f.quote, f)
    if f.kind in _FACT_ROWS:
        kind, category = _FACT_ROWS[f.kind]
        label = {
            F.CERTIFICATION: f"Certification: {f.value.get('name', '')}",
            F.FORM: f"Form: {f.value.get('name', '')}",
            F.INSURANCE: "Insurance"
            + (f" (${f.value['amount']:,.0f})" if f.value.get("amount") else ""),
            F.VALIDITY: f"Bid validity: {f.value.get('days')} days",
        }[f.kind]
        return _row(kind, category, label, f.quote, f)
    return None


def _row(kind: str, category: str, title: str, quote: str, f: Any, **more: Any) -> dict[str, Any]:
    return {
        "requirement_type": kind,
        "category": category,
        "title": title[:200],
        "description": quote[:1500],
        "criterion_id": more.get("criterion_id"),
        "weight": more.get("weight"),
        "origin": more.get("origin", "rules"),
        "source_id": f.source_id,
        "source_label": f.source_label,
        "page": getattr(f, "page", None),
        "quote": quote[:1500],
    }


async def extract_requirements(
    db: Database,
    rfp_id: Any,
    *,
    use_model: bool | None = None,
    agent: X.RequirementExtractorAgent | None = None,
    settings: Settings | None = None,
    requested_by: str = ACTOR,
) -> dict[str, Any]:
    settings = settings or get_settings()
    use_model = settings.REQUIREMENTS_LLM_ENABLED if use_model is None else use_model
    rfp = await load_rfp(db, rfp_id)
    model_only = False
    shared_rows: list[dict[str, Any]] = []
    if rfp["tenant_id"] is None and current_scope().tenant_id is not None:
        # a shared tender asked about by a tenant: the rules part is everyone's (make sure it is there)
        with platform_scope(actor=requested_by):
            shared = await extract_requirements(
                db, rfp_id, use_model=False, settings=settings, requested_by=requested_by
            )
        mine = await db.fetch_val(
            "SELECT EXISTS (SELECT 1 FROM tender_documents WHERE rfp_id = %s "
            "AND tenant_id = app_tenant())",
            (rfp["id"],),
        )
        if not use_model and not mine:
            return shared
        # only what is THIS business's own is stored here: items from a document it uploaded, and its model's
        shared_rows = await db.fetch_all(
            "SELECT criterion_id, source_quote FROM requirements "
            "WHERE rfp_id = %s AND tenant_id IS NULL",
            (rfp["id"],),
        )
        model_only = True
    docs = await current_documents(db, rfp)
    done = await completeness(db, rfp)
    version = await db.fetch_one(
        "SELECT record FROM tender_versions WHERE rfp_id = %s ORDER BY id DESC LIMIT 1",
        (rfp["id"],),
    )
    rec = (version or {}).get("record") or {}
    sources, _ = build_sources(
        rfp,
        rec.get("description_en") or (rfp["description"] or ""),
        rec.get("description_fr") or "",
        docs,
    )

    rows: list[dict[str, Any]] = []
    for c in C.extract_all(sources):
        rows.append(
            {
                "requirement_type": c.requirement_type,
                "category": c.category,
                "title": c.text[:120],
                "description": c.text[:1500],
                "criterion_id": c.criterion_id,
                "weight": c.weight,
                "origin": "rules",
                "source_id": c.source_id,
                "source_label": c.source_label,
                "page": c.page,
                "quote": c.quote[:1500],
            }
        )
    facts, _, _ = await gather_facts(db, rfp)
    for f in facts:
        row = _fact_row(f)
        if row:
            rows.append(row)
    if model_only:
        # the shared rules rows are already stored (for everyone): keep what is new to this business
        known = {(r["criterion_id"], r["source_quote"]) for r in shared_rows}
        rows = [r for r in rows if (r["criterion_id"], r["quote"]) not in known]
    rules_count = len(rows)

    problems: list[str] = []
    if not done.complete:
        problems.append(f"documents: {done.note}")
    model_run = X.ModelRun()
    if use_model:
        model_run = await X.run_model(
            str(rfp["id"]), sources, agent=agent, max_windows=settings.REQUIREMENTS_MAX_WINDOWS
        )
        problems += model_run.problems
        have = {R.fold(" ".join(r["quote"].split())) for r in rows}
        for item in model_run.items:
            q = R.fold(" ".join(item.quote.split()))
            if any(q in h or h in q for h in have):
                continue  # a numbered criterion or fact the rules already stored
            rows.append(
                {
                    "requirement_type": item.requirement_type,
                    "category": item.category,
                    "title": item.title,
                    "description": item.description,
                    "criterion_id": item.criterion_id or None,
                    "weight": item.weight,
                    "origin": "model",
                    "source_id": item.source_id,
                    "source_label": next((s.label for s in sources if s.id == item.source_id), ""),
                    "page": None,
                    "quote": item.quote,
                }
            )
    else:
        problems.append(
            "rules only: the model stage is off, so unnumbered requirements are not extracted"
        )

    # "complete" means nothing was missed that this run set out to read; rules-only is complete for what
    # rules can do, provided every document was read.
    hard_problems = [p for p in problems if not p.startswith("rules only")]
    status = "incomplete" if hard_problems else "complete"
    digest = digest_of(docs)

    async with db.transaction() as conn:
        cur = await conn.execute(
            """
            INSERT INTO requirement_extractions (rfp_id, content_hash, docs_digest, status, note,
                rules_count, model_count, rejected_count, windows_total, windows_done, created_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *
            """,
            (
                rfp["id"],
                rfp["content_hash"],
                digest,
                status,
                "; ".join(problems)[:1500],
                rules_count,
                len(rows) - rules_count,
                model_run.rejected,
                model_run.windows_total,
                model_run.windows_done,
                requested_by,
            ),
        )
        extraction = await cur.fetchone()
        assert extraction is not None
        await conn.execute(
            "DELETE FROM requirements WHERE rfp_id = %s AND origin IN ('rules', 'model')",
            (rfp["id"],),
        )
        for r in rows:
            await conn.execute(
                """
                INSERT INTO requirements (rfp_id, section_number, title, description, requirement_type,
                    weight, category, origin, criterion_id, source_document_id, source_label,
                    source_page, source_quote, content_hash, extraction_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    rfp["id"],
                    r["criterion_id"],
                    r["title"],
                    r["description"],
                    r["requirement_type"],
                    r["weight"],
                    r["category"],
                    r["origin"],
                    r["criterion_id"],
                    _doc_id(r["source_id"]),
                    r["source_label"],
                    r["page"],
                    r["quote"],
                    rfp["content_hash"],
                    extraction["id"],
                ),
            )
        await audit.record(
            "decision",
            requested_by,
            rfp_id=rfp["id"],
            subject="requirements",
            detail={
                "status": status,
                "rules": rules_count,
                "model": len(rows) - rules_count,
                "rejected": model_run.rejected,
                "problems": problems,
            },
            conn=conn,
        )
    return extraction
