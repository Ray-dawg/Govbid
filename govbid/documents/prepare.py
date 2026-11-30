"""Prepare a tender: download and read its documents, classify it, queue it for a human if needed.

``prepare_tender`` is idempotent and resumable: run it twice and the second run does nothing new
unless the tender, its documents, or the rules changed. ``due`` lists the tenders that need it,
soonest closing first, for the scheduler and the CLI.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from govbid.bidding.requirements import extract_requirements
from govbid.bidding.service import evaluate_bid
from govbid.classification.service import ACTOR, Outcome, classify, load_rfp
from govbid.config import Settings, get_settings
from govbid.db import Database, get_db
from govbid.documents.fetch import DocumentFetcher
from govbid.documents.service import fetch_documents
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
         WHERE r.status = 'active'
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
    db = db or get_db()
    settings = settings or get_settings()
    rid = as_uuid(rfp_id)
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
        if attempts >= MAX_ATTEMPTS:
            async with db.transaction() as conn:
                await esc.raise_escalation(
                    conn,
                    rfp_id=rid,
                    kind=esc.PREPARATION_FAILED,
                    reason=f"Preparing this tender failed {attempts} times: {type(exc).__name__}: {exc}"[
                        :1800
                    ],
                    raised_by=ACTOR,
                    detail={"attempts": attempts},
                )
        return PrepareResult(str(rid), "failed", f"{type(exc).__name__}: {exc}")
    finally:
        if own_fetcher:
            await fetcher.aclose()

    cls = outcome.classification
    # Requirements are read by rules for every prepared tender (free). The hard stops are evaluated for
    # the ones that could be bid on unattended, the only ones a model might be asked about.
    await extract_requirements(db, rid, use_model=False, requested_by=requested_by)
    if cls["autonomous_eligible"]:
        await evaluate_bid(db, rid)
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
    """Prepare up to ``limit`` tenders that need it, one at a time (the fetcher paces itself)."""
    db = db or get_db()
    own = fetcher is None
    fetcher = fetcher or DocumentFetcher()
    results: list[PrepareResult] = []
    try:
        for rid in await due(limit, db=db):
            results.append(await prepare_tender(rid, db=db, fetcher=fetcher))
    finally:
        if own:
            await fetcher.aclose()
    return results
