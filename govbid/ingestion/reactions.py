"""What each tenant does about a change to a tender: match it, and react to it.

Ingestion (``govbid.ingestion.sync``) writes the shared tender data and the ``tender_events`` that say what
changed. It never reads or writes a tenant's bid. This module is the tenant's side, and every function here
runs under ONE tenant's scope (``fanout.for_each_tenant``):

* **match**  a tender in scope that the tenant's filters accept becomes a bid in that tenant's own
  pipeline (``bid_state``, stage ``discovered``, unattended driving OFF) and is recorded in
  ``tender_matches``. A tender the filters refuse is recorded too, with the reason, and can be matched
  later if the filters change.
* **react**  an amended, cancelled, closed, reopened or unexplained tender behind that tenant's in-flight
  bid switches that bid's unattended driving off and puts an escalation in front of that tenant's people.

Both are level-triggered: they look at what exists now (matches) or at events newer than the tenant's own
cursor (reactions), so a run that crashed half-way is simply finished by the next one.
"""

from __future__ import annotations

import logging
from collections import Counter
from typing import Any

from psycopg import AsyncConnection

from govbid.db import Database, get_db
from govbid.repo import escalations
from govbid.safety import audit
from govbid.tenancy import fanout
from govbid.tenancy import settings as tenant_settings

logger = logging.getLogger(__name__)

ACTOR = "system:ingestion"
_REACTING = ("amended", "cancelled", "closed", "reopened", "unexplained")
_BATCH = 2000


# --------------------------------------------------------------------------------------- matching


async def match_tenders(*, db: Database | None = None) -> dict[str, int]:
    """Open this tenant's bids for the shared tenders its filters accept."""
    db = db or get_db()
    cfg = await tenant_settings.get(db=db)
    interest = cfg.interest
    counts: Counter[str] = Counter()
    async with db.transaction() as conn:
        cur = await conn.execute(
            """
            SELECT r.id, r.title, r.department, r.category, r.description, r.content_hash
              FROM rfps r
             WHERE r.tenant_id IS NULL AND r.source = 'canadabuys' AND r.status = 'active'
               AND r.scope_status <> 'out_of_scope'
               AND NOT EXISTS (SELECT 1 FROM tenant_matches m WHERE m.rfp_id = r.id)
             ORDER BY r.created_at, r.id LIMIT %s
            """,
            (_BATCH,),
        )
        for r in await cur.fetchall():
            ok, why = interest.accepts(r)
            await conn.execute(
                "INSERT INTO tenant_matches (rfp_id, matched, reason, content_hash) "
                "VALUES (%s, %s, %s, %s) ON CONFLICT (tenant_id, rfp_id) DO NOTHING",
                (r["id"], ok, why, r["content_hash"]),
            )
            if not ok:
                counts["filtered_out"] += 1
                continue
            made = await conn.execute(
                "INSERT INTO bid_state (rfp_id, current_stage, priority) "
                "VALUES (%s, 'discovered', 'MEDIUM') ON CONFLICT (tenant_id, rfp_id) DO NOTHING "
                "RETURNING 1",
                (r["id"],),
            )
            if await made.fetchone() is not None:
                counts["bids_created"] += 1
    return dict(counts)


# --------------------------------------------------------------------------------------- reacting

_INFLIGHT = """
SELECT b.rfp_id, b.autodrive,
       (b.current_stage <> 'discovered' OR b.autodrive
        OR EXISTS (SELECT 1 FROM approval_queue a WHERE a.rfp_id = b.rfp_id AND a.status = 'pending')
        OR EXISTS (SELECT 1 FROM jobs j WHERE j.rfp_id = b.rfp_id AND j.status IN ('queued', 'running'))
       ) AS inflight
  FROM bid_state b WHERE b.rfp_id = %s
"""


def _describe(kind: str, detail: dict[str, Any]) -> tuple[str, str, dict[str, Any]] | None:
    """The escalation kind, reason and detail an event calls for (None: nothing to do)."""
    if kind == "amended":
        if not detail.get("stops_inflight", detail.get("material")):
            return None
        fields = detail.get("material_fields") or detail.get("changed_fields") or []
        return (
            escalations.TENDER_AMENDED,
            f"the tender was amended ({', '.join(fields)})",
            {"changed_fields": fields, "amendment": detail.get("to_amendment")},
        )
    if kind in ("cancelled", "closed", "reopened"):
        now = {"cancelled": "cancelled", "closed": "closed", "reopened": "active"}[kind]
        esc = {
            "cancelled": escalations.TENDER_CANCELLED,
            "closed": escalations.TENDER_CLOSED,
            "reopened": escalations.TENDER_AMENDED,
        }[kind]
        return esc, f"the tender is now {now} (was {detail.get('was')})", dict(detail)
    if kind == "unexplained":
        return (
            escalations.TENDER_MISSING,
            "the tender is no longer in the open-tender feed and no cancelled or expired status explains it",
            {"reference_number": detail.get("reference_number")},
        )
    return None


async def _halt(
    conn: AsyncConnection,
    rfp_id: Any,
    autodrive: bool,
    kind: str,
    reason: str,
    detail: dict[str, Any],
) -> bool:
    if autodrive:
        await conn.execute("UPDATE bid_state SET autodrive = false WHERE rfp_id = %s", (rfp_id,))
        await audit.record(
            "decision", ACTOR, rfp_id=rfp_id, subject="autodrive",
            detail={"enabled": False, "because": reason}, conn=conn,
        )  # fmt: skip
    opened = await escalations.raise_escalation(
        conn, rfp_id=rfp_id, kind=kind, reason=reason, raised_by=ACTOR, detail=detail
    )
    return opened is not None


async def react(*, db: Database | None = None) -> dict[str, int]:
    """Handle the tender events this tenant has not seen yet, for this tenant's own in-flight bids."""
    db = db or get_db()
    counts: Counter[str] = Counter()
    async with db.transaction() as conn:
        cur = await conn.execute("SELECT event_cursor FROM tenant_settings FOR UPDATE")
        row = await cur.fetchone()
        if row is None:
            return {}
        cursor = int(row["event_cursor"])
        cur = await conn.execute(
            "SELECT id, rfp_id, kind, detail FROM tender_events "
            "WHERE id > %s AND kind = ANY(%s) ORDER BY id LIMIT %s",
            (cursor, list(_REACTING), _BATCH),
        )
        events = await cur.fetchall()
        newest = cursor
        for e in events:
            newest = max(newest, int(e["id"]))
            call = _describe(e["kind"], e["detail"] or {})
            if call is None:
                continue
            cur = await conn.execute(_INFLIGHT, (e["rfp_id"],))
            bid = await cur.fetchone()
            if bid is None or not bid["inflight"]:
                continue
            if await _halt(conn, e["rfp_id"], bool(bid["autodrive"]), *call):
                counts["escalations"] += 1
        if newest != cursor:
            await conn.execute("UPDATE tenant_settings SET event_cursor = %s", (newest,))
    return dict(counts)


# ------------------------------------------------------------------------------- every tenant


async def after_feed(*, db: Database | None = None) -> dict[str, int]:
    """After shared tender data changed: every active tenant matches and reacts, each for itself."""
    totals: Counter[str] = Counter()

    async def one() -> dict[str, int]:
        out = Counter(await match_tenders(db=db))
        out.update(await react(db=db))
        return dict(out)

    for tid, result in (await fanout.for_each_tenant(one, actor=ACTOR, db=db)).items():
        if isinstance(result, BaseException):
            logger.error("tenant %s could not react to the tender changes: %s", tid, result)
            totals["tenant_errors"] += 1
            continue
        totals.update(result)
    return dict(totals)
