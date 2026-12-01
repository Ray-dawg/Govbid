"""What a new business must set up before it can bid for real, as a checklist it can read.

Nothing here changes anything: it reports. A business starts with dry-run ON, every budget 0, no channel,
an empty knowledge base and nothing driven automatically, and each of those is an item below until the
owner has done it on purpose.
"""

from __future__ import annotations

from typing import Any

from govbid.db import Database, get_db
from govbid.safety import controls
from govbid.submission import package
from govbid.tenancy import channels


def _item(
    key: str, label: str, done: bool, detail: str, where: str, *, required: bool = True
) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "done": bool(done),
        "required": required,
        "detail": detail,
        "where": where,
    }


async def checklist(*, db: Database | None = None) -> dict[str, Any]:
    db = db or get_db()
    legal = await package.legal_name(db)
    rates = int(await db.fetch_val("SELECT count(*) FROM rate_card_usable") or 0)
    status_facts = await db.fetch_all(
        "SELECT lower(coalesce(key, title)) AS k FROM kb_usable_facts WHERE kind = 'status'"
    )
    certs_reviewed = any(r["k"] == "certifications_complete" for r in status_facts)
    verified_facts = int(await db.fetch_val("SELECT count(*) FROM kb_usable_facts") or 0)
    chans = await channels.describe(db=db)
    bid = chans["bid_email"]
    mailbox_ok = bool(
        bid["enabled"] and bid["config"].get("host") and bid["config"].get("from_address")
    )
    mailbox_matches = bool(
        legal
        and " ".join((bid["config"].get("legal_name") or "").split()).casefold()
        == " ".join(legal.split()).casefold()
    )
    try:
        ctl = await controls.get_controls(db=db)
        budgets = ctl.daily_token_budget > 0 and ctl.per_bid_token_budget > 0
        dry = ctl.dry_run
    except controls.ControlsError:
        budgets, dry = False, True
    owners = int(
        await db.fetch_val("SELECT count(*) FROM users WHERE role = 'owner' AND is_active") or 0
    )

    items = [
        _item(
            "legal_name",
            "Legal name, verified",
            legal is not None,
            f"Bidding as {legal!r}."
            if legal
            else "No bid can be packaged until the legal name is a verified company fact.",
            "#/knowledge",
        ),
        _item(
            "facts",
            "Company facts entered and verified",
            verified_facts > 0 and certs_reviewed,
            f"{verified_facts} verified fact(s)."
            + (
                ""
                if certs_reviewed
                else " Say whether the list of certifications is complete (a status record)."
            ),
            "#/knowledge",
        ),
        _item(
            "rate_card",
            "Rate card",
            rates > 0,
            f"{rates} usable rate(s)."
            if rates
            else "No rate card means no price: a bid cannot be priced.",
            "#/knowledge",
        ),
        _item(
            "mailbox",
            "Bid mailbox and sending domain",
            mailbox_ok and mailbox_matches,
            "Set up, and it belongs to the verified legal name."
            if mailbox_ok and mailbox_matches
            else "A bid is sent only from this business's own mailbox, for the legal entity on the package."
            if not mailbox_ok
            else "The mailbox names a different legal entity than the verified legal name.",
            "#/settings",
        ),
        _item(
            "budgets",
            "Token budgets (per bid and per day)",
            budgets,
            "Set." if budgets else "Budgets are 0: nothing may use the model until you set them.",
            "#/settings",
        ),
        _item(
            "owner",
            "An owner",
            owners > 0,
            f"{owners} active owner(s).",
            "#/settings",
        ),
        _item(
            "alerts",
            "Alert recipients",
            bool(chans["notify"]["enabled"]),
            "Alerts stay in the inbox until a recipient is set.",
            "#/settings",
            required=False,
        ),
        _item(
            "dry_run",
            "Go live (turn dry-run off)",
            not dry,
            "Dry-run is ON: nothing is sent. Turn it off only after a real send to your own mailbox has worked."
            if dry
            else "Dry-run is off: a bid goes out after your final approval.",
            "#/settings",
            required=False,
        ),
    ]
    required_done = all(i["done"] for i in items if i["required"])
    return {"items": items, "ready_to_bid": required_done}
