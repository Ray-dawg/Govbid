"""Users, sessions, login. Sessions are opaque random bearer tokens stored only as sha256.

Every user belongs to exactly one tenant, and its session carries that tenant. The tenant that a request
works for is taken from the session and from nothing the client sends.

Fail closed: any problem resolving a token means "not authenticated". Login failures are
indistinguishable to the caller (unknown user, wrong password, locked, disabled, suspended tenant) and
every attempt is written to an append-only audit log: the tenant's own when the person is known, the
platform's when they are not.

Roles (per tenant):
  owner     everything, including users, controls, channels and company facts
  approver  works the bids and decides approvals; cannot change users, controls or channels
  viewer    reads only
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
from govbid.db.scope import platform_scope, require_tenant_id, tenant_scope
from govbid.safety import audit

ROLES = ("owner", "approver", "viewer")
_RANK = {"viewer": 0, "approver": 1, "owner": 2}


class InvalidCredentials(Exception):
    """Deliberately generic: never says which part was wrong."""


class UserExists(Exception):
    pass


class TenantSuspended(Exception):
    """The session is genuine but its tenant is suspended: the request is refused, not forgotten."""


@dataclass(frozen=True)
class Principal:
    user_id: str
    email: str
    role: str
    session_id: str
    tenant_id: str = ""
    csrf_hash: str | None = None

    @property
    def actor(self) -> str:
        return f"user:{self.email}"

    def at_least(self, role: str) -> bool:
        return _RANK.get(self.role, -1) >= _RANK[role]


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


_token_hash = token_hash  # kept for the modules that imported the private name


def normalise_email(email: str) -> str:
    email = (email or "").strip()
    if "@" not in email or len(email) > 254 or any(c.isspace() for c in email):
        raise ValueError("a valid email address is required")
    return email


async def create_user(
    email: str, password: str, *, role: str = "viewer", db: Database | None = None
) -> dict[str, Any]:
    """Create a user in the CURRENT tenant. The tenant is the scope's, never an argument."""
    db = db or get_db()
    if role not in ROLES:
        raise ValueError(f"role must be one of {ROLES}")
    email = normalise_email(email)
    password_hash = hash_password(password)  # raises WeakPassword
    require_tenant_id()
    # An address is one person in one business: refuse it if ANY tenant already has it, without saying
    # whose it is (the unique index is global; this check only gives a clean error).
    row = await db.fetch_one(
        """
        INSERT INTO users (email, password_hash, role) VALUES (%s, %s, %s)
        ON CONFLICT ((lower(email))) DO NOTHING
        RETURNING id, tenant_id, email, role, is_active, created_at
        """,
        (email, password_hash, role),
    )
    if row is None:
        raise UserExists(f"a user with email {email!r} already exists")
    await audit.record(
        "auth", "system", subject="user_created", detail={"email": email, "role": role}, db=db
    )
    return row


def new_csrf_token() -> str:
    return secrets.token_urlsafe(24)


async def login(
    email: str, password: str, *, client_ip: str | None = None, db: Database | None = None
) -> tuple[str, Principal, datetime, str]:
    """Return ``(token, principal, expires_at, csrf_token)`` or raise :class:`InvalidCredentials`."""
    db = db or get_db()
    settings = get_settings()
    email = (email or "").strip()
    # Sign-in happens before any tenant is known: this one lookup is a narrow database function that
    # returns exactly the person with this address (or nobody).
    user = await db.fetch_one("SELECT * FROM auth_find_user(%s)", (email[:254],))

    if user is None:
        burn_equivalent_work(password)
        with platform_scope(actor="system:login"):
            await audit.record(
                "auth", f"anonymous:{client_ip or '?'}", subject="login_failed",
                detail={"email": email[:254], "reason": "unknown_user"}, db=db,
            )  # fmt: skip
        raise InvalidCredentials

    with tenant_scope(user["tenant_id"], actor=f"user:{user['email']}"):
        locked = user["locked_until"] is not None and await db.fetch_val(
            "SELECT %s > now()", (user["locked_until"],)
        )
        password_ok = verify_password(password, user["password_hash"])  # always run: constant work
        suspended = user["tenant_status"] != "active"

        if locked or suspended or not user["is_active"] or not password_ok:
            reason = (
                "locked"
                if locked
                else "tenant_suspended"
                if suspended
                else "inactive"
                if not user["is_active"]
                else "bad_password"
            )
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
        csrf = new_csrf_token()
        row = await db.fetch_one(
            """
            INSERT INTO sessions (user_id, token_hash, csrf_hash, expires_at, client_ip)
            VALUES (%s, %s, %s, now() + make_interval(hours => %s), %s)
            RETURNING id, expires_at
            """,
            (
                user["id"],
                token_hash(token),
                token_hash(csrf),
                settings.SESSION_TTL_HOURS,
                client_ip,
            ),
        )
        await db.execute(
            "UPDATE users SET failed_attempts = 0, locked_until = NULL, last_login_at = now() "
            "WHERE id = %s",
            (user["id"],),
        )
        await audit.record(
            "auth", f"user:{user['email']}", subject="login", detail={"ip": client_ip}, db=db
        )
    principal = Principal(
        str(user["id"]),
        user["email"],
        user["role"],
        str(row["id"]),
        str(user["tenant_id"]),
        token_hash(csrf),
    )
    return token, principal, row["expires_at"], csrf


async def principal_for_token(token: str, *, db: Database | None = None) -> Principal | None:
    """The principal behind a live session, or None. Never raises on bad input.

    Raises :class:`TenantSuspended` for a genuine session of a suspended tenant, so the caller can say so.
    """
    if not token or len(token) > 512:
        return None
    db = db or get_db()
    row = await db.fetch_one("SELECT * FROM auth_find_session(%s)", (token_hash(token),))
    if row is None:
        return None
    if row["tenant_status"] != "active":
        raise TenantSuspended
    with tenant_scope(row["tenant_id"]):
        await db.execute(
            "UPDATE sessions SET last_seen_at = now() WHERE id = %s", (row["session_id"],)
        )
    return Principal(
        str(row["user_id"]),
        row["email"],
        row["role"],
        str(row["session_id"]),
        str(row["tenant_id"]),
        row["csrf_hash"],
    )


async def logout(principal: Principal, *, db: Database | None = None) -> None:
    db = db or get_db()
    await db.execute(
        "UPDATE sessions SET revoked_at = now() WHERE id = %s AND revoked_at IS NULL",
        (principal.session_id,),
    )
    await audit.record("auth", principal.actor, subject="logout", db=db)


async def may_release(principal: Principal, *, db: Database | None = None) -> bool:
    """May this person release a bid (the final send gate)? An owner, or a person the owner has given the
    release permission to by name. Looked up now, not read from the session, so taking the permission away
    takes effect at once."""
    row = await (db or get_db()).fetch_one(
        "SELECT role, can_release, is_active FROM users WHERE id = %s", (principal.user_id,)
    )
    return bool(row and row["is_active"] and (row["role"] == "owner" or row["can_release"]))


async def count_users(*, db: Database | None = None) -> int:
    return int(await (db or get_db()).fetch_val("SELECT count(*) FROM users"))


# ------------------------------------------------------------------ a tenant's own users


async def list_users(*, db: Database | None = None) -> list[dict[str, Any]]:
    return await (db or get_db()).fetch_all(
        "SELECT id, email, role, can_release, is_active, last_login_at, created_at FROM users "
        "ORDER BY created_at, id"
    )


async def _owner_count(db: Database, *, excluding: Any = None) -> int:
    return int(
        await db.fetch_val(
            "SELECT count(*) FROM users WHERE role = 'owner' AND is_active "
            "AND (%s::uuid IS NULL OR id <> %s::uuid)",
            (excluding, excluding),
        )
    )


class LastOwner(Exception):
    """A change that would leave the tenant with nobody who can manage it."""


async def update_user(
    user_id: Any,
    *,
    role: str | None = None,
    is_active: bool | None = None,
    can_release: bool | None = None,
    actor: str,
    db: Database | None = None,
) -> dict[str, Any] | None:
    """Change a user of the current tenant. A tenant always keeps at least one active owner."""
    db = db or get_db()
    if role is not None and role not in ROLES:
        raise ValueError(f"role must be one of {ROLES}")
    current = await db.fetch_one(
        "SELECT id, role, is_active, can_release FROM users WHERE id = %s", (user_id,)
    )
    if current is None:
        return None
    new_role = role if role is not None else current["role"]
    new_active = is_active if is_active is not None else current["is_active"]
    new_release = can_release if can_release is not None else current["can_release"]
    if can_release and new_role not in ("owner", "approver"):
        raise ValueError("only an owner or an approver can be given the release permission")
    if new_role == "viewer":
        new_release = (
            False  # moving someone to viewer takes the permission away; it is never kept silently
        )
    leaves_owner = current["role"] == "owner" and current["is_active"]
    still_owner = new_role == "owner" and new_active
    if leaves_owner and not still_owner and await _owner_count(db, excluding=user_id) == 0:
        raise LastOwner("a business must keep at least one active owner")
    row = await db.fetch_one(
        "UPDATE users SET role = %s, is_active = %s, can_release = %s WHERE id = %s "
        "RETURNING id, email, role, can_release, is_active, last_login_at, created_at",
        (new_role, new_active, new_release, user_id),
    )
    if row is not None and (new_active is False):
        # a deactivated person's sessions end now
        await db.execute(
            "UPDATE sessions SET revoked_at = now() WHERE user_id = %s AND revoked_at IS NULL",
            (user_id,),
        )
    await audit.record(
        "auth", actor, subject="user_updated",
        detail={"user_id": str(user_id), "role": new_role, "is_active": new_active,
                "can_release": new_release}, db=db,
    )  # fmt: skip
    return row
