"""Preparing a tender: download, read, classify, queue. On a real PostgreSQL, with real notices and
real documents; only the HTTP boundary is replaced (``FeedHost`` serves recorded bytes).

What matters here is that the autonomous path stays CLOSED unless everything is in order, and that
every way it can stay closed leaves a person an item in the queue that says why.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
import pytest

from govbid.classification import ARIBA, CONNECT_BRU, DIRECT, OTHER, UNKNOWN
from govbid.classification import service as cls_service
from govbid.config import get_settings
from govbid.db import Database
from govbid.db.scope import platform_scope
from govbid.documents import storage
from govbid.documents.prepare import MAX_ATTEMPTS, due, prepare_tender
from govbid.documents.service import add_upload, completeness
from govbid.ingestion.runner import run_ingestion
from govbid.orchestrator import driver
from govbid.repo import bids, escalations
from govbid.repo.errors import Conflict
from govbid.safety import audit

from .conftest import make_bid, shared_execute
from .feeds import OPEN_URL, FeedHost, edited, load

FIXTURES = Path(__file__).parent / "fixtures"
MANIFEST = json.loads((FIXTURES / "documents" / "MANIFEST.json").read_text(encoding="utf-8"))
ROBOTS_URL = "https://canadabuys.canada.ca/robots.txt"
REAL_ROBOTS = (FIXTURES / "robots" / "canadabuys.txt").read_text(encoding="utf-8")
NOW = datetime(2026, 11, 28, 16, 0, tzinfo=UTC)
FUTURE = "2035-06-30T14:00:00"

HEADER, DEV = load("classification_set.csv")
_, HOLD = load("holdout_set.csv")
_, SNAP = load("open_snapshot_A.csv")
BY_REF = {r["referenceNumber-numeroReference"]: r for r in [*DEV, *HOLD, *SNAP]}

NPP = next(d for d in MANIFEST["documents"] if "npp-w0114" in d["url"])
RFP = next(d for d in MANIFEST["documents"] if "t2062-260013" in d["url"])
ITQ = next(d for d in MANIFEST["documents"] if "itq-stage-1" in d["url"])
DOCX = next(d for d in MANIFEST["documents"] if d["url"].endswith(".docx"))


def doc_bytes(entry: dict[str, Any]) -> bytes:
    return (FIXTURES / "documents" / entry["file"]).read_bytes()


def real_row(reference: str, **changes: str) -> dict[str, str]:
    """A real notice, optionally with named columns replaced (a derived row, and said so)."""
    return edited(BY_REF[reference], **{"closing": FUTURE, **changes})


def nrc_direct(*attachments: str, **changes: str) -> dict[str, str]:
    """Real NRC notice cb-197-36066706 (tells bidders to email the NRC Bid Receiving Unit) with its
    attachment list replaced by documents we hold recordings of."""
    return real_row("cb-197-36066706", **{"attachments": ",".join(attachments), **changes})


def host_with(*docs: dict[str, Any], robots: str | None = "") -> FeedHost:
    host = FeedHost()
    for d in docs:
        host.serve_bytes(d["url"], doc_bytes(d))
    if robots is not None:
        host.serve_text(ROBOTS_URL, robots)
    return host


async def ingest(db: Database, rows: list[dict[str, str]]) -> dict[str, Any]:
    host = FeedHost()
    host.serve(OPEN_URL, HEADER, rows)
    await run_ingestion(
        feed="open",
        reconcile=False,
        trigger="cli",
        requested_by="test",
        db=db,
        fetcher=host.fetcher(),
        now=NOW,
    )
    out = {}
    for r in rows:
        ref = r["referenceNumber-numeroReference"]
        out[ref] = await db.fetch_one("SELECT * FROM rfps WHERE reference_number = %s", (ref,))
    return out


async def prepare(db: Database, rfp_id: Any, host: FeedHost, **kw: Any):
    return await prepare_tender(rfp_id, db=db, fetcher=host.document_fetcher(), **kw)


async def current(db: Database, rfp_id: Any) -> dict[str, Any]:
    row = await db.fetch_one("SELECT * FROM current_classifications WHERE rfp_id = %s", (rfp_id,))
    assert row is not None
    return row


async def queue(db: Database, rfp_id: Any, *, open_only: bool = True) -> list[str]:
    where = " AND resolved_at IS NULL" if open_only else ""
    rows = await db.fetch_all(
        f"SELECT kind FROM escalations WHERE rfp_id = %s{where} ORDER BY kind",  # noqa: S608
        (rfp_id,),
    )
    return [r["kind"] for r in rows]


# ================================================================================ the closed default


async def test_by_default_no_document_is_downloaded_and_the_tender_goes_to_a_person(db: Database):
    # Both real hosts publish `Disallow: /` for a generic client; the product honours it.
    row = nrc_direct(NPP["url"])
    rfp = (await ingest(db, [row]))["cb-197-36066706"]
    host = host_with(NPP, robots=REAL_ROBOTS)

    result = await prepare(db, rfp["id"], host)

    assert result.status == "done" and not result.eligible
    assert host.count(NPP["url"]) == 0, "the document must not be requested at all"
    assert host.count(ROBOTS_URL) == 1
    doc = await db.fetch_one("SELECT * FROM tender_documents WHERE rfp_id = %s", (rfp["id"],))
    assert (
        doc["status"] == "blocked"
        and "robots.txt" in doc["reason"]
        and "Disallow: /" in doc["reason"]
    )
    assert doc["storage_key"] is None
    # The notice itself says DIRECT, but a document nobody read could say otherwise: UNKNOWN, with
    # the candidate kept for the person, and one queue item that says documents are the problem.
    cls = await current(db, rfp["id"])
    assert (
        cls["label"] == UNKNOWN and not cls["autonomous_eligible"] and not cls["documents_complete"]
    )
    assert any(e["label"] == DIRECT for e in cls["evidence"])
    assert await queue(db, rfp["id"]) == [escalations.CLASSIFICATION_UNKNOWN]
    assert await bids.autonomy_blocker(rfp["id"], db=db)
    with pytest.raises(Conflict):
        await bids.set_autodrive(rfp["id"], True, db=db)


async def test_an_unreadable_robots_file_blocks_and_a_missing_one_does_not(db: Database):
    rfp = (await ingest(db, [nrc_direct(NPP["url"])]))["cb-197-36066706"]
    server_error = host_with(NPP, robots=None)
    server_error.serve_text(ROBOTS_URL, "", status=503)
    with platform_scope():  # forcing a shared tender to be read again is the platform's decision
        r = await prepare(db, rfp["id"], server_error, force=True)
    doc = await db.fetch_one("SELECT * FROM tender_documents WHERE rfp_id = %s", (rfp["id"],))
    assert doc["status"] == "blocked" and "robots.txt could not be read" in doc["reason"]
    assert r.status == "done" and server_error.count(NPP["url"]) == 0

    missing = host_with(NPP, robots=None)  # a 404 for robots.txt means: no restrictions
    await prepare(db, rfp["id"], missing)
    doc = await db.fetch_one("SELECT * FROM tender_documents WHERE rfp_id = %s", (rfp["id"],))
    assert doc["status"] == "parsed" and missing.count(NPP["url"]) == 1


async def test_a_document_on_a_third_party_host_is_never_requested(db: Database):
    url = "https://discovery.ariba.com/rfx/1/doc.pdf"
    rfp = (await ingest(db, [nrc_direct(url)]))["cb-197-36066706"]
    host = host_with(robots="")
    await prepare(db, rfp["id"], host)
    doc = await db.fetch_one("SELECT * FROM tender_documents WHERE rfp_id = %s", (rfp["id"],))
    assert doc["status"] == "external" and "third party" in doc["reason"]
    assert host.requests == [], "not even robots.txt: the host is not one we ever talk to"


async def test_the_owner_override_fetches_stores_parses_and_is_audited(
    db: Database, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("DOCUMENT_FETCH_IGNORE_ROBOTS", "true")
    get_settings.cache_clear()
    rfp = (await ingest(db, [nrc_direct(NPP["url"])]))["cb-197-36066706"]
    host = host_with(NPP, robots=REAL_ROBOTS)

    await prepare(db, rfp["id"], host)

    doc = await db.fetch_one("SELECT * FROM tender_documents WHERE rfp_id = %s", (rfp["id"],))
    assert doc["status"] == "parsed" and doc["sha256"] == NPP["sha256"]
    assert storage.get(doc["storage_key"], shared=True) == doc_bytes(
        NPP
    )  # the original, byte for byte
    assert doc["page_count"] == 1 and doc["parse_method"] == "pdf_text" and doc["language"] == "en"
    # reading a shared tender is platform work: it is on the PLATFORM's trail
    with platform_scope():
        events = await db.fetch_all(
            "SELECT detail FROM platform_audit_log WHERE event_type = 'document' ORDER BY seq"
        )
    details = [e["detail"].get("event") for e in events]
    assert "fetched_despite_robots_txt" in details and "fetched" in details


# ================================================================================ the open path


async def test_a_direct_tender_with_every_document_read_is_eligible_and_only_then(db: Database):
    rfp = (await ingest(db, [nrc_direct(NPP["url"], DOCX["url"])]))["cb-197-36066706"]
    host = host_with(NPP, DOCX)
    r = await prepare(db, rfp["id"], host)

    assert r.status == "done" and r.label == DIRECT and r.eligible and r.queue_kind is None
    cls = await current(db, rfp["id"])
    assert cls["label"] == DIRECT and cls["autonomous_eligible"] and cls["blockers"] == []
    assert cls["documents_complete"] and cls["language"] in ("en", "bilingual")
    assert cls["evidence"][0]["emails"] == [
        "nrc.bidreceiving-receptiondessoumissions.cnrc@nrc-cnrc.gc.ca"
    ]
    assert "Bid Receiving Unit" in cls["evidence"][0]["quote"]
    assert await queue(db, rfp["id"]) == []

    # now, and only now, the bid may be driven unattended
    assert await bids.autonomy_blocker(rfp["id"], db=db) is None
    await bids.set_autodrive(rfp["id"], True, db=db)
    job_id = await driver.continue_driving(rfp["id"], db=db)
    assert job_id is not None


async def test_a_real_document_that_mentions_another_way_to_submit_closes_the_path(db: Database):
    # The attached document is a real Transport Canada RFP that talks about electronic submission
    # and delivery; next to an NRC notice that says "email the Bid Receiving Unit" the two disagree,
    # so a person reads them. (More documents can only add doubt, never remove it.)
    rfp = (await ingest(db, [nrc_direct(NPP["url"], RFP["url"])]))["cb-197-36066706"]
    await prepare(db, rfp["id"], host_with(NPP, RFP))
    cls = await current(db, rfp["id"])
    assert cls["label"] == UNKNOWN and cls["documents_complete"] and not cls["autonomous_eligible"]
    assert cls["conflicts"] and any(e["label"] == DIRECT for e in cls["evidence"])


async def test_preparing_twice_changes_nothing_and_asks_the_host_for_nothing_more(db: Database):
    rfp = (await ingest(db, [nrc_direct(NPP["url"])]))["cb-197-36066706"]
    host = host_with(NPP)
    await prepare(db, rfp["id"], host)
    first = await current(db, rfp["id"])
    again = await prepare(db, rfp["id"], host)

    assert again.status == "done" and again.classification_id == str(first["id"])
    assert (
        await db.fetch_val("SELECT count(*) FROM classifications WHERE rfp_id = %s", (rfp["id"],))
        == 1
    )
    assert (
        await db.fetch_val("SELECT count(*) FROM tender_documents WHERE rfp_id = %s", (rfp["id"],))
        == 1
    )
    assert host.count(NPP["url"]) == 1, "a document already read is not fetched again"


@pytest.mark.parametrize(
    ("what", "change", "kind", "blocker"),
    [
        (
            "no document is listed at all",
            {"attachments": ""},
            escalations.CLASSIFICATION_UNKNOWN,
            "no documents",
        ),
        (
            "a listed document cannot be fetched",
            {"attachments": "https://canadabuys.canada.ca/documents/pub/att/gone.pdf"},
            escalations.CLASSIFICATION_UNKNOWN,
            "not read",
        ),
        (
            "an ordinary RFP is only an information request",
            {"notice_type": "Request for Information"},
            escalations.NOT_AUTONOMOUS,
            "not an ordinary request for proposal",
        ),
        (
            "the notice states no type",
            {"notice_type": ""},
            escalations.NOT_AUTONOMOUS,
            "states no type",
        ),
    ],
)
async def test_every_way_the_path_stays_closed_leaves_a_queue_item(
    db: Database, what: str, change: dict[str, str], kind: str, blocker: str
):
    docs = [] if "attachments" in change else [NPP]
    row = nrc_direct(*[d["url"] for d in docs], **change)
    rfp = (await ingest(db, [row]))["cb-197-36066706"]
    r = await prepare(db, rfp["id"], host_with(*docs))

    cls = await current(db, rfp["id"])
    assert r.status == "done" and not cls["autonomous_eligible"], what
    assert blocker in " ".join(cls["blockers"]) or blocker in cls["rationale"], (
        what,
        cls["blockers"],
    )
    assert await queue(db, rfp["id"]) == [kind], what
    assert await bids.autonomy_blocker(rfp["id"], db=db)


async def test_a_listed_document_that_will_not_parse_is_never_silently_skipped(db: Database):
    legacy = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 600
    url = "https://canadabuys.canada.ca/documents/pub/att/old_form.doc"
    rfp = (await ingest(db, [nrc_direct(NPP["url"], url)]))["cb-197-36066706"]
    host = host_with(NPP)
    host.serve_bytes(url, legacy)
    await prepare(db, rfp["id"], host)

    docs = {
        d["name"]: d
        for d in await db.fetch_all(
            "SELECT * FROM tender_documents WHERE rfp_id = %s", (rfp["id"],)
        )
    }
    assert (
        docs["old_form.doc"]["status"] == "unsupported" and ".doc" in docs["old_form.doc"]["reason"]
    )
    assert docs["old_form.doc"]["storage_key"], "the original is still kept for the person"
    done = await completeness(db, await cls_service.load_rfp(db, rfp["id"]))
    assert not done.complete and "old_form.doc" in done.note
    assert not (await current(db, rfp["id"]))["autonomous_eligible"]


async def test_a_zip_is_opened_and_every_member_must_be_read_too(db: Database):
    zip_doc = next(d for d in MANIFEST["documents"] if d["url"].endswith(".zip"))
    rfp = (await ingest(db, [nrc_direct(NPP["url"], zip_doc["url"])]))["cb-197-36066706"]
    await prepare(db, rfp["id"], host_with(NPP, zip_doc))
    rows = await db.fetch_all(
        "SELECT * FROM tender_documents WHERE rfp_id = %s ORDER BY created_at", (rfp["id"],)
    )
    archive = next(r for r in rows if r["detected_type"] == "zip")
    member = next(r for r in rows if r["parent_id"] == archive["id"])
    assert (
        member["origin"] == "archive"
        and member["status"] == "parsed"
        and member["detected_type"] == "docx"
    )
    assert (await current(db, rfp["id"]))["autonomous_eligible"]

    # a member that cannot be read keeps the whole tender closed
    await shared_execute(
        db,
        "UPDATE tender_documents SET status = 'failed', reason = 'x' WHERE id = %s",
        (member["id"],),
    )
    again = await completeness(db, await cls_service.load_rfp(db, rfp["id"]))
    assert not again.complete and again.problems[0]["name"] == member["name"]


async def test_the_feeds_dropped_attachment_entries_count_as_missing_documents(db: Database):
    rfp = (await ingest(db, [nrc_direct(NPP["url"])]))["cb-197-36066706"]
    await shared_execute(
        db,
        "UPDATE rfps SET feed = feed || '{\"dropped_attachment_entries\": 2}'::jsonb WHERE id = %s",
        (rfp["id"],),
    )
    await prepare(db, rfp["id"], host_with(NPP))
    cls = await current(db, rfp["id"])
    assert not cls["documents_complete"] and not cls["autonomous_eligible"]


async def test_a_french_only_tender_goes_to_the_human_queue(db: Database):
    row = nrc_direct("", description="")
    row["tenderDescription-descriptionAppelOffres-fra"] = (
        "Les soumissions doivent être envoyées par courriel à l'adresse suivante : "
        "soumissions@exemple.gc.ca. Le soumissionnaire doit présenter la proposition et le contrat "
        "sera attribué à l'offre qui répond aux exigences obligatoires de la demande."
    )
    rfp = (await ingest(db, [row]))["cb-197-36066706"]
    french = (
        "Instructions aux soumissionnaires. Le soumissionnaire doit présenter sa proposition à "
        "l'autorité contractante, et le contrat sera attribué à la soumission qui répond à toutes les "
        "exigences obligatoires de la demande de propositions."
    ).encode()
    await add_upload(db, rfp["id"], french, "instructions.txt", uploaded_by="ray@example.test")
    await prepare(db, rfp["id"], host_with())

    cls = await current(db, rfp["id"])
    assert cls["label"] == DIRECT and cls["language"] == "fr"
    assert not cls["autonomous_eligible"] and "French only" in " ".join(cls["blockers"])
    assert await queue(db, rfp["id"]) == [escalations.FRENCH_ONLY]


async def test_the_system_never_drafts_in_french_only_gate_does_not_hide_an_english_description(
    db: Database,
):
    # A bilingual notice (both descriptions) is not French-only.
    rfp = (await ingest(db, [nrc_direct(NPP["url"])]))["cb-197-36066706"]
    await prepare(db, rfp["id"], host_with(NPP))
    assert (await current(db, rfp["id"]))["language"] in ("en", "bilingual")


# ================================================================================ third parties


@pytest.mark.parametrize(
    ("reference", "label", "rule"),
    [
        ("WS5551293086-Doc5915300074", ARIBA, "notice_url"),
        ("MX-243100787103", OTHER, "notice_url"),
        ("cb-936-44023845", CONNECT_BRU, "epost_connect"),
    ],
)
async def test_a_third_party_tender_is_classified_quoted_and_handed_to_a_person(
    db: Database, reference: str, label: str, rule: str
):
    rfp = (await ingest(db, [real_row(reference)]))[reference]
    host = host_with()
    r = await prepare(db, rfp["id"], host)

    cls = await current(db, rfp["id"])
    assert r.label == label == cls["label"] and not cls["autonomous_eligible"]
    assert cls["evidence"] and cls["evidence"][0]["quote"], "a label always carries its quotation"
    assert await queue(db, rfp["id"]) == [escalations.THIRD_PARTY_SUBMISSION]
    item = (await escalations.list_escalations(db=db))[0]
    assert label in item["reason"] and "person" in item["reason"]
    assert not any("ariba.com" in str(rq.url) or "merx.com" in str(rq.url) for rq in host.requests)


async def test_the_handoff_package_has_what_a_person_needs_to_submit(db: Database):
    from govbid.classification import handoff

    rfp = (await ingest(db, [real_row("cb-936-44023845", attachments=NPP["url"])]))[
        "cb-936-44023845"
    ]
    await prepare(db, rfp["id"], host_with(NPP))
    pkg = await handoff.build(db, rfp["id"])

    assert pkg["classification"]["label"] == CONNECT_BRU and pkg["classification"]["evidence"]
    assert pkg["tender"]["title"] and pkg["tender"]["hours_to_close"] > 0
    assert pkg["tender"]["contact"]["email"]
    assert any("Connect" in step for step in pkg["how_to_submit"])
    assert any("never signs in" in step for step in pkg["how_to_submit"])
    doc = pkg["documents"][0]
    assert doc["status"] == "parsed" and doc["download"] == f"/api/documents/{doc['id']}/download"
    assert [q["kind"] for q in pkg["queue"] if q["open"]] == [escalations.THIRD_PARTY_SUBMISSION]
    text = handoff.render_markdown(pkg)
    assert (
        "# Hand-off:" in text and "epost Connect" in text and "Why the system will not bid" in text
    )


# ================================================================================ change and queue


async def test_an_amendment_makes_the_classification_stale_and_closes_the_path(db: Database):
    row = nrc_direct(NPP["url"])
    rfp = (await ingest(db, [row]))["cb-197-36066706"]
    await prepare(db, rfp["id"], host_with(NPP))
    await bids.set_autodrive(rfp["id"], True, db=db)
    assert await driver.continue_driving(rfp["id"], db=db)

    amended = edited(
        row,
        amendment="1",
        description="Amended: bids now go through MERX only. "
        + row["tenderDescription-descriptionAppelOffres-eng"],
    )
    await ingest(db, [amended])

    assert "changed since it was classified" in (
        await bids.autonomy_blocker(rfp["id"], db=db) or ""
    )
    await db.execute(
        "UPDATE jobs SET status = 'succeeded', finished_at = now() WHERE rfp_id = %s", (rfp["id"],)
    )
    assert await driver.continue_driving(rfp["id"], db=db) is None
    assert await driver.sweep(db=db) == []
    assert str(rfp["id"]) in await due(10, db=db)

    r = await prepare(db, rfp["id"], host_with(NPP))  # prepared again on the amended notice
    assert r.label == UNKNOWN  # the amended text names MERX and the NRC email: a conflict
    assert await queue(db, rfp["id"], open_only=False) != []
    assert not (await current(db, rfp["id"]))["autonomous_eligible"]


async def test_the_system_closes_its_own_queue_item_when_the_reason_goes_away_and_only_its_own(
    db: Database,
):
    rfp = (
        await ingest(db, [nrc_direct("https://canadabuys.canada.ca/documents/pub/att/gone.pdf")])
    )["cb-197-36066706"]
    host = host_with()
    await prepare(db, rfp["id"], host)
    assert await queue(db, rfp["id"]) == [escalations.CLASSIFICATION_UNKNOWN]
    async with db.transaction() as conn:
        await escalations.raise_escalation(
            conn,
            rfp_id=rfp["id"],
            kind="tender_amended",
            reason="a person's own flag",
            raised_by="ray",
        )

    # a person supplies the document the system could not fetch
    gone = (await db.fetch_one("SELECT id FROM tender_documents WHERE rfp_id = %s", (rfp["id"],)))[
        "id"
    ]
    await add_upload(
        db, rfp["id"], doc_bytes(NPP), "npp.pdf", replaces=gone, uploaded_by="ray@example.test"
    )
    r = await prepare(db, rfp["id"], host)

    assert r.label == DIRECT and r.eligible
    assert await queue(db, rfp["id"]) == ["tender_amended"], "only the system's own item was closed"
    closed = await db.fetch_one(
        "SELECT * FROM escalations WHERE rfp_id = %s AND kind = %s",
        (rfp["id"], escalations.CLASSIFICATION_UNKNOWN),
    )
    assert (
        closed["resolved_by"] == "system:prepare" and "Closed automatically" in closed["resolution"]
    )


async def test_a_tender_that_stops_being_eligible_stops_being_driven(db: Database):
    rfp = (await ingest(db, [nrc_direct(NPP["url"])]))["cb-197-36066706"]
    host = host_with(NPP)
    await prepare(db, rfp["id"], host)
    await bids.set_autodrive(rfp["id"], True, db=db)
    # the document disappears from the notice's list (the feed amended it away): nothing to read
    await shared_execute(db, "UPDATE rfps SET attachment_urls = '{}' WHERE id = %s", (rfp["id"],))
    await prepare(db, rfp["id"], host)
    state = await bids.get_stage_state(rfp["id"], db=db)
    assert state["autodrive"] is False
    decisions = await audit.list_events(event_type="decision", rfp_id=rfp["id"], db=db)
    assert any(e["subject"] == "autodrive" and e["detail"]["enabled"] is False for e in decisions)


# ================================================================================ a person decides


async def test_a_person_can_classify_with_a_reason_and_it_stands_until_the_facts_change(
    db: Database,
):
    rfp = (await ingest(db, [real_row("cb-485-47484340")]))["cb-485-47484340"]
    host = host_with()
    await prepare(db, rfp["id"], host)
    assert (await current(db, rfp["id"]))["label"] == UNKNOWN

    with pytest.raises(ValueError, match="needs a reason"):
        await cls_service.human_classification(
            db, rfp["id"], ARIBA, "  ", decided_by="ray@example.test"
        )
    with pytest.raises(ValueError, match="label must be"):
        await cls_service.human_classification(db, rfp["id"], "EMAIL", "x", decided_by="ray")

    row = await cls_service.human_classification(
        db,
        rfp["id"],
        OTHER,
        "The solicitation document says bids go by courier.",
        decided_by="ray@example.test",
    )
    assert row["label"] == OTHER and row["method"] == "human" and not row["autonomous_eligible"]
    assert row["evidence"][0]["quote"].startswith("The solicitation document")
    await prepare(db, rfp["id"], host)  # same facts: the rules do not overrule a person
    assert (await current(db, rfp["id"]))["id"] == row["id"]


async def test_a_person_calling_it_direct_still_cannot_open_the_path_past_a_blocker(db: Database):
    rfp = (await ingest(db, [real_row("cb-485-47484340")]))[
        "cb-485-47484340"
    ]  # no documents listed
    await prepare(db, rfp["id"], host_with())
    row = await cls_service.human_classification(
        db,
        rfp["id"],
        DIRECT,
        "I read the solicitation: bids by email.",
        decided_by="ray@example.test",
    )
    assert row["label"] == DIRECT and not row["autonomous_eligible"]
    assert any("documents" in b for b in row["blockers"])
    with pytest.raises(Conflict):
        await bids.set_autodrive(rfp["id"], True, db=db)


# ================================================================================ the database itself


async def classification_insert(db: Database, rfp_id: Any, **over: Any) -> None:
    values: dict[str, Any] = {
        "label": "DIRECT",
        "evidence": '[{"label": "DIRECT"}]',
        "documents_complete": True,
        "autonomous_eligible": True,
        "blockers": "[]",
        "method": "rules",
        "rationale": "x",
    }
    values.update(over)
    await db.execute(
        """
        INSERT INTO classifications (rfp_id, content_hash, docs_digest, label, method, rationale,
            evidence, blockers, documents_complete, autonomous_eligible, decided_by)
        VALUES (%s, NULL, 'd', %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, 'test')
        """,
        (
            rfp_id, values["label"], values["method"], values["rationale"], values["evidence"],
            values["blockers"], values["documents_complete"], values["autonomous_eligible"],
        ),
    )  # fmt: skip


@pytest.mark.parametrize(
    "over",
    [
        {"label": "ARIBA"},  # only DIRECT may be eligible
        {"label": "UNKNOWN"},
        {"documents_complete": False},  # ... with every document read
        {"blockers": '["something"]'},  # ... and nothing in the way
        {
            "label": "ARIBA",
            "autonomous_eligible": False,
            "evidence": "[]",
        },  # a class needs evidence
        {
            "method": "human",
            "rationale": "   ",
            "autonomous_eligible": False,
        },  # a person gives a reason
    ],
)
async def test_the_database_refuses_a_classification_that_breaks_the_rules(
    db: Database, over: dict[str, Any]
):
    bid = await make_bid(db)
    with pytest.raises(psycopg.errors.CheckViolation):
        await classification_insert(db, bid["id"], **over)


async def test_classifications_are_append_only(db: Database):
    bid = await make_bid(db)
    await classification_insert(db, bid["id"])
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        await db.execute(
            "UPDATE classifications SET label = 'ARIBA' WHERE rfp_id = %s", (bid["id"],)
        )


async def test_the_database_refuses_autodrive_without_a_current_eligible_classification(
    db: Database,
):
    bid = await make_bid(db)
    with pytest.raises(psycopg.errors.CheckViolation, match="autodrive needs"):
        await db.execute("UPDATE bid_state SET autodrive = true WHERE rfp_id = %s", (bid["id"],))
    await classification_insert(db, bid["id"])
    await db.execute("UPDATE bid_state SET autodrive = true WHERE rfp_id = %s", (bid["id"],))
    await db.execute("UPDATE bid_state SET autodrive = false WHERE rfp_id = %s", (bid["id"],))

    # a classification decided on another version of the tender does not count
    await db.execute("UPDATE rfps SET content_hash = 'new-version' WHERE id = %s", (bid["id"],))
    with pytest.raises(psycopg.errors.CheckViolation):
        await db.execute("UPDATE bid_state SET autodrive = true WHERE rfp_id = %s", (bid["id"],))


# ================================================================================ selection and failure


async def test_due_lists_what_needs_preparing_soonest_first_and_skips_what_cannot_be_bid_on(
    db: Database,
):
    soon = real_row("cb-197-36066706", closing="2034-01-01T14:00:00")
    later = real_row("cb-118-33676955", closing="2036-01-01T14:00:00")
    construction = real_row("cb-119-68580445")
    construction["procurementCategory-categorieApprovisionnement"] = "*CNST"
    closed = real_row("cb-194-78592691", closing="2020-01-01T14:00:00")
    out = await ingest(db, [later, soon, construction, closed])
    ids = await due(10, db=db)
    assert ids == [str(out["cb-197-36066706"]["id"]), str(out["cb-118-33676955"]["id"])]

    await prepare(db, out["cb-197-36066706"]["id"], host_with())
    assert await due(10, db=db) == [str(out["cb-118-33676955"]["id"])]


async def test_a_failing_preparation_is_recorded_retried_and_then_escalated(
    db: Database, monkeypatch: pytest.MonkeyPatch
):
    rfp = (await ingest(db, [nrc_direct(NPP["url"])]))["cb-197-36066706"]

    async def boom(*a: Any, **k: Any) -> Any:
        raise RuntimeError("the parser fell over")

    monkeypatch.setattr("govbid.documents.prepare.classify", boom)
    for n in range(1, MAX_ATTEMPTS + 1):
        r = await prepare(db, rfp["id"], host_with(NPP))
        assert r.status == "failed" and "the parser fell over" in r.note
        prep = await db.fetch_one(
            "SELECT * FROM tender_preparations WHERE rfp_id = %s", (rfp["id"],)
        )
        assert prep["status"] == "failed" and prep["attempts"] == n
        assert (await queue(db, rfp["id"])) == (
            [] if n < MAX_ATTEMPTS else [escalations.PREPARATION_FAILED]
        )


async def test_two_preparations_of_one_tender_do_not_run_at_once(db: Database):
    rfp = (await ingest(db, [nrc_direct(NPP["url"])]))["cb-197-36066706"]
    await shared_execute(
        db, "INSERT INTO tender_preparations (rfp_id, status) VALUES (%s, 'running')", (rfp["id"],)
    )
    r = await prepare(db, rfp["id"], host_with(NPP))
    assert r.status == "busy"
    await shared_execute(
        db,
        "UPDATE tender_preparations SET updated_at = now() - interval '2 hours' WHERE rfp_id = %s",
        (rfp["id"],),
    )
    assert (
        await prepare(db, rfp["id"], host_with(NPP))
    ).status == "done"  # a stale claim is taken over


async def test_a_tender_outside_scope_is_not_prepared(db: Database):
    row = real_row("cb-197-36066706")
    row["procurementCategory-categorieApprovisionnement"] = "*CNST"
    rfp = (await ingest(db, [row]))["cb-197-36066706"]
    r = await prepare(db, rfp["id"], host_with(NPP))
    assert r.status == "skipped" and "scope" in r.note
    assert await db.fetch_val("SELECT count(*) FROM classifications") == 0


async def test_nested_archives_share_one_member_budget(
    db: Database, monkeypatch: pytest.MonkeyPatch
):
    import io
    import zipfile

    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w") as z:
        z.writestr("a.txt", "first file in the inner archive, plain text " * 3)
        z.writestr("b.txt", "second file in the inner archive, plain text " * 3)
    outer = io.BytesIO()
    with zipfile.ZipFile(outer, "w") as z:
        z.writestr("inner.zip", inner.getvalue())
    # each archive on its own is within the limit of 2 files; the tree (inner.zip + a + b) is not
    monkeypatch.setenv("DOCUMENT_MAX_ARCHIVE_MEMBERS", "2")
    get_settings.cache_clear()
    bid = await make_bid(db)
    await add_upload(db, bid["id"], outer.getvalue(), "outer.zip", uploaded_by="ray@example.test")

    rows = await db.fetch_all(
        "SELECT name, status, reason FROM tender_documents WHERE rfp_id = %s", (bid["id"],)
    )
    by_name = {r["name"]: r for r in rows}
    assert by_name["a.txt"]["status"] == "parsed"
    assert (
        by_name["b.txt"]["status"] == "failed" and "over the member" in by_name["b.txt"]["reason"]
    )
    done = await completeness(db, await cls_service.load_rfp(db, bid["id"]))
    assert not done.complete
