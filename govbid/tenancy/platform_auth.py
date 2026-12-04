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

from govbid.auth import mfa
from govbid.auth.passwords import burn_equivalent_work, hash_password, verify_password
from govbid.auth.service import InvalidCredentials, MfaRequired, new_csrf_token, token_hash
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
    # whether this session showed a second factor when it was made (every staff session must)
    mfa_verified: bool = False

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
    email: str,
    password: str,
    *,
    client_ip: str | None = None,
    transport: str = "cookie",
    db: Database | None = None,
) -> tuple[str, StaffPrincipal, datetime, str]:
    """A staff member's password makes a session only where no second factor is needed, which is nowhere in
    production: every member of the staff must have one, so this raises :class:`MfaRequired` for the next step."""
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
        who = mfa.Who("staff", str(user["id"]), user["email"])
        enrolled = await mfa.is_enrolled(who, db=db)
        if enrolled or not mfa.allow_unenrolled():
            mfa.require_key()  # no key, no way to check a code: refuse rather than let the password through
            kind = "verify" if enrolled else "enrol"
            challenge, ttl = mfa.issue_challenge(who, kind, transport=transport)
            await audit.record(
                "auth", f"staff:{user['email']}", subject="staff_login_password_accepted",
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
) -> tuple[str, StaffPrincipal, datetime, str]:
    """Runs inside the platform scope."""
    token, csrf = secrets.token_urlsafe(32), new_csrf_token()
    row = await db.fetch_one(
        "INSERT INTO platform_sessions (staff_id, token_hash, csrf_hash, expires_at, client_ip, mfa_verified_at) "
        "VALUES (%s, %s, %s, now() + make_interval(hours => %s), %s, CASE WHEN %s THEN now() END) "
        "RETURNING id, expires_at",
        (
            user["id"],
            token_hash(token),
            token_hash(csrf),
            get_settings().PLATFORM_SESSION_TTL_HOURS,
            client_ip,
            mfa_verified,
        ),
    )
    await db.execute(
        "UPDATE platform_users SET failed_attempts = 0, locked_until = NULL, last_login_at = now() "
        "WHERE id = %s",
        (user["id"],),
    )
    await audit.record(
        "auth", f"staff:{user['email']}", subject="staff_login",
        detail={"ip": client_ip, "second_factor": method}, db=db,
    )  # fmt: skip
    return (
        token,
        StaffPrincipal(
            str(user["id"]), user["email"], str(row["id"]), token_hash(csrf), mfa_verified
        ),
        row["expires_at"],
        csrf,
    )


async def _checked_staff(db: Database, who: mfa.Who, client_ip: str | None) -> dict[str, Any]:
    """The staff member a half-finished sign-in is for, if they may still sign in (active, not locked)."""
    user = await db.fetch_one("SELECT * FROM platform_users WHERE id = %s", (who.id,))
    if user is None or user["email"] != who.email:
        raise InvalidCredentials
    locked = user["locked_until"] is not None and await db.fetch_val(
        "SELECT %s > now()", (user["locked_until"],)
    )
    if locked or not user["is_active"]:
        await audit.record(
            "auth", f"staff:{user['email']}", subject="staff_login_failed",
            detail={"reason": "locked" if locked else "inactive", "step": "second_factor", "ip": client_ip},
            db=db,
        )  # fmt: skip
        raise InvalidCredentials
    return user


async def complete_mfa_login(
    challenge: str, code: str, *, client_ip: str | None = None, db: Database | None = None
) -> tuple[str, StaffPrincipal, datetime, str, mfa.Verified, str]:
    db = db or get_db()
    settings = get_settings()
    try:
        who, transport = mfa.read_challenge(challenge, realm="staff", kind="verify")
    except mfa.InvalidChallenge:
        raise InvalidCredentials from None
    with platform_scope(actor="system:login"):
        user = await _checked_staff(db, who, client_ip)
        try:
            verified = await mfa.verify(who, code, db=db)
        except mfa.InvalidCode:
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
    db = db or get_db()
    try:
        who, transport = mfa.read_challenge(challenge, realm="staff", kind="enrol")
    except mfa.InvalidChallenge:
        raise InvalidCredentials from None
    with platform_scope(actor="system:login"):
        user = await _checked_staff(db, who, client_ip)
    return who, transport, user


async def complete_enrolment_login(
    challenge: str, code: str, *, client_ip: str | None = None, db: Database | None = None
) -> tuple[str, StaffPrincipal, datetime, str, list[str], str]:
    db = db or get_db()
    who, transport, user = await enrolment_for_challenge(challenge, client_ip=client_ip, db=db)
    with platform_scope(actor="system:login"):
        codes = await mfa.confirm(who, code, replace=False, db=db)
        token, principal, expires_at, csrf = await _open_session(
            db, user, client_ip=client_ip, mfa_verified=True, method="enrolment"
        )
    return token, principal, expires_at, csrf, codes, transport


def who_is(staff: StaffPrincipal) -> mfa.Who:
    return mfa.Who("staff", staff.staff_id, staff.email)


async def mfa_status(staff: StaffPrincipal, *, db: Database | None = None) -> mfa.Status:
    return await mfa.status(who_is(staff), required=True, db=db)


async def _count_failure(db: Database, staff_id: str) -> bool:
    """A wrong code counts toward the same lock-out as a wrong password. True if the member is now locked out."""
    settings = get_settings()
    with platform_scope(actor="system:session"):
        row = await db.fetch_one(
            """
            UPDATE platform_users
               SET failed_attempts = failed_attempts + 1,
                   locked_until = CASE WHEN failed_attempts + 1 >= %s
                                       THEN now() + make_interval(mins => %s)
                                       ELSE locked_until END
             WHERE id = %s
            RETURNING (locked_until IS NOT NULL AND locked_until > now()) AS locked
            """,
            (settings.LOGIN_MAX_FAILURES, settings.LOGIN_LOCKOUT_MINUTES, staff_id),
        )
    return bool(row and row["locked"])


async def _failed_proof(staff: StaffPrincipal, db: Database) -> None:
    """A signed-in member (or whoever holds their session) got the current code wrong when changing the factor or
    asking for recovery codes: that is guessing. Counted; at the limit the account is locked and every session ends."""
    locked = await _count_failure(db, staff.staff_id)
    with platform_scope(actor=staff.actor):
        await audit.record(
            "auth", staff.actor, subject="mfa_proof_failed", detail={"locked": locked}, db=db
        )
        if locked:
            await db.execute(
                "UPDATE platform_sessions SET revoked_at = now() WHERE staff_id = %s AND revoked_at IS NULL",
                (staff.staff_id,),
            )


async def begin_mfa_enrolment(
    staff: StaffPrincipal, code: str | None = None, *, db: Database | None = None
) -> mfa.Enrolment:
    """Replacing an active factor needs a code from the current authenticator now, not just a session that showed one."""
    db = db or get_db()
    try:
        return await mfa.begin(who_is(staff), replace=staff.mfa_verified, current_code=code, db=db)
    except mfa.InvalidCode:
        await _failed_proof(staff, db)
        raise


async def confirm_mfa_enrolment(
    staff: StaffPrincipal, code: str, *, db: Database | None = None
) -> list[str]:
    db = db or get_db()
    codes = await mfa.confirm(who_is(staff), code, replace=staff.mfa_verified, db=db)
    with platform_scope(actor=staff.actor):
        await db.execute(
            "UPDATE platform_sessions SET mfa_verified_at = COALESCE(mfa_verified_at, now()) WHERE id = %s",
            (staff.session_id,),
        )
    return codes


async def regenerate_mfa_recovery_codes(
    staff: StaffPrincipal, code: str, *, db: Database | None = None
) -> list[str]:
    db = db or get_db()
    try:
        return await mfa.regenerate_recovery_codes(who_is(staff), code, db=db)
    except mfa.InvalidCode:
        await _failed_proof(staff, db)
        raise


async def staff_for_token(token: str, *, db: Database | None = None) -> StaffPrincipal | None:
    if not token or len(token) > 512:
        return None
    db = db or get_db()
    with platform_scope(actor="system:session"):
        row = await db.fetch_one(
            "SELECT s.id AS session_id, u.id AS staff_id, u.email, s.csrf_hash, s.mfa_verified_at "
            "FROM platform_sessions s JOIN platform_users u ON u.id = s.staff_id "
            "WHERE s.token_hash = %s AND s.revoked_at IS NULL AND s.expires_at > now() AND u.is_active",
            (token_hash(token),),
        )
        if row is None:
            return None
        # every member of the staff must have shown a second factor; a session that did not is no session
        if row["mfa_verified_at"] is None and not mfa.allow_unenrolled():
            return None
        await db.execute(
            "UPDATE platform_sessions SET last_seen_at = now() WHERE id = %s", (row["session_id"],)
        )
    return StaffPrincipal(
        str(row["staff_id"]),
        row["email"],
        str(row["session_id"]),
        row["csrf_hash"],
        row["mfa_verified_at"] is not None,
    )


async def logout(staff: StaffPrincipal, *, db: Database | None = None) -> None:
    db = db or get_db()
    with platform_scope(actor=staff.actor):
        await db.execute(
            "UPDATE platform_sessions SET revoked_at = now() WHERE id = %s AND revoked_at IS NULL",
            (staff.session_id,),
        )
        await audit.record("auth", staff.actor, subject="staff_logout", db=db)
