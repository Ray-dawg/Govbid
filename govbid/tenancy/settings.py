"""A tenant's own settings: the business decides each of these for itself.

Every value has a conservative default (what the platform did for the single operator before tenants
existed), and nothing here can widen what the system may do unattended: the controls (kill switch, dry-run,
budgets, value cap, channels) are separate, owner-only, and audited.

  interest        which shared tenders become this tenant's bids: departments, procurement categories and
                  keywords. Empty (the default) = every tender in scope.
  min_hours_to_close
                  a tender closing sooner than this is not bid on (a hard stop). Default: the platform's
                  BID_MIN_HOURS_TO_CLOSE.
  notify          the lowest severity that leaves the inbox for email / WhatsApp (never lower than the
                  platform's floor) and the daily cap on alerts that leave.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from govbid.config import get_settings
from govbid.db import Database, Jsonb, get_db

_SEVERITIES = ("info", "attention", "urgent")
_MAX_ITEMS = 50
_MAX_LEN = 120


class SettingsError(ValueError):
    pass


@dataclass(frozen=True)
class Interest:
    departments: tuple[str, ...] = ()
    categories: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()

    @property
    def empty(self) -> bool:
        return not (self.departments or self.categories or self.keywords)

    def accepts(self, tender: dict[str, Any]) -> tuple[bool, str]:
        """Does this shared tender fit the tenant's filters? Every filter that is set must be satisfied."""
        if self.empty:
            return True, "no interest filter is set"
        dept = (tender.get("department") or "").lower()
        cat = (tender.get("category") or "").lower()
        text = f"{tender.get('title') or ''} {tender.get('description') or ''}".lower()
        if self.departments and not any(d in dept for d in self.departments):
            return False, "the department is not one of the tenant's"
        if self.categories and not any(c in cat for c in self.categories):
            return False, "the procurement category is not one of the tenant's"
        if self.keywords and not any(k in text for k in self.keywords):
            return False, "none of the tenant's keywords appears in the notice"
        return True, "matches the tenant's interest filter"


@dataclass(frozen=True)
class TenantSettings:
    interest: Interest = field(default_factory=Interest)
    min_hours_to_close: int | None = None
    notify_min_severity: str | None = None
    notify_max_per_day: int | None = None

    def effective_min_hours(self) -> int:
        return self.min_hours_to_close or get_settings().BID_MIN_HOURS_TO_CLOSE

    def as_dict(self) -> dict[str, Any]:
        return {
            "interest": {
                "departments": list(self.interest.departments),
                "categories": list(self.interest.categories),
                "keywords": list(self.interest.keywords),
            },
            "min_hours_to_close": self.min_hours_to_close,
            "notify_min_severity": self.notify_min_severity,
            "notify_max_per_day": self.notify_max_per_day,
            "effective": {
                "min_hours_to_close": self.effective_min_hours(),
            },
        }


def _terms(value: Any, name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise SettingsError(f"{name} must be a list of words")
    out = []
    for v in value:
        v = re.sub(r"\s+", " ", v).strip().lower()
        if not v:
            continue
        if len(v) > _MAX_LEN:
            raise SettingsError(f"a {name} entry is longer than {_MAX_LEN} characters")
        out.append(v)
    if len(out) > _MAX_ITEMS:
        raise SettingsError(f"at most {_MAX_ITEMS} {name}")
    return tuple(dict.fromkeys(out))


def parse(raw: dict[str, Any] | None) -> TenantSettings:
    raw = raw or {}
    interest = raw.get("interest") or {}
    return TenantSettings(
        interest=Interest(
            _terms(interest.get("departments"), "departments"),
            _terms(interest.get("categories"), "categories"),
            _terms(interest.get("keywords"), "keywords"),
        ),
        min_hours_to_close=raw.get("min_hours_to_close"),
        notify_min_severity=raw.get("notify_min_severity"),
        notify_max_per_day=raw.get("notify_max_per_day"),
    )


def validate(changes: dict[str, Any]) -> dict[str, Any]:
    """Check a change from the API. Unknown keys and out-of-range values are refused, never ignored."""
    unknown = set(changes) - {
        "interest", "min_hours_to_close", "notify_min_severity", "notify_max_per_day",
    }  # fmt: skip
    if unknown:
        raise SettingsError(f"unknown setting(s): {sorted(unknown)}")
    out: dict[str, Any] = {}
    if "interest" in changes:
        i = changes["interest"] or {}
        if not isinstance(i, dict) or set(i) - {"departments", "categories", "keywords"}:
            raise SettingsError("interest takes departments, categories and keywords")
        out["interest"] = {
            "departments": list(_terms(i.get("departments"), "departments")),
            "categories": list(_terms(i.get("categories"), "categories")),
            "keywords": list(_terms(i.get("keywords"), "keywords")),
        }
    if "min_hours_to_close" in changes:
        v = changes["min_hours_to_close"]
        floor = get_settings().BID_MIN_HOURS_TO_CLOSE
        if v is not None and (
            isinstance(v, bool) or not isinstance(v, int) or not floor <= v <= 24 * 90
        ):
            raise SettingsError(
                f"min_hours_to_close must be a whole number of hours from {floor} (the platform's "
                "floor: a business can ask for more time, never less) to 2160"
            )
        out["min_hours_to_close"] = v
    if "notify_min_severity" in changes:
        v = changes["notify_min_severity"]
        floor = get_settings().NOTIFY_EXTERNAL_MIN_SEVERITY
        if v is not None and (
            v not in _SEVERITIES or _SEVERITIES.index(v) < _SEVERITIES.index(floor)
        ):
            raise SettingsError(
                f"notify_min_severity must be {floor} or higher (the platform's floor)"
            )
        out["notify_min_severity"] = v
    if "notify_max_per_day" in changes:
        v = changes["notify_max_per_day"]
        cap = get_settings().NOTIFY_MAX_EXTERNAL_PER_DAY
        if v is not None and (isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= cap):
            raise SettingsError(
                f"notify_max_per_day must be a whole number from 1 to {cap} (the platform's cap)"
            )
        out["notify_max_per_day"] = v
    return out


async def get(*, db: Database | None = None) -> TenantSettings:
    row = await (db or get_db()).fetch_one("SELECT settings FROM tenant_settings")
    return parse(row["settings"] if row else None)


async def put(
    changes: dict[str, Any], *, updated_by: str, db: Database | None = None
) -> TenantSettings:
    db = db or get_db()
    clean = validate(changes)
    if not clean:
        raise SettingsError("no changes supplied")
    row = await db.fetch_one("SELECT settings FROM tenant_settings")
    merged = {**(row["settings"] if row else {}), **clean}
    await db.execute(
        "INSERT INTO tenant_settings (settings, updated_by) VALUES (%s, %s) "
        "ON CONFLICT (tenant_id) DO UPDATE SET settings = EXCLUDED.settings, updated_at = now(), "
        "updated_by = EXCLUDED.updated_by",
        (Jsonb(merged), updated_by),
    )
    if "interest" in clean:
        # a changed filter may now accept tenders it refused before: look at them again
        await db.execute("DELETE FROM tenant_matches WHERE NOT matched")
    return parse(merged)
