"""One pass over everything Phase 8 watches: facts, notifications, deliveries.

Run by the worker every ``TRACKING_SWEEP_SECONDS``; safe to run from any number of workers, as often as
you like, after a crash, and with the kill switch on (notifications still reach the inbox; nothing leaves
the system, see ``deliver``).

A failure in one part never stops the others, and is reported rather than hidden.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime

from govbid.config import Settings
from govbid.db import Database, get_db
from govbid.tenancy.effective import effective_settings
from govbid.tracking import deadlines, deliver, events, notify, outcomes

logger = logging.getLogger(__name__)


@dataclass
class SweepReport:
    new_facts: int = 0
    notifications: int = 0
    delivery: deliver.DeliveryReport = field(default_factory=deliver.DeliveryReport)
    recovered: int = 0
    errors: list[str] = field(default_factory=list)


async def run(
    *, db: Database | None = None, settings: Settings | None = None, now: datetime | None = None
) -> SweepReport:
    db = db or get_db()
    settings = settings or await effective_settings(db)
    # A caller that passes ``now`` is time-travelling (a test); otherwise every step reads the clock
    # when it runs, so an alert written a moment ago is due in this same pass, not the next one.
    pinned = now
    now = pinned or datetime.now(UTC)
    report = SweepReport()

    async def step(name: str, coro):  # noqa: ANN001, ANN202 - a tiny local helper
        try:
            return await coro
        except Exception as exc:  # noqa: BLE001 - one part failing must not silence the rest
            logger.exception("tracking sweep: %s failed", name)
            report.errors.append(f"{name}: {type(exc).__name__}: {exc}")
            return None

    # 1. facts about bids that were submitted
    failed_facts: list[str] = []
    report.new_facts = (
        await step("outcome facts", outcomes.detect(db=db, failures=failed_facts)) or 0
    )
    if failed_facts:
        report.errors.append(
            f"outcome facts: {len(failed_facts)} could not be recorded: "
            + ", ".join(failed_facts[:5])
        )

    # 2. what a person should be told
    drafts: list[notify.Draft] = []
    scans = [("deadlines", deadlines.scan(db=db, settings=settings, now=now))]
    scans += [(fn.__name__, fn(db, settings, now)) for fn in events.ALL]
    for name, coro in scans:
        found = await step(name, coro)
        if found:
            drafts.extend(found)
    failed_writes: list[str] = []
    created = await step(
        "publish", notify.publish(drafts, db=db, settings=settings, failures=failed_writes)
    )
    report.notifications = len(created or [])
    if failed_writes:
        # A notification that could not be written is not "nothing to report": say so.
        report.errors.append(
            f"publish: {len(failed_writes)} notification(s) could not be written: "
            + ", ".join(failed_writes[:5])
        )

    # 3. send what is due (nothing leaves while dry-run or the kill switch is on)
    report.recovered = (
        await step("recover", deliver.recover_stuck(db=db, settings=settings, now=pinned)) or 0
    )
    result = await step("deliver", deliver.deliver_due(db=db, settings=settings, now=pinned))
    if result is not None:
        report.delivery = result
    return report
