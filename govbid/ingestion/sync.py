"""Apply CanadaBuys feeds to the database, one transaction per feed.

The rules, in the order they matter:

* **One row per tender**, keyed by CanadaBuys' ``referenceNumber``. Re-reading the same file is a
  no-op. A tender seen again with different content gets a new immutable version and an ``amended``
  event; a moved closing time also gets ``closing_date_changed`` (with the direction).
* **Never move backwards.** An amendment number lower than the one we hold is ignored and recorded
  (``stale_ignored``): an old copy of a notice must not overwrite a newer one.
* **Cancellations and closings are explicit.** ``Cancelled`` / ``Expired`` statuses come from the
  per-fiscal-year status files; a tender that merely vanishes from the open snapshot is *missing*,
  not cancelled, until a status file or its closing time says what happened.
* **A change under an in-flight bid stops it.** If the tender behind a bid that is past
  ``discovered`` (or opted in, or waiting on an approval or a job) is amended, cancelled, closed or
  goes missing, unattended driving is switched off and an escalation puts it in front of a human.
* **Fail closed.** A damaged or suspicious file (bad structure, too many rejected rows, far fewer
  rows than last time) is refused whole and nothing is applied; a failure while applying rolls the
  whole feed back.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from psycopg import AsyncConnection, errors

from govbid.config import Settings, get_settings
from govbid.db import Database, Jsonb, get_db
from govbid.ingestion import fetch as fetch_mod
from govbid.ingestion.feed import (
    SCOPE_OUT,
    STATUS_CANCELLED,
    STATUS_EXPIRED,
    STATUS_OPEN,
    FeedFormatError,
    ParsedFeed,
    Reject,
    Tender,
    parse_feed,
)
from govbid.ingestion.fetch import FetchError, PoliteFetcher
from govbid.repo import escalations
from govbid.safety import audit

logger = logging.getLogger(__name__)

ACTOR = "system:ingestion"
SOURCE = "canadabuys"

_RFP_STATUS = {STATUS_OPEN: "active", STATUS_EXPIRED: "closed", STATUS_CANCELLED: "cancelled"}

# A run that has been "running" this long was abandoned (its process died); a new run may start.
ABANDONED_AFTER = timedelta(minutes=30)
# How often the status files are re-read while some tender is still unexplained.
STATUS_RECHECK = timedelta(hours=6)

# Fields whose change can alter what we would bid on or whether we can: a bid already in flight is
# stopped for a human when one of these changes. (Contact details, French wording, the publisher's
# bookkeeping dates do not.)
MATERIAL_FIELDS = frozenset(
    {
        "title_en",
        "description_en",
        "solicitation_number",
        "status",
        "closing_at",
        "amendment_number",
        "categories",
        "scope_status",
        "notice_type",
        "procurement_method",
        "selection_criteria",
        "notice_url",
        "attachment_urls",
    }
)
_DIFFED_FIELDS = (
    "title_en",
    "title_fr",
    "description_en",
    "description_fr",
    "solicitation_number",
    "status",
    "closing_at",
    "amendment_number",
    "amendment_date",
    "categories",
    "scope_status",
    "notice_type",
    "procurement_method",
    "selection_criteria",
    "entity_name",
    "notice_url",
    "attachment_urls",
)


class IngestionRefused(Exception):
    """The file was understood but must not be applied (fail closed)."""


@dataclass
class RunSummary:
    feed: str
    status: str  # succeeded | unchanged | failed | skipped
    run_id: str | None = None
    counts: dict[str, int] = field(default_factory=dict)
    error: str | None = None


@dataclass
class Existing:
    id: Any
    reference_number: str
    amendment_number: str | None
    content_hash: str | None
    status: str
    closing_date: datetime | None
    scope_status: str
    feed_state: str | None
    stage: str | None
    autodrive: bool
    has_bid: bool
    inflight: bool


# ------------------------------------------------------------------------------ run records


async def _start_run(
    db: Database, feed: str, url: str, trigger: str, requested_by: str
) -> str | None:
    """Open a ``running`` row, or return ``None`` if another run of this feed is in progress."""
    await db.execute(
        """
        UPDATE feed_runs SET status = 'failed', finished_at = now(),
               error = 'abandoned: the process that started it did not finish'
         WHERE feed = %s AND status = 'running' AND started_at < now() - %s
        """,
        (feed, ABANDONED_AFTER),
    )
    try:
        row = await db.fetch_one(
            """
            INSERT INTO feed_runs (feed, url, trigger, requested_by)
            VALUES (%s, %s, %s, %s) RETURNING id
            """,
            (feed, url, trigger, requested_by),
        )
    except errors.UniqueViolation:
        return None
    return str(row["id"]) if row else None


async def _finish_run(
    db: Database | AsyncConnection,
    run_id: str,
    status: str,
    *,
    http: dict[str, Any] | None = None,
    counts: dict[str, Any] | None = None,
    error: str | None = None,
) -> None:
    sql = """
        UPDATE feed_runs SET status = %s, finished_at = now(), http = %s, counts = %s, error = %s
         WHERE id = %s AND status = 'running'
    """
    params = (status, Jsonb(http or {}), Jsonb(counts or {}), (error or "")[:2000] or None, run_id)
    await db.execute(sql, params)


async def _previous_success(db: Database, feed: str) -> dict[str, Any] | None:
    return await db.fetch_one(
        "SELECT http, counts FROM feed_runs WHERE feed = %s AND status = 'succeeded' "
        "ORDER BY started_at DESC LIMIT 1",
        (feed,),
    )


# --------------------------------------------------------------------------- applying rows


def _is_numeric(value: str | None) -> bool:
    return bool(value) and value.isdigit()  # type: ignore[union-attr]


def diff_records(old: dict[str, Any] | None, new: dict[str, Any]) -> list[str]:
    """Names of the normalized fields that differ (``extra.<key>`` for the secondary ones)."""
    if old is None:
        return ["*"]
    changed = [f for f in _DIFFED_FIELDS if old.get(f) != new.get(f)]
    old_extra, new_extra = old.get("extra") or {}, new.get("extra") or {}
    changed += [
        f"extra.{k}"
        for k in sorted(set(old_extra) | set(new_extra))
        if old_extra.get(k) != new_extra.get(k)
    ]
    return changed


_EXISTING_SELECT = """
SELECT r.id, r.reference_number, r.amendment_number, r.content_hash, r.status, r.closing_date,
       r.scope_status, r.feed_state,
       b.current_stage AS stage, COALESCE(b.autodrive, false) AS autodrive,
       (b.rfp_id IS NOT NULL) AS has_bid,
       (b.rfp_id IS NOT NULL AND (
            b.current_stage <> 'discovered' OR b.autodrive
            OR EXISTS (SELECT 1 FROM approval_queue a WHERE a.rfp_id = r.id AND a.status = 'pending')
            OR EXISTS (SELECT 1 FROM jobs j
                        WHERE j.rfp_id = r.id AND j.status IN ('queued', 'running'))
       )) AS inflight
  FROM rfps r LEFT JOIN bid_state b ON b.rfp_id = r.id
"""


async def fetch_existing(conn: AsyncConnection, where: str, params: Any) -> list[Existing]:
    """Tenders we hold, with whether a bid is in flight on each. ``where`` is fixed SQL text."""
    cur = await conn.execute(_EXISTING_SELECT + " WHERE " + where, params)  # noqa: S608
    return [Existing(**row) for row in await cur.fetchall()]


async def halt_bid(
    conn: AsyncConnection, ex: Existing, kind: str, reason: str, detail: dict[str, Any]
) -> bool:
    """Stop unattended driving and put the bid in front of a human. In-flight bids only.

    Returns True when a new escalation was opened (an open one of this kind is not duplicated).
    """
    if not ex.inflight:
        return False
    if ex.autodrive:
        await conn.execute("UPDATE bid_state SET autodrive = false WHERE rfp_id = %s", (ex.id,))
        await audit.record(
            "decision",
            ACTOR,
            rfp_id=ex.id,
            subject="autodrive",
            detail={"enabled": False, "because": reason},
            conn=conn,
        )
    opened = await escalations.raise_escalation(
        conn, rfp_id=ex.id, kind=kind, reason=reason, raised_by=ACTOR, detail=detail
    )
    return opened is not None


class Applier:
    """Applies tenders inside one open transaction and counts what happened."""

    def __init__(self, conn: AsyncConnection, run_id: str, feed: str, now: datetime) -> None:
        self.conn = conn
        self.run_id = run_id
        self.feed = feed
        self.now = now
        self.counts: Counter[str] = Counter()
        self.listing = feed in ("open", "new")  # these feeds say "this tender is listed as open"

    # -- helpers ------------------------------------------------------------------------

    async def _q(self, sql: str, params: Any = None) -> list[dict[str, Any]]:
        cur = await self.conn.execute(sql, params)
        return list(await cur.fetchall()) if cur.description else []

    async def event(self, rfp_id: Any, kind: str, detail: dict[str, Any]) -> None:
        await self.conn.execute(
            "INSERT INTO tender_events (rfp_id, run_id, kind, detail) VALUES (%s, %s, %s, %s)",
            (rfp_id, self.run_id, kind, Jsonb(detail)),
        )
        self.counts[kind] += 1

    async def load_existing(self, references: list[str]) -> dict[str, Existing]:
        rows = await fetch_existing(self.conn, "r.reference_number = ANY(%s)", (references,))
        return {e.reference_number: e for e in rows}

    async def _latest_records(self, ids: list[Any]) -> dict[str, dict[str, Any]]:
        if not ids:
            return {}
        rows = await self._q(
            "SELECT DISTINCT ON (rfp_id) rfp_id, record FROM tender_versions "
            "WHERE rfp_id = ANY(%s) ORDER BY rfp_id, id DESC",
            (ids,),
        )
        return {str(r["rfp_id"]): r["record"] for r in rows}

    async def _ensure_bid(self, rfp_id: Any) -> bool:
        cur = await self.conn.execute(
            "INSERT INTO bid_state (rfp_id, current_stage, priority) "
            "VALUES (%s, 'discovered', 'MEDIUM') ON CONFLICT (rfp_id) DO NOTHING RETURNING 1",
            (rfp_id,),
        )
        created = await cur.fetchone() is not None
        if created:
            self.counts["bids_created"] += 1
        return created

    async def _add_version(self, rfp_id: Any, t: Tender) -> None:
        await self.conn.execute(
            """
            INSERT INTO tender_versions (rfp_id, amendment_number, content_hash, record, raw, run_id)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (rfp_id, content_hash) DO NOTHING
            """,
            (
                rfp_id,
                t.amendment_number,
                t.content_hash,
                Jsonb(t.record()),
                Jsonb(t.raw),
                self.run_id,
            ),
        )

    async def halt_bid(self, ex: Existing, kind: str, reason: str, detail: dict[str, Any]) -> None:
        if await halt_bid(self.conn, ex, kind, reason, detail):
            self.counts["escalations"] += 1

    # -- one tender ---------------------------------------------------------------------

    async def apply(self, tenders: list[Tender]) -> None:
        existing = await self.load_existing([t.reference_number for t in tenders])
        known = [e.id for e in existing.values()]
        latest = await self._latest_records(known)
        unchanged_ids: list[Any] = []
        reappeared: list[Existing] = []

        for t in tenders:
            ex = existing.get(t.reference_number)
            if ex is None:
                await self._insert(t)
            elif ex.content_hash == t.content_hash:
                if await self._maybe_reopen(ex, t):
                    continue
                unchanged_ids.append(ex.id)
                if ex.feed_state == "missing" and self.listing:
                    reappeared.append(ex)
            else:
                await self._update(ex, t, latest.get(str(ex.id)))

        if unchanged_ids:
            self.counts["unchanged"] += len(unchanged_ids)
            await self.conn.execute(
                "UPDATE rfps SET last_seen_at = %s"
                + (", feed_state = 'listed'" if self.listing else "")
                + " WHERE id = ANY(%s)",
                (self.now, unchanged_ids),
            )
        for ex in reappeared:
            await self.event(ex.id, "reappeared", {"was": "missing"})

    async def _insert(self, t: Tender) -> None:
        if t.status != STATUS_OPEN:
            # Never saw it open, so it was never an opportunity: nothing to track.
            self.counts["ignored_not_open"] += 1
            return
        row = (
            await self._q(
                """
                INSERT INTO rfps (
                    title, solicitation_number, description, department, category, closing_date,
                    published_date, source, source_url, status, reference_number, amendment_number,
                    amendment_date, notice_type, procurement_method, selection_criteria,
                    procurement_categories, scope_status, scope_reason, notice_url, attachment_urls,
                    feed, content_hash, feed_state, first_seen_at, last_seen_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                self._row_values(t, status="active", first_seen=self.now),
            )
        )[0]
        rfp_id = row["id"]
        await self._add_version(rfp_id, t)
        await self.event(
            rfp_id,
            "new",
            {"reference_number": t.reference_number, "scope_status": t.scope_status},
        )
        if t.scope_status != SCOPE_OUT:
            await self._ensure_bid(rfp_id)

    def _row_values(
        self, t: Tender, *, status: str, first_seen: datetime | None
    ) -> tuple[Any, ...]:
        return (
            (t.title_en or t.title_fr)[:500],
            t.solicitation_number,
            t.description_en or t.description_fr,
            t.entity_name,
            "/".join(t.categories) or None,
            t.closing_at,
            t.published_date,
            SOURCE,
            t.notice_url,
            status,
            t.reference_number,
            t.amendment_number,
            t.amendment_date,
            t.notice_type,
            t.procurement_method,
            t.selection_criteria,
            list(t.categories),
            t.scope_status,
            t.scope_reason,
            t.notice_url,
            list(t.attachment_urls),
            Jsonb(t.extra),
            t.content_hash,
            "listed" if self.listing else None,
            first_seen,
            self.now,
        )

    async def _maybe_reopen(self, ex: Existing, t: Tender) -> bool:
        """The feed lists this tender as open again, with nothing else changed."""
        if (
            t.status == STATUS_OPEN
            and ex.status in ("closed", "cancelled")
            and t.closing_at is not None
            and t.closing_at > self.now
        ):
            await self._set_status(ex, "active", {"reason": "listed as open again"})
            return True
        return False

    async def _set_status(self, ex: Existing, status: str, detail: dict[str, Any]) -> None:
        kind = {"cancelled": "cancelled", "closed": "closed", "active": "reopened"}[status]
        await self.conn.execute(
            """
            UPDATE rfps SET status = %s, updated_at = now(),
                   cancelled_at = CASE WHEN %s = 'cancelled' THEN %s
                                       WHEN %s = 'active' THEN NULL ELSE cancelled_at END,
                   closed_at = CASE WHEN %s = 'closed' THEN %s
                                    WHEN %s = 'active' THEN NULL ELSE closed_at END
             WHERE id = %s
            """,
            (status, status, self.now, status, status, self.now, status, ex.id),
        )
        await self.event(ex.id, kind, {"was": ex.status, **detail})
        escalation_kind = {
            "cancelled": escalations.TENDER_CANCELLED,
            "closed": escalations.TENDER_CLOSED,
            "active": escalations.TENDER_AMENDED,
        }[status]
        await self.halt_bid(
            ex, escalation_kind, f"the tender is now {status} (was {ex.status})", detail
        )

    async def _update(self, ex: Existing, t: Tender, previous: dict[str, Any] | None) -> None:
        # Never move backwards: an older amendment than the one we hold is a stale copy.
        if (
            _is_numeric(ex.amendment_number)
            and _is_numeric(t.amendment_number)
            and int(t.amendment_number) < int(ex.amendment_number or 0)
        ):
            await self.event(
                ex.id,
                "stale_ignored",
                {"kept_amendment": ex.amendment_number, "ignored_amendment": t.amendment_number},
            )
            if self.listing:
                await self.conn.execute(
                    "UPDATE rfps SET last_seen_at = %s, feed_state = 'listed' WHERE id = %s",
                    (self.now, ex.id),
                )
            return

        new_record = t.record()
        changed = diff_records(previous, new_record)
        material = [f for f in changed if f in MATERIAL_FIELDS or f == "*"]
        old_closing = ex.closing_date

        # Where the lifecycle goes: the feed's status for this notice decides.
        target = _RFP_STATUS[t.status]
        if target == "active" and ex.status != "active":
            # Listed as open: reopen only if its closing time is still ahead.
            target = "active" if (t.closing_at and t.closing_at > self.now) else ex.status

        await self.conn.execute(
            """
            UPDATE rfps SET
                title = %s, solicitation_number = %s, description = %s, department = %s,
                category = %s, closing_date = %s, published_date = %s, source_url = %s,
                amendment_number = %s, amendment_date = %s, notice_type = %s,
                procurement_method = %s, selection_criteria = %s, procurement_categories = %s,
                scope_status = %s, scope_reason = %s, notice_url = %s, attachment_urls = %s,
                feed = %s, content_hash = %s, last_seen_at = %s,
                feed_state = CASE WHEN %s THEN 'listed' ELSE feed_state END,
                updated_at = now()
             WHERE id = %s
            """,
            (
                (t.title_en or t.title_fr)[:500],
                t.solicitation_number,
                t.description_en or t.description_fr,
                t.entity_name,
                "/".join(t.categories) or None,
                t.closing_at,
                t.published_date,
                t.notice_url,
                t.amendment_number,
                t.amendment_date,
                t.notice_type,
                t.procurement_method,
                t.selection_criteria,
                list(t.categories),
                t.scope_status,
                t.scope_reason,
                t.notice_url,
                list(t.attachment_urls),
                Jsonb(t.extra),
                t.content_hash,
                self.now,
                self.listing,
                ex.id,
            ),
        )
        await self._add_version(ex.id, t)
        await self.event(
            ex.id,
            "amended",
            {
                "from_amendment": ex.amendment_number,
                "to_amendment": t.amendment_number,
                "changed_fields": changed,
                "material": bool(material),
            },
        )

        if t.closing_at is not None and old_closing is not None and t.closing_at != old_closing:
            delta = t.closing_at - old_closing
            await self.event(
                ex.id,
                "closing_date_changed",
                {
                    "from": old_closing.astimezone(UTC).isoformat(),
                    "to": t.closing_at.astimezone(UTC).isoformat(),
                    "direction": "later" if delta > timedelta(0) else "earlier",
                    "hours": round(delta.total_seconds() / 3600, 2),
                },
            )
        if ex.scope_status != t.scope_status:
            await self.event(
                ex.id,
                "scope_changed",
                {"from": ex.scope_status, "to": t.scope_status, "reason": t.scope_reason},
            )
        if t.scope_status != SCOPE_OUT and target == "active":
            await self._ensure_bid(ex.id)

        if target != ex.status:
            await self._set_status(ex, target, {"feed_status": t.status})
        elif material:
            await self.halt_bid(
                ex,
                escalations.TENDER_AMENDED,
                f"the tender was amended ({', '.join(material)})",
                {"changed_fields": material, "amendment": t.amendment_number},
            )

    # -- tenders that are no longer listed ------------------------------------------------

    async def apply_unlisted(self, listed: set[str]) -> None:
        """After a full open-tender snapshot: what became of the tenders it no longer lists?"""
        rows = await fetch_existing(
            self.conn,
            "r.source = %s AND r.status = 'active' AND r.reference_number IS NOT NULL "
            "AND NOT (r.reference_number = ANY(%s))",
            (SOURCE, sorted(listed)),
        )
        for ex in rows:
            if ex.closing_date is not None and ex.closing_date <= self.now:
                await self._set_status(
                    ex, "closed", {"reason": "closing time passed and no longer listed"}
                )
            elif ex.feed_state != "missing":
                await self.conn.execute(
                    "UPDATE rfps SET feed_state = 'missing', updated_at = now() WHERE id = %s",
                    (ex.id,),
                )
                await self.event(ex.id, "missing", {"closing_date": _iso(ex.closing_date)})


def _iso(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat() if value else None


# ----------------------------------------------------------------------------------- runs


def _sanity_check(
    parsed: ParsedFeed, feed: str, previous: dict[str, Any] | None, settings: Settings
) -> None:
    """Refuse a file that looks wrong before anything is applied."""
    if parsed.reject_ratio > settings.INGEST_MAX_REJECT_RATIO and len(parsed.rejects) > 2:
        raise IngestionRefused(
            f"{len(parsed.rejects)} of {parsed.row_count} rows were rejected "
            f"({parsed.reject_ratio:.0%}, limit {settings.INGEST_MAX_REJECT_RATIO:.0%}); "
            "the format has probably changed"
        )
    if feed == "open":
        if parsed.row_count == 0:
            raise IngestionRefused("the open-tender snapshot contains no rows")
        last_rows = int((previous or {}).get("counts", {}).get("rows", 0) or 0)
        if last_rows and parsed.row_count < last_rows * settings.INGEST_MIN_ROWS_RATIO:
            raise IngestionRefused(
                f"the snapshot has {parsed.row_count} rows, far fewer than the last one "
                f"({last_rows}); refusing it so that a damaged file cannot make every tender look "
                "missing"
            )


async def _store_rejects(conn: AsyncConnection, run_id: str, rejects: list[Reject]) -> None:
    for r in rejects[:1000]:  # evidence, not an archive
        await conn.execute(
            "INSERT INTO feed_rejects (run_id, row_number, reference_number, reason, raw) "
            "VALUES (%s, %s, %s, %s, %s)",
            (run_id, r.row_number, r.reference_number, r.reason[:500], Jsonb(r.raw)),
        )


async def run_feed(
    feed: str,
    *,
    db: Database | None = None,
    fetcher: PoliteFetcher | None = None,
    trigger: str = "manual",
    requested_by: str = ACTOR,
    only_references: frozenset[str] | None = None,
    now: datetime | None = None,
    settings: Settings | None = None,
) -> RunSummary:
    """Fetch one feed and apply it. Never raises for a bad file: the outcome is the summary."""
    db = db or get_db()
    settings = settings or get_settings()
    url = fetch_mod.FEED_URLS.get(feed)
    if url is None and feed.startswith("status_"):
        url = fetch_mod.status_feed_url(int(feed.split("_")[1]))
    if url is None:
        raise ValueError(f"unknown feed {feed!r}")

    run_id = await _start_run(db, feed, url, trigger, requested_by)
    if run_id is None:
        return RunSummary(feed, "skipped", error="another run of this feed is in progress")

    owns_fetcher = fetcher is None
    fetcher = fetcher or PoliteFetcher(settings=settings)
    http: dict[str, Any] = {}
    try:
        previous = await _previous_success(db, feed)
        prev_http = (previous or {}).get("http") or {}
        async with fetcher.download(
            url,
            etag=prev_http.get("etag"),
            last_modified=prev_http.get("last_modified"),
        ) as dl:
            http = dl.http
            if dl.not_modified or (
                prev_http.get("sha256") and prev_http.get("sha256") == http.get("sha256")
            ):
                await _finish_run(db, run_id, "unchanged", http=http, counts={})
                return RunSummary(feed, "unchanged", run_id)
            assert dl.path is not None
            parsed = await asyncio.to_thread(parse_feed, dl.path, only_references=only_references)

        _sanity_check(parsed, feed, previous, settings)
        counts = await _apply(db, run_id, feed, parsed, http, now or datetime.now(UTC))
        return RunSummary(feed, "succeeded", run_id, counts)
    except (FetchError, FeedFormatError, IngestionRefused) as exc:
        message = f"{type(exc).__name__}: {exc}"
    except Exception as exc:  # a bug or a database failure: nothing was committed
        logger.exception("[ingest] %s run failed", feed)
        message = f"{type(exc).__name__}: {exc}"
    finally:
        if owns_fetcher:
            await fetcher.aclose()

    logger.error("[ingest] %s refused/failed: %s", feed, message)
    await _finish_run(db, run_id, "failed", http=http, error=message)
    try:
        await audit.record(
            "ingestion",
            ACTOR,
            subject=run_id,
            detail={"feed": feed, "outcome": "failed", "error": message},
            db=db,
        )
    except Exception:
        logger.exception("[ingest] could not audit the failed run")
    return RunSummary(feed, "failed", run_id, error=message)


async def _apply(
    db: Database, run_id: str, feed: str, parsed: ParsedFeed, http: dict[str, Any], now: datetime
) -> dict[str, int]:
    async with db.transaction() as conn:
        applier = Applier(conn, run_id, feed, now)
        await applier.apply(parsed.tenders)
        if feed == "open":
            await applier.apply_unlisted({t.reference_number for t in parsed.tenders})
        await _store_rejects(conn, run_id, parsed.rejects)
        counts = dict(applier.counts)
        counts.update(
            rows=parsed.row_count, accepted=len(parsed.tenders), rejected=len(parsed.rejects)
        )
        await _finish_run(conn, run_id, "succeeded", http=http, counts=counts)
        await audit.record(
            "ingestion",
            ACTOR,
            subject=run_id,
            detail={
                "feed": feed,
                "outcome": "succeeded",
                "sha256": http.get("sha256"),
                "unknown_columns": parsed.unknown_columns,
                **counts,
            },
            conn=conn,
        )
    return counts


# ---------------------------------------------------------------- tenders that went missing


async def _missing_references(db: Database) -> list[str]:
    rows = await db.fetch_all(
        "SELECT reference_number FROM rfps WHERE source = %s AND status = 'active' "
        "AND feed_state = 'missing' AND reference_number IS NOT NULL",
        (SOURCE,),
    )
    return [r["reference_number"] for r in rows]


async def reconcile_missing(
    *,
    db: Database | None = None,
    fetcher: PoliteFetcher | None = None,
    requested_by: str = ACTOR,
    now: datetime | None = None,
    settings: Settings | None = None,
    force: bool = False,
) -> list[RunSummary]:
    """Find out what happened to tenders that vanished from the open snapshot.

    The per-fiscal-year status files say Cancelled or Expired. They are large, so they are read
    only when something is unexplained and not more often than ``STATUS_RECHECK``. Whatever is
    still unexplained afterwards and sits under an in-flight bid goes to a human.
    """
    db = db or get_db()
    settings = settings or get_settings()
    now = now or datetime.now(UTC)
    missing = await _missing_references(db)
    if not missing:
        return []

    summaries: list[RunSummary] = []
    last = await db.fetch_val(
        "SELECT max(started_at) FROM feed_runs WHERE feed ~ '^status_' "
        "AND status IN ('succeeded', 'unchanged')"
    )
    if force or last is None or now - last >= STATUS_RECHECK:
        year = fetch_mod.fiscal_year_start(now.date())
        wanted = frozenset(missing)
        for start in (year, year - 1):
            summary = await run_feed(
                fetch_mod.status_feed_name(start),
                db=db,
                fetcher=fetcher,
                trigger="reconcile",
                requested_by=requested_by,
                only_references=wanted,
                now=now,
                settings=settings,
            )
            summaries.append(summary)
            wanted = frozenset(await _missing_references(db))
            if not wanted:
                break

    await _escalate_unexplained(db, now)
    return summaries


async def _escalate_unexplained(db: Database, now: datetime) -> None:
    """Tenders still unexplained after the status files: a human looks at any that are in flight."""
    async with db.transaction() as conn:
        rows = await fetch_existing(
            conn,
            "r.source = %s AND r.status = 'active' AND r.feed_state = 'missing'",
            (SOURCE,),
        )
        for ex in rows:
            await halt_bid(
                conn,
                ex,
                escalations.TENDER_MISSING,
                "the tender is no longer in the open-tender feed and no cancelled or expired "
                "status explains it",
                {"reference_number": ex.reference_number},
            )
