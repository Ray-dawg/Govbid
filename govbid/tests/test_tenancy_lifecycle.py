"""Phase 10 (Q97): closing a business. Terminate, reinstate, and delete for good after the retention period.

The deletion tests do not trust the deletion code's own list of tables. After it runs, they ask the CATALOG
which tables carry a ``tenant_id`` and look in every one of them, with the table owner's connection (row
security cannot hide a leftover from it), for any row of the deleted business. A second business, with a
real bid built the same way, must be byte-for-byte unaffected.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import psycopg
import pytest

from govbid.config import get_settings
from govbid.db import Database
from govbid.db.scope import no_scope, platform_scope, tenant_scope
from govbid.documents import storage
from govbid.tenancy import lifecycle
from govbid.tenancy import service as tenants

from .conftest import make_app
from .submission_helpers import make_ready_bid
from .tenancy_helpers import PASSWORD, body, new_tenant
from .test_tenancy_isolation import canary_insert


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DOCUMENT_STORE_DIR", str(tmp_path / "docs"))
    get_settings.cache_clear()
    yield tmp_path / "docs"
    get_settings.cache_clear()


def owner(db: Database) -> psycopg.Connection:
    return psycopg.connect(db.owner_dsn, autocommit=True)  # type: ignore[attr-defined]


def tables_with_tenant_id(conn: psycopg.Connection) -> list[str]:
    return [
        r[0]
        for r in conn.execute(
            "SELECT table_name FROM information_schema.columns WHERE table_schema = 'public' "
            "AND column_name = 'tenant_id' AND table_name IN "
            "(SELECT tablename FROM pg_tables WHERE schemaname = 'public') "
            "AND table_name NOT IN ('tenants', 'platform_audit_log') ORDER BY table_name"
        )
    ]


def rows_of(conn: psycopg.Connection, tenant: uuid.UUID) -> dict[str, int]:
    out = {}
    for t in tables_with_tenant_id(conn):
        n = conn.execute(f'SELECT count(*) FROM "{t}" WHERE tenant_id = %s', (tenant,)).fetchone()[
            0
        ]  # noqa: S608
        if n:
            out[t] = n
    return out


async def make_business(db: Database, slug: str, legal: str) -> Any:
    """A business with a bid taken all the way to READY (real rows, real foreign keys), one stored file, an
    embedding, and a canary row in every table that does not already have one."""
    t = await new_tenant(slug, legal)
    with tenant_scope(t.id):
        bid = await make_ready_bid(db, legal_name=legal)
        t.key = storage.put(f"private bytes of {slug}".encode())
        await db.execute(
            "INSERT INTO templates (title, category, content, embedding) VALUES (%s, 'other', %s, %s::vector)",
            (f"{slug} template", f"{slug} words", str([1.0] + [0.0] * 1535)),
        )
    t.bid = bid
    return t


def add_canaries(db: Database, t: Any) -> None:
    """A row in every table that does not already have one (as the table owner, with no checks: the rows
    are only there to be found, or not, after the deletion)."""
    with owner(db) as conn:
        conn.execute("SET session_replication_role = replica")
        for table in tables_with_tenant_id(conn):
            if rows_of(conn, t.id).get(table) or table in ("system_controls", "tenant_settings"):
                continue
            q, p = canary_insert(conn, table, t.id)
            try:
                conn.execute(q, p)
            except psycopg.Error:
                pass  # a table whose checks need a hand-made row: the real bid covers it


def backdate(db: Database, tenant: uuid.UUID, days: int = 31) -> None:
    """Move a business's termination into the past (as the table owner: nothing in the app can)."""
    with owner(db) as conn:
        conn.execute(
            "UPDATE tenants SET terminated_at = terminated_at - make_interval(days => %s), "
            "deletion_due_at = deletion_due_at - make_interval(days => %s) WHERE id = %s",
            (days, days, tenant),
        )


async def status_of(db: Database, tenant: uuid.UUID) -> dict[str, Any]:
    with platform_scope():
        return await db.fetch_one("SELECT * FROM tenants WHERE id = %s", (tenant,))


# =========================================================================== terminating and reinstating


async def test_closing_a_business_needs_a_reason_and_a_named_export_confirmation(db: Database):
    t = await new_tenant("closing")
    with pytest.raises(tenants.TenantError, match="reason"):
        await lifecycle.terminate_tenant(t.id, by="staff:a", reason=" ", export_confirmed_by="x")
    with pytest.raises(tenants.TenantError, match="export"):
        await lifecycle.terminate_tenant(t.id, by="staff:a", reason="left", export_confirmed_by=" ")
    assert (await status_of(db, t.id))["status"] == "active"


async def test_a_terminated_business_is_halted_signed_out_and_due_for_deletion_in_the_retention_period(
    db: Database, platform_client: httpx.AsyncClient
):
    from govbid.safety import controls

    t = await new_tenant("leaving")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=make_app()), base_url="http://test"
    ) as c:
        assert (
            await c.post("/api/auth/login", json={"email": t.email, "password": PASSWORD})
        ).status_code == 200
        assert (await c.get("/api/bids")).status_code == 200
        closed = await platform_client.post(
            f"/api/platform/tenants/{t.id}/terminate",
            json={"reason": "contract ended", "export_confirmed_by": "staff:ops"},
        )
        assert closed.status_code == 200, closed.text
        row = closed.json()["tenant"]
        assert row["status"] == "terminated" and row["terminated_by"].startswith("staff:")
        # the signed-in session ends at once, and signing in again is refused
        assert (await c.get("/api/bids")).status_code in (401, 403)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=make_app()), base_url="http://test"
    ) as c:
        assert (
            await c.post("/api/auth/login", json={"email": t.email, "password": PASSWORD})
        ).status_code == 401
    # nothing runs for it: the same halt as a suspension
    with tenant_scope(t.id):
        with pytest.raises(controls.KillSwitchEngaged, match="not active"):
            await controls.assert_running()
    # 30 days by default, written on the business's own row
    from datetime import datetime

    due = datetime.fromisoformat(row["deletion_due_at"])
    closed_at = datetime.fromisoformat(row["terminated_at"])
    assert round((due - closed_at).total_seconds() / 86400) == 30
    # closing it twice, or suspending or resuming it, is refused
    again = await platform_client.post(
        f"/api/platform/tenants/{t.id}/terminate",
        json={"reason": "again", "export_confirmed_by": "staff:ops"},
    )
    assert again.status_code == 409 and "terminated" in again.json()["detail"]
    assert (
        await platform_client.post(
            f"/api/platform/tenants/{t.id}/suspend", json={"reason": "x y z"}
        )
    ).status_code == 409
    assert (await platform_client.post(f"/api/platform/tenants/{t.id}/resume")).status_code == 409
    # both audit trails say so
    mine = [
        e["subject"]
        for e in body(await platform_client.get(f"/api/platform/audit?tenant_id={t.id}"))["events"]
    ]
    assert "tenant_terminated" in mine


async def test_the_retention_period_is_a_platform_setting_fixed_for_each_business_when_it_closes(
    db: Database, platform_client: httpx.AsyncClient
):
    a, b = await new_tenant("seven"), await new_tenant("ninety")
    set_ = await platform_client.put("/api/platform/controls", json={"retention_days": 7})
    assert set_.status_code == 200 and set_.json()["controls"]["retention_days"] == 7
    ra = await lifecycle.terminate_tenant(
        a.id, by="staff:x", reason="left", export_confirmed_by="o"
    )
    await platform_client.put("/api/platform/controls", json={"retention_days": 90})
    rb = await lifecycle.terminate_tenant(
        b.id, by="staff:x", reason="left", export_confirmed_by="o"
    )
    assert round((ra["deletion_due_at"] - ra["terminated_at"]).total_seconds() / 86400) == 7
    assert round((rb["deletion_due_at"] - rb["terminated_at"]).total_seconds() / 86400) == 90
    after = await status_of(db, a.id)  # the later change did not move the first business's date
    assert after["deletion_due_at"] == ra["deletion_due_at"]
    bad = await platform_client.put("/api/platform/controls", json={"retention_days": 0})
    assert bad.status_code == 422


async def test_a_terminated_business_can_be_reinstated_until_it_is_deleted(db: Database):
    t = await new_tenant("changed-mind")
    await lifecycle.terminate_tenant(t.id, by="staff:x", reason="left", export_confirmed_by="o")
    with pytest.raises(tenants.TenantError, match="reason"):
        await lifecycle.reinstate_tenant(t.id, by="staff:x", reason="")
    back = await lifecycle.reinstate_tenant(t.id, by="staff:x", reason="they stayed")
    assert back["status"] == "active" and back["deletion_due_at"] is None
    with pytest.raises(tenants.TenantError, match="not terminated"):
        await lifecycle.reinstate_tenant(t.id, by="staff:x", reason="again")


# =========================================================================== deleting


async def test_nothing_is_deleted_early_or_for_a_business_that_is_not_closed(db: Database):
    live = await new_tenant("still-here")
    closing = await new_tenant("not-yet")
    await lifecycle.terminate_tenant(
        closing.id, by="staff:x", reason="left", export_confirmed_by="o"
    )
    with pytest.raises(tenants.TenantError, match="only a terminated"):
        await lifecycle.purge_tenant(live.id, by="staff:x")
    with pytest.raises(tenants.TenantError, match="not due"):
        await lifecycle.purge_tenant(closing.id, by="staff:x")
    assert await lifecycle.delete_due() == []  # the sweep finds nothing due
    # the database refuses too: the function does not trust its caller
    with platform_scope(actor="staff:x"):
        for tid, why in ((live.id, "only a terminated"), (closing.id, "retention period")):
            with pytest.raises(psycopg.errors.CheckViolation, match=why):
                await db.fetch_val("SELECT purge_tenant(%s, 'staff:x', '{}'::jsonb)", (tid,))
    with no_scope():
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            await db.fetch_val("SELECT purge_tenant(%s, 'x', '{}'::jsonb)", (closing.id,))
    with tenant_scope(closing.id):  # a business cannot delete itself, or anyone else
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            await db.fetch_val("SELECT purge_tenant(%s, 'x', '{}'::jsonb)", (closing.id,))
    with owner(db) as conn:
        assert rows_of(conn, closing.id)  # all still there


async def test_deleting_a_business_removes_all_of_it_and_none_of_anyone_elses(
    db: Database, store, platform_client: httpx.AsyncClient
):
    gone = await make_business(db, "goner", "Goner Holdings Ltd.")
    kept = await make_business(db, "keeper", "Keeper Industries Inc.")
    assert (store / "tenants" / str(gone.id)).is_dir() and (
        store / "tenants" / str(kept.id)
    ).is_dir()

    await lifecycle.terminate_tenant(
        gone.id, by="staff:ops", reason="closed", export_confirmed_by="o"
    )
    await lifecycle.terminate_tenant(
        kept.id, by="staff:ops", reason="closed", export_confirmed_by="o"
    )
    add_canaries(db, gone)
    add_canaries(db, kept)
    with owner(db) as conn:
        before_gone = rows_of(conn, gone.id)
        before_kept = rows_of(conn, kept.id)
        shared_rfps = conn.execute("SELECT count(*) FROM rfps WHERE tenant_id IS NULL").fetchone()[
            0
        ]
        # the evidence is not vacuous: the business has rows in many tables, an embedding, and a file
        assert len(before_gone) >= 25, before_gone
        assert "templates" in before_gone and "audit_log" in before_gone and "users" in before_gone
        assert (
            conn.execute(
                "SELECT count(*) FROM templates WHERE tenant_id = %s AND embedding IS NOT NULL",
                (gone.id,),
            ).fetchone()[0]
            == 1
        )
    backdate(db, gone.id)  # only the first business's date has come
    done = await lifecycle.delete_due()
    assert [d["tenant_id"] for d in done] == [str(gone.id)]
    assert done[0]["files"]["files"] >= 1

    with owner(db) as conn:
        assert rows_of(conn, gone.id) == {}, "rows of the deleted business remain"
        assert (
            conn.execute(
                "SELECT count(*) FROM templates WHERE embedding IS NOT NULL AND tenant_id = %s",
                (gone.id,),
            ).fetchone()[0]
            == 0
        )
        assert rows_of(conn, kept.id) == before_kept, "another business was changed"
        assert (
            conn.execute("SELECT count(*) FROM rfps WHERE tenant_id IS NULL").fetchone()[0]
            == shared_rfps
        )
        # the guards that protect history are back on every table the deletion set them aside on
        off = conn.execute(
            "SELECT c.relname FROM pg_trigger g JOIN pg_class c ON c.oid = g.tgrelid "
            "WHERE NOT g.tgisinternal AND g.tgenabled = 'D' AND c.relnamespace = 'public'::regnamespace"
        ).fetchall()
        assert off == [], f"triggers left disabled: {off}"
        row = conn.execute(
            "SELECT status, deleted_at, deletion_record FROM tenants WHERE id = %s", (gone.id,)
        ).fetchone()
    assert row[0] == "deleted" and row[1] is not None
    record = row[2]
    assert (
        record["rows"]["audit_log"] == before_gone["audit_log"] + 0
        or record["rows"]["audit_log"] >= 1
    )
    assert (
        record["audit_chain_tip"]
        and record["files"]["files"] >= 1
        and record["deleted_by"] == "system:retention"
    )
    assert sum(record["rows"].values()) >= sum(
        before_gone.values()
    )  # (terminating added its own audit rows)
    assert not (store / "tenants" / str(gone.id)).exists()
    assert (store / "tenants" / str(kept.id)).is_dir()
    assert storage  # (module under test)

    # the platform keeps its record, and it holds counts, never content
    audit = body(await platform_client.get(f"/api/platform/audit?tenant_id={gone.id}"))["events"]
    mine = [e for e in audit if e["subject"] == "tenant_deleted"]
    assert len(mine) == 1 and "rows" in mine[0]["detail"]
    assert "private bytes" not in str(mine[0]) and "Goner Holdings" not in str(mine[0]["detail"])
    assert body(await platform_client.get("/api/platform/audit/verify"))["intact"] is True

    # the other business's own audit chain is untouched
    with tenant_scope(kept.id):
        assert await db.fetch_all("SELECT * FROM audit_log_verify()") == []

    # it cannot come back, be deleted twice, or be signed in to; and its owner's email is free again
    with pytest.raises(tenants.TenantError, match="cannot be undone"):
        await lifecycle.reinstate_tenant(gone.id, by="staff:ops", reason="please")
    with pytest.raises(tenants.TenantError, match="already been deleted"):
        await lifecycle.purge_tenant(gone.id, by="staff:ops")
    with tenant_scope((await new_tenant("successor")).id):
        from govbid.auth import service as auth

        await auth.create_user(gone.email, PASSWORD, role="owner")


async def test_a_deletion_that_fails_changes_nothing_and_is_tried_again(db: Database, store):
    t = await make_business(db, "stuck", "Stuck Ltd.")
    await lifecycle.terminate_tenant(t.id, by="staff:x", reason="closed", export_confirmed_by="o")
    add_canaries(db, t)
    backdate(db, t.id)
    with (
        owner(db) as conn
    ):  # something outside the business's own tables points at its bid (and refuses to let go)
        conn.execute(
            "CREATE TABLE zz_blocker (rfp_id uuid REFERENCES rfps (id) ON DELETE RESTRICT)"
        )
        conn.execute("INSERT INTO zz_blocker VALUES (%s)", (t.bid["id"],))
        before = rows_of(conn, t.id)
    try:
        assert await lifecycle.delete_due() == []  # failed, did not stop the sweep, did not raise
        with owner(db) as conn:
            assert rows_of(conn, t.id) == before, "a failed deletion left the business half deleted"
            off = conn.execute(
                "SELECT count(*) FROM pg_trigger g WHERE NOT g.tgisinternal AND g.tgenabled = 'D'"
            ).fetchone()[0]
            assert off == 0, "a failed deletion left a guard switched off"
        assert (await status_of(db, t.id))["status"] == "terminated"
        assert (store / "tenants" / str(t.id)).is_dir(), (
            "the files went although the database step failed"
        )
        with platform_scope():
            failed = await db.fetch_all(
                "SELECT subject FROM platform_audit_log WHERE tenant_id = %s", (t.id,)
            )
        assert "tenant_deletion_failed" in [r["subject"] for r in failed]
    finally:
        with owner(db) as conn:
            conn.execute("DROP TABLE zz_blocker")
    done = await lifecycle.delete_due()  # the obstacle is gone: the next sweep finishes the job
    assert [d["tenant_id"] for d in done] == [str(t.id)]
    with owner(db) as conn:
        assert rows_of(conn, t.id) == {}


async def test_only_a_business_own_files_can_be_deleted_and_never_through_a_link(
    store, monkeypatch
):
    a, b = uuid.uuid4(), uuid.uuid4()
    for t in (a, b):
        d = store / "tenants" / str(t) / "ab" / "cd"
        d.mkdir(parents=True)
        (d / "f").write_bytes(b"x" * 10)
    (store / "shared").mkdir()
    (store / "shared" / "keep").write_bytes(b"shared")
    assert storage.delete_tenant_files(a) == {"files": 1, "bytes": 10}
    assert storage.delete_tenant_files(a) == {"files": 0, "bytes": 0}  # repeating is harmless
    assert (store / "tenants" / str(b)).is_dir() and (store / "shared" / "keep").exists()
    with pytest.raises(ValueError):
        storage.delete_tenant_files("../shared")  # not an id
    # a directory that IS a link (simulated: making one needs a privilege this machine may not give) is refused
    from pathlib import Path

    victim = uuid.uuid4()
    (store / "tenants" / str(victim)).mkdir(parents=True)
    monkeypatch.setattr(Path, "is_symlink", lambda self: self.name == str(victim))
    with pytest.raises(storage.StorageError, match="link"):
        storage.delete_tenant_files(victim)
    assert (store / "tenants" / str(victim)).is_dir()


async def test_the_daily_sweep_is_scheduled():
    from govbid.orchestrator import scheduler

    s = scheduler.setup_scheduler()
    try:
        assert "delete_closed_businesses" in {j.id for j in s.get_jobs()}
    finally:
        scheduler.stop_scheduler()


async def test_a_closed_or_suspended_business_gives_platform_staff_no_access_even_with_a_grant(
    db: Database, platform_client: httpx.AsyncClient
):
    """Closing a business ends every support grant it gave; and a grant never works for a business that is
    not active (a suspended one included), whatever its dates say."""
    from .tenancy_helpers import signed_in

    closed, held = await new_tenant("grant-closed"), await new_tenant("grant-held")
    for t in (closed, held):
        async with signed_in(t.email) as o:
            made = await o.post(
                "/api/tenant/support-grants", json={"reason": "help me", "hours": 48}
            )
            assert made.status_code == 201
        assert (await platform_client.get(f"/api/platform/support/{t.id}/bids")).status_code == 200

    await lifecycle.terminate_tenant(
        closed.id, by="staff:x", reason="left", export_confirmed_by="o"
    )
    with tenant_scope(closed.id):
        grants = await db.fetch_all("SELECT revoked_at, revoked_by FROM support_grants")
    assert grants and all(
        g["revoked_at"] is not None and g["revoked_by"] == "staff:x" for g in grants
    )
    assert (await platform_client.get(f"/api/platform/support/{closed.id}/bids")).status_code == 403
    await lifecycle.reinstate_tenant(closed.id, by="staff:x", reason="stayed")
    assert (
        await platform_client.get(f"/api/platform/support/{closed.id}/bids")
    ).status_code == 403  # not revived

    suspended = await platform_client.post(
        f"/api/platform/tenants/{held.id}/suspend", json={"reason": "unpaid"}
    )
    assert suspended.status_code == 200
    assert (await platform_client.get(f"/api/platform/support/{held.id}/bids")).status_code == 403


async def test_files_are_removed_only_after_the_database_has_committed_and_leftovers_are_swept(
    db: Database, store
):
    """The database goes first, all or nothing. If removing the files then fails, the business is already gone
    from the database and the next sweep removes what is left, and ONLY what belongs to a deleted business."""
    from govbid.documents import storage as st

    t = await make_business(db, "orphaned", "Orphaned Ltd.")
    other = await new_tenant("bystander")
    with tenant_scope(other.id):
        st.put(b"the bystander's own file")
    await lifecycle.terminate_tenant(t.id, by="staff:x", reason="closed", export_confirmed_by="o")
    backdate(db, t.id)
    real = st.delete_tenant_files
    calls = []

    def fail_once(tid):
        calls.append(tid)
        if len(calls) == 1:
            raise OSError("disk trouble")
        return real(tid)

    import pytest as _pytest

    with _pytest.MonkeyPatch.context() as mp:
        mp.setattr(st, "delete_tenant_files", fail_once)
        done = await lifecycle.purge_tenant(t.id, by="staff:ops")
        assert done["rows"]  # the database part committed
        assert (await status_of(db, t.id))["status"] == "deleted"
        assert (
            store / "tenants" / str(t.id)
        ).is_dir()  # the files are still there: the removal failed
        assert await lifecycle.remove_orphan_files() == [str(t.id)]  # the sweep finishes it
    assert not (store / "tenants" / str(t.id)).exists()
    assert (store / "tenants" / str(other.id)).is_dir()  # nobody else's directory was touched
    (store / "tenants" / ".restore-something").mkdir()  # nor a name that is not a business
    (store / "tenants" / str(uuid.uuid4())).mkdir()  # nor a directory of no business we know
    assert await lifecycle.remove_orphan_files() == []


async def test_a_reinstatement_in_the_instant_before_deletion_deletes_nothing_not_even_files(
    db: Database, store
):
    t = await make_business(db, "reprieved", "Reprieved Ltd.")
    await lifecycle.terminate_tenant(t.id, by="staff:x", reason="closed", export_confirmed_by="o")
    backdate(db, t.id)
    real_purge = lifecycle.storage.count_tenant_files

    def reinstated_meanwhile(
        tid,
    ):  # the check passed; then staff reinstate, before the function takes its lock
        with owner(db) as conn:
            conn.execute(
                "UPDATE tenants SET status = 'active', terminated_at = NULL, terminated_by = NULL, "
                "terminated_reason = NULL, export_confirmed_by = NULL, deletion_due_at = NULL WHERE id = %s",
                (tid,),
            )
        return real_purge(tid)

    import pytest as _pytest

    with _pytest.MonkeyPatch.context() as mp:
        mp.setattr(lifecycle.storage, "count_tenant_files", reinstated_meanwhile)
        with _pytest.raises(tenants.TenantError, match="only a terminated"):
            await lifecycle.purge_tenant(t.id, by="staff:ops")
    assert (await status_of(db, t.id))["status"] == "active"
    assert (store / "tenants" / str(t.id)).is_dir()  # an active business keeps every file
    with owner(db) as conn:
        assert rows_of(conn, t.id)  # and every row


async def test_a_failure_while_closing_never_leaves_a_closed_business_with_live_access(
    db: Database,
):
    """Access ends first and the status changes last: if the status change fails the business is still active
    (its people signed out), and never closed with sessions or grants still alive."""
    from .tenancy_helpers import signed_in

    t = await new_tenant("half-closed")
    async with signed_in(t.email) as c:
        assert (
            await c.post("/api/tenant/support-grants", json={"reason": "help", "hours": 5})
        ).status_code == 201
        with owner(db) as conn:
            conn.execute(
                "CREATE FUNCTION zz_refuse() RETURNS trigger LANGUAGE plpgsql AS "
                "$$ BEGIN RAISE EXCEPTION 'simulated failure'; END $$"
            )
            conn.execute(
                "CREATE TRIGGER zz_refuse_close BEFORE UPDATE ON tenants FOR EACH ROW "
                "WHEN (NEW.status = 'terminated') EXECUTE FUNCTION zz_refuse()"
            )
        try:
            with pytest.raises(psycopg.Error, match="simulated failure"):
                await lifecycle.terminate_tenant(
                    t.id, by="staff:x", reason="left", export_confirmed_by="o"
                )
        finally:
            with owner(db) as conn:
                conn.execute("DROP TRIGGER zz_refuse_close ON tenants")
                conn.execute("DROP FUNCTION zz_refuse()")
        assert (await status_of(db, t.id))["status"] == "active"
        assert (
            await c.get("/api/bids")
        ).status_code == 401  # signed out: the first thing that happened
    with tenant_scope(t.id):
        assert all(
            g["revoked_at"] is not None
            for g in await db.fetch_all("SELECT revoked_at FROM support_grants")
        )


async def test_reinstating_a_business_revokes_anything_that_slipped_in_while_it_was_closed(
    db: Database,
):
    from .tenancy_helpers import signed_in

    t = await new_tenant("slipped")
    await lifecycle.terminate_tenant(t.id, by="staff:x", reason="left", export_confirmed_by="o")
    with (
        owner(db) as conn
    ):  # a session and a grant that appeared after it was closed (or raced with the closing)
        conn.execute(
            "INSERT INTO sessions (user_id, token_hash, csrf_hash, expires_at, tenant_id) "
            "SELECT id, 'x' || id::text, 'y', now() + interval '1 day', tenant_id FROM users WHERE tenant_id = %s",
            (t.id,),
        )
        conn.execute(
            "INSERT INTO support_grants (tenant_id, reason, granted_by, created_at, expires_at) "
            "VALUES (%s, 'late', 'o', now(), now() + interval '2 hours')",
            (t.id,),
        )
    await lifecycle.reinstate_tenant(t.id, by="staff:x", reason="they stayed")
    with tenant_scope(t.id):
        assert await db.fetch_val("SELECT count(*) FROM sessions WHERE revoked_at IS NULL") == 0
        assert (
            await db.fetch_val("SELECT count(*) FROM support_grants WHERE revoked_at IS NULL") == 0
        )
    async with signed_in(t.email) as c:  # a fresh sign-in works: the business is back
        assert (await c.get("/api/bids")).status_code == 200
