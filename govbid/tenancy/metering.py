"""Per-business usage metering, suitable for billing.

Billing itself is out of scope: the platform only RECORDS what each business used, and this module turns the
record into a report a person (or a billing system) can rely on:

* A period is half-open and in UTC, ``[start, end)``: an event exactly at midnight belongs to the period that
  starts there, never to two. The same period asked twice gives the same numbers and the same fingerprint.
* A model call with no price is never counted as free. Its cost is left out of ``cost_usd`` and the call is
  counted in ``unpriced_calls``, so a total that is missing part of itself says so (``complete`` is false).
* Counts and sums only, never any content of any bid.
* The platform's report is exactly the sum of the businesses' reports, and a business can read its own.
* ``report_sha256`` covers every number in the report, so a copy can be checked against what was issued.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from govbid.db import Database, get_db
from govbid.db.scope import platform_scope, tenant_scope


class PeriodError(ValueError):
    """The period asked for is not usable. The message says why."""


MAX_DAYS = 400


def parse_period(start: str | datetime, end: str | datetime) -> tuple[datetime, datetime]:
    """Two instants in UTC, ``start`` before ``end``. A date alone means midnight UTC; an instant needs an offset."""

    def one(v: str | datetime, name: str) -> datetime:
        if isinstance(v, datetime):
            d = v
        else:
            try:
                d = datetime.fromisoformat(v.strip())
            except ValueError:
                raise PeriodError(f"{name} is not a date or a date and time: {v!r}") from None
        if d.tzinfo is None:
            if isinstance(v, str) and len(v.strip()) > 10:
                raise PeriodError(f"{name} has a time but no offset (use Z or +00:00): {v!r}")
            d = d.replace(tzinfo=UTC)
        return d.astimezone(UTC)

    a, b = one(start, "start"), one(end, "end")
    if not a < b:
        raise PeriodError("the period must end after it starts")
    if b - a > timedelta(days=MAX_DAYS):
        raise PeriodError(f"the period is longer than {MAX_DAYS} days")
    return a, b


def _num(v: Any) -> Any:
    return str(v) if isinstance(v, Decimal) else v


def _fingerprint(body: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _line(
    tenant: dict[str, Any], models: list[dict[str, Any]], activity: dict[str, Any]
) -> dict[str, Any]:
    calls = sum(m["calls"] for m in models)
    unpriced = sum(m["unpriced_calls"] for m in models)
    cost = sum((Decimal(str(m["cost_usd"])) for m in models), Decimal(0))
    return {
        "tenant_id": str(tenant["tenant_id"]),
        "slug": tenant.get("slug"),
        "name": tenant.get("name"),
        "status": tenant.get("status"),
        "model_calls": calls,
        "input_tokens": sum(m["input_tokens"] for m in models),
        "output_tokens": sum(m["output_tokens"] for m in models),
        "cost_usd": str(cost),
        "unpriced_calls": unpriced,
        "complete": unpriced
        == 0,  # false: some calls had no price, so cost_usd is a floor, not the total
        "by_model": [
            {
                "model": m["model"],
                "calls": m["calls"],
                "input_tokens": m["input_tokens"],
                "output_tokens": m["output_tokens"],
                "cost_usd": str(_num(m["cost_usd"])),
                "unpriced_calls": m["unpriced_calls"],
            }
            for m in models
        ],  # fmt: skip
        "bids_started": activity["bids_started"],
        "packages_built": activity["packages_built"],
        "submissions_sent": activity["submissions_sent"],
        "submissions_rehearsed": activity["submissions_rehearsed"],
        "documents_uploaded": activity["documents_uploaded"],
        "jobs_finished": activity["jobs_finished"],
        "active_users": activity["active_users"],
    }


_SUMMED = (
    "model_calls", "input_tokens", "output_tokens", "unpriced_calls", "bids_started", "packages_built",
    "submissions_sent", "submissions_rehearsed", "documents_uploaded", "jobs_finished", "active_users",
)  # fmt: skip


def _wrap(
    period: tuple[datetime, datetime], lines: list[dict[str, Any]], scope: str
) -> dict[str, Any]:
    totals: dict[str, Any] = {k: sum(line[k] for line in lines) for k in _SUMMED}
    totals["cost_usd"] = str(sum((Decimal(line["cost_usd"]) for line in lines), Decimal(0)))
    totals["complete"] = all(line["complete"] for line in lines)
    body = {
        "scope": scope,
        "period": {
            "start": period[0].isoformat(),
            "end": period[1].isoformat(),
            "interval": "[start, end)",
        },
        "currency": "USD",
        "businesses": lines,
        "totals": totals,
    }
    return {**body, "report_sha256": _fingerprint(body)}


async def platform_report(
    start: str | datetime, end: str | datetime, *, db: Database | None = None
) -> dict[str, Any]:
    """Every business that used anything, or has anyone, in the period."""
    period = parse_period(start, end)
    db = db or get_db()
    with platform_scope(actor="system:metering"):
        llm = await db.fetch_all("SELECT * FROM platform_metering_llm(%s, %s)", period)
        act = {
            r["tenant_id"]: r
            for r in await db.fetch_all("SELECT * FROM platform_metering_activity(%s, %s)", period)
        }
        names = {
            r["id"]: r for r in await db.fetch_all("SELECT id, slug, name, status FROM tenants")
        }
    by_tenant: dict[Any, list[dict[str, Any]]] = {}
    for r in llm:
        by_tenant.setdefault(r["tenant_id"], []).append(r)
    empty = dict.fromkeys(
        ("bids_started", "packages_built", "submissions_sent", "submissions_rehearsed", "documents_uploaded",
         "jobs_finished", "active_users"), 0,
    )  # fmt: skip
    lines = []
    for tid in sorted(set(by_tenant) | set(act), key=str):
        info = {"tenant_id": tid, **{k: v for k, v in (names.get(tid) or {}).items() if k != "id"}}
        lines.append(_line(info, by_tenant.get(tid, []), act.get(tid, empty)))
    return _wrap(period, lines, "platform")


async def tenant_report(
    tenant_id: Any, start: str | datetime, end: str | datetime, *, db: Database | None = None
) -> dict[str, Any]:
    """One business's own usage (it can ask for this itself; the database lets it read nothing else)."""
    period = parse_period(start, end)
    db = db or get_db()
    with tenant_scope(tenant_id, actor="system:metering"):
        models = await db.fetch_all(
            "SELECT model, count(*) AS calls, coalesce(sum(input_tokens), 0)::bigint AS input_tokens, "
            "coalesce(sum(output_tokens), 0)::bigint AS output_tokens, coalesce(sum(cost_usd), 0) AS cost_usd, "
            "count(*) FILTER (WHERE cost_usd IS NULL) AS unpriced_calls "
            "FROM llm_usage WHERE occurred_at >= %s AND occurred_at < %s GROUP BY model ORDER BY model",
            period,
        )
        activity = await db.fetch_one(
            """
            SELECT
              (SELECT count(*) FROM bid_state WHERE created_at >= %(a)s AND created_at < %(b)s) AS bids_started,
              (SELECT count(*) FROM submission_packages WHERE created_at >= %(a)s AND created_at < %(b)s) AS packages_built,
              (SELECT count(*) FROM submissions WHERE mode = 'live' AND status = 'sent'
                  AND created_at >= %(a)s AND created_at < %(b)s) AS submissions_sent,
              (SELECT count(*) FROM submissions WHERE status = 'rehearsed'
                  AND created_at >= %(a)s AND created_at < %(b)s) AS submissions_rehearsed,
              (SELECT count(*) FROM tender_documents WHERE origin = 'upload' AND tenant_id = app_tenant()
                  AND created_at >= %(a)s AND created_at < %(b)s) AS documents_uploaded,
              (SELECT count(*) FROM jobs WHERE finished_at >= %(a)s AND finished_at < %(b)s) AS jobs_finished,
              (SELECT count(*) FROM users WHERE is_active) AS active_users
            """,
            {"a": period[0], "b": period[1]},
        )
        info = await db.fetch_one("SELECT id AS tenant_id, slug, name, status FROM tenants")
    return _wrap(period, [_line(info, models, activity)], "business")


CSV_COLUMNS = (
    "tenant_id", "slug", "name", "period_start", "period_end", "model_calls", "input_tokens", "output_tokens",
    "cost_usd", "unpriced_calls", "complete", "bids_started", "packages_built", "submissions_sent",
    "submissions_rehearsed", "documents_uploaded", "jobs_finished", "active_users",
)  # fmt: skip


def to_csv(report: dict[str, Any]) -> str:
    """One row per business. Formula characters in a name are neutralised so a spreadsheet cannot run them."""
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(CSV_COLUMNS)
    for b in report["businesses"]:
        row = {
            **b,
            "period_start": report["period"]["start"],
            "period_end": report["period"]["end"],
        }
        cells = []
        for c in CSV_COLUMNS:
            v = row.get(c)
            text = "" if v is None else str(v)
            cells.append(
                "'" + text
                if text[:1] in ("=", "+", "-", "@", "\t", "\r") and c in ("slug", "name")
                else text
            )
        w.writerow(cells)
    return out.getvalue()
