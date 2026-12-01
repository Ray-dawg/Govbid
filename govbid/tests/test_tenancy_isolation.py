"""Phase 9M: one business can never read, list, change or detect another's data. The database proves it.

These tests do not trust the application's queries. For every table they put a row of business A in place
(as the table owner, with triggers off so that nothing about how the row got there can matter) and then act
as business B through the unprivileged application role, exactly as the application connects. B must see
nothing of A's, change nothing of A's, and be unable to write a row that says it is A's.

The catalog guard at the top is what makes the suite fail when someone adds a table and forgets to give it a
policy: every table in the database must be classified in ``govbid.tenancy.registry`` and must carry the
row-level security its kind requires.
"""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest
from psycopg import sql

from govbid.db import Database
from govbid.db.scope import no_scope, platform_scope, tenant_scope
from govbid.tenancy import registry
from govbid.tenancy import service as tenants

# ----------------------------------------------------------------------------- the catalog guard


def policy_problems(conn: psycopg.Connection) -> list[str]:
    """What is wrong with the database's row-level security, in words (empty = nothing)."""
    problems: list[str] = []
    have = {
        r[0] for r in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
    }
    for table in sorted(have - registry.all_tables()):
        problems.append(
            f"{table}: not classified in govbid.tenancy.registry (tenant, mixed, shared, platform or system)"
        )
    for table in sorted(registry.all_tables() - have):
        problems.append(f"{table}: listed in the registry but it does not exist")
    for table in sorted(have & registry.all_tables()):
        kind = registry.kind_of(table)
        if kind == "system":
            granted = conn.execute(
                "SELECT has_table_privilege('govbid_app', %s, 'SELECT')", (f"public.{table}",)
            ).fetchone()[0]
            if granted:
                problems.append(
                    f"{table}: a system table must not be readable by the application role"
                )
            continue
        rls = conn.execute(
            "SELECT relrowsecurity FROM pg_class WHERE oid = %s::regclass", (f"public.{table}",)
        ).fetchone()[0]
        if not rls:
            problems.append(f"{table}: row-level security is not enabled")
        policies = conn.execute(
            "SELECT policyname FROM pg_policies WHERE schemaname = 'public' AND tablename = %s",
            (table,),
        ).fetchall()
        if not policies:
            problems.append(f"{table}: has no row-level security policy")
        if kind in ("tenant", "mixed"):
            col = conn.execute(
                "SELECT is_nullable FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = %s AND column_name = 'tenant_id'",
                (table,),
            ).fetchone()
            if col is None:
                problems.append(f"{table}: a {kind} table needs a tenant_id column")
            elif kind == "tenant" and col[0] != "NO":
                problems.append(f"{table}: a tenant table's tenant_id must be NOT NULL")
            elif kind == "mixed" and col[0] != "YES":
                problems.append(
                    f"{table}: a mixed table's tenant_id must be nullable (NULL = shared)"
                )
    for view in registry.VIEWS:
        opts = conn.execute(
            "SELECT reloptions FROM pg_class WHERE oid = %s::regclass", (f"public.{view}",)
        ).fetchone()[0]
        if not opts or "security_invoker=true" not in opts:
            problems.append(f"{view}: a view must run with the caller's rights (security_invoker)")
    return problems


def test_every_table_is_classified_and_carries_the_policy_its_kind_requires(owner_dsn: str, db):
    with psycopg.connect(owner_dsn) as conn:
        assert policy_problems(conn) == []


def test_the_guard_fails_when_a_table_is_added_without_a_policy(owner_dsn: str, db):
    """The same check, shown to catch the mistake it exists for."""
    with psycopg.connect(owner_dsn, autocommit=True) as conn:
        conn.execute(
            "CREATE TABLE zz_new_tenant_table (id uuid PRIMARY KEY, tenant_id uuid NOT NULL)"
        )
        try:
            problems = policy_problems(conn)
            assert any("zz_new_tenant_table: not classified" in p for p in problems)
        finally:
            conn.execute("DROP TABLE zz_new_tenant_table")
        # classified but forgotten: the registry names it, the database has it, nothing protects it
        conn.execute("CREATE TABLE zz_listed (id uuid PRIMARY KEY, tenant_id uuid NOT NULL)")
        registry.TENANT = registry.TENANT | {"zz_listed"}  # type: ignore[misc]
        try:
            problems = policy_problems(conn)
            assert any("zz_listed: row-level security is not enabled" in p for p in problems)
            assert any("zz_listed: has no row-level security policy" in p for p in problems)
        finally:
            registry.TENANT = registry.TENANT - {"zz_listed"}  # type: ignore[misc]
            conn.execute("DROP TABLE zz_listed")


# ----------------------------------------------------------------------------- canary rows

# Columns that need a particular value to satisfy a CHECK. Everything else gets a type-based dummy.
OVERRIDES: dict[str, dict[str, Any]] = {
    "agent_logs": {"status": "completed"},
    "approval_queue": {"checkpoint_type": "qualification"},
    "audit_log": {"event_type": "system", "seq": 900001},
    "bid_attachments": {
        "kind": "not_applicable",
        "note": "canary",
        "requirement_id": "SQL:gen_random_uuid()",
    },
    "bid_decisions": {"verdict": "PROCEED"},
    "bid_outcomes": {"kind": "note", "source": "operator"},
    "bid_state": {"current_stage": "discovered"},
    "classifications": {"label": "UNKNOWN", "method": "rules"},
    "company_profile": {},
    "escalations": {"kind": "canary"},
    "jobs": {"kind": "advance", "status": "queued"},
    "kb_events": {"event": "created", "subject": "fact"},
    "kb_facts": {"kind": "corporate"},
    "notification_deliveries": {"channel": "email", "status": "pending"},
    "notifications": {"severity": "info", "dedupe_key": "canary", "kind": "test"},
    "price_proposals": {"status": "needs_input"},
    "proposal_sections": {"status": "draft"},
    "rate_card": {"unit": "hour"},
    "requirement_extractions": {"status": "complete"},
    "support_grants": {"expires_at": "SQL:now() + interval '1 day'"},
    "templates": {"category": "other"},
    "requirements": {"requirement_type": "mandatory"},
    "sessions": {},
    "submission_packages": {"status": "ready"},
    "submissions": {
        "channel": "manual",
        "mode": "dry_run",
        "status": "rehearsed",
        "authorisation": "human",
    },
    "tender_documents": {"origin": "upload", "status": "pending"},
    "tender_events": {"kind": "new"},
    "feed_runs": {"feed": "open", "trigger": "manual"},
    "tender_preparations": {"status": "pending"},
    "tender_versions": {},
    "tenant_channels": {"kind": "notify"},
    "users": {"role": "viewer"},
}


def _dummy(data_type: str, udt: str) -> Any:
    if data_type in ("text", "character varying"):
        return "canary"
    if data_type == "uuid":
        return uuid.uuid4()
    if data_type in ("integer", "bigint", "smallint"):
        return 1
    if data_type in ("numeric", "double precision", "real"):
        return 1
    if data_type == "boolean":
        return False
    if data_type.startswith("timestamp"):
        return "now"
    if data_type == "date":
        return "today"
    if data_type == "jsonb":
        return "{}"
    if data_type == "ARRAY":
        return "{}"
    if data_type == "USER-DEFINED":
        return None
    return "canary"


def canary_insert(
    conn: psycopg.Connection, table: str, tenant: uuid.UUID | None
) -> tuple[sql.Composed, list[Any]]:
    """The INSERT of one minimally valid row of ``table`` that belongs to ``tenant`` (None = shared)."""
    cols = conn.execute(
        """
        SELECT column_name, data_type, udt_name, is_nullable, column_default, is_identity, is_generated
          FROM information_schema.columns WHERE table_schema = 'public' AND table_name = %s
         ORDER BY ordinal_position
        """,
        (table,),
    ).fetchall()
    names: list[sql.Composable] = []
    values: list[sql.Composable] = []
    params: list[Any] = []
    over = OVERRIDES.get(table, {})
    for name, dtype, udt, nullable, default, identity, generated in cols:
        if name == "tenant_id":
            names.append(sql.Identifier(name))
            values.append(sql.SQL("%s"))
            params.append(tenant)
            continue
        if name in over and isinstance(over[name], str) and over[name].startswith("SQL:"):
            names.append(sql.Identifier(name))
            values.append(sql.SQL(over[name][4:]))
            continue
        if name in over:
            names.append(sql.Identifier(name))
            if dtype == "jsonb":
                values.append(sql.SQL("%s::jsonb"))
            else:
                values.append(sql.SQL("%s"))
            params.append(over[name])
            continue
        if default is not None or identity == "YES" or generated == "ALWAYS" or nullable == "YES":
            continue
        v = _dummy(dtype, udt)
        names.append(sql.Identifier(name))
        if v == "now":
            values.append(sql.SQL("now()"))
        elif v == "today":
            values.append(sql.SQL("current_date"))
        elif dtype == "jsonb":
            values.append(sql.SQL("%s::jsonb"))
            params.append(v)
        elif dtype == "ARRAY":
            values.append(sql.SQL("%s::" + ("text[]" if udt == "_text" else "int[]")))
            params.append(v)
        else:
            values.append(sql.SQL("%s"))
            params.append(v)
    if not names:
        return sql.SQL("INSERT INTO {} DEFAULT VALUES").format(sql.Identifier(table)), []
    query = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
        sql.Identifier(table), sql.SQL(", ").join(names), sql.SQL(", ").join(values)
    )
    return query, params


@pytest.fixture
async def two(db: Database, owner_dsn: str):
    """Two businesses, A and B, with a canary row of A in every table that can hold one."""
    a = await tenants.create_tenant("alpha", "Alpha Ltd.", created_by="test")
    b = await tenants.create_tenant("bravo", "Bravo Ltd.", created_by="test")
    seeded: dict[str, str] = {}
    with psycopg.connect(owner_dsn, autocommit=True) as conn:
        conn.execute(
            "SET session_replication_role = replica"
        )  # no triggers, no foreign keys: just rows
        for table in sorted(registry.TENANT | registry.MIXED):
            if table in (
                "system_controls",
                "tenant_settings",
            ):  # one per tenant, created with the tenant
                seeded[table] = "exists"
                continue
            q, p = canary_insert(conn, table, a["id"])
            try:
                conn.execute(q, p)
                seeded[table] = "inserted"
            except (
                psycopg.Error
            ) as exc:  # a table whose CHECKs need a hand-made row: say so, never hide
                seeded[table] = f"FAILED: {exc}"
        for table in sorted(registry.MIXED):  # a shared row too
            q, p = canary_insert(conn, table, None)
            try:
                conn.execute(q, p)
            except psycopg.Error as exc:
                seeded[f"{table} (shared)"] = f"FAILED: {exc}"
    return a, b, seeded


async def test_a_canary_row_of_business_a_is_in_every_table_the_tests_look_at(two):
    _, _, seeded = two
    failed = {t: why for t, why in seeded.items() if why.startswith("FAILED")}
    # otherwise the tables below are not being tested at all
    report = [f"{t}: {why.splitlines()[0][:230]}" for t, why in failed.items()]
    assert failed == {}, "\n".join(report)


# ----------------------------------------------------------------------------- B cannot see or touch A


TENANT_AND_MIXED = sorted(registry.TENANT | registry.MIXED)


async def changes_nothing(db: Database, statement: str, params: Any = None) -> bool:
    """A write that touches no row, or is refused outright: either way, nothing was changed."""
    try:
        return await db.execute(statement, params) == 0
    except psycopg.errors.InsufficientPrivilege:
        return True


@pytest.mark.parametrize("table", TENANT_AND_MIXED)
async def test_business_b_cannot_read_list_change_or_write_as_business_a(
    table: str, two, db: Database
):
    a, b, _ = two

    # A itself sees its canary (the check is not vacuous)
    with tenant_scope(a["id"]):
        mine = await db.fetch_val(f"SELECT count(*) FROM {table} WHERE tenant_id = %s", (a["id"],))  # noqa: S608
        assert mine >= 1

    with tenant_scope(b["id"]):
        # read / list / count / guess: nothing of A's
        assert (
            await db.fetch_val(f"SELECT count(*) FROM {table} WHERE tenant_id = %s", (a["id"],))
            == 0
        )  # noqa: S608
        rows = await db.fetch_all(f"SELECT tenant_id FROM {table}")  # noqa: S608
        assert all(r["tenant_id"] != a["id"] for r in rows), "business B listed a row of business A"
        # change / delete: A's rows are not there to be touched
        assert await changes_nothing(
            db, f"UPDATE {table} SET tenant_id = tenant_id WHERE tenant_id = %s", (a["id"],)
        )  # noqa: S608
        assert await changes_nothing(db, f"DELETE FROM {table} WHERE tenant_id = %s", (a["id"],))  # noqa: S608
        # move one of its own onto A, or write a row that is A's: refused by row security
        with psycopg.connect(db.owner_dsn, autocommit=True) as conn:  # type: ignore[attr-defined]
            q, p = canary_insert(conn, table, a["id"])
            text = q.as_string(conn)
            # the foreign-key visibility triggers would answer first; this asks the policy itself
            conn.execute(f"ALTER TABLE {table} DISABLE TRIGGER USER")  # noqa: S608
        try:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                await db.execute(text.replace("%", "%%").replace("%%s", "%s"), p)
        finally:
            with psycopg.connect(db.owner_dsn, autocommit=True) as conn:  # type: ignore[attr-defined]
                conn.execute(f"ALTER TABLE {table} ENABLE TRIGGER USER")  # noqa: S608


@pytest.mark.parametrize("table", TENANT_AND_MIXED)
async def test_with_no_tenant_set_a_query_returns_nothing(table: str, two, db: Database):
    """A forgotten scope fails closed: nothing comes back, and nothing can be written."""
    with no_scope():
        rows = await db.fetch_all(f"SELECT * FROM {table}")  # noqa: S608
        if table in registry.MIXED:
            assert all(r["tenant_id"] is None for r in rows)  # only shared rows, never a business's
        else:
            assert rows == []
        assert await changes_nothing(db, f"DELETE FROM {table}")  # noqa: S608


@pytest.mark.parametrize("table", sorted(registry.MIXED))
async def test_a_business_sees_shared_rows_and_its_own_but_cannot_change_a_shared_one(
    table: str, two, db: Database
):
    a, b, _ = two
    with tenant_scope(b["id"]):
        assert await db.fetch_val(f"SELECT count(*) FROM {table} WHERE tenant_id IS NULL") >= 1  # noqa: S608
        assert await changes_nothing(
            db, f"UPDATE {table} SET tenant_id = tenant_id WHERE tenant_id IS NULL"
        )  # noqa: S608
        assert await changes_nothing(db, f"DELETE FROM {table} WHERE tenant_id IS NULL")  # noqa: S608
    # a business cannot publish a row (turn its own into a shared one); the foreign-key visibility triggers
    # would answer first, so they are off for this one statement and the policy itself is what refuses
    with psycopg.connect(db.owner_dsn, autocommit=True) as conn:  # type: ignore[attr-defined]
        conn.execute(f"ALTER TABLE {table} DISABLE TRIGGER USER")  # noqa: S608
    try:
        with tenant_scope(a["id"]):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                await db.execute(
                    f"UPDATE {table} SET tenant_id = NULL WHERE tenant_id = %s", (a["id"],)
                )  # noqa: S608
    finally:
        with psycopg.connect(db.owner_dsn, autocommit=True) as conn:  # type: ignore[attr-defined]
            conn.execute(f"ALTER TABLE {table} ENABLE TRIGGER USER")  # noqa: S608


@pytest.mark.parametrize("table", sorted(registry.SHARED))
async def test_shared_tender_data_is_read_only_to_a_business(
    table: str, two, owner_dsn: str, db: Database
):
    a, _, _ = two
    with psycopg.connect(owner_dsn, autocommit=True) as conn:
        conn.execute("SET session_replication_role = replica")
        q, p = canary_insert(conn, table, None)
        conn.execute(q, p)
        text = q.as_string(conn)
    with tenant_scope(a["id"]):
        assert (
            await db.fetch_val(f"SELECT count(*) FROM {table}") >= 1
        )  # reading is allowed: it is public  # noqa: S608
        key = "code" if table in ("naics_reference", "department_reference") else "id"
        assert await changes_nothing(db, f"UPDATE {table} SET {key} = {key}")  # noqa: S608
        assert await changes_nothing(db, f"DELETE FROM {table}")  # noqa: S608
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            await db.execute(text.replace("%", "%%").replace("%%s", "%s"), p)


@pytest.mark.parametrize("table", sorted(registry.PLATFORM))
async def test_the_platforms_own_tables_are_closed_to_a_business(table: str, two, db: Database):
    a, _, _ = two
    with tenant_scope(a["id"]):
        if table == "platform_controls":  # every business's code reads it (it overrides theirs)
            assert await db.fetch_val("SELECT count(*) FROM platform_controls") == 1
            assert await changes_nothing(db, "UPDATE platform_controls SET kill_switch = true")
            return
        if table == "tenants":
            assert [r["id"] for r in await db.fetch_all("SELECT id FROM tenants")] == [a["id"]]
            assert await changes_nothing(db, "UPDATE tenants SET status = 'suspended'")
            return
        assert await db.fetch_all(f"SELECT * FROM {table}") == []  # noqa: S608
        assert await changes_nothing(db, f"DELETE FROM {table}")  # noqa: S608


# ----------------------------------------------------------------------------- the platform sees no content


async def test_platform_work_sees_no_tenant_owned_row(two, db: Database):
    """Platform scope is for shared tender data and administering businesses: it reads no business's bids."""
    with platform_scope():
        for table in sorted(registry.TENANT):
            if table == "support_grants":
                continue  # staff may read grants (they say whether they may look); they hold no content
            rows = await db.fetch_all(f"SELECT tenant_id FROM {table}")  # noqa: S608
            assert rows == [], f"platform work could read {table}"
