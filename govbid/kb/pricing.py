"""Prices come from the company's own verified rate card, or they do not exist.

The model (or a person) says WHICH rate-card entry and HOW MANY; it never says the rate. The extended
price is computed here from the verified record, to the cent, and the total is the sum. If there is no
usable entry, or a line points at one that is unverified, expired, retired or missing, there is no price:
the proposal is stored as ``needs_input`` with the reasons, and a person is told. There is no benchmark,
no markup, no margin and no default rate anywhere on this path.
"""

from __future__ import annotations

import uuid
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from govbid.db import Database, Jsonb, get_db
from govbid.repo import escalations as esc
from govbid.repo.bids import as_uuid
from govbid.safety import audit

ACTOR = "system:pricing"
MAX_QUANTITY = Decimal("1000000")
CENT = Decimal("0.01")


async def propose(
    rfp_id: Any,
    lines: list[dict[str, Any]],
    *,
    created_by: str,
    db: Database | None = None,
) -> dict[str, Any]:
    """Build and store a price from ``lines`` = ``[{rate_card_id, quantity, description}]``."""
    db = db or get_db()
    rid = as_uuid(rfp_id)
    rfp = await db.fetch_one("SELECT content_hash FROM rfps WHERE id = %s", (rid,))
    usable = {str(r["id"]): r for r in await db.fetch_all("SELECT * FROM rate_card_usable")}
    issues: list[dict[str, str]] = []
    priced: list[dict[str, Any]] = []
    total = Decimal("0")

    if not usable:
        issues.append(
            {
                "code": "no_rate_card",
                "detail": "the company has no verified, unexpired rate-card entry; nothing can be priced",
            }
        )
    if not lines:
        issues.append({"code": "no_lines", "detail": "no price lines were given"})

    for n, line in enumerate(lines, 1):
        label = str(line.get("description") or f"line {n}")[:300]
        rate_id = str(line.get("rate_card_id", "")).lower()
        try:
            uuid.UUID(rate_id)
        except ValueError:
            issues.append(
                {"code": "bad_rate_card_id", "detail": f"{label}: not a rate-card entry id"}
            )
            continue
        entry = usable.get(rate_id)
        if entry is None:
            issues.append(
                {
                    "code": "rate_not_usable",
                    "detail": f"{label}: the rate-card entry is not verified, or has expired or been retired",
                }
            )
            continue
        try:
            qty = Decimal(str(line.get("quantity")))
        except (InvalidOperation, ValueError):
            issues.append(
                {"code": "bad_quantity", "detail": f"{label}: the quantity is not a number"}
            )
            continue
        if not (Decimal("0") < qty <= MAX_QUANTITY):
            issues.append(
                {
                    "code": "bad_quantity",
                    "detail": f"{label}: the quantity must be above 0 and at most {MAX_QUANTITY}",
                }
            )
            continue
        rate = Decimal(str(entry["rate"]))
        extended = (rate * qty).quantize(CENT, rounding=ROUND_HALF_UP)
        total += extended
        priced.append(
            {
                "rate_card_id": rate_id,
                "role": entry["role"],
                "unit": entry["unit"],
                "rate": str(rate),
                "quantity": str(qty),
                "extended": str(extended),
                "description": label,
            }
        )

    ready = not issues and bool(priced)
    row = await db.fetch_one(
        """
        INSERT INTO price_proposals (rfp_id, content_hash, status, lines, total, issues, created_by)
        VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING *
        """,
        (
            rid,
            rfp["content_hash"] if rfp else None,
            "ready" if ready else "needs_input",
            Jsonb(
                priced
            ),  # when not ready these are only the lines that did price; no total is stored
            total if ready else None,
            Jsonb(issues),
            created_by,
        ),
    )
    assert row is not None
    await audit.record(
        "pricing",
        created_by,
        rfp_id=rid,
        subject=str(row["id"]),
        detail={
            "status": row["status"],
            "total": str(total) if ready else None,
            "issues": [i["code"] for i in issues],
        },
    )
    await _sync_queue(db, rid, row)
    return row


async def _sync_queue(db: Database, rid: Any, row: dict[str, Any]) -> None:
    async with db.transaction() as conn:
        if row["status"] == "ready":
            await conn.execute(
                "UPDATE escalations SET resolved_at = now(), resolved_by = %s, resolution = %s "
                "WHERE rfp_id = %s AND kind = %s AND raised_by = %s AND resolved_at IS NULL",
                (
                    ACTOR,
                    "Closed automatically: a price was built from the verified rate card.",
                    rid,
                    esc.PRICING_INPUT,
                    ACTOR,
                ),
            )
            return
        await esc.raise_escalation(
            conn,
            rfp_id=rid,
            kind=esc.PRICING_INPUT,
            reason="No price can be built: " + "; ".join(i["detail"] for i in row["issues"])[:1700],
            raised_by=ACTOR,
            detail={
                "price_proposal_id": str(row["id"]),
                "codes": [i["code"] for i in row["issues"]],
            },
        )


async def current(rfp_id: Any, *, db: Database | None = None) -> dict[str, Any] | None:
    return await (db or get_db()).fetch_one(
        "SELECT * FROM current_price_proposals WHERE rfp_id = %s", (as_uuid(rfp_id),)
    )
