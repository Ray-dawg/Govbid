"""WhatsApp channel pieces: preferences (real DB), payload parsing, and the document path."""

from __future__ import annotations

import psycopg
import pytest

from govbid.db import Database
from govbid.services import user_preferences as prefs
from govbid.services.whatsapp_service import _chunk_text, parse_webhook_payload


@pytest.fixture(autouse=True)
def _clean_cache():
    prefs._preferences_cache.clear()
    yield
    prefs._preferences_cache.clear()


def test_defaults_are_never_shared_between_users():
    """Regression: user B inherited the keywords user A added (shared mutable defaults)."""
    a = prefs.get_preferences("+1555A")
    a["auto_bid_keywords"].append("cloud")
    prefs.update_preference("+1555A", "auto_bid_keywords", a["auto_bid_keywords"])
    assert prefs.get_preferences("+1555B")["auto_bid_keywords"] == []
    assert prefs._DEFAULTS["auto_bid_keywords"] == []


def test_unknown_preference_key_is_rejected():
    with pytest.raises(ValueError, match="Unknown preference"):
        prefs.update_preference("+1", "not_a_setting", 1)


async def test_preferences_persist_and_reload(db: Database):
    prefs.update_preference("+1555A", "auto_bid_keywords", ["cloud"])
    prefs.update_preference("+1555A", "min_bid_value", 5000)
    await prefs.save_preferences_to_db("+1555A")
    prefs._preferences_cache.clear()  # simulate a process restart
    loaded = await prefs.load_preferences_from_db("+1555A")
    assert loaded["auto_bid_keywords"] == ["cloud"] and loaded["min_bid_value"] == 5000
    assert loaded["notify_deadlines"] is True  # defaults merged under stored values
    assert prefs.get_preferences("+1555A")["min_bid_value"] == 5000


async def test_loading_unknown_user_returns_defaults(db: Database):
    assert (await prefs.load_preferences_from_db("+1999"))["auto_bid_keywords"] == []


async def test_save_failure_is_not_swallowed(db: Database, owner_db: Database):
    await owner_db.execute("DROP TABLE user_preferences")
    prefs.update_preference("+1", "min_bid_value", 1)
    with pytest.raises(psycopg.errors.UndefinedTable):
        await prefs.save_preferences_to_db("+1")


def test_settings_command_parsing():
    assert prefs.parse_settings_command("show settings") == ("_show", None)
    assert prefs.parse_settings_command("hello there, how are you") is None


def test_webhook_payload_parsing():
    payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "contacts": [{"wa_id": "15551234567", "profile": {"name": "Ray"}}],
                            "messages": [
                                {
                                    "from": "15551234567",
                                    "id": "wamid.1",
                                    "type": "text",
                                    "text": {"body": "show pipeline"},
                                }
                            ],
                        }
                    }
                ]
            }
        ]
    }
    [msg] = parse_webhook_payload(payload)
    assert (msg.sender, msg.text, msg.msg_type, msg.message_id) == (
        "15551234567",
        "show pipeline",
        "text",
        "wamid.1",
    )
    assert parse_webhook_payload({}) == [] and parse_webhook_payload({"entry": []}) == []


def test_long_messages_are_chunked_within_the_limit():
    chunks = _chunk_text("word " * 3000, max_len=4096)
    assert len(chunks) > 1 and all(len(c) <= 4096 for c in chunks)
    assert "".join(chunks).replace(" ", "") == ("word " * 3000).replace(" ", "")
