"""Create, edit, verify and retire knowledge-base facts and rate-card entries.

Rules (the brief's, enforced here and again by the database):
  * a record is created UNVERIFIED, by a person;
  * verifying needs a person, a source, and writes who and when;
  * editing what a verified record says un-verifies it (a database trigger, so no code path can skip it);
  * an expired or retired record is not usable;
  * no agent has a tool that writes here: the only agent tool reads usable facts.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Any

from govbid.db import Database, Jsonb, get_db
from govbid.repo.bids import as_uuid
from govbid.repo.errors import Conflict, NotFound
from govbid.safety import audit

FACT_KINDS = (
    "certification", "registration", "status", "personnel", "past_performance", "capability",
    "insurance", "corporate",
)  # fmt: skip
RATE_UNITS = ("hour", "day", "month", "unit", "fixed")

_TABLES = {"fact": "kb_facts", "rate": "rate_card"}
_EDITABLE = {
    "fact": ("kind", "key", "title", "statement", "data", "source", "expires_at"),
    "rate": ("role", "unit", "rate", "source", "expires_at"),
}


def claim_hash(statement: str) -> str:
    """What a draft recorded it asserted: used to notice that a cited fact has since changed."""
    return hashlib.sha256(" ".join(statement.split()).encode("utf-8")).hexdigest()


async def _event(
    db: Database, subject: str, row: dict[str, Any], event: str, actor: str, **extra: Any
) -> None:
    snapshot = {k: v for k, v in row.items() if k not in ("created_at", "updated_at")}
    snapshot.update(extra)
    await db.execute(
        "INSERT INTO kb_events (subject, subject_id, event, actor, snapshot) VALUES (%s, %s, %s, %s, %s)",
        (subject, row["id"], event, actor, Jsonb(json.loads(json.dumps(snapshot, default=str)))),
    )
    await audit.record(
        "knowledge",
        actor,
        subject=f"{subject}:{row['id']}",
        detail={"event": event, **{k: v for k, v in extra.items()}},
    )


async def _get(db: Database, subject: str, record_id: Any) -> dict[str, Any]:
    row = await db.fetch_one(
        f"SELECT * FROM {_TABLES[subject]} WHERE id = %s",  # noqa: S608 - fixed table names
        (as_uuid(record_id),),
    )
    if row is None:
        raise NotFound(f"{subject} {record_id} not found")
    return row


# ------------------------------------------------------------------------------ facts


async def create_fact(
    *,
    kind: str,
    title: str,
    statement: str,
    created_by: str,
    key: str | None = None,
    data: dict[str, Any] | None = None,
    source: str | None = None,
    expires_at: date | None = None,
    db: Database | None = None,
) -> dict[str, Any]:
    db = db or get_db()
    if kind not in FACT_KINDS:
        raise ValueError(f"kind must be one of {', '.join(FACT_KINDS)}")
    row = await db.fetch_one(
        """
        INSERT INTO kb_facts (kind, key, title, statement, data, source, expires_at, created_by)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING *
        """,
        (kind, (key or "").strip().lower() or None, title.strip(), statement.strip(),
         Jsonb(data or {}), (source or "").strip() or None, expires_at, created_by),
    )  # fmt: skip
    assert row is not None
    await _event(db, "fact", row, "created", created_by)
    return row


async def create_rate(
    *,
    role: str,
    unit: str,
    rate: float,
    created_by: str,
    source: str | None = None,
    expires_at: date | None = None,
    db: Database | None = None,
) -> dict[str, Any]:
    db = db or get_db()
    if unit not in RATE_UNITS:
        raise ValueError(f"unit must be one of {', '.join(RATE_UNITS)}")
    row = await db.fetch_one(
        "INSERT INTO rate_card (role, unit, rate, source, expires_at, created_by) "
        "VALUES (%s, %s, %s, %s, %s, %s) RETURNING *",
        (role.strip(), unit, rate, (source or "").strip() or None, expires_at, created_by),
    )
    assert row is not None
    await _event(db, "rate", row, "created", created_by)
    return row


async def edit(
    subject: str,
    record_id: Any,
    *,
    actor: str,
    changes: dict[str, Any],
    db: Database | None = None,
) -> dict[str, Any]:
    """Change what a record says. A verified record is un-verified by the database."""
    db = db or get_db()
    unknown = set(changes) - set(_EDITABLE[subject])
    if unknown:
        raise ValueError(f"not editable: {sorted(unknown)}")
    if not changes:
        raise ValueError("no changes supplied")
    before = await _get(db, subject, record_id)
    sets, params = [], []
    for name, value in changes.items():
        sets.append(f"{name} = %s")
        params.append(Jsonb(value) if name == "data" else value)
    row = await db.fetch_one(
        f"UPDATE {_TABLES[subject]} SET {', '.join(sets)} WHERE id = %s RETURNING *",  # noqa: S608
        (*params, before["id"]),
    )
    assert row is not None
    await _event(db, subject, row, "edited", actor, changed=sorted(changes))
    if before["verified"] and not row["verified"]:
        await _event(db, subject, row, "unverified", actor, reason="edited after verification")
    return row


async def verify(
    subject: str,
    record_id: Any,
    *,
    actor: str,
    source: str,
    expires_at: date | None = None,
    db: Database | None = None,
) -> dict[str, Any]:
    """A person says: I checked this, here is where."""
    db = db or get_db()
    if not source.strip():
        raise ValueError("verifying needs a source: where was this checked?")
    if expires_at is not None and expires_at < date.today():
        raise ValueError("a record cannot be verified with an expiry in the past")
    before = await _get(db, subject, record_id)
    if not before["active"]:
        raise Conflict("a retired record cannot be verified")
    row = await db.fetch_one(
        f"UPDATE {_TABLES[subject]} SET verified = true, verified_by = %s, verified_at = now(), "  # noqa: S608
        "source = %s, expires_at = COALESCE(%s, expires_at) WHERE id = %s RETURNING *",
        (actor, source.strip(), expires_at, before["id"]),
    )
    assert row is not None
    await _event(db, subject, row, "verified", actor, source=source.strip())
    return row


async def unverify(
    subject: str, record_id: Any, *, actor: str, reason: str, db: Database | None = None
) -> dict[str, Any]:
    db = db or get_db()
    if not reason.strip():
        raise ValueError("un-verifying needs a reason")
    before = await _get(db, subject, record_id)
    row = await db.fetch_one(
        f"UPDATE {_TABLES[subject]} SET verified = false, verified_by = NULL, verified_at = NULL "  # noqa: S608
        "WHERE id = %s RETURNING *",
        (before["id"],),
    )
    assert row is not None
    await _event(db, subject, row, "unverified", actor, reason=reason.strip())
    return row


async def set_active(
    subject: str, record_id: Any, active: bool, *, actor: str, db: Database | None = None
) -> dict[str, Any]:
    """Retire (or restore) a record. A restored record is NOT verified again: a person must."""
    db = db or get_db()
    before = await _get(db, subject, record_id)
    row = await db.fetch_one(
        f"UPDATE {_TABLES[subject]} SET active = %s, verified = CASE WHEN %s THEN false ELSE verified END, "  # noqa: S608
        "verified_by = CASE WHEN %s THEN NULL ELSE verified_by END, "
        "verified_at = CASE WHEN %s THEN NULL ELSE verified_at END WHERE id = %s RETURNING *",
        (active, active, active, active, before["id"]),
    )
    assert row is not None
    await _event(db, subject, row, "reactivated" if active else "deactivated", actor)
    return row


# ------------------------------------------------------------------------------ reading


async def list_facts(
    *, kind: str | None = None, usable_only: bool = False, db: Database | None = None
) -> list[dict[str, Any]]:
    table = "kb_usable_facts" if usable_only else "kb_facts WHERE active"
    where = " AND " if not usable_only else " WHERE "
    sql = f"SELECT * FROM {table}"  # noqa: S608 - fixed text
    params: list[Any] = []
    if kind:
        sql += where + "kind = %s"
        params.append(kind)
    return await (db or get_db()).fetch_all(sql + " ORDER BY kind, title", params)


async def list_rates(
    *, usable_only: bool = False, db: Database | None = None
) -> list[dict[str, Any]]:
    sql = (
        "SELECT * FROM rate_card_usable" if usable_only else "SELECT * FROM rate_card WHERE active"
    )
    return await (db or get_db()).fetch_all(sql + " ORDER BY role, unit")


async def get_record(subject: str, record_id: Any, *, db: Database | None = None) -> dict[str, Any]:
    return await _get(db or get_db(), subject, record_id)


async def history(
    subject: str, record_id: Any, *, db: Database | None = None
) -> list[dict[str, Any]]:
    return await (db or get_db()).fetch_all(
        "SELECT id, event, actor, snapshot, created_at FROM kb_events "
        "WHERE subject = %s AND subject_id = %s ORDER BY id",
        (subject, as_uuid(record_id)),
    )
