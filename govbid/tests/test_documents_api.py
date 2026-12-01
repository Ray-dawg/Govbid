"""The documents / classification / hand-off API, the scheduler job and the command line.

Everything is behind the session; documents are only ever served as inert downloads; and nothing in
the scheduler or CLI test can reach the real network (the suite has a guard) or use a real host.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from typing import Any

import httpx
import pytest

from govbid.api import routes_documents as routes
from govbid.config import get_settings
from govbid.db import Database
from govbid.db.scope import platform_scope
from govbid.orchestrator import driver, scheduler
from govbid.repo import bids, escalations

from .conftest import make_bid, shared_execute
from .test_prepare import (
    NPP,
    current,
    doc_bytes,
    host_with,
    ingest,
    nrc_direct,
    prepare,
    real_row,
)


async def wait_for_preparation(db: Database, rfp_id: Any, timeout: float = 30.0) -> dict[str, Any]:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        row = await db.fetch_one(
            "SELECT * FROM tender_preparations WHERE rfp_id = %s AND status <> 'running'", (rfp_id,)
        )
        if row:
            return row
        await asyncio.sleep(0.1)
    raise AssertionError("the preparation did not finish")


@pytest.fixture
async def prepared(db: Database):
    """A real notice with one recorded real document, prepared (and so classified)."""
    rfp = (await ingest(db, [nrc_direct(NPP["url"])]))["cb-197-36066706"]
    await prepare(db, rfp["id"], host_with(NPP))
    return rfp


# ======================================================================================= access

PATHS = [
    ("get", "/api/bids/{id}/documents"),
    ("get", "/api/bids/{id}/preparation"),
    ("post", "/api/bids/{id}/prepare"),
    ("post", "/api/bids/{id}/documents"),
    ("get", "/api/bids/{id}/classification"),
    ("post", "/api/bids/{id}/classification"),
    ("get", "/api/bids/{id}/handoff"),
    ("get", "/api/documents/{id}"),
    ("get", "/api/documents/{id}/download"),
]


async def test_every_new_route_is_closed_to_anonymous_callers(
    anon_client: httpx.AsyncClient, db: Database
):
    bid = await make_bid(db)
    for method, path in PATHS:
        r = await getattr(anon_client, method)(path.format(id=bid["id"]))
        assert r.status_code == 401, (method, path, r.status_code)


async def test_bad_ids_are_404_never_500(client: httpx.AsyncClient):
    for method, path in PATHS:
        r = await getattr(client, method)(path.format(id="not-an-id"))
        assert r.status_code in (404, 422), (method, path, r.status_code)
        r = await getattr(client, method)(path.format(id="00000000-0000-0000-0000-000000000000"))
        assert r.status_code in (404, 422), (method, path, r.status_code)


# ======================================================================================= documents


async def test_documents_are_listed_and_the_original_downloads_as_an_inert_file(
    client: httpx.AsyncClient, prepared: dict[str, Any]
):
    listing = (await client.get(f"/api/bids/{prepared['id']}/documents")).json()
    assert listing["count"] == 1
    doc = listing["documents"][0]
    assert doc["status"] == "parsed" and doc["sha256"] == NPP["sha256"] and doc["stored"]
    assert "text" not in doc

    detail = (await client.get(f"/api/documents/{doc['id']}", params={"text": True})).json()
    assert "Notice of Proposed Procurement" in detail["text"] or len(detail["text"]) > 100

    r = await client.get(f"/api/documents/{doc['id']}/download")
    assert r.status_code == 200 and r.content == doc_bytes(NPP)
    assert r.headers["content-type"] == "application/octet-stream"
    assert r.headers["content-disposition"].startswith("attachment;")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-security-policy"] == "sandbox"


async def test_a_blocked_document_has_no_download(client: httpx.AsyncClient, db: Database):
    rfp = (await ingest(db, [nrc_direct(NPP["url"])]))["cb-197-36066706"]
    from .test_prepare import REAL_ROBOTS

    await prepare(db, rfp["id"], host_with(NPP, robots=REAL_ROBOTS))
    doc = (await client.get(f"/api/bids/{rfp['id']}/documents")).json()["documents"][0]
    assert doc["status"] == "blocked" and not doc["stored"]
    assert (await client.get(f"/api/documents/{doc['id']}/download")).status_code == 404


async def test_an_upload_stands_in_for_a_blocked_document_and_prepares_the_bid_again(
    client: httpx.AsyncClient, db: Database, monkeypatch: pytest.MonkeyPatch
):
    from .test_prepare import REAL_ROBOTS

    rfp = (await ingest(db, [nrc_direct(NPP["url"])]))["cb-197-36066706"]
    host = host_with(NPP, robots=REAL_ROBOTS)
    monkeypatch.setattr(routes, "make_fetcher", lambda: host.document_fetcher())
    await prepare(db, rfp["id"], host)
    blocked = (await client.get(f"/api/bids/{rfp['id']}/documents")).json()["documents"][0]
    assert not (await current(db, rfp["id"]))["autonomous_eligible"]

    # the person downloads it themselves and uploads it, saying which document it replaces
    r = await client.post(
        f"/api/bids/{rfp['id']}/documents",
        files={"file": ("../../npp.pdf", doc_bytes(NPP), "application/pdf")},
        data={"replaces": blocked["id"]},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["label"] == "DIRECT" and body["eligible"] is True
    docs = (await client.get(f"/api/bids/{rfp['id']}/documents")).json()["documents"]
    upload = next(d for d in docs if d["origin"] == "upload")
    assert upload["name"] == "npp.pdf", "a file name is a label, never a path"
    assert next(d for d in docs if d["id"] == blocked["id"])["resolved_by"] == upload["id"]
    assert await bids.autonomy_blocker(rfp["id"], db=db) is None
    assert host.count(NPP["url"]) == 0, "nothing was downloaded: the person supplied the document"


async def test_uploads_are_bounded_and_validated(
    client: httpx.AsyncClient, db: Database, monkeypatch: pytest.MonkeyPatch
):
    bid = await make_bid(db)
    path = f"/api/bids/{bid['id']}/documents"
    assert (
        await client.post(path, files={"file": ("e.txt", b"", "text/plain")})
    ).status_code == 422
    assert (
        await client.post(
            path, files={"file": ("a.txt", b"x" * 10, "text/plain")}, data={"replaces": "nope"}
        )
    ).status_code == 422
    monkeypatch.setenv("DOCUMENT_MAX_BYTES", "1024")
    get_settings.cache_clear()
    assert (
        await client.post(path, files={"file": ("big.txt", b"x" * 2000, "text/plain")})
    ).status_code == 413


# ======================================================================================= preparation


async def test_preparing_runs_in_the_background_and_reports(
    client: httpx.AsyncClient, db: Database, monkeypatch: pytest.MonkeyPatch
):
    rfp = (await ingest(db, [nrc_direct(NPP["url"])]))["cb-197-36066706"]
    monkeypatch.setattr(routes, "make_fetcher", lambda: host_with(NPP).document_fetcher())

    r = await client.post(f"/api/bids/{rfp['id']}/prepare", json={})
    assert r.status_code == 202 and r.json()["started"] is True
    prep = await wait_for_preparation(db, rfp["id"])
    assert prep["status"] == "done" and prep["documents_complete"] is True
    shown = (await client.get(f"/api/bids/{rfp['id']}/preparation")).json()["preparation"]
    assert shown["status"] == "done" and shown["classification_id"]

    await shared_execute(
        db,
        "UPDATE tender_preparations SET status = 'running', updated_at = now() WHERE rfp_id = %s",
        (rfp["id"],),
    )
    assert (await client.post(f"/api/bids/{rfp['id']}/prepare")).status_code == 409
    assert (
        await client.post(f"/api/bids/{rfp['id']}/prepare", json={"surprise": 1})
    ).status_code == 422


# ======================================================================================= classification


async def test_classification_history_and_a_persons_decision(
    client: httpx.AsyncClient, prepared: dict[str, Any]
):
    rid = prepared["id"]
    shown = (await client.get(f"/api/bids/{rid}/classification")).json()
    assert shown["current"]["label"] == "DIRECT" and shown["current"]["autonomous_eligible"] is True
    assert shown["current"]["evidence"][0]["quote"]

    path = f"/api/bids/{rid}/classification"
    assert (
        await client.post(path, json={"label": "EMAIL", "reason": "because"})
    ).status_code == 422
    assert (await client.post(path, json={"label": "ARIBA", "reason": "x"})).status_code == 422
    assert (
        await client.post(path, json={"label": "ARIBA", "reason": "ok", "extra": 1})
    ).status_code == 422

    r = await client.post(
        path, json={"label": "ARIBA", "reason": "The solicitation says Ariba only."}
    )
    assert (
        r.status_code == 201
        and r.json()["label"] == "ARIBA"
        and r.json()["autonomous_eligible"] is False
    )
    after = (await client.get(path)).json()
    assert after["current"]["method"] == "human" and len(after["history"]) == 2
    assert after["current"]["decided_by"] == "operator@example.test"


async def test_turning_autodrive_on_is_refused_for_a_tender_that_is_not_eligible(
    client: httpx.AsyncClient, db: Database, prepared: dict[str, Any]
):
    rid = prepared["id"]
    assert (
        await client.put(f"/api/bids/{rid}/autodrive", json={"enabled": True})
    ).status_code == 200
    await client.put(f"/api/bids/{rid}/autodrive", json={"enabled": False})
    await client.post(
        f"/api/bids/{rid}/classification", json={"label": "OTHER", "reason": "It is by courier."}
    )
    # the human-queue item the decision opened stops it first ...
    r = await client.put(f"/api/bids/{rid}/autodrive", json={"enabled": True})
    assert r.status_code == 409 and "open escalation" in r.json()["detail"]
    # ... and with that item closed, the classification itself still does
    for item in await escalations.list_escalations(db=db):
        await escalations.resolve(
            item["id"], resolved_by="ray@example.test", resolution="seen", db=db
        )
    r = await client.put(f"/api/bids/{rid}/autodrive", json={"enabled": True})
    assert r.status_code == 409 and "not open to the autonomous path" in r.json()["detail"]
    assert (await bids.get_stage_state(rid, db=db))["autodrive"] is False


# ======================================================================================= hand-off


async def test_the_handoff_package_is_served_as_json_and_as_markdown(
    client: httpx.AsyncClient, db: Database
):
    rfp = (await ingest(db, [real_row("cb-936-44023845", attachments=NPP["url"])]))[
        "cb-936-44023845"
    ]
    await prepare(db, rfp["id"], host_with(NPP))
    pkg = (await client.get(f"/api/bids/{rfp['id']}/handoff")).json()
    assert pkg["classification"]["label"] == "CONNECT_BRU" and pkg["documents"]
    md = await client.get(f"/api/bids/{rfp['id']}/handoff", params={"format": "markdown"})
    assert md.headers["content-type"].startswith("text/markdown")
    assert md.text.startswith("# Hand-off:") and "Connect" in md.text
    assert (
        await client.get(f"/api/bids/{rfp['id']}/handoff", params={"format": "pdf"})
    ).status_code == 422


async def test_a_tender_not_prepared_yet_has_an_honest_handoff(
    client: httpx.AsyncClient, db: Database
):
    bid = await make_bid(db)
    pkg = (await client.get(f"/api/bids/{bid['id']}/handoff")).json()
    assert pkg["classification"] is None and pkg["documents"] == []
    md = (await client.get(f"/api/bids/{bid['id']}/handoff", params={"format": "markdown"})).text
    assert "prepare the tender first" in md


# ======================================================================================= scheduler / CLI


def test_the_prepare_job_is_registered_only_when_switched_on(monkeypatch: pytest.MonkeyPatch):
    scheduler._scheduler = None
    assert "prepare_tenders" not in {j.id for j in scheduler.setup_scheduler().get_jobs()}
    monkeypatch.setenv("PREPARE_ENABLED", "true")
    monkeypatch.setenv("PREPARE_INTERVAL_MINUTES", "20")
    get_settings.cache_clear()
    jobs = {j.id: j for j in scheduler.setup_scheduler().get_jobs()}
    assert jobs["prepare_tenders"].max_instances == 1
    assert jobs["prepare_tenders"].trigger.interval.total_seconds() == 20 * 60
    scheduler._scheduler = None


async def test_the_prepare_job_prepares_due_tenders_and_stops_for_the_kill_switch(
    db: Database, monkeypatch: pytest.MonkeyPatch
):
    rfp = (await ingest(db, [nrc_direct(NPP["url"])]))["cb-197-36066706"]
    host = host_with(NPP)
    monkeypatch.setattr("govbid.documents.fetch.DocumentFetcher", lambda: host.document_fetcher())

    async def platform_switch(on: bool) -> None:
        with platform_scope():  # reading shared tenders is the PLATFORM's work: its switch stops it
            await db.execute("UPDATE platform_controls SET kill_switch = %s", (on,))

    await platform_switch(True)
    await scheduler.prepare_tenders()
    assert host.requests == [] and await db.fetch_val("SELECT count(*) FROM classifications") == 0

    await platform_switch(False)
    await scheduler.prepare_tenders()
    assert (await current(db, rfp["id"]))["label"] == "DIRECT"


async def test_the_command_line_reports_and_prepares_without_touching_the_network(
    db: Database, db_dsn: str
):
    # a tender with no documents listed needs no download, so this never leaves the machine
    rfp = (await ingest(db, [nrc_direct()]))["cb-197-36066706"]
    env = {**os.environ, "DATABASE_URL": db_dsn, "APP_ENV": "test"}

    def run_sync(*args: str) -> tuple[int, str]:
        done = subprocess.run(  # noqa: S603 - our own interpreter and module
            [sys.executable, "-m", "govbid.documents", *args],
            capture_output=True, text=True, env=env, timeout=120, check=False,
        )  # fmt: skip
        return done.returncode, done.stdout + done.stderr

    async def run(*args: str) -> tuple[int, str]:
        return await asyncio.to_thread(run_sync, *args)

    code, out = await run("prepare", "--bid", str(rfp["id"]))
    # the command line is platform work: it reads the tender; no business's queue is its to fill
    assert code == 0 and "UNKNOWN" in out and "queue=-" in out, out
    from govbid.documents.prepare import settle_pending

    assert await settle_pending(db=db) == 1  # each business then settles its own queue
    items = await db.fetch_all("SELECT kind FROM escalations WHERE rfp_id = %s", (rfp["id"],))
    assert [i["kind"] for i in items] == ["classification_unknown"]
    code, out = await run("status")
    assert code == 0 and "UNKNOWN" in out and "due:" in out, out


# ======================================================================================= other paths in


async def test_an_uploaded_pdf_is_kept_read_and_classified_like_any_tender(
    client: httpx.AsyncClient, db: Database
):
    r = await client.post(
        "/api/bids/ingest", files={"file": ("npp.pdf", doc_bytes(NPP), "application/pdf")}
    )
    assert r.status_code in (200, 201), r.text
    rfp_id = r.json()["bid"]["id"]
    docs = (await client.get(f"/api/bids/{rfp_id}/documents")).json()["documents"]
    assert len(docs) == 1 and docs[0]["origin"] == "upload" and docs[0]["status"] == "parsed"
    assert docs[0]["sha256"] == NPP["sha256"]
    cls = (await client.get(f"/api/bids/{rfp_id}/classification")).json()["current"]
    assert cls["label"] == "UNKNOWN" and cls["autonomous_eligible"] is False
    items = [e["kind"] for e in await escalations.list_escalations(db=db)]
    assert items == ["classification_unknown"]


async def test_the_driver_re_checks_eligibility_every_time_even_with_autodrive_already_on(
    db: Database,
):
    rfp = (await ingest(db, [nrc_direct(NPP["url"])]))["cb-197-36066706"]
    await prepare(db, rfp["id"], host_with(NPP))
    await bids.set_autodrive(rfp["id"], True, db=db)
    assert await driver.continue_driving(rfp["id"], db=db)
    await db.execute(
        "UPDATE jobs SET status = 'succeeded', finished_at = now() WHERE rfp_id = %s", (rfp["id"],)
    )

    # the tender changes behind the system's back (no halt, autodrive still on): nothing may be queued
    await shared_execute(
        db, "UPDATE rfps SET content_hash = 'a-newer-version' WHERE id = %s", (rfp["id"],)
    )
    assert (await bids.get_stage_state(rfp["id"], db=db))["autodrive"] is True
    assert await driver.continue_driving(rfp["id"], db=db) is None
    assert await driver.sweep(db=db) == []
