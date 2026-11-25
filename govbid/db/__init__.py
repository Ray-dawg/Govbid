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


class DatabaseNotInitialised(RuntimeError):
    """Raised when code asks for the database before the app opened it."""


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
            cur = await conn.execute(sql, params)
            return list(await cur.fetchall()) if cur.description else []

    async def fetch_one(self, sql: str, params: Params = None) -> dict[str, Any] | None:
        async with self._pool.connection() as conn:
            cur = await conn.execute(sql, params)
            return await cur.fetchone() if cur.description else None

    async def fetch_val(self, sql: str, params: Params = None) -> Any:
        row = await self.fetch_one(sql, params)
        return next(iter(row.values())) if row else None

    async def execute(self, sql: str, params: Params = None) -> int:
        async with self._pool.connection() as conn:
            cur = await conn.execute(sql, params)
            return cur.rowcount

    # -- multi-statement transactions ---------------------------------------

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[AsyncConnection]:
        """Yield a connection inside a transaction; commits on success, rolls back on error."""
        async with self._pool.connection() as conn:
            async with conn.transaction():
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


async def open_db(dsn: str, *, min_size: int = 1, max_size: int = 10) -> Database:
    db = await Database.connect(dsn, min_size=min_size, max_size=max_size)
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
