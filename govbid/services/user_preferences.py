"""
User preferences for WhatsApp-based bid management.

Stores per-user settings that control how the system behaves:
- Bid filters (which bids to auto-pursue)
- Notification preferences
- Auto-qualification rules

Preferences are stored in Supabase (user_preferences table) and
cached in memory for fast access during WhatsApp conversations.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

# In-memory cache: phone_number -> preferences dict
_preferences_cache: dict[str, dict[str, Any]] = {}

# Default preferences for new users
_DEFAULTS: dict[str, Any] = {
    # Bid filters — which bids to auto-ingest and pursue
    "auto_bid_keywords": [],         # e.g. ["PPE", "cybersecurity", "cloud"]
    "auto_bid_naics": [],            # e.g. ["339113", "541512"]
    "auto_bid_departments": [],      # e.g. ["PSPC", "DND", "PHAC"]
    "min_bid_value": 0,              # minimum estimated value ($)
    "max_bid_value": 0,              # 0 = no limit

    # Auto-qualification rules
    "auto_qualify_threshold": 0,     # 0 = manual, 1-100 = auto-approve if score >= N
    "skip_security_clearance": False,  # skip bids requiring security clearance
    "required_certifications": [],     # only bid if we have these certs

    # Notifications
    "notify_new_bids": True,
    "notify_deadlines": True,        # alert 48h before closing
    "notify_approvals": True,        # alert when approval is needed
    "notify_agent_complete": False,  # alert when agents finish processing

    # Display
    "language": "en",
    "summary_length": "brief",      # "brief" | "detailed"
}


def get_preferences(phone: str) -> dict[str, Any]:
    """Get preferences for a user, returning defaults if not set."""
    if phone in _preferences_cache:
        return _preferences_cache[phone]
    return dict(_DEFAULTS)


def update_preference(phone: str, key: str, value: Any) -> dict[str, Any]:
    """Update a single preference for a user.

    Returns the full updated preferences dict.
    """
    prefs = get_preferences(phone)
    if key not in _DEFAULTS:
        raise ValueError(
            f"Unknown preference '{key}'. "
            f"Valid keys: {', '.join(sorted(_DEFAULTS.keys()))}"
        )
    prefs[key] = value
    _preferences_cache[phone] = prefs
    logger.info("Updated preference for %s: %s = %s", phone, key, value)
    return prefs


async def save_preferences_to_db(phone: str) -> None:
    """Persist preferences to Supabase (best-effort)."""
    try:
        from govbid.tools.supabase_tools import execute_supabase_upsert

        prefs = get_preferences(phone)
        await execute_supabase_upsert({
            "table": "user_preferences",
            "records": [{"phone": phone, "preferences": prefs}],
            "on_conflict": "phone",
        })
    except Exception:
        logger.warning("Failed to save preferences for %s to DB", phone, exc_info=True)


async def load_preferences_from_db(phone: str) -> dict[str, Any]:
    """Load preferences from Supabase into cache."""
    try:
        from govbid.tools.supabase_tools import execute_supabase_query

        result = await execute_supabase_query({
            "table": "user_preferences",
            "filters": [{"column": "phone", "operator": "eq", "value": phone}],
            "limit": 1,
        })
        records = result.get("records", [])
        if records:
            stored = records[0].get("preferences", {})
            # Merge with defaults so new keys are always present
            merged = dict(_DEFAULTS)
            merged.update(stored)
            _preferences_cache[phone] = merged
            return merged
    except Exception:
        logger.warning("Failed to load preferences for %s from DB", phone, exc_info=True)

    return dict(_DEFAULTS)


def parse_settings_command(text: str) -> tuple[str, Any] | None:
    """Parse a natural-language settings command into (key, value).

    Supports patterns like:
      "only bid on PPE"
      "set min value to 50000"
      "add keyword cybersecurity"
      "remove department DND"
      "auto qualify above 80"
      "notify me about deadlines"
      "show my settings"

    Returns:
        (key, value) tuple, or None if not a settings command.
    """
    lower = text.lower().strip()

    # Show current settings
    if lower in ("settings", "show settings", "my settings", "show my settings", "/settings"):
        return ("_show", None)

    # Help
    if lower in ("help settings", "settings help", "/settings help"):
        return ("_help", None)

    # "only bid on X" / "focus on X" / "filter for X"
    for prefix in ("only bid on ", "focus on ", "filter for ", "only show "):
        if lower.startswith(prefix):
            keyword = text[len(prefix):].strip()
            return ("auto_bid_keywords", keyword)

    # "add keyword X"
    if lower.startswith("add keyword "):
        return ("auto_bid_keywords", text[12:].strip())

    # "remove keyword X"
    if lower.startswith("remove keyword "):
        return ("_remove_keyword", text[15:].strip())

    # "add department X" / "only department X"
    for prefix in ("add department ", "only department ", "filter department "):
        if lower.startswith(prefix):
            return ("auto_bid_departments", text[len(prefix):].strip().upper())

    # "remove department X"
    if lower.startswith("remove department "):
        return ("_remove_department", text[18:].strip().upper())

    # "add naics X"
    if lower.startswith("add naics "):
        return ("auto_bid_naics", text[10:].strip())

    # "set min value to X" / "minimum value X"
    for prefix in ("set min value to ", "set minimum value to ", "min value ", "minimum value "):
        if lower.startswith(prefix):
            try:
                val = int(text[len(prefix):].strip().replace(",", "").replace("$", ""))
                return ("min_bid_value", val)
            except ValueError:
                return None

    # "set max value to X"
    for prefix in ("set max value to ", "max value ", "maximum value "):
        if lower.startswith(prefix):
            try:
                val = int(text[len(prefix):].strip().replace(",", "").replace("$", ""))
                return ("max_bid_value", val)
            except ValueError:
                return None

    # "auto qualify above N" / "auto approve above N"
    for prefix in ("auto qualify above ", "auto approve above ", "auto-qualify above "):
        if lower.startswith(prefix):
            try:
                val = int(text[len(prefix):].strip())
                return ("auto_qualify_threshold", min(val, 100))
            except ValueError:
                return None

    # "stop notifying about X" — check BEFORE positive "notify" matches
    if "stop notif" in lower and "deadline" in lower:
        return ("notify_deadlines", False)
    if "stop notif" in lower and "approval" in lower:
        return ("notify_approvals", False)
    if "stop notif" in lower and "new bid" in lower:
        return ("notify_new_bids", False)

    # "notify me about X" / "turn on X notifications"
    if "notify" in lower and "deadline" in lower:
        return ("notify_deadlines", True)
    if "notify" in lower and "approval" in lower:
        return ("notify_approvals", True)
    if "notify" in lower and "new bid" in lower:
        return ("notify_new_bids", True)

    # "detailed summaries" / "brief summaries"
    if "detailed summar" in lower:
        return ("summary_length", "detailed")
    if "brief summar" in lower:
        return ("summary_length", "brief")

    # "clear filters" / "reset filters"
    if lower in ("clear filters", "reset filters", "remove all filters", "clear all filters"):
        return ("_clear_filters", None)

    return None


def format_preferences(prefs: dict[str, Any]) -> str:
    """Format preferences as a readable WhatsApp message."""
    lines = ["⚙️ *Your GovBid Settings*\n"]

    # Bid filters
    kw = prefs.get("auto_bid_keywords", [])
    lines.append(f"📋 *Keywords*: {', '.join(kw) if kw else 'all (no filter)'}")

    depts = prefs.get("auto_bid_departments", [])
    lines.append(f"🏛 *Departments*: {', '.join(depts) if depts else 'all'}")

    naics = prefs.get("auto_bid_naics", [])
    lines.append(f"📊 *NAICS codes*: {', '.join(naics) if naics else 'all'}")

    min_v = prefs.get("min_bid_value", 0)
    max_v = prefs.get("max_bid_value", 0)
    val_range = f"${min_v:,}" if min_v else "any"
    if max_v:
        val_range += f" – ${max_v:,}"
    lines.append(f"💰 *Value range*: {val_range}")

    # Auto-qualification
    threshold = prefs.get("auto_qualify_threshold", 0)
    if threshold > 0:
        lines.append(f"✅ *Auto-qualify*: score ≥ {threshold}")
    else:
        lines.append("✅ *Auto-qualify*: manual (all bids need approval)")

    # Notifications
    notifs = []
    if prefs.get("notify_new_bids"):
        notifs.append("new bids")
    if prefs.get("notify_deadlines"):
        notifs.append("deadlines")
    if prefs.get("notify_approvals"):
        notifs.append("approvals")
    lines.append(f"🔔 *Notifications*: {', '.join(notifs) if notifs else 'none'}")

    lines.append(f"📝 *Summary style*: {prefs.get('summary_length', 'brief')}")

    lines.append("\n_Type 'settings help' to see available commands._")
    return "\n".join(lines)


SETTINGS_HELP = """⚙️ *Settings Commands*

*Bid Filters:*
• "only bid on PPE" — filter by keyword
• "add keyword cybersecurity" — add a keyword
• "remove keyword PPE" — remove a keyword
• "add department PSPC" — filter by department
• "remove department DND" — remove department
• "add naics 541512" — filter by NAICS code
• "set min value to 50000" — minimum bid value
• "set max value to 500000" — maximum bid value
• "clear filters" — remove all filters

*Auto-Qualification:*
• "auto qualify above 80" — auto-approve high-scoring bids
• "auto qualify above 0" — turn off (manual approval)

*Notifications:*
• "notify me about deadlines" — enable deadline alerts
• "stop notifying about approvals" — disable alerts

*Display:*
• "detailed summaries" — longer responses
• "brief summaries" — shorter responses

*Other:*
• "settings" — show current settings
"""
