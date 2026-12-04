"""Second-factor sign-in: who must have one, enrolling, proving it, recovery codes, and losing it.

Who: a *business* user is required to have a factor if they are an owner or hold the release permission (the final
send gate), and every *platform staff* member is. Anyone else may enrol if they want to; once they have, they are
always asked. The rule is computed from who the person is, not stored, so promoting someone cannot leave them
without the requirement (and the application checks it on every request, not only at sign-in: see
``principal_for_token``).

How a sign-in goes: the password alone never makes a session for someone who has, or must have, a factor. It makes
a short-lived **challenge** (sealed, expires in five minutes, carries nothing but who and what is expected next);
the person shows a code or a recovery code, and only then does a session exist. A person who must have a factor
and has none is given an *enrolment* challenge instead: they set one up, and are signed in by proving it works.

What a code can and cannot do: a TOTP code is accepted once (the step is recorded atomically, so two requests
with the same code cannot both win), a wrong code counts toward the same lock-out as a wrong password, and a
recovery code is good once and is stored only as a salted hash.

**Losing a factor.** There are exactly three ways back, and none is "support":
  1. a recovery code (signs in; the person then sets up the factor again);
  2. another *owner of the same business* resets it (a business user only; audited; the person's sessions end);
  3. the operator, at the command line of the deployment (``python -m govbid.auth reset-mfa``), which needs the
     service's own credentials, a name and a stated reason, and is written to both audit trails.
A support grant (read-only, owner-granted) is consulted by none of them and could perform none of them. Staff cannot
reset a business user's factor, and staff cannot reset another staff member's.
"""

from __future__ import annotations

import hmac
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from govbid.auth import secretbox, totp
from govbid.config import get_settings
from govbid.db import Database, get_db
from govbid.db.scope import platform_scope, tenant_scope
from govbid.safety import audit

logger = logging.getLogger(__name__)

CHALLENGE_PURPOSE = "mfa-challenge"
FACTOR_SEAL = "totp-secret"


class MfaError(Exception):
    """Base for the refusals below. The text is safe to show a person."""


class InvalidCode(MfaError):
    """Not a code that works now: wrong, expired, already used. Deliberately never says which."""


class InvalidChallenge(MfaError):
    """The half-finished sign-in is not valid any more (too old, damaged, or for something else)."""


class CodeRequired(MfaError):
    """Replacing an active factor needs a code from the current one, and none was given. Not a wrong guess."""


class AlreadyEnrolled(MfaError):
    """A factor is already active. Replacing it needs a session that has shown the current one."""


class NothingToConfirm(MfaError):
    """No enrolment is in progress."""


@dataclass(frozen=True)
class Who:
    """The person a factor belongs to: a user of one business, or a member of the platform's staff."""

    kind: str  # "user" | "staff"
    id: str
    email: str
    tenant_id: str = ""

    @property
    def actor(self) -> str:
        return f"{'user' if self.kind == 'user' else 'staff'}:{self.email}"

    @property
    def label(self) -> str:
        return f"{self.kind}:{self.id}"


@dataclass(frozen=True)
class Status:
    enrolled: bool
    required: bool
    recovery_codes_left: int
    enrolling: bool


@dataclass(frozen=True)
class Enrolment:
    secret: str
    uri: str
    issuer: str
    account: str


@dataclass(frozen=True)
class Verified:
    method: str  # "totp" | "recovery"
    recovery_codes_left: int


@contextmanager
def scope_for(who: Who) -> Iterator[None]:
    """Work as the person's own scope: a business user's business, or the platform for staff."""
    if who.kind == "user":
        with tenant_scope(who.tenant_id, actor=who.actor):
            yield
    else:
        with platform_scope(actor=who.actor):
            yield


def required_for_user(role: str, can_release: bool) -> bool:
    """Must this business user have a second factor?"""
    return role == "owner" or bool(can_release)


def allow_unenrolled() -> bool:
    """Local development and tests only (refused when APP_ENV is production)."""
    return get_settings().MFA_ALLOW_UNENROLLED


# ------------------------------------------------------------------------------- the secret at rest


def _seal_secret(who: Who, secret: str) -> str:
    return secretbox.seal(
        {"who": who.label, "tenant": who.tenant_id, "secret": secret}, purpose=FACTOR_SEAL
    )


def _open_secret(who: Who, sealed: str) -> str:
    try:
        data = secretbox.unseal(sealed, purpose=FACTOR_SEAL)
    except secretbox.Unsealable:
        logger.error("a stored second-factor secret cannot be opened (%s)", who.label)
        raise InvalidCode from None
    if data.get("who") != who.label or data.get("tenant") != who.tenant_id:
        # a sealed secret copied into somebody else's row: refuse, never use
        logger.error("a stored second-factor secret does not belong to %s", who.label)
        raise InvalidCode
    return str(data.get("secret") or "")


# ------------------------------------------------------------------------------- the challenge


def issue_challenge(who: Who, kind: str, *, transport: str = "cookie") -> tuple[str, int]:
    """A sealed, short-lived token for a sign-in that has shown the password and nothing more.

    ``kind`` is "verify" (a factor exists: show a code) or "enrol" (one is required and none exists)."""
    if kind not in ("verify", "enrol"):
        raise ValueError(kind)
    token = secretbox.seal(
        {
            "kind": kind,
            "sub": who.kind,
            "id": who.id,
            "email": who.email,
            "tid": who.tenant_id,
            "transport": transport,
        },
        purpose=CHALLENGE_PURPOSE,
    )
    return token, get_settings().MFA_CHALLENGE_SECONDS


def read_challenge(token: str, *, realm: str, kind: str) -> tuple[Who, str]:
    """Who the challenge is for and which transport the sign-in asked for. Raises :class:`InvalidChallenge`.

    ``realm`` is "user" or "staff": a staff challenge never opens at the business door, nor the reverse."""
    try:
        data = secretbox.unseal(
            token, purpose=CHALLENGE_PURPOSE, max_age_seconds=get_settings().MFA_CHALLENGE_SECONDS
        )
    except secretbox.Unsealable:
        raise InvalidChallenge from None
    if data.get("sub") != realm or data.get("kind") != kind:
        raise InvalidChallenge
    who = Who(realm, str(data.get("id", "")), str(data.get("email", "")), str(data.get("tid", "")))
    if not who.id or (realm == "user" and not who.tenant_id):
        raise InvalidChallenge
    return who, str(data.get("transport") or "cookie")


# ------------------------------------------------------------------------------- reading and writing the rows
# Two near-identical sets of statements, one per kind of person, written out in full so that every statement is a
# literal (nothing is assembled from text).


async def _row(db: Database, who: Who):
    if who.kind == "user":
        return await db.fetch_one(
            "SELECT secret_enc, pending_secret_enc, confirmed_at, last_used_step "
            "FROM user_mfa WHERE user_id = %s",
            (who.id,),
        )
    return await db.fetch_one(
        "SELECT secret_enc, pending_secret_enc, confirmed_at, last_used_step "
        "FROM platform_user_mfa WHERE staff_id = %s",
        (who.id,),
    )


async def _codes_left(db: Database, who: Who) -> int:
    if who.kind == "user":
        n = await db.fetch_val(
            "SELECT count(*) FROM user_recovery_codes WHERE user_id = %s AND used_at IS NULL",
            (who.id,),
        )
    else:
        n = await db.fetch_val(
            "SELECT count(*) FROM platform_recovery_codes WHERE staff_id = %s AND used_at IS NULL",
            (who.id,),
        )
    return int(n or 0)


async def _start(db: Database, who: Who, sealed: str, *, replace: bool) -> bool:
    """Record a secret being set up. Refused (False) if a factor is active and ``replace`` is not allowed."""
    if who.kind == "user":
        n = await db.execute(
            "INSERT INTO user_mfa (user_id, pending_secret_enc) VALUES (%s, %s) "
            "ON CONFLICT (user_id) DO UPDATE SET pending_secret_enc = EXCLUDED.pending_secret_enc "
            "WHERE user_mfa.confirmed_at IS NULL OR %s",
            (who.id, sealed, replace),
        )
    else:
        n = await db.execute(
            "INSERT INTO platform_user_mfa (staff_id, pending_secret_enc) VALUES (%s, %s) "
            "ON CONFLICT (staff_id) DO UPDATE SET pending_secret_enc = EXCLUDED.pending_secret_enc "
            "WHERE platform_user_mfa.confirmed_at IS NULL OR %s",
            (who.id, sealed, replace),
        )
    return n == 1


async def _advance(db: Database, who: Who, step: int) -> bool:
    """Accept this step, once. True only for the one request that moved the counter forward."""
    if who.kind == "user":
        n = await db.execute(
            "UPDATE user_mfa SET last_used_step = %s "
            "WHERE user_id = %s AND last_used_step < %s AND secret_enc IS NOT NULL",
            (step, who.id, step),
        )
    else:
        n = await db.execute(
            "UPDATE platform_user_mfa SET last_used_step = %s "
            "WHERE staff_id = %s AND last_used_step < %s AND secret_enc IS NOT NULL",
            (step, who.id, step),
        )
    return n == 1


async def _activate(conn, who: Who, pending: str, step: int, *, replace: bool) -> bool:
    """Make the pending secret the active one (and record the code that proved it), only if it is still the
    pending one and, unless replacing, no factor became active meanwhile."""
    if who.kind == "user":
        cur = await conn.execute(
            "UPDATE user_mfa SET secret_enc = pending_secret_enc, pending_secret_enc = NULL, "
            "confirmed_at = now(), last_used_step = %s "
            "WHERE user_id = %s AND pending_secret_enc = %s AND (confirmed_at IS NULL OR %s)",
            (step, who.id, pending, replace),
        )
    else:
        cur = await conn.execute(
            "UPDATE platform_user_mfa SET secret_enc = pending_secret_enc, pending_secret_enc = NULL, "
            "confirmed_at = now(), last_used_step = %s "
            "WHERE staff_id = %s AND pending_secret_enc = %s AND (confirmed_at IS NULL OR %s)",
            (step, who.id, pending, replace),
        )
    return cur.rowcount == 1


async def _replace_codes(conn, who: Who, hashed: list[tuple[str, str]]) -> None:
    if who.kind == "user":
        await conn.execute("DELETE FROM user_recovery_codes WHERE user_id = %s", (who.id,))
        for salt, digest in hashed:
            await conn.execute(
                "INSERT INTO user_recovery_codes (user_id, salt, code_hash) VALUES (%s, %s, %s)",
                (who.id, salt, digest),
            )
    else:
        await conn.execute("DELETE FROM platform_recovery_codes WHERE staff_id = %s", (who.id,))
        for salt, digest in hashed:
            await conn.execute(
                "INSERT INTO platform_recovery_codes (staff_id, salt, code_hash) VALUES (%s, %s, %s)",
                (who.id, salt, digest),
            )


async def _unused_codes(db: Database, who: Who):
    if who.kind == "user":
        return await db.fetch_all(
            "SELECT id, salt, code_hash FROM user_recovery_codes WHERE user_id = %s AND used_at IS NULL",
            (who.id,),
        )
    return await db.fetch_all(
        "SELECT id, salt, code_hash FROM platform_recovery_codes WHERE staff_id = %s AND used_at IS NULL",
        (who.id,),
    )


async def _spend(db: Database, who: Who, code_id) -> bool:
    if who.kind == "user":
        n = await db.execute(
            "UPDATE user_recovery_codes SET used_at = now() WHERE id = %s AND user_id = %s AND used_at IS NULL",
            (code_id, who.id),
        )
    else:
        n = await db.execute(
            "UPDATE platform_recovery_codes SET used_at = now() WHERE id = %s AND staff_id = %s AND used_at IS NULL",
            (code_id, who.id),
        )
    return n == 1


# ------------------------------------------------------------------------------- the public operations


async def status(who: Who, *, required: bool, db: Database | None = None) -> Status:
    db = db or get_db()
    with scope_for(who):
        row = await _row(db, who)
        left = await _codes_left(db, who)
    return Status(
        enrolled=bool(row and row["confirmed_at"] is not None and row["secret_enc"]),
        required=required,
        recovery_codes_left=left,
        enrolling=bool(row and row["pending_secret_enc"]),
    )


async def is_enrolled(who: Who, *, db: Database | None = None) -> bool:
    db = db or get_db()
    with scope_for(who):
        row = await _row(db, who)
    return bool(row and row["confirmed_at"] is not None and row["secret_enc"])


async def prove_current(who: Who, code: str, *, db: Database | None = None) -> None:
    """Show that this person holds their CURRENT authenticator right now: a code from it, not a recovery code, and the
    step is spent. This is the re-authentication that changing the factor, or minting recovery codes, needs: a session
    that showed a factor hours ago (or was stolen since) is not enough. Raises :class:`InvalidCode`."""
    db = db or get_db()
    with scope_for(who):
        row = await _row(db, who)
        if row is None or row["confirmed_at"] is None or not row["secret_enc"]:
            raise InvalidCode
        step = totp.check(
            _open_secret(who, row["secret_enc"]), code, last_used_step=int(row["last_used_step"])
        )
        if step is None or not await _advance(db, who, step):
            raise InvalidCode


async def begin(
    who: Who, *, replace: bool = False, current_code: str | None = None, db: Database | None = None
) -> Enrolment:
    """Start setting up a factor: a new secret, shown once. Nothing is active until a code from it is shown.

    Replacing an ACTIVE factor needs ``current_code``, a code from the authenticator being replaced: the session's having
    shown one at sign-in is not enough, or whoever held the session (a stolen one, an unlocked laptop) could swap in
    their own device and lock the person out. The first setup has nothing to ask for."""
    db = db or get_db()
    if replace and await is_enrolled(who, db=db):
        if not current_code:
            raise CodeRequired
        await prove_current(who, current_code, db=db)
    secret = totp.new_secret()
    sealed = _seal_secret(who, secret)  # fails closed before anything is written if there is no key
    with scope_for(who):
        if not await _start(db, who, sealed, replace=replace):
            raise AlreadyEnrolled
        await audit.record("auth", who.actor, subject="mfa_enrolment_started", db=db)
    issuer = get_settings().MFA_ISSUER
    return Enrolment(secret, totp.provisioning_uri(secret, who.email, issuer), issuer, who.email)


async def confirm(
    who: Who, code: str, *, replace: bool = False, db: Database | None = None
) -> list[str]:
    """Show a code from the new secret. On success the factor is active and ten recovery codes are returned, once.

    The code that proved it is spent: it cannot be used to sign in a second later."""
    db = db or get_db()
    with scope_for(who):
        row = await _row(db, who)
        if row is None or not row["pending_secret_enc"]:
            raise NothingToConfirm
        if row["confirmed_at"] is not None and not replace:
            raise AlreadyEnrolled
        step = totp.check(_open_secret(who, row["pending_secret_enc"]), code)
        if step is None:
            await audit.record("auth", who.actor, subject="mfa_enrolment_failed", db=db)
            raise InvalidCode
        codes = [totp.new_recovery_code() for _ in range(totp.RECOVERY_COUNT)]
        hashed = []
        for c in codes:
            salt = totp.new_salt()
            hashed.append(
                (salt, totp.hash_recovery_code(totp.normalise_recovery_code(c) or "", salt))
            )
        async with db.transaction() as conn:
            if not await _activate(conn, who, row["pending_secret_enc"], step, replace=replace):
                raise InvalidCode  # changed under us (another request finished or replaced it)
            await _replace_codes(conn, who, hashed)
        await audit.record(
            "auth", who.actor, subject="mfa_enrolled",
            detail={"recovery_codes": len(codes), "replaced": bool(row["confirmed_at"])}, db=db,
        )  # fmt: skip
    return codes


async def verify(who: Who, code: str, *, db: Database | None = None) -> Verified:
    """A code from the authenticator, or a recovery code. Raises :class:`InvalidCode` (and says no more than that).

    The caller counts a failure toward the lock-out and writes nothing on success except what this wrote."""
    db = db or get_db()
    with scope_for(who):
        row = await _row(db, who)
        if row is None or row["confirmed_at"] is None or not row["secret_enc"]:
            raise InvalidCode
        if totp.looks_like_recovery_code(code):
            return await _verify_recovery(db, who, code)
        step = totp.check(
            _open_secret(who, row["secret_enc"]), code, last_used_step=int(row["last_used_step"])
        )
        if step is None or not await _advance(db, who, step):
            raise InvalidCode
        return Verified("totp", await _codes_left(db, who))


async def _verify_recovery(db: Database, who: Who, typed: str) -> Verified:
    wanted = totp.normalise_recovery_code(typed) or ""
    found = None
    for row in await _unused_codes(db, who):
        # every unused code is compared, whichever matches
        if hmac_equal(totp.hash_recovery_code(wanted, row["salt"]), row["code_hash"]):
            found = row
    if found is None or not await _spend(db, who, found["id"]):
        raise InvalidCode
    left = await _codes_left(db, who)
    await audit.record(
        "auth", who.actor, subject="mfa_recovery_code_used", detail={"codes_left": left}, db=db
    )
    return Verified("recovery", left)


def hmac_equal(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


async def regenerate_recovery_codes(
    who: Who, code: str, *, db: Database | None = None
) -> list[str]:
    """New recovery codes (the old ones stop working), after showing a current authenticator code."""
    db = db or get_db()
    await prove_current(who, code, db=db)  # a recovery code cannot be used to mint more of them
    with scope_for(who):
        codes = [totp.new_recovery_code() for _ in range(totp.RECOVERY_COUNT)]
        hashed = []
        for c in codes:
            salt = totp.new_salt()
            hashed.append(
                (salt, totp.hash_recovery_code(totp.normalise_recovery_code(c) or "", salt))
            )
        async with db.transaction() as conn:
            await _replace_codes(conn, who, hashed)
        await audit.record("auth", who.actor, subject="mfa_recovery_codes_regenerated", db=db)
    return codes


async def remove(
    who: Who, *, by: str, reason: str = "", via: str, db: Database | None = None
) -> bool:
    """Take the factor away (and its recovery codes) and end the person's sessions: they must set one up again at
    their next sign-in. ``via`` says which of the sanctioned ways this was ("owner", "operator"); the caller has
    already checked that this way is allowed for this person. Audited in the person's own trail."""
    db = db or get_db()
    with scope_for(who):
        if who.kind == "user":
            n = await db.execute("DELETE FROM user_mfa WHERE user_id = %s", (who.id,))
            await db.execute("DELETE FROM user_recovery_codes WHERE user_id = %s", (who.id,))
            await db.execute(
                "UPDATE sessions SET revoked_at = now() WHERE user_id = %s AND revoked_at IS NULL",
                (who.id,),
            )
        else:
            n = await db.execute("DELETE FROM platform_user_mfa WHERE staff_id = %s", (who.id,))
            await db.execute("DELETE FROM platform_recovery_codes WHERE staff_id = %s", (who.id,))
            await db.execute(
                "UPDATE platform_sessions SET revoked_at = now() WHERE staff_id = %s AND revoked_at IS NULL",
                (who.id,),
            )
        await audit.record(
            "auth", by, subject="mfa_reset",
            detail={"target": who.email, "via": via, "reason": reason[:500], "had_factor": n > 0}, db=db,
        )  # fmt: skip
    return n > 0


def require_key() -> None:
    """Fail closed up front: a sign-in that needs a second factor cannot proceed without the key that seals it."""
    secretbox.fernet("a second-factor secret")
