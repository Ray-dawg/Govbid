"""Advisory competitive intelligence for a bid that has been submitted (the AwardIntelAgent).

What makes this safe to run on a model:

  * the agent is read-only: its tools are fixed in ``tools/registry.py`` and none writes anything;
  * it can only finish by submitting an ``IntelligencePackage`` that validates (free text is never
    parsed); an invalid, truncated or missing result stores NOTHING;
  * it runs through ``BaseAgent``, so the kill switch and the token / spend budgets are checked before
    every model call, and every call is audited;
  * it is given the bid's title, department, NAICS code and solicitation number only, never the tender
    text; the award data it reads is itself treated as untrusted (``_safety.md``);
  * the stored package is marked advisory in the schema, and NOTHING in drafting, pricing or bid / no-bid
    reads ``bid_intel`` (a test greps the code for it).

It runs as a ``intel`` job on the durable queue so a long model run never holds up a web request.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from govbid.config import ConfigError, get_settings
from govbid.db import Database, Jsonb, get_db
from govbid.models.schemas import IntelligencePackage
from govbid.orchestrator import queue
from govbid.repo.bids import as_uuid
from govbid.repo.errors import Conflict, NotFound
from govbid.safety import audit, controls

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class IntelRun:
    outcome: str  # stored | halted | not_configured | not_submitted | failed | lease_lost
    detail: str = ""


async def _stage(db: Database, rfp_id: Any) -> str | None:
    return await db.fetch_val(
        "SELECT current_stage FROM bid_state WHERE rfp_id = %s", (as_uuid(rfp_id),)
    )


async def request(
    rfp_id: Any, *, requested_by: str, db: Database | None = None
) -> tuple[str, bool]:
    """Queue an intelligence run for a submitted bid. Returns ``(job_id, created)``."""
    db = db or get_db()
    stage = await _stage(db, rfp_id)
    if stage is None:
        raise NotFound(f"bid {rfp_id} not found")
    if stage != "submitted":
        raise Conflict(
            f"intelligence is produced after a bid is submitted (this one is at '{stage}')"
        )
    try:
        get_settings().require_llm()
    except ConfigError as exc:
        raise Conflict(f"no language model is configured: {exc}") from None
    return await queue.enqueue(rfp_id, queue.INTEL, requested_by=requested_by, db=db)


async def run(
    rfp_id: Any,
    *,
    requested_by: str = "system:intel",
    db: Database | None = None,
    still_mine: Callable[[], Awaitable[bool]] | None = None,
) -> IntelRun:
    """Run the agent once and store its package if, and only if, it is valid.

    ``still_mine`` says whether the job running this still holds its lease; it is asked just before the
    package is stored, so a worker that lost its lease during the (slow) model run stores nothing and the
    worker that took over is not duplicated."""
    db = db or get_db()
    try:
        await controls.assert_running(db=db)
    except controls.ControlsError as exc:
        return IntelRun("halted", str(exc))
    if await _stage(db, rfp_id) != "submitted":
        return IntelRun("not_submitted", "the bid is not at the submitted stage")
    try:
        settings = get_settings()
        settings.require_llm()
        from govbid.agents.award_intel import AwardIntelAgent

        agent = AwardIntelAgent()
    except ConfigError as exc:
        return IntelRun("not_configured", str(exc))

    rfp = await db.fetch_one(
        "SELECT title, solicitation_number, department, naics_code FROM rfps WHERE id = %s",
        (as_uuid(rfp_id),),
    )
    if rfp is None:
        return IntelRun("failed", "bid not found")
    context = {
        "rfp_title": rfp["title"],
        "department": rfp["department"] or "",
        "naics_code": rfp["naics_code"] or "",
        "solicitation_number": rfp["solicitation_number"] or "",
    }
    result = await agent.run(str(rfp_id), {k: v for k, v in context.items() if v})
    if result.status != "success":
        return IntelRun("failed", "; ".join(result.errors or [result.output])[:500])
    try:
        package = IntelligencePackage.model_validate(result.data)
    except ValidationError as exc:  # the agent validated already; this is the belt to its braces
        return IntelRun("failed", f"the package did not validate: {exc}"[:500])
    if package.bid_id != str(rfp_id):
        return IntelRun("failed", "the package is for a different bid; it was discarded")

    if still_mine is not None and not await still_mine():
        return IntelRun("lease_lost", "the job's lease was lost during the run; nothing was stored")
    async with db.transaction() as conn:
        cur = await conn.execute(
            """
            INSERT INTO bid_intel (rfp_id, package, model, tokens_used, requested_by)
            VALUES (%s, %s, %s, %s, %s) RETURNING id
            """,
            (
                as_uuid(rfp_id),
                Jsonb(package.model_dump(mode="json")),
                settings.LLM_MODEL,
                result.tokens_used or 0,
                requested_by,
            ),
        )
        row = await cur.fetchone()
        await audit.record(
            "system",
            requested_by,
            rfp_id=rfp_id,
            subject=str(row["id"]),
            detail={"intel": "stored", "injection_suspected": package.injection_suspected},
            conn=conn,
        )
    return IntelRun("stored", str(row["id"]))


async def latest(rfp_id: Any, *, db: Database | None = None) -> dict[str, Any] | None:
    return await (db or get_db()).fetch_one(
        "SELECT * FROM bid_intel WHERE rfp_id = %s ORDER BY created_at DESC LIMIT 1",
        (as_uuid(rfp_id),),
    )
