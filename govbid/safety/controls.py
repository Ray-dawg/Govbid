"""System controls at two levels.

Each tenant has its own row in ``system_controls``: kill switch, dry-run, unattended value cap,
autonomous channels and token / spend budgets. Every default is the safe one: the kill switch is off but a
MISSING row counts as engaged, dry-run is ON, the unattended value cap is 0 (nothing may act unattended),
and budgets are 0 (nothing may be spent until an owner sets one).

Above them sits the platform's own ``platform_controls``: a global kill switch and a global daily budget
ceiling that override every tenant. A suspended tenant is halted the same way. What the rest of the code
asks (``Controls.kill_switch``) is therefore the EFFECTIVE answer: halted if the tenant's own switch, the
platform's switch, or the tenant's suspension says so. No agent tool can reach any of these tables; only
the authenticated API changes them, and the database records every change in the append-only audit log.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from govbid.config import get_settings
from govbid.db import Database, get_db
from govbid.repo.bids import as_uuid_or_none


class ControlsError(RuntimeError):
    """Base class: an action was refused by a system control. Callers must stop, not retry."""


class KillSwitchEngaged(ControlsError):
    pass


class BudgetExceeded(ControlsError):
    pass


class DryRunActive(ControlsError):
    pass


@dataclass(frozen=True)
class Controls:
    kill_switch: bool
    dry_run: bool
    unattended_value_cap: float
    autonomous_channels: tuple[str, ...]
    daily_token_budget: int
    per_bid_token_budget: int
    daily_spend_budget_usd: float
    per_bid_spend_budget_usd: float
    updated_at: Any = None
    updated_by: str | None = None
    # Why it is halted, when it is: the effective kill_switch is the OR of these three.
    tenant_kill_switch: bool = False
    platform_kill_switch: bool = False
    tenant_suspended: bool = False
    # The PLATFORM's switch for releasing a bid with no person. Off unless the platform turns it on; no tenant
    # setting can override it (it is read from platform_controls, which a tenant cannot write).
    platform_unattended_release: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "kill_switch": self.kill_switch,
            "tenant_kill_switch": self.tenant_kill_switch,
            "platform_kill_switch": self.platform_kill_switch,
            "tenant_suspended": self.tenant_suspended,
            "dry_run": self.dry_run,
            "unattended_value_cap": self.unattended_value_cap,
            "autonomous_channels": list(self.autonomous_channels),
            "daily_token_budget": self.daily_token_budget,
            "per_bid_token_budget": self.per_bid_token_budget,
            "daily_spend_budget_usd": self.daily_spend_budget_usd,
            "per_bid_spend_budget_usd": self.per_bid_spend_budget_usd,
            "updated_at": self.updated_at,
            "updated_by": self.updated_by,
        }


# Fields an operator may change through the API (everything else in the table is fixed).
EDITABLE_FIELDS: dict[str, type] = {
    "kill_switch": bool,
    "dry_run": bool,
    "unattended_value_cap": float,
    "autonomous_channels": list,
    "daily_token_budget": int,
    "per_bid_token_budget": int,
    "daily_spend_budget_usd": float,
    "per_bid_spend_budget_usd": float,
}


async def get_controls(*, db: Database | None = None) -> Controls:
    db = db or get_db()
    row = await db.fetch_one("SELECT * FROM system_controls")  # row-level security: this tenant's
    if row is None:
        # Fail closed: without a controls row (or without a tenant) nothing is allowed to run.
        raise KillSwitchEngaged(
            "this tenant's controls row is missing; treating the kill switch as engaged"
        )
    platform = await db.fetch_one(
        "SELECT kill_switch, unattended_release_enabled FROM platform_controls WHERE singleton"
    )
    tenant = await db.fetch_one("SELECT status FROM tenants WHERE id = %s", (row["tenant_id"],))
    platform_kill = True if platform is None else bool(platform["kill_switch"])
    suspended = tenant is None or tenant["status"] != "active"
    return Controls(
        kill_switch=bool(row["kill_switch"]) or platform_kill or suspended,
        dry_run=row["dry_run"],
        unattended_value_cap=float(row["unattended_value_cap"]),
        autonomous_channels=tuple(row["autonomous_channels"] or ()),
        daily_token_budget=int(row["daily_token_budget"]),
        per_bid_token_budget=int(row["per_bid_token_budget"]),
        daily_spend_budget_usd=float(row["daily_spend_budget_usd"]),
        per_bid_spend_budget_usd=float(row["per_bid_spend_budget_usd"]),
        updated_at=row["updated_at"],
        updated_by=row["updated_by"],
        tenant_kill_switch=bool(row["kill_switch"]),
        platform_kill_switch=platform_kill,
        tenant_suspended=suspended,
        platform_unattended_release=(
            False if platform is None else bool(platform["unattended_release_enabled"])
        ),
    )


async def update_controls(
    changes: dict[str, Any], *, updated_by: str, db: Database | None = None
) -> Controls:
    """Apply a partial update. Unknown or non-editable fields are rejected, never ignored."""
    if not changes:
        raise ValueError("no changes supplied")
    unknown = set(changes) - set(EDITABLE_FIELDS)
    if unknown:
        raise ValueError(f"not editable: {sorted(unknown)}")
    assignments: list[str] = []
    params: list[Any] = []
    for name, value in changes.items():
        expected = EDITABLE_FIELDS[name]
        if expected is bool:
            if not isinstance(value, bool):
                raise ValueError(f"{name} must be a boolean")
        elif expected is list:
            if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
                raise ValueError(f"{name} must be a list of non-empty strings")
        else:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                raise ValueError(f"{name} must be a non-negative number")
            value = expected(value)
        assignments.append(f"{name} = %s")  # name is from the EDITABLE_FIELDS allowlist
        params.append(value)
    assignments.append("updated_by = %s")
    params.append(updated_by)
    await (db or get_db()).execute(
        f"UPDATE system_controls SET {', '.join(assignments)} WHERE tenant_id = app_tenant()",
        params,
    )
    return await get_controls(db=db)


async def assert_running(*, db: Database | None = None) -> Controls:
    """Raise :class:`KillSwitchEngaged` if the kill switch is on. Call before any autonomous work."""
    controls = await get_controls(db=db)
    if controls.kill_switch:
        if controls.platform_kill_switch:
            raise KillSwitchEngaged(
                "the platform kill switch is engaged; autonomous work is halted"
            )
        if controls.tenant_suspended:
            raise KillSwitchEngaged("this tenant is not active; autonomous work is halted")
        raise KillSwitchEngaged("kill switch is engaged; autonomous work is halted")
    return controls


def assert_live_allowed(controls: Controls, action: str) -> None:
    """Raise :class:`DryRunActive` for any real-world side effect while dry-run is on."""
    if controls.kill_switch:
        raise KillSwitchEngaged("kill switch is engaged")
    if controls.dry_run:
        raise DryRunActive(f"dry-run is active; '{action}' was not performed")


def unattended_allowed(controls: Controls, channel: str, bid_value: float | None) -> bool:
    """May ``channel`` act with no human releasing it for a bid worth ``bid_value`` (CAD)?

    False unless ALL hold: the PLATFORM allows it at all (it does not, by default), not killed, not dry-run, the channel is explicitly listed, the cap is
    positive, and the value is KNOWN and within the cap. An unknown value is never within a cap.
    """
    return (
        controls.platform_unattended_release
        and not controls.kill_switch
        and not controls.dry_run
        and channel in controls.autonomous_channels
        and controls.unattended_value_cap > 0
        and bid_value is not None
        and bid_value <= controls.unattended_value_cap
    )


# ---------------------------------------------------------------------------
# Budgets
# ---------------------------------------------------------------------------


def day_start() -> datetime:
    """Start of the current budget day (midnight in ``BUDGET_TIMEZONE``), timezone-aware.

    Computed here, not with the database's tz tables, so it behaves identically on any Postgres
    build and an unknown zone name fails loudly (the setting is validated at startup).
    """
    now = datetime.now(ZoneInfo(get_settings().BUDGET_TIMEZONE))
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def llm_cost_usd(input_tokens: int, output_tokens: int) -> float | None:
    """Cost of a call from the configured per-million-token prices; None if unconfigured."""
    s = get_settings()
    if s.LLM_INPUT_USD_PER_MTOK <= 0 and s.LLM_OUTPUT_USD_PER_MTOK <= 0:
        return None
    return (
        input_tokens * s.LLM_INPUT_USD_PER_MTOK + output_tokens * s.LLM_OUTPUT_USD_PER_MTOK
    ) / 1_000_000


async def record_usage(
    *,
    agent_name: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    rfp_id: Any = None,
    db: Database | None = None,
) -> None:
    await (db or get_db()).execute(
        "INSERT INTO llm_usage (rfp_id, agent_name, model, input_tokens, output_tokens, cost_usd) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        (
            as_uuid_or_none(rfp_id),
            agent_name,
            model,
            input_tokens,
            output_tokens,
            llm_cost_usd(input_tokens, output_tokens),
        ),
    )


async def usage_today(*, db: Database | None = None) -> dict[str, float]:
    row = await (db or get_db()).fetch_one(
        "SELECT coalesce(sum(input_tokens + output_tokens), 0) AS tokens, "
        "coalesce(sum(cost_usd), 0) AS usd, bool_or(cost_usd IS NULL) AS unpriced "
        "FROM llm_usage WHERE occurred_at >= %s",
        (day_start(),),
    )
    return {
        "tokens": int(row["tokens"]),
        "usd": float(row["usd"]),
        "unpriced": bool(row["unpriced"]),
    }


async def usage_for_bid(rfp_id: Any, *, db: Database | None = None) -> dict[str, float]:
    rid = as_uuid_or_none(rfp_id)
    row = await (db or get_db()).fetch_one(
        "SELECT coalesce(sum(input_tokens + output_tokens), 0) AS tokens, "
        "coalesce(sum(cost_usd), 0) AS usd, bool_or(cost_usd IS NULL) AS unpriced "
        "FROM llm_usage WHERE rfp_id = %s",
        (rid,),
    )
    return {
        "tokens": int(row["tokens"]),
        "usd": float(row["usd"]),
        "unpriced": bool(row["unpriced"]),
    }


async def assert_can_spend(rfp_id: Any = None, *, db: Database | None = None) -> Controls:
    """Raise before a model call if the kill switch is on or any budget is exhausted.

    Token budgets are always enforced (0 means none may be spent). Spend budgets are enforced
    when set (> 0) and require the per-token prices to be configured; otherwise they refuse.
    """
    controls = await assert_running(db=db)
    # The platform's own ceiling over every tenant (it says whether it is reached, never anyone's numbers).
    refusal = await (db or get_db()).fetch_val("SELECT platform_budget_refusal(%s)", (day_start(),))
    if refusal:
        raise BudgetExceeded(str(refusal))
    today = await usage_today(db=db)
    if today["tokens"] >= controls.daily_token_budget:
        raise BudgetExceeded(
            f"daily token budget exhausted ({today['tokens']} used of {controls.daily_token_budget})"
        )
    bid_usage: dict[str, float] | None = None
    if as_uuid_or_none(rfp_id) is not None:
        bid_usage = await usage_for_bid(rfp_id, db=db)
        if bid_usage["tokens"] >= controls.per_bid_token_budget:
            raise BudgetExceeded(
                f"per-bid token budget exhausted ({bid_usage['tokens']} used of "
                f"{controls.per_bid_token_budget})"
            )

    spend_budgets = (controls.daily_spend_budget_usd, controls.per_bid_spend_budget_usd)
    if any(b > 0 for b in spend_budgets):
        s = get_settings()
        if s.LLM_INPUT_USD_PER_MTOK <= 0 and s.LLM_OUTPUT_USD_PER_MTOK <= 0:
            raise BudgetExceeded(
                "a spend budget is set but LLM_INPUT_USD_PER_MTOK / LLM_OUTPUT_USD_PER_MTOK "
                "are not configured, so spend cannot be measured"
            )
        if today["unpriced"] and controls.daily_spend_budget_usd > 0:
            raise BudgetExceeded("today's usage includes calls with no price; spend is unknown")
        if controls.daily_spend_budget_usd > 0 and today["usd"] >= controls.daily_spend_budget_usd:
            raise BudgetExceeded(
                f"daily spend budget exhausted (${today['usd']:.4f} of "
                f"${controls.daily_spend_budget_usd:.4f})"
            )
        if bid_usage is not None and controls.per_bid_spend_budget_usd > 0:
            if bid_usage["unpriced"]:
                raise BudgetExceeded("this bid's usage includes calls with no price; spend unknown")
            if bid_usage["usd"] >= controls.per_bid_spend_budget_usd:
                raise BudgetExceeded(
                    f"per-bid spend budget exhausted (${bid_usage['usd']:.4f} of "
                    f"${controls.per_bid_spend_budget_usd:.4f})"
                )
    return controls
