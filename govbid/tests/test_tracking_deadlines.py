"""Phase 8: closing-time tracking.

* a bid still in progress is reminded about as its closing time nears, once per threshold;
* only the tightest threshold already passed fires (no burst of the whole ladder);
* when the buyer moves the date the reminders start again for the new date;
* a bid waiting on a person is one step more urgent;
* a bid nobody has said yes to, one already submitted, and a cancelled tender are not nagged about;
* a closing time that passed with the bid unsubmitted is said once, urgently, while it is recent news.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from govbid.config import Settings, get_settings
from govbid.db import Database
from govbid.models.enums import PipelineStage
from govbid.orchestrator.hitl import HITLManager
from govbid.repo import escalations
from govbid.tracking import deadlines, notify

from .conftest import force_stage, make_bid
from .tracking_helpers import notifications, set_closing, submitted_bid, tracked_bid

pytestmark = pytest.mark.asyncio

HOURS = (168, 72, 24, 4, 1)


async def scan(db: Database, **kw):
    return await deadlines.scan(db=db, **kw)


def keyed(drafts):
    return {d.dedupe_key.rsplit(":", 1)[-1]: d for d in drafts}


# ================================================================================== the ladder


@pytest.mark.parametrize(
    ("hours_left", "threshold", "severity"),
    [
        (400, None, None),  # nothing yet
        (150, "168h", "info"),
        (70, "72h", "attention"),
        (23, "24h", "urgent"),
        (3, "4h", "urgent"),
        (0.5, "1h", "urgent"),
    ],
)
async def test_the_tightest_threshold_already_passed_is_the_one_that_fires(
    db: Database, hours_left: float, threshold: str | None, severity: str | None
):
    await tracked_bid(db, hours=hours_left)
    drafts = await scan(db)
    if threshold is None:
        assert drafts == []
        return
    assert len(drafts) == 1  # one alert, never the whole ladder at once
    assert drafts[0].dedupe_key.endswith(f":{threshold}") and drafts[0].severity == severity
    assert drafts[0].kind == "deadline"


async def test_each_threshold_is_said_once_as_time_passes(db: Database):
    await tracked_bid(db, hours=170)
    now = datetime.now(UTC)
    seen: list[str] = []
    for step in (0, 5, 30, 100, 120, 160, 166, 169.5):
        for d in await scan(db, now=now + timedelta(hours=step)):
            if await notify.publish([d], db=db):
                seen.append(d.dedupe_key.rsplit(":", 1)[-1])
    assert seen == ["168h", "72h", "24h", "4h", "1h"]
    assert len(await notifications(db)) == 5


async def test_scanning_again_changes_nothing(db: Database):
    await tracked_bid(db, hours=20)
    first = await notify.publish(await scan(db), db=db)
    second = await notify.publish(await scan(db), db=db)
    assert len(first) == 1 and second == []


async def test_a_moved_closing_time_starts_the_reminders_again(db: Database):
    bid = await tracked_bid(db, hours=20)
    await notify.publish(await scan(db), db=db)
    await set_closing(db, bid["id"], 3)  # the buyer moved it EARLIER
    drafts = await scan(db)
    assert len(drafts) == 1 and drafts[0].dedupe_key.endswith(":4h")
    assert len(await notify.publish(drafts, db=db)) == 1
    await set_closing(
        db, bid["id"], 90
    )  # and later: the old keys are about a date that no longer applies
    later = await scan(db)
    assert len(later) == 1 and later[0].dedupe_key.endswith(":168h")


async def test_the_message_says_what_matters(db: Database):
    bid = await tracked_bid(db, hours=3, title="Cloud Services\r\nBcc: x@evil.example")
    [d] = await scan(db)
    assert str(bid["solicitation_number"]) in d.body
    assert "closes in 2 h" in d.body or "closes in 3 h" in d.body or "closes in 2 h 5" in d.body
    assert "\n" not in d.title and "\r" not in d.body
    assert "UTC" in d.body
    assert "last 15 minutes" in d.body  # the system will not send in the final minutes
    assert d.detail["threshold_hours"] == 4 and d.detail["stage"] == "drafting"


async def test_the_reserved_minutes_follow_the_setting(db: Database, monkeypatch):
    monkeypatch.setenv("SUBMISSION_MIN_MINUTES_BEFORE_CLOSE", "30")
    get_settings.cache_clear()
    await tracked_bid(db, hours=3)
    assert "last 30 minutes" in (await scan(db))[0].body


# ============================================================================ waiting on a person


async def test_a_bid_waiting_on_a_person_is_one_step_more_urgent(db: Database):
    quiet = await tracked_bid(db, hours=100)
    busy = await tracked_bid(db, hours=100)
    await HITLManager(db).request_approval(
        str(busy["id"]),
        "compliance",
        "ComplianceAgent",
        {},
        stage_from=PipelineStage.DRAFTING,
        stage_to=PipelineStage.REVIEW,
    )
    by_bid = {str(d.rfp_id): d for d in await scan(db)}
    assert by_bid[str(quiet["id"])].severity == "info"
    assert by_bid[str(busy["id"])].severity == "attention"
    assert "your review of the draft" in by_bid[str(busy["id"])].body


async def test_an_open_item_in_the_human_queue_is_named(db: Database):
    bid = await tracked_bid(db, hours=20)
    async with db.transaction() as conn:
        await escalations.raise_escalation(
            conn, rfp_id=bid["id"], kind=escalations.HARD_STOP, reason="x", raised_by="test"
        )
    [d] = await scan(db)
    assert "hard stop" in d.body and d.detail["waiting_on"]
    assert d.severity == "urgent"  # already the top: waiting cannot raise it further


# ============================================================================== who is tracked


async def test_only_bids_in_progress_are_tracked(db: Database):
    await tracked_bid(db, hours=20, stage="discovered")  # nobody has said yes
    await submitted_bid(db)  # already in
    cancelled = await tracked_bid(db, hours=20)
    await db.execute("UPDATE rfps SET status = 'cancelled' WHERE id = %s", (cancelled["id"],))
    no_time = await tracked_bid(db, hours=None)
    assert no_time["id"]
    live = await tracked_bid(db, hours=20, stage="ready")
    assert [str(d.rfp_id) for d in await scan(db)] == [str(live["id"])]


@pytest.mark.parametrize("stage", ["qualified", "decomposition", "drafting", "review", "ready"])
async def test_every_stage_between_the_first_yes_and_submission_is_tracked(
    db: Database, stage: str
):
    await tracked_bid(db, hours=20, stage=stage)
    assert len(await scan(db)) == 1


# ================================================================================ a missed deadline


async def test_a_closing_time_that_passed_unsubmitted_is_said_once_and_urgently(db: Database):
    bid = await tracked_bid(db, hours=-2)
    [d] = await scan(db)
    assert d.severity == "urgent" and d.detail["missed"] is True
    assert "never submitted" in d.body and "Nothing more will be sent" in d.body
    assert len(await notify.publish([d], db=db)) == 1
    assert await notify.publish(await scan(db), db=db) == []
    assert str(bid["id"]) == str(d.rfp_id)


async def test_a_long_dead_bid_is_not_announced_again(db: Database):
    await tracked_bid(db, hours=-24 * 30)
    assert await scan(db) == []


# ================================================================================ the app's view


async def test_upcoming_lists_every_bid_with_time_left_and_what_it_waits_on(db: Database):
    soon = await tracked_bid(db, hours=5)
    later = await tracked_bid(db, hours=500)
    rows = await deadlines.upcoming(db=db)
    assert [r["rfp_id"] for r in rows] == [str(soon["id"]), str(later["id"])]  # soonest first
    assert 4.9 < rows[0]["hours_left"] < 5.1 and rows[0]["closed"] is False
    assert rows[0]["stage"] == "drafting" and rows[0]["severity"] == "urgent"
    assert rows[1]["severity"] == "info"


# ================================================================================ the settings


async def test_the_reminder_hours_are_validated_and_sorted():
    assert Settings(DEADLINE_REMINDER_HOURS="1, 24,72,24").deadline_reminder_hours() == (72, 24, 1)
    for bad in ("", "abc", "0", "-5", "99999"):
        with pytest.raises(ValidationError):
            Settings(DEADLINE_REMINDER_HOURS=bad)


async def test_a_custom_ladder_is_honoured(db: Database, monkeypatch):
    monkeypatch.setenv("DEADLINE_REMINDER_HOURS", "10,2")
    get_settings.cache_clear()
    await tracked_bid(db, hours=50)
    assert await scan(db) == []
    await force_stage(db, (await make_bid(db))["id"], "drafting")  # no closing time: ignored
    other = await tracked_bid(db, hours=9)
    drafts = await scan(db)
    assert [str(d.rfp_id) for d in drafts] == [str(other["id"])]
    assert drafts[0].dedupe_key.endswith(":10h")
