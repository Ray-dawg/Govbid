"""Phase 10: a save of a draft section checks the version being edited, and a stale save is refused.

Two people, or a person and a drafting job, can have the same section open. Whoever saves second must not
silently throw away what the first wrote: the save names the version it was made against and the server says no
when that is not the current one. Agents get the same protection by a different route: a run may not overwrite
a section that someone else changed after the run began.
"""

from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest

from govbid.db import Database
from govbid.db.scope import current_tenant_id
from govbid.tools.catalog import CATALOG
from govbid.tools.framework import ToolExecutionError, ToolInputError, new_run_context, run_scope

from .conftest import make_bid

PLAIN = "Our approach is described here, with no claims about the company."


def url(bid, number="1") -> str:
    return f"/api/bids/{bid['id']}/sections/{number}"


async def put(
    client: httpx.AsyncClient, bid, version: int, content: str = PLAIN, number: str = "1"
):
    return await client.put(
        url(bid, number),
        json={"title": "Approach", "content": content, "expected_version": version},
    )


async def stored(db: Database, bid, number="1") -> dict:
    return await db.fetch_one(
        "SELECT content, version, agent_id FROM proposal_sections WHERE rfp_id = %s AND section_number = %s",
        (bid["id"], number),
    )


async def test_a_save_without_the_version_it_was_made_against_is_refused(
    client: httpx.AsyncClient, db: Database
):
    bid = await make_bid(db)
    r = await client.put(url(bid), json={"content": PLAIN})
    assert r.status_code == 422 and "expected_version" in r.text
    assert await db.fetch_val("SELECT count(*) FROM proposal_sections") == 0


async def test_a_stale_save_is_refused_and_changes_nothing(client: httpx.AsyncClient, db: Database):
    bid = await make_bid(db)
    first = await put(client, bid, 0, "First text. " + PLAIN)  # a new section is version 0 -> 1
    assert first.status_code == 200 and first.json()["version"] == 1
    # two people open version 1; the first saves, the second is now editing a version that no longer exists
    mine = await put(client, bid, 1, "Alice's text. " + PLAIN)
    assert mine.status_code == 200 and mine.json()["version"] == 2
    late = await put(client, bid, 1, "Bob's text. " + PLAIN)
    assert late.status_code == 409
    assert "version 2" in late.json()["detail"] and "Reload" in late.json()["detail"]
    row = await stored(db, bid)
    assert row["version"] == 2 and row["content"].startswith(
        "Alice's text."
    )  # Alice's work is still there
    # having reloaded, Bob can save against the current version
    assert (await put(client, bid, 2, "Bob's text. " + PLAIN)).status_code == 200
    assert (await stored(db, bid))["version"] == 3


async def test_a_new_section_cannot_be_created_twice_and_an_existing_one_is_never_created_over(
    client: httpx.AsyncClient, db: Database
):
    bid = await make_bid(db)
    assert (await put(client, bid, 0)).status_code == 200
    again = await put(client, bid, 0, "Somebody else's idea of section 1. " + PLAIN)
    assert again.status_code == 409  # "this is new" is not true any more
    assert (
        await db.fetch_val("SELECT count(*) FROM proposal_sections WHERE rfp_id = %s", (bid["id"],))
        == 1
    )
    claims_a_version = await put(
        client, bid, 7, number="2"
    )  # a section that does not exist at that version
    assert claims_a_version.status_code == 409
    assert await stored(db, bid, "2") is None


async def test_two_saves_made_at_the_same_moment_against_the_same_version_cannot_both_win(
    client: httpx.AsyncClient, db: Database
):
    bid = await make_bid(db)
    assert (await put(client, bid, 0)).status_code == 200
    answers = await asyncio.gather(
        *[put(client, bid, 1, f"Writer {i}. " + PLAIN) for i in range(6)]
    )
    codes = sorted(a.status_code for a in answers)
    assert codes == [200] + [409] * 5, codes
    assert (await stored(db, bid))["version"] == 2
    # and two people both creating the section at once: exactly one creates it
    fresh = await make_bid(db)
    both = await asyncio.gather(
        *[put(client, fresh, 0, f"Creator {i}. " + PLAIN) for i in range(4)]
    )
    assert sorted(a.status_code for a in both) == [200, 409, 409, 409]
    assert (
        await db.fetch_val(
            "SELECT count(*) FROM proposal_sections WHERE rfp_id = %s", (fresh["id"],)
        )
        == 1
    )


# ------------------------------------------------------------------------------ a drafting run


async def test_an_agent_run_does_not_overwrite_what_a_person_wrote_while_it_was_working(
    client: httpx.AsyncClient, db: Database, llm_env
):
    bid = await make_bid(db)
    save = CATALOG["save_proposal_sections"]
    ctx = new_run_context("writer", str(bid["id"]))
    assert current_tenant_id() is not None
    with run_scope(ctx):
        # the run begins; the section does not exist yet, so its first save is fine...
        assert (await save.execute({"sections": [{"section_number": "1", "content": PLAIN}]}))[
            "saved"
        ] == 1
        # ...a person then edits it by hand while the run is still working...
        person = await put(client, bid, 1, "A person's careful rewrite. " + PLAIN)
        assert person.status_code == 200
        before = await stored(db, bid)
        # ...so the run's next save of that section is refused, whole, and nothing is overwritten
        with pytest.raises((ToolInputError, ToolExecutionError), match="changed by"):
            await save.execute(
                {
                    "sections": [
                        {"section_number": "2", "content": "Another new section. " + PLAIN},
                        {"section_number": "1", "content": "The agent's second thoughts. " + PLAIN},
                    ]
                }
            )
    after = await stored(db, bid)
    assert after == before and after["content"].startswith("A person's careful rewrite.")
    assert (
        await stored(db, bid, "2") is None
    )  # all or nothing: the new section was not saved either


async def test_an_agent_run_may_overwrite_its_own_work_and_what_was_there_before_it_began(
    client: httpx.AsyncClient, db: Database, llm_env
):
    bid = await make_bid(db)
    assert (await put(client, bid, 0, "A person wrote this first. " + PLAIN)).status_code == 200
    await asyncio.sleep(0.05)  # the run begins after the person's edit
    save = CATALOG["save_proposal_sections"]
    with run_scope(new_run_context("writer", str(bid["id"]))):
        for text in ("Draft one. ", "Draft two. "):
            out = await save.execute(
                {"sections": [{"section_number": "1", "content": text + PLAIN}]}
            )
            assert out["saved"] == 1
    assert (await stored(db, bid))["content"].startswith("Draft two.")
    assert uuid  # (module used by neighbours)


async def test_two_businesses_editing_a_shared_tenders_section_never_take_the_same_lock(
    db: Database,
):
    from govbid.drafting.locking import section_lock_key

    rfp = (
        "11111111-1111-4111-8111-111111111111"  # one shared tender, the same id for every business
    )
    a = section_lock_key("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", rfp, "4.1")
    b = section_lock_key("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", rfp, "4.1")
    assert (
        a != b
    )  # so one business's edit can never make another wait (a timing signal between them)
    assert a == section_lock_key("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", rfp, "4.1")
    assert a != section_lock_key("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", rfp, "4.2")


async def test_a_bid_cannot_hold_two_sections_with_one_number(
    client: httpx.AsyncClient, db: Database
):
    import psycopg

    bid = await make_bid(db)
    assert (await put(client, bid, 0)).status_code == 200
    tenant = await db.fetch_val("SELECT tenant_id FROM proposal_sections")
    with psycopg.connect(db.owner_dsn, autocommit=True) as conn:  # type: ignore[attr-defined]
        with pytest.raises(psycopg.errors.UniqueViolation):
            conn.execute(
                "INSERT INTO proposal_sections (tenant_id, rfp_id, section_number, title, content, status) "
                "VALUES (%s, %s, '1', 'again', 'x', 'draft')",
                (tenant, bid["id"]),
            )
