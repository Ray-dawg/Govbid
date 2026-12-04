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

from govbid.auth import mfa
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


class MfaRequired(Exception):
    """The password was right, and no session exists yet: the person must show a second factor (``kind`` "verify")
    or, being required to have one and having none, set one up (``kind`` "enrol"). ``challenge`` carries the
    half-finished sign-in to the next request."""

    def __init__(self, challenge: str, kind: str, expires_in: int) -> None:
        super().__init__("a second factor is required")
        self.challenge, self.kind, self.expires_in = challenge, kind, expires_in


@dataclass(frozen=True)
class Principal:
    user_id: str
    email: str
    role: str
    session_id: str
    tenant_id: str = ""
    csrf_hash: str | None = None
    # whether this session showed a second factor when it was made
    mfa_verified: bool = False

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
    email: str,
    password: str,
    *,
    client_ip: str | None = None,
    transport: str = "cookie",
    db: Database | None = None,
) -> tuple[str, Principal, datetime, str]:
    """Return ``(token, principal, expires_at, csrf_token)`` or raise :class:`InvalidCredentials`.

    A person who has a second factor, or must have one, does not get a session from the password: this raises
    :class:`MfaRequired` carrying the challenge for the next step (:func:`complete_mfa_login`)."""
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

        # The password is right. A person who has a second factor (or must have one) gets no session yet.
        who = mfa.Who("user", str(user["id"]), user["email"], str(user["tenant_id"]))
        can_release = bool(
            await db.fetch_val("SELECT can_release FROM users WHERE id = %s", (user["id"],))
        )
        enrolled = await mfa.is_enrolled(who, db=db)
        required = mfa.required_for_user(user["role"], can_release)
        if enrolled or (required and not mfa.allow_unenrolled()):
            mfa.require_key()  # no key, no way to check a code: refuse rather than let the password through
            kind = "verify" if enrolled else "enrol"
            challenge, ttl = mfa.issue_challenge(who, kind, transport=transport)
            await audit.record(
                "auth", f"user:{user['email']}", subject="login_password_accepted",
                detail={"ip": client_ip, "next": kind}, db=db,
            )  # fmt: skip
            raise MfaRequired(challenge, kind, ttl)
        return await _open_session(db, user, client_ip=client_ip, mfa_verified=False, method=None)


async def _open_session(
    db: Database,
    user: dict[str, Any],
    *,
    client_ip: str | None,
    mfa_verified: bool,
    method: str | None,
) -> tuple[str, Principal, datetime, str]:
    """Make the session for a person who has passed every check. Runs inside the person's tenant scope."""
    settings = get_settings()
    token = secrets.token_urlsafe(32)
    csrf = new_csrf_token()
    row = await db.fetch_one(
        """
        INSERT INTO sessions (user_id, token_hash, csrf_hash, expires_at, client_ip, mfa_verified_at)
        VALUES (%s, %s, %s, now() + make_interval(hours => %s), %s, CASE WHEN %s THEN now() END)
        RETURNING id, expires_at
        """,
        (
            user["id"],
            token_hash(token),
            token_hash(csrf),
            settings.SESSION_TTL_HOURS,
            client_ip,
            mfa_verified,
        ),
    )
    await db.execute(
        "UPDATE users SET failed_attempts = 0, locked_until = NULL, last_login_at = now() "
        "WHERE id = %s",
        (user["id"],),
    )
    await audit.record(
        "auth", f"user:{user['email']}", subject="login",
        detail={"ip": client_ip, "second_factor": method}, db=db,
    )  # fmt: skip
    principal = Principal(
        str(user["id"]),
        user["email"],
        user["role"],
        str(row["id"]),
        str(user["tenant_id"]),
        token_hash(csrf),
        mfa_verified,
    )
    return token, principal, row["expires_at"], csrf


async def _checked_user(db: Database, who: mfa.Who) -> dict[str, Any]:
    """The person a half-finished sign-in is for (looked up again: the challenge only names them).

    Anything that does not match is the same generic refusal as a wrong password."""
    user = await db.fetch_one("SELECT * FROM auth_find_user(%s)", (who.email[:254],))
    if user is None or str(user["id"]) != who.id or str(user["tenant_id"]) != who.tenant_id:
        raise InvalidCredentials
    return user


async def _refuse_if_barred(db: Database, user: dict[str, Any], client_ip: str | None) -> None:
    locked = user["locked_until"] is not None and await db.fetch_val(
        "SELECT %s > now()", (user["locked_until"],)
    )
    if locked or user["tenant_status"] != "active" or not user["is_active"]:
        reason = (
            "locked"
            if locked
            else "tenant_suspended"
            if user["tenant_status"] != "active"
            else "inactive"
        )
        await audit.record(
            "auth", f"user:{user['email']}", subject="login_failed",
            detail={"reason": reason, "step": "second_factor", "ip": client_ip}, db=db,
        )  # fmt: skip
        raise InvalidCredentials


async def _count_failure(db: Database, user_id: Any) -> bool:
    """A wrong code counts toward the same lock-out as a wrong password. True if the person is now locked out."""
    settings = get_settings()
    row = await db.fetch_one(
        """
        UPDATE users
           SET failed_attempts = failed_attempts + 1,
               locked_until = CASE WHEN failed_attempts + 1 >= %s
                                   THEN now() + make_interval(mins => %s)
                                   ELSE locked_until END
         WHERE id = %s
        RETURNING (locked_until IS NOT NULL AND locked_until > now()) AS locked
        """,
        (settings.LOGIN_MAX_FAILURES, settings.LOGIN_LOCKOUT_MINUTES, user_id),
    )
    return bool(row and row["locked"])


async def _failed_proof(principal: Principal, db: Database) -> None:
    """A signed-in person (or whoever holds their session) got the current code wrong when changing the factor or
    asking for recovery codes. That is guessing, and is counted like any other: at the limit the account is locked
    and every session of the person ends, so a stolen session cannot go on guessing."""
    locked = await _count_failure(db, principal.user_id)
    await audit.record(
        "auth", principal.actor, subject="mfa_proof_failed", detail={"locked": locked}, db=db
    )
    if locked:
        await db.execute(
            "UPDATE sessions SET revoked_at = now() WHERE user_id = %s AND revoked_at IS NULL",
            (principal.user_id,),
        )


async def complete_mfa_login(
    challenge: str, code: str, *, client_ip: str | None = None, db: Database | None = None
) -> tuple[str, Principal, datetime, str, mfa.Verified, str]:
    """The second step: a code (or a recovery code) for a challenge from :func:`login`.

    Returns ``(token, principal, expires_at, csrf, verified, transport)``. Every refusal is
    :class:`InvalidCredentials`, and a wrong code counts toward the same lock-out as a wrong password."""
    db = db or get_db()
    try:
        who, transport = mfa.read_challenge(challenge, realm="user", kind="verify")
    except mfa.InvalidChallenge:
        raise InvalidCredentials from None
    with tenant_scope(who.tenant_id, actor=who.actor):
        user = await _checked_user(db, who)
        await _refuse_if_barred(db, user, client_ip)
        try:
            verified = await mfa.verify(who, code, db=db)
        except mfa.InvalidCode:
            await _count_failure(db, user["id"])
            await audit.record(
                "auth", f"user:{user['email']}", subject="login_failed",
                detail={"reason": "bad_second_factor", "ip": client_ip}, db=db,
            )  # fmt: skip
            raise InvalidCredentials from None
        token, principal, expires_at, csrf = await _open_session(
            db, user, client_ip=client_ip, mfa_verified=True, method=verified.method
        )
    return token, principal, expires_at, csrf, verified, transport


async def enrolment_for_challenge(
    challenge: str, *, client_ip: str | None = None, db: Database | None = None
) -> tuple[mfa.Who, str, dict[str, Any]]:
    """Check an *enrol* challenge and the person behind it. ``(who, transport, user)``; refusals are generic."""
    db = db or get_db()
    try:
        who, transport = mfa.read_challenge(challenge, realm="user", kind="enrol")
    except mfa.InvalidChallenge:
        raise InvalidCredentials from None
    with tenant_scope(who.tenant_id, actor=who.actor):
        user = await _checked_user(db, who)
        await _refuse_if_barred(db, user, client_ip)
    return who, transport, user


async def complete_enrolment_login(
    challenge: str, code: str, *, client_ip: str | None = None, db: Database | None = None
) -> tuple[str, Principal, datetime, str, list[str], str]:
    """First-time setup of a required factor at sign-in: show a code from the new secret, get the recovery
    codes (once) and a session. Returns ``(token, principal, expires_at, csrf, recovery_codes, transport)``.
    Refused if a factor has been set up meanwhile (an old enrol challenge cannot replace one)."""
    db = db or get_db()
    who, transport, user = await enrolment_for_challenge(challenge, client_ip=client_ip, db=db)
    with tenant_scope(who.tenant_id, actor=who.actor):
        codes = await mfa.confirm(who, code, replace=False, db=db)
        token, principal, expires_at, csrf = await _open_session(
            db, user, client_ip=client_ip, mfa_verified=True, method="enrolment"
        )
    return token, principal, expires_at, csrf, codes, transport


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
    # A person who must have a second factor (an owner, or anyone with the release permission) has no use of a session
    # that did not show one, however it came about: signed in before they were promoted, or by the password alone.
    # Checked here, on every request, so there is no path around it. (Local development and tests may waive it.)
    if (
        mfa.required_for_user(row["role"], row["can_release"])
        and row["mfa_verified_at"] is None
        and not mfa.allow_unenrolled()
    ):
        return None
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
        row["mfa_verified_at"] is not None,
    )


async def logout(principal: Principal, *, db: Database | None = None) -> None:
    db = db or get_db()
    await db.execute(
        "UPDATE sessions SET revoked_at = now() WHERE id = %s AND revoked_at IS NULL",
        (principal.session_id,),
    )
    await audit.record("auth", principal.actor, subject="logout", db=db)


# ------------------------------------------------------------------ the second factor, for a signed-in person


def who_is(principal: Principal) -> mfa.Who:
    return mfa.Who("user", principal.user_id, principal.email, principal.tenant_id)


async def mfa_required_for(principal: Principal, *, db: Database | None = None) -> bool:
    row = await (db or get_db()).fetch_one(
        "SELECT role, can_release FROM users WHERE id = %s", (principal.user_id,)
    )
    return bool(row and mfa.required_for_user(row["role"], row["can_release"]))


async def mfa_status(principal: Principal, *, db: Database | None = None) -> mfa.Status:
    db = db or get_db()
    return await mfa.status(
        who_is(principal), required=await mfa_required_for(principal, db=db), db=db
    )


async def begin_mfa_enrolment(
    principal: Principal, code: str | None = None, *, db: Database | None = None
) -> mfa.Enrolment:
    """Set up a factor from a signed-in session. Replacing a factor that is already active needs a session that showed
    it AND a code from the current authenticator now (``code``): a stolen session cannot swap in its own device. A wrong
    code counts toward the lock-out."""
    db = db or get_db()
    try:
        return await mfa.begin(
            who_is(principal), replace=principal.mfa_verified, current_code=code, db=db
        )
    except mfa.InvalidCode:
        await _failed_proof(principal, db)
        raise


async def confirm_mfa_enrolment(
    principal: Principal, code: str, *, db: Database | None = None
) -> list[str]:
    db = db or get_db()
    codes = await mfa.confirm(who_is(principal), code, replace=principal.mfa_verified, db=db)
    # they have just shown that they hold it: this session now counts as one that showed a second factor
    await db.execute(
        "UPDATE sessions SET mfa_verified_at = COALESCE(mfa_verified_at, now()) WHERE id = %s",
        (principal.session_id,),
    )
    return codes


async def regenerate_mfa_recovery_codes(
    principal: Principal, code: str, *, db: Database | None = None
) -> list[str]:
    db = db or get_db()
    try:
        return await mfa.regenerate_recovery_codes(who_is(principal), code, db=db)
    except mfa.InvalidCode:
        await _failed_proof(principal, db)
        raise


async def reset_user_mfa(
    user_id: Any, *, actor: str, reason: str, db: Database | None = None
) -> bool | None:
    """An owner takes a colleague's second factor away (they lost it and have no recovery code). Their sessions end
    and they set one up again at their next sign-in. None if there is no such person in this business. Never
    the caller's own: that is what the recovery codes are for."""
    db = db or get_db()
    row = await db.fetch_one("SELECT id, email FROM users WHERE id = %s", (user_id,))
    if row is None:
        return None
    who = mfa.Who("user", str(row["id"]), row["email"], str(require_tenant_id()))
    return await mfa.remove(who, by=actor, reason=reason, via="owner", db=db)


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
    rows = await (db or get_db()).fetch_all(
        "SELECT id, email, role, can_release, is_active, last_login_at, created_at, "
        "EXISTS (SELECT 1 FROM user_mfa m WHERE m.user_id = users.id AND m.confirmed_at IS NOT NULL) "
        "AS mfa_enrolled FROM users ORDER BY created_at, id"
    )
    for r in rows:  # who must have one follows from who they are (see govbid.auth.mfa)
        r["mfa_required"] = mfa.required_for_user(r["role"], r["can_release"])
    return rows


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
