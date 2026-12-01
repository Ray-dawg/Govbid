"""Prepare a tender: download and read its documents, classify it, queue it for a human if needed.

``prepare_tender`` is idempotent and resumable: run it twice and the second run does nothing new
unless the tender, its documents, or the rules changed. ``due`` lists the tenders that need it,
soonest closing first, for the scheduler and the CLI.

Reading a shared tender (downloading its documents, classifying it by rules, extracting its requirements
by rules) is PLATFORM work done once for every tenant; it runs with no tenant and cannot see a tenant's
bid. What a tenant then does about it (its human queue, its hard stops) is ``settle``, run inside that
tenant's scope. A private tender (one a tenant uploaded) is entirely the tenant's and is read in its scope.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from govbid.bidding.requirements import extract_requirements
from govbid.bidding.service import evaluate_bid
from govbid.classification.service import (
    ACTOR,
    Outcome,
    classify,
    current_documents,
    load_rfp,
    sync_queue,
)
from govbid.config import Settings, get_settings
from govbid.db import Database, get_db
from govbid.db.scope import current_scope, platform_scope, tenant_scope
from govbid.documents import language
from govbid.documents.fetch import DocumentFetcher
from govbid.documents.service import completeness, fetch_documents
from govbid.repo import escalations as esc
from govbid.repo.bids import as_uuid
from govbid.safety import audit

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
STALE_RUNNING_MINUTES = 30


@dataclass
class PrepareResult:
    rfp_id: str
    status: str  # done | failed | skipped | busy
    note: str = ""
    label: str | None = None
    eligible: bool = False
    documents: str = ""
    queue_kind: str | None = None
    classification_id: str | None = None


async def due(limit: int, *, db: Database | None = None) -> list[str]:
    """Tenders that need preparing: never prepared, amended since, or retryable after a failure."""
    rows = await (db or get_db()).fetch_all(
        """
        SELECT r.id FROM rfps r
          LEFT JOIN tender_preparations p ON p.rfp_id = r.id
         WHERE r.status = 'active' AND r.tenant_id IS NULL
           AND r.reference_number IS NOT NULL
           AND r.scope_status <> 'out_of_scope'
           AND (r.closing_date IS NULL OR r.closing_date > now())
           AND (   p.rfp_id IS NULL
                OR (p.status = 'done' AND p.content_hash IS DISTINCT FROM r.content_hash)
                OR (p.status = 'failed' AND p.attempts < %s
                    AND p.updated_at < now() - interval '15 minutes')
                OR (p.status = 'running'
                    AND p.updated_at < now() - make_interval(mins => %s)))
         ORDER BY r.closing_date NULLS LAST, r.id
         LIMIT %s
        """,
        (MAX_ATTEMPTS, STALE_RUNNING_MINUTES, limit),
    )
    return [str(r["id"]) for r in rows]


async def prepare_tender(
    rfp_id: Any,
    *,
    db: Database | None = None,
    fetcher: DocumentFetcher | None = None,
    settings: Settings | None = None,
    llm: Any = None,
    force: bool = False,
    requested_by: str = ACTOR,
) -> PrepareResult:
    """Read a tender (platform work for a shared tender), then, if a tenant asked, settle it for them."""
    db = db or get_db()
    rid = as_uuid(rfp_id)
    caller = current_scope().tenant_id
    rfp = await load_rfp(db, rid)  # whatever the caller can see: a shared tender or its own
    owner = rfp["tenant_id"]
    if owner is None and caller is not None and force:
        # A business may ask for a shared tender to be read for the first time; it may not make the
        # platform go back out and read it again. That is the platform's decision.
        raise PermissionError("a business cannot force the platform to re-read a shared tender")
    reading = platform_scope(actor=requested_by) if owner is None else tenant_scope(owner)
    with reading:
        result = await _prepare_shared(
            db,
            rid,
            fetcher=fetcher,
            settings=settings,
            llm=llm,
            force=force,
            requested_by=requested_by,
            on_behalf_of=caller if owner is None else None,
        )
    if caller is not None and result.status == "done":
        with tenant_scope(caller, actor=requested_by):
            result.queue_kind = await settle(db, rid, requested_by=requested_by, llm=llm)
            mine = await db.fetch_one(
                "SELECT id, label, autonomous_eligible FROM current_classifications WHERE rfp_id = %s",
                (rid,),
            )
            if mine is not None:  # what the tender says TO THIS BUSINESS (its own uploads included)
                result.label = mine["label"]
                result.eligible = bool(mine["autonomous_eligible"])
                result.classification_id = str(mine["id"])
    elif caller is not None and result.status == "failed":
        with tenant_scope(caller, actor=requested_by):
            await _escalate_exhausted(db, rid, result.note)
    return result


async def _escalate_exhausted(db: Database, rid: Any, why: str) -> None:
    """A tender that could not be prepared, however often it was tried, is a person's to look at: the
    business with a bid on it gets its own item in its own queue."""
    attempts = await db.fetch_val(
        "SELECT attempts FROM tender_preparations WHERE rfp_id = %s", (rid,)
    )
    if attempts is None or attempts < MAX_ATTEMPTS:
        return
    async with db.transaction() as conn:
        await esc.raise_escalation(
            conn,
            rfp_id=rid,
            kind=esc.PREPARATION_FAILED,
            reason=f"Preparing this tender failed {attempts} times: {why}"[:1800],
            raised_by=ACTOR,
            detail={"attempts": attempts},
        )


async def settle(
    db: Database, rfp_id: Any, *, requested_by: str = ACTOR, llm: Any = None
) -> str | None:
    """A tenant's reaction to a prepared tender: its own human-queue item and its own hard stops.

    Runs inside a tenant's scope. Returns the kind of queue item now open (or None)."""
    rid = as_uuid(rfp_id)
    rfp = await load_rfp(db, rid)
    own_upload = rfp["tenant_id"] is None and await db.fetch_val(
        "SELECT EXISTS (SELECT 1 FROM tender_documents WHERE rfp_id = %s AND tenant_id = app_tenant())",
        (rid,),
    )
    if own_upload or get_settings().CLASSIFY_LLM_ENABLED:
        # A document this business uploaded for a shared tender is one the platform never saw, and the model
        # stage is paid for by a business: either way what the tender says TO THIS BUSINESS is read again in its
        # own scope and stored as its own rows (a decision identical to the shared one is not stored twice).
        await classify(db, rid, llm=llm, decided_by=requested_by)
        if own_upload:
            await extract_requirements(db, rid, use_model=False, requested_by=requested_by)
    cls = await db.fetch_one("SELECT * FROM current_classifications WHERE rfp_id = %s", (rid,))
    if cls is None:
        return None
    done = await completeness(db, rfp)
    docs = await current_documents(db, rfp)
    langs = [d["language"] or "unknown" for d in docs if d["text"]] or [
        cls["language"] or "unknown"
    ]
    lang = cls["language"] or language.combine(langs)
    kind = await sync_queue(db, rfp, cls, done, lang)
    if cls["autonomous_eligible"]:
        await evaluate_bid(db, rid)
    await db.execute(
        "UPDATE bid_state SET queue_sync_classification = %s WHERE rfp_id = %s", (cls["id"], rid)
    )
    return kind


async def settle_pending(*, limit: int = 100, db: Database | None = None) -> int:
    """Level-triggered: settle this tenant's bids whose tender was (re)classified since they last were."""
    db = db or get_db()
    rows = await db.fetch_all(
        """
        SELECT b.rfp_id FROM bid_state b
          JOIN current_classifications c ON c.rfp_id = b.rfp_id
         WHERE b.current_stage <> 'submitted'
           AND c.tenant_id IS NULL  -- the platform's reading of a shared tender; a tenant's own is settled when made
           AND b.queue_sync_classification IS DISTINCT FROM c.id
         ORDER BY c.created_at LIMIT %s
        """,
        (limit,),
    )
    n = 0
    for r in rows:
        try:
            await settle(db, r["rfp_id"], requested_by="system:prepare")
            n += 1
        except Exception:  # noqa: BLE001 - one bid must not stop the rest
            logger.exception("[prepare] could not settle bid %s", r["rfp_id"])
    return n


async def _prepare_shared(
    db: Database,
    rid: Any,
    *,
    fetcher: DocumentFetcher | None,
    settings: Settings | None,
    llm: Any,
    force: bool,
    requested_by: str,
    on_behalf_of: Any = None,
) -> PrepareResult:
    settings = settings or get_settings()
    rfp = await load_rfp(db, rid)
    if rfp["scope_status"] == "out_of_scope":
        return PrepareResult(str(rid), "skipped", "the tender is outside the owner's scope")

    claimed = await db.fetch_one(
        """
        INSERT INTO tender_preparations (rfp_id, status, attempts, started_at)
        VALUES (%s, 'running', 1, now())
        ON CONFLICT (rfp_id) DO UPDATE
           SET status = 'running', attempts = tender_preparations.attempts + 1,
               started_at = now(), updated_at = now(), last_error = NULL
         WHERE tender_preparations.status <> 'running'
            OR tender_preparations.updated_at < now() - make_interval(mins => %s)
        RETURNING attempts
        """,
        (rid, STALE_RUNNING_MINUTES),
    )
    if claimed is None:
        return PrepareResult(str(rid), "busy", "another preparation of this tender is running")

    if on_behalf_of is not None:
        # shared work done at a business's request: the platform's own trail says so
        await audit.record(
            "document",
            requested_by,
            rfp_id=rid,
            subject="prepare_on_request",
            detail={"on_behalf_of_tenant": str(on_behalf_of)},
        )

    own_fetcher = fetcher is None
    fetcher = fetcher or DocumentFetcher(settings=settings)
    try:
        await fetch_documents(db, rfp, fetcher, settings=settings, force=force)
        outcome: Outcome = await classify(
            db, rid, settings=settings, llm=llm, decided_by=requested_by
        )
    except Exception as exc:
        logger.exception("[prepare] failed for %s", rid)
        attempts = claimed["attempts"]
        await db.execute(
            "UPDATE tender_preparations SET status = 'failed', last_error = %s, "
            "finished_at = now(), updated_at = now() WHERE rfp_id = %s",
            (f"{type(exc).__name__}: {exc}"[:1000], rid),
        )
        if attempts >= MAX_ATTEMPTS and current_scope().tenant_id is not None:
            await _escalate_exhausted(db, rid, f"{type(exc).__name__}: {exc}")
        return PrepareResult(str(rid), "failed", f"{type(exc).__name__}: {exc}")
    finally:
        if own_fetcher:
            await fetcher.aclose()

    cls = outcome.classification
    # Requirements are read by rules for every prepared tender (free). The hard stops are evaluated for
    # the ones that could be bid on unattended, the only ones a model might be asked about.
    await extract_requirements(db, rid, use_model=False, requested_by=requested_by)
    await db.execute(
        """
        UPDATE tender_preparations
           SET status = 'done', content_hash = %s, documents_total = %s, documents_parsed = %s,
               documents_complete = %s, documents_note = %s, language = %s,
               classification_id = %s, attempts = 0, last_error = NULL,
               finished_at = now(), updated_at = now()
         WHERE rfp_id = %s
        """,
        (
            rfp["content_hash"],
            outcome.completeness.total,
            outcome.completeness.parsed,
            outcome.completeness.complete,
            outcome.completeness.note[:1000],
            cls["language"],
            cls["id"],
            rid,
        ),
    )
    await audit.record(
        "document",
        requested_by,
        rfp_id=rid,
        subject="prepared",
        detail={
            "label": cls["label"],
            "eligible": cls["autonomous_eligible"],
            "documents": outcome.completeness.note,
            "queue": outcome.queue_kind,
        },
    )
    return PrepareResult(
        str(rid),
        "done",
        outcome.completeness.note,
        cls["label"],
        cls["autonomous_eligible"],
        outcome.completeness.note,
        outcome.queue_kind,
        str(cls["id"]),
    )


async def prepare_due(
    *, limit: int, fetcher: DocumentFetcher | None = None, db: Database | None = None
) -> list[PrepareResult]:
    """Prepare up to ``limit`` shared tenders that need it, one at a time (the fetcher paces itself).

    This is platform work. When it is done every tenant settles its own bids on what was prepared."""
    from govbid.tenancy import fanout

    db = db or get_db()
    own = fetcher is None
    fetcher = fetcher or DocumentFetcher()
    results: list[PrepareResult] = []
    try:
        with platform_scope(actor=ACTOR):
            for rid in await due(limit, db=db):
                results.append(await prepare_tender(rid, db=db, fetcher=fetcher))
    finally:
        if own:
            await fetcher.aclose()

    async def settle_mine() -> int:
        return await settle_pending(db=db)

    await fanout.for_each_tenant(settle_mine, actor=ACTOR, db=db)
    return results
