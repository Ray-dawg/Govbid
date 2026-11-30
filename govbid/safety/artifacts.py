"""Artifact binding: an approval authorises ONE exact version of the thing being approved.

The artifact for a gate is (the agent's submitted result) + (the live content the gate
depends on: tender record, requirements, drafted sections, checklist, pricing). It is hashed
when the approval is requested, the human approves *that hash*, and the approval is applied
only if the live content still hashes to the same value. Edit a section after approval and
the approval is stale: the bid does not advance and a fresh approval must be requested.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from psycopg import AsyncConnection

from govbid.db import Database, get_db

Queryable = Database | AsyncConnection


async def _all(q: Queryable, sql: str, params: Any = None) -> list[dict[str, Any]]:
    if isinstance(q, AsyncConnection):
        cur = await q.execute(sql, params)
        return list(await cur.fetchall())
    return await q.fetch_all(sql, params)


async def _one(q: Queryable, sql: str, params: Any = None) -> dict[str, Any] | None:
    if isinstance(q, AsyncConnection):
        cur = await q.execute(sql, params)
        return await cur.fetchone()
    return await q.fetch_one(sql, params)


def _digest(text: str | None) -> str | None:
    return None if text is None else hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


async def _tender_snapshot(db: Queryable, rfp_id: Any) -> dict[str, Any]:
    row = await _one(
        db,
        "SELECT title, solicitation_number, description, department, category, naics_code, "
        "estimated_value, closing_date, raw_text FROM rfps WHERE id = %s",
        (rfp_id,),
    )
    if row is None:
        return {"tender": None}
    raw = row.pop("raw_text")
    row["raw_text_sha256"] = _digest(raw)
    row["description"] = _digest(row["description"])
    return {"tender": row}


async def _drafts_snapshot(db: Queryable, rfp_id: Any) -> dict[str, Any]:
    requirements = await _all(
        db,
        "SELECT section_number, requirement_type, weight, description FROM requirements "
        "WHERE rfp_id = %s ORDER BY section_number, id",
        (rfp_id,),
    )
    sections = await _all(
        db,
        "SELECT section_number, status, version, content, blocking, fact_snapshots "
        "FROM proposal_sections "
        "WHERE rfp_id = %s ORDER BY section_number, id",
        (rfp_id,),
    )
    checklist = await _all(
        db,
        "SELECT status, risk_level, evidence_text, reviewer_notes FROM compliance_checklists "
        "WHERE rfp_id = %s ORDER BY status, id",
        (rfp_id,),
    )
    # The state of every fact the draft cites: an expiry, a withdrawn verification or an edit changes
    # this, so an approval given before it is stale (the date matters: `usable` flips at expiry).
    cited = await _all(
        db,
        "SELECT f.id::text AS id, md5(f.statement) AS statement_md5, "
        "(f.active AND f.verified AND f.source IS NOT NULL "
        " AND (f.expires_at IS NULL OR f.expires_at >= current_date)) AS usable "
        "FROM kb_facts f WHERE f.id IN "
        "(SELECT unnest(fact_ids) FROM proposal_sections WHERE rfp_id = %s) ORDER BY f.id",
        (rfp_id,),
    )
    return {
        "cited_facts": cited,
        "requirements": [{**r, "description": _digest(r["description"])} for r in requirements],
        "sections": [{**s, "content": _digest(s["content"])} for s in sections],
        "checklist": [
            {
                **c,
                "evidence_text": _digest(c["evidence_text"]),
                "reviewer_notes": _digest(c["reviewer_notes"]),
            }
            for c in checklist
        ],
    }


async def _pricing_snapshot(db: Queryable, rfp_id: Any) -> dict[str, Any]:
    rows = await _all(
        db,
        "SELECT labour_category, unit_price, quantity, total_price, notes FROM pricing_models "
        "WHERE rfp_id = %s ORDER BY labour_category, id",
        (rfp_id,),
    )
    proposal = await _one(
        db,
        "SELECT status, lines, total, issues FROM current_price_proposals WHERE rfp_id = %s",
        (rfp_id,),
    )
    rates = await _all(
        db,
        "SELECT r.id::text AS id, r.rate::text AS rate, "
        "(r.active AND r.verified AND r.source IS NOT NULL "
        " AND (r.expires_at IS NULL OR r.expires_at >= current_date)) AS usable "
        "FROM rate_card r WHERE r.id::text IN (SELECT l->>'rate_card_id' "
        "FROM current_price_proposals p, jsonb_array_elements(p.lines) l WHERE p.rfp_id = %s) "
        "ORDER BY r.id",
        (rfp_id,),
    )
    return {
        "pricing": [{**r, "notes": _digest(r["notes"])} for r in rows],
        "price_proposal": proposal,
        "priced_rates": rates,
    }


async def live_snapshot(
    rfp_id: Any, checkpoint_type: str, *, db: Queryable | None = None
) -> dict[str, Any]:
    """The live content that the given gate's approval depends on."""
    db = db or get_db()
    snap = await _tender_snapshot(db, rfp_id)
    if checkpoint_type == "qualification":
        return snap
    snap.update(await _drafts_snapshot(db, rfp_id))
    if checkpoint_type in ("review", "submission"):
        snap.update(await _pricing_snapshot(db, rfp_id))
    if checkpoint_type == "submission":
        # Which package, which channel, which address, real or rehearsal. Read on its own connection:
        # it depends on committed state (the classification, the controls), never on this transaction.
        from govbid.submission import service as submission

        snap["submission"] = await submission.live_snapshot(get_db(), rfp_id)
    return snap


def artifact_hash(checkpoint_type: str, context_text: str, snapshot: dict[str, Any]) -> str:
    """``context_text`` is the approval's stored context exactly as the database renders it
    (``context::text``), so the hash is identical at request time and at apply time."""
    payload = f"{checkpoint_type}|{context_text}|{canonical(snapshot)}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


async def current_hash_for_row(row: dict[str, Any], *, db: Queryable | None = None) -> str:
    """Hash of the artifact as it is NOW, for an existing approval row."""
    db = db or get_db()
    ctx_row = await _one(
        db, "SELECT context::text AS t FROM approval_queue WHERE id = %s", (row["id"],)
    )
    context_text = ctx_row["t"] if ctx_row else None
    snap = await live_snapshot(row["rfp_id"], row["checkpoint_type"], db=db)
    return artifact_hash(row["checkpoint_type"], context_text or "null", snap)
