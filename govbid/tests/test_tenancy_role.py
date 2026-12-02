"""Phase 9M: the application's database role cannot bypass row-level security, and the application will not
start as a role that could.

Isolation that rests on every query remembering a WHERE clause is only as good as the last query written. These
tests connect exactly as the application does and try everything that would take the policies away.
"""

from __future__ import annotations

import psycopg
import pytest

from govbid.config import get_settings
from govbid.db import Database, PrivilegedDatabaseRole, assert_unprivileged_role, open_db
from govbid.tenancy import registry

from .tenancy_helpers import new_tenant


def app_connection(db_dsn: str) -> psycopg.Connection:
    return psycopg.connect(db_dsn, autocommit=True)


def test_the_application_role_is_unprivileged_and_owns_nothing(db_dsn: str, db):
    with app_connection(db_dsn) as c:
        who, superuser, bypass, createrole, createdb, login = c.execute(
            "SELECT current_user, rolsuper, rolbypassrls, rolcreaterole, rolcreatedb, rolcanlogin "
            "FROM pg_roles WHERE rolname = current_user"
        ).fetchone()
        assert who == "govbid_app" and login
        assert not (superuser or bypass or createrole or createdb)
        owned = c.execute(
            "SELECT count(*) FROM pg_tables WHERE tableowner = current_user"
        ).fetchone()[0]
        assert owned == 0, (
            "the application role owns tables, and an owner is not bound by row-level security"
        )
        member_of_privileged = c.execute(
            "SELECT count(*) FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.roleid "
            "WHERE m.member = (SELECT oid FROM pg_roles WHERE rolname = current_user) "
            "AND (r.rolsuper OR r.rolbypassrls)"
        ).fetchone()[0]
        assert member_of_privileged == 0


@pytest.mark.parametrize(
    "statement",
    [
        "ALTER TABLE bid_state DISABLE ROW LEVEL SECURITY",
        "ALTER TABLE bid_state NO FORCE ROW LEVEL SECURITY",
        "DROP POLICY tenant_isolation ON bid_state",
        "CREATE POLICY let_me_in ON bid_state USING (true)",
        "ALTER ROLE govbid_app BYPASSRLS",
        "ALTER ROLE govbid_app SUPERUSER",
        "SET ROLE postgres",
        "CREATE TABLE sneaky (id int)",
        "CREATE FUNCTION sneaky() RETURNS int LANGUAGE sql AS 'SELECT 1'",
        "DROP TABLE bid_state",
        "TRUNCATE bid_state",
        "ALTER TABLE bid_state OWNER TO govbid_app",
        "SELECT * FROM schema_migrations",
        "SELECT * FROM pg_authid",
        "ALTER TABLE audit_log DISABLE TRIGGER USER",
        "ALTER TABLE bid_state DISABLE TRIGGER trg_bid_state_guard_stage",
    ],
)
def test_the_application_role_cannot_take_row_level_security_or_a_guard_away(
    db_dsn: str, db, statement: str
):
    with app_connection(db_dsn) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(statement)


def test_the_application_role_cannot_hand_out_access_to_anyone_else(db_dsn: str, db):
    with app_connection(db_dsn) as c:
        c.execute(
            "GRANT ALL ON bid_state TO PUBLIC"
        )  # PostgreSQL only warns: the role has no grant option
        granted = c.execute(
            "SELECT count(*) FROM information_schema.role_table_grants "
            "WHERE grantee = 'PUBLIC' AND table_name = 'bid_state'"
        ).fetchone()[0]
        assert granted == 0


def test_turning_row_security_off_does_not_turn_it_off_for_this_role(db_dsn: str, db):
    """``SET row_security = off`` makes a query that WOULD be filtered an error, never an unfiltered answer."""
    with app_connection(db_dsn) as c:
        c.execute("SET row_security = off")
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level security"):
            c.execute("SELECT count(*) FROM bid_state").fetchone()


async def test_a_connection_that_names_no_tenant_sees_no_business_data(
    db_dsn: str, db: Database, owner_dsn: str
):
    """The application sets the tenant per transaction; a raw connection that never does gets nothing."""
    t = await new_tenant("quiet")
    with psycopg.connect(owner_dsn, autocommit=True) as o:
        o.execute("SET session_replication_role = replica")
        o.execute(
            "INSERT INTO kb_facts (tenant_id, kind, title, statement, created_by) "
            "VALUES (%s, 'capability', 'x', 'y', 'z')",
            (t.id,),
        )
        assert o.execute("SELECT count(*) FROM kb_facts").fetchone()[0] >= 1
    with app_connection(db_dsn) as c:
        for table in sorted(registry.TENANT):
            if table in ("tenants",):
                continue
            assert c.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0, table  # noqa: S608
        # a setting that is not a valid tenant makes the policy fail, never open
        c.execute("SET app.tenant_id = 'not-a-uuid'")
        with pytest.raises(psycopg.errors.InvalidTextRepresentation):
            c.execute("SELECT count(*) FROM kb_facts")


async def test_the_application_refuses_to_start_as_a_role_row_level_security_does_not_bind(
    owner_dsn: str, db_dsn: str, db, monkeypatch: pytest.MonkeyPatch
):
    # the table owner (the migrator) must not be what the API or the worker connects as
    with pytest.raises(PrivilegedDatabaseRole, match="owner of the tables|superuser"):
        await open_db(owner_dsn, min_size=1, max_size=1)
    # the unprivileged role is accepted
    opened = await open_db(db_dsn, min_size=1, max_size=1)
    await opened.close()
    # a developer may allow it on their own machine, loudly; production never may
    monkeypatch.setenv("DB_ALLOW_PRIVILEGED_ROLE", "true")
    get_settings.cache_clear()
    owner = await Database.connect(owner_dsn, min_size=1, max_size=1)
    try:
        await assert_unprivileged_role(owner)  # allowed (with a warning) in development
    finally:
        await owner.close()
    monkeypatch.setenv("APP_ENV", "production")
    get_settings.cache_clear()
    with pytest.raises(Exception, match="must not be set in production"):
        get_settings()
