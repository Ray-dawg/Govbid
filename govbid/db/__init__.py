"""
Database access for GovBid: a thin async wrapper over a psycopg3 connection pool.

There is exactly one way to reach the database from application code: the
:class:`Database` returned by :func:`get_db`. Repositories (``govbid.repo``) take a
``Database`` (or default to the global one) and run parameterised SQL. No SQL is ever
assembled from caller-supplied strings except through :func:`ident`, which only accepts
identifiers from an explicit allowlist.

Fail-closed: errors propagate. There is no "return an error dict and carry on".
"""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import AsyncIterator, Iterable, Sequence
from contextlib import asynccontextmanager
from typing import Any

from psycopg import AsyncConnection
from psycopg.adapt import Loader
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from govbid.db.scope import current_scope

logger = logging.getLogger(__name__)

# psycopg's async mode cannot run on the Windows ProactorEventLoop (the Windows default).
if sys.platform == "win32":  # pragma: no cover - platform specific
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

__all__ = [
    "Database",
    "Jsonb",
    "get_db",
    "set_db",
    "close_db",
    "open_db",
    "assert_unprivileged_role",
    "PrivilegedDatabaseRole",
    "vec_literal",
    "ident",
]

Params = Sequence[Any] | dict[str, Any] | None


class _FloatNumericLoader(Loader):
    """Load ``numeric`` as float. The application does float arithmetic on prices/weights."""

    def load(self, data: bytes | memoryview) -> float:
        return float(bytes(data).decode())


async def _configure(conn: AsyncConnection) -> None:
    conn.adapters.register_loader("numeric", _FloatNumericLoader)


async def _enter_scope(conn: AsyncConnection) -> None:
    """Tell PostgreSQL who this transaction works for.

    ``SET LOCAL`` lasts to the end of the transaction, so a pooled connection never carries one caller's
    tenant into the next caller's work. (Unlike a ``SELECT set_config(...)`` it is not a query, so a caller
    may still choose the transaction's isolation level afterwards.) The values are interpolated, not bound,
    because SET takes no parameters; they are safe: the tenant is a ``uuid.UUID`` rendered by Python (or
    empty) and the platform flag is one of two fixed words.
    """
    tenant, platform = current_scope().settings()
    await conn.execute(
        f"SET LOCAL app.tenant_id = '{tenant}'; SET LOCAL app.platform = '{platform}'"  # noqa: S608
    )


class DatabaseNotInitialised(RuntimeError):
    """Raised when code asks for the database before the app opened it."""


class PrivilegedDatabaseRole(RuntimeError):
    """The application is connected as a role that is not subject to row-level security.

    Tenant isolation is enforced by the database. A superuser, a role with BYPASSRLS, or the owner of the
    tables is exempt from it, so connecting as one would leave the isolation resting on application code
    alone. The API and the worker refuse to start that way.
    """


class Database:
    """Async pool wrapper. All rows come back as plain ``dict``."""

    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    @classmethod
    async def connect(cls, dsn: str, *, min_size: int = 1, max_size: int = 10) -> Database:
        if not dsn:
            raise DatabaseNotInitialised("No database DSN provided.")
        pool = AsyncConnectionPool(
            dsn,
            min_size=min_size,
            max_size=max_size,
            kwargs={"row_factory": dict_row, "autocommit": False},
            configure=_configure,
            open=False,
        )
        await pool.open(wait=True, timeout=15)
        return cls(pool)

    async def close(self) -> None:
        await self._pool.close()

    # -- single statements (each runs in its own short transaction) ----------

    async def fetch_all(self, sql: str, params: Params = None) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            await _enter_scope(conn)
            cur = await conn.execute(sql, params)
            return list(await cur.fetchall()) if cur.description else []

    async def fetch_one(self, sql: str, params: Params = None) -> dict[str, Any] | None:
        async with self._pool.connection() as conn:
            await _enter_scope(conn)
            cur = await conn.execute(sql, params)
            return await cur.fetchone() if cur.description else None

    async def fetch_val(self, sql: str, params: Params = None) -> Any:
        row = await self.fetch_one(sql, params)
        return next(iter(row.values())) if row else None

    async def execute(self, sql: str, params: Params = None) -> int:
        async with self._pool.connection() as conn:
            await _enter_scope(conn)
            cur = await conn.execute(sql, params)
            return cur.rowcount

    # -- multi-statement transactions ---------------------------------------

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[AsyncConnection]:
        """Yield a connection inside a transaction; commits on success, rolls back on error."""
        async with self._pool.connection() as conn:
            async with conn.transaction():
                await _enter_scope(conn)
                yield conn


_db: Database | None = None


def set_db(db: Database | None) -> None:
    global _db
    _db = db


def get_db() -> Database:
    """Return the process-wide database. Raises if the app has not opened one."""
    if _db is None:
        raise DatabaseNotInitialised(
            "Database is not initialised (call open_db() during app startup)."
        )
    return _db


async def assert_unprivileged_role(db: Database) -> None:
    """Refuse to run as a role that row-level security does not bind (unless explicitly allowed in dev)."""
    from govbid.config import get_settings

    row = await db.fetch_one(
        """
        SELECT current_user AS who, r.rolsuper, r.rolbypassrls,
               EXISTS (SELECT 1 FROM pg_tables t
                        WHERE t.schemaname = 'public' AND t.tableowner = current_user) AS owns_tables
          FROM pg_roles r WHERE r.rolname = current_user
        """
    )
    if row is None:
        raise PrivilegedDatabaseRole("could not determine the database role this connection uses")
    problems = [
        label
        for label, bad in (
            ("a superuser", row["rolsuper"]),
            ("a role with BYPASSRLS", row["rolbypassrls"]),
            ("the owner of the tables", row["owns_tables"]),
        )
        if bad
    ]
    if not problems:
        return
    s = get_settings()
    if s.DB_ALLOW_PRIVILEGED_ROLE and s.APP_ENV != "production":
        logger.warning(
            "connected as %s, which is %s: row-level security is NOT enforced on this connection",
            row["who"],
            " and ".join(problems),
        )
        return
    raise PrivilegedDatabaseRole(
        f"the database role {row['who']!r} is {' and '.join(problems)}, so row-level security would not "
        "protect one tenant from another. Connect as the unprivileged application role (govbid_app) "
        "and run migrations with DATABASE_MIGRATION_URL."
    )


async def open_db(dsn: str, *, min_size: int = 1, max_size: int = 10) -> Database:
    db = await Database.connect(dsn, min_size=min_size, max_size=max_size)
    try:
        await assert_unprivileged_role(db)
    except BaseException:
        await db.close()
        raise
    set_db(db)
    logger.info("Database pool opened")
    return db


async def close_db() -> None:
    global _db
    if _db is not None:
        await _db.close()
        _db = None
        logger.info("Database pool closed")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def vec_literal(vector: Iterable[float]) -> str:
    """Render a vector as a pgvector text literal, to be bound as ``%s::vector``."""
    return "[" + ",".join(repr(float(x)) for x in vector) + "]"


def ident(name: str, allowed: Iterable[str]) -> str:
    """Return ``name`` quoted as a SQL identifier iff it is in ``allowed``.

    The only sanctioned way to place a table/column name into SQL text.
    """
    if name not in set(allowed):
        raise ValueError(f"identifier {name!r} is not allowed")
    return '"' + name.replace('"', '""') + '"'
