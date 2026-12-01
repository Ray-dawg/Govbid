"""Platform staff: the people who run the service (not anyone's business).

Staff are a different kind of account from a tenant's users: separate table, separate sessions, separate
sign-in, a shorter session. A tenant user can never become staff and staff are never users of a tenant.
Staff manage tenants (create, suspend, export, usage, health) and the platform's own controls. They do
NOT see any tenant's bids, drafts, prices or facts unless that tenant has granted a time-limited support
grant (``govbid.tenancy.support``); every such look is recorded on both audit trails.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from govbid.auth.passwords import burn_equivalent_work, hash_password, verify_password
from govbid.auth.service import InvalidCredentials, new_csrf_token, token_hash
from govbid.config import get_settings
from govbid.db import Database, get_db
from govbid.db.scope import platform_scope
from govbid.safety import audit


class StaffExists(Exception):
    pass


@dataclass(frozen=True)
class StaffPrincipal:
    staff_id: str
    email: str
    session_id: str
    csrf_hash: str | None = None

    @property
    def actor(self) -> str:
        return f"staff:{self.email}"


def _email(value: str) -> str:
    value = (value or "").strip()
    if "@" not in value or len(value) > 254 or any(c.isspace() for c in value):
        raise ValueError("a valid email address is required")
    return value


async def create_staff(email: str, password: str, *, db: Database | None = None) -> dict[str, Any]:
    db = db or get_db()
    email = _email(email)
    pw = hash_password(password)
    with platform_scope(actor="system:cli"):
        row = await db.fetch_one(
            "INSERT INTO platform_users (email, password_hash) VALUES (%s, %s) "
            "ON CONFLICT ((lower(email))) DO NOTHING RETURNING id, email, created_at",
            (email, pw),
        )
        if row is None:
            raise StaffExists(f"a staff account for {email!r} already exists")
        await audit.record(
            "auth", "system:cli", subject="staff_created", detail={"email": email}, db=db
        )
    return row


async def login(
    email: str, password: str, *, client_ip: str | None = None, db: Database | None = None
) -> tuple[str, StaffPrincipal, datetime, str]:
    db = db or get_db()
    settings = get_settings()
    email = (email or "").strip()
    with platform_scope(actor="system:login"):
        user = await db.fetch_one(
            "SELECT * FROM platform_users WHERE lower(email) = lower(%s)", (email[:254],)
        )
        if user is None:
            burn_equivalent_work(password)
            await audit.record(
                "auth", f"anonymous:{client_ip or '?'}", subject="staff_login_failed",
                detail={"reason": "unknown_user"}, db=db,
            )  # fmt: skip
            raise InvalidCredentials
        locked = user["locked_until"] is not None and await db.fetch_val(
            "SELECT %s > now()", (user["locked_until"],)
        )
        ok = verify_password(password, user["password_hash"])
        if locked or not user["is_active"] or not ok:
            if not ok and not locked:
                await db.execute(
                    """
                    UPDATE platform_users
                       SET failed_attempts = failed_attempts + 1,
                           locked_until = CASE WHEN failed_attempts + 1 >= %s
                                               THEN now() + make_interval(mins => %s)
                                               ELSE locked_until END
                     WHERE id = %s
                    """,
                    (settings.LOGIN_MAX_FAILURES, settings.LOGIN_LOCKOUT_MINUTES, user["id"]),
                )
            await audit.record(
                "auth", f"staff:{user['email']}", subject="staff_login_failed",
                detail={"reason": "locked" if locked else "inactive" if not user["is_active"] else "bad_password"},
                db=db,
            )  # fmt: skip
            raise InvalidCredentials
        token, csrf = secrets.token_urlsafe(32), new_csrf_token()
        row = await db.fetch_one(
            "INSERT INTO platform_sessions (staff_id, token_hash, csrf_hash, expires_at, client_ip) "
            "VALUES (%s, %s, %s, now() + make_interval(hours => %s), %s) RETURNING id, expires_at",
            (
                user["id"],
                token_hash(token),
                token_hash(csrf),
                settings.PLATFORM_SESSION_TTL_HOURS,
                client_ip,
            ),
        )
        await db.execute(
            "UPDATE platform_users SET failed_attempts = 0, locked_until = NULL, last_login_at = now() "
            "WHERE id = %s",
            (user["id"],),
        )
        await audit.record("auth", f"staff:{user['email']}", subject="staff_login", db=db)
    return (
        token,
        StaffPrincipal(str(user["id"]), user["email"], str(row["id"]), token_hash(csrf)),
        row["expires_at"],
        csrf,
    )


async def staff_for_token(token: str, *, db: Database | None = None) -> StaffPrincipal | None:
    if not token or len(token) > 512:
        return None
    db = db or get_db()
    with platform_scope(actor="system:session"):
        row = await db.fetch_one(
            "SELECT s.id AS session_id, u.id AS staff_id, u.email, s.csrf_hash "
            "FROM platform_sessions s JOIN platform_users u ON u.id = s.staff_id "
            "WHERE s.token_hash = %s AND s.revoked_at IS NULL AND s.expires_at > now() AND u.is_active",
            (token_hash(token),),
        )
        if row is None:
            return None
        await db.execute(
            "UPDATE platform_sessions SET last_seen_at = now() WHERE id = %s", (row["session_id"],)
        )
    return StaffPrincipal(
        str(row["staff_id"]), row["email"], str(row["session_id"]), row["csrf_hash"]
    )


async def logout(staff: StaffPrincipal, *, db: Database | None = None) -> None:
    db = db or get_db()
    with platform_scope(actor=staff.actor):
        await db.execute(
            "UPDATE platform_sessions SET revoked_at = now() WHERE id = %s AND revoked_at IS NULL",
            (staff.session_id,),
        )
        await audit.record("auth", staff.actor, subject="staff_logout", db=db)
