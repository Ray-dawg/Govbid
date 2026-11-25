"""Users, sessions, login. Sessions are opaque random bearer tokens stored only as sha256.

Fail closed: any problem resolving a token means "not authenticated". Login failures are
indistinguishable to the caller (unknown user, wrong password, locked, disabled) and every
attempt is written to the append-only audit log.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from govbid.auth.passwords import burn_equivalent_work, hash_password, verify_password
from govbid.config import get_settings
from govbid.db import Database, get_db
from govbid.safety import audit


class InvalidCredentials(Exception):
    """Deliberately generic: never says which part was wrong."""


class UserExists(Exception):
    pass


@dataclass(frozen=True)
class Principal:
    user_id: str
    email: str
    role: str
    session_id: str

    @property
    def actor(self) -> str:
        return f"user:{self.email}"


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _normalise_email(email: str) -> str:
    email = (email or "").strip()
    if "@" not in email or len(email) > 254 or any(c.isspace() for c in email):
        raise ValueError("a valid email address is required")
    return email


async def create_user(
    email: str, password: str, *, role: str = "admin", db: Database | None = None
) -> dict[str, Any]:
    db = db or get_db()
    email = _normalise_email(email)
    password_hash = hash_password(password)  # raises WeakPassword
    row = await db.fetch_one(
        """
        INSERT INTO users (email, password_hash, role) VALUES (%s, %s, %s)
        ON CONFLICT ((lower(email))) DO NOTHING
        RETURNING id, email, role, is_active, created_at
        """,
        (email, password_hash, role),
    )
    if row is None:
        raise UserExists(f"a user with email {email!r} already exists")
    await audit.record("auth", "system", subject="user_created", detail={"email": email}, db=db)
    return row


async def login(
    email: str, password: str, *, client_ip: str | None = None, db: Database | None = None
) -> tuple[str, Principal, datetime]:
    """Return ``(token, principal, expires_at)`` or raise :class:`InvalidCredentials`."""
    db = db or get_db()
    settings = get_settings()
    email = (email or "").strip()
    user = await db.fetch_one("SELECT * FROM users WHERE lower(email) = lower(%s)", (email,))

    if user is None:
        burn_equivalent_work(password)
        await audit.record(
            "auth", f"anonymous:{client_ip or '?'}", subject="login_failed",
            detail={"email": email[:254], "reason": "unknown_user"}, db=db,
        )  # fmt: skip
        raise InvalidCredentials

    locked = user["locked_until"] is not None and await db.fetch_val(
        "SELECT %s > now()", (user["locked_until"],)
    )
    password_ok = verify_password(password, user["password_hash"])  # always run: constant work

    if locked or not user["is_active"] or not password_ok:
        reason = "locked" if locked else "inactive" if not user["is_active"] else "bad_password"
        if not password_ok and not locked:
            await db.execute(
                """
                UPDATE users
                   SET failed_attempts = failed_attempts + 1,
                       locked_until = CASE WHEN failed_attempts + 1 >= %s
                                           THEN now() + make_interval(mins => %s)
                                           ELSE locked_until END
                 WHERE id = %s
                """,
                (settings.LOGIN_MAX_FAILURES, settings.LOGIN_LOCKOUT_MINUTES, user["id"]),
            )
        await audit.record(
            "auth", f"user:{user['email']}", subject="login_failed",
            detail={"reason": reason, "ip": client_ip}, db=db,
        )  # fmt: skip
        raise InvalidCredentials

    token = secrets.token_urlsafe(32)
    row = await db.fetch_one(
        """
        INSERT INTO sessions (user_id, token_hash, expires_at, client_ip)
        VALUES (%s, %s, now() + make_interval(hours => %s), %s)
        RETURNING id, expires_at
        """,
        (user["id"], _token_hash(token), settings.SESSION_TTL_HOURS, client_ip),
    )
    await db.execute(
        "UPDATE users SET failed_attempts = 0, locked_until = NULL, last_login_at = now() "
        "WHERE id = %s",
        (user["id"],),
    )
    await audit.record(
        "auth", f"user:{user['email']}", subject="login", detail={"ip": client_ip}, db=db
    )
    principal = Principal(str(user["id"]), user["email"], user["role"], str(row["id"]))
    return token, principal, row["expires_at"]


async def principal_for_token(token: str, *, db: Database | None = None) -> Principal | None:
    """The principal behind a live session, or None. Never raises on bad input."""
    if not token or len(token) > 512:
        return None
    db = db or get_db()
    row = await db.fetch_one(
        """
        SELECT s.id AS session_id, u.id AS user_id, u.email, u.role
          FROM sessions s JOIN users u ON u.id = s.user_id
         WHERE s.token_hash = %s AND s.revoked_at IS NULL AND s.expires_at > now()
           AND u.is_active
        """,
        (_token_hash(token),),
    )
    if row is None:
        return None
    await db.execute("UPDATE sessions SET last_seen_at = now() WHERE id = %s", (row["session_id"],))
    return Principal(str(row["user_id"]), row["email"], row["role"], str(row["session_id"]))


async def logout(principal: Principal, *, db: Database | None = None) -> None:
    db = db or get_db()
    await db.execute(
        "UPDATE sessions SET revoked_at = now() WHERE id = %s AND revoked_at IS NULL",
        (principal.session_id,),
    )
    await audit.record("auth", principal.actor, subject="logout", db=db)


async def count_users(*, db: Database | None = None) -> int:
    return int(await (db or get_db()).fetch_val("SELECT count(*) FROM users"))
