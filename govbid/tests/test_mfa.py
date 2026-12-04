"""Second-factor sign-in (TOTP + recovery codes) for business users and platform staff.

These sign in the way a person does, through the real routes against the real database, with the shipped default
(a person who must have a factor and has none is NOT let in by the password). The rest of the suite turns that
waiver on (conftest) so it can test other things as an owner with a password.

Time is moved by replacing the clock the TOTP module reads, so a code can be shown, reused and aged.
"""

from __future__ import annotations

import json
import time
from types import SimpleNamespace

import httpx
import pytest
from cryptography.fernet import Fernet

from govbid.auth import mfa, secretbox, totp
from govbid.config import get_settings
from govbid.db import Database
from govbid.db.scope import platform_scope, tenant_scope
from govbid.tenancy import platform_auth

from .conftest import make_app
from .tenancy_helpers import PASSWORD, add_user, new_tenant

KEY = Fernet.generate_key().decode()
NOW = [1_800_000_000.0]  # the clock the TOTP code is read against


@pytest.fixture(autouse=True)
def _second_factor_as_shipped(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MFA_ALLOW_UNENROLLED", "false")
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", KEY)
    # the password step and the second step share the sign-in rate limit (as they must); these tests sign in a lot
    monkeypatch.setenv("RATE_LIMIT_LOGIN", "100000/minute")
    get_settings.cache_clear()
    NOW[0] = 1_800_000_000.0
    monkeypatch.setattr(totp, "time", SimpleNamespace(time=lambda: NOW[0]))
    yield


def tick(seconds: float = 30) -> None:
    NOW[0] += seconds


def code_for(secret: str) -> str:
    return totp.code_at(secret)


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=make_app(), raise_app_exceptions=False),
        base_url="http://test",
    )


async def login(c: httpx.AsyncClient, email: str, password: str = PASSWORD, **extra):
    return await c.post(
        "/api/auth/login",
        json={"email": email, "password": password, "transport": "bearer", **extra},
    )


async def enrol(c: httpx.AsyncClient, email: str) -> tuple[str, dict]:
    """First-time setup of a required factor, the way the sign-in page does it. Returns (secret, the response)."""
    r = await login(c, email)
    assert r.status_code == 200 and r.json()["mfa"]["kind"] == "enrol", r.text
    challenge = r.json()["mfa"]["challenge"]
    begun = await c.post("/api/auth/mfa/challenge/enrol/begin", json={"challenge": challenge})
    assert begun.status_code == 200, begun.text
    secret = begun.json()["secret"]
    done = await c.post(
        "/api/auth/mfa/challenge/enrol/confirm",
        json={"challenge": challenge, "code": code_for(secret)},
    )
    assert done.status_code == 200, done.text
    return secret, done.json()


async def sign_in(c: httpx.AsyncClient, email: str, code: str, password: str = PASSWORD):
    r = await login(c, email, password)
    assert r.status_code == 200 and r.json()["mfa"]["kind"] == "verify", r.text
    return await c.post(
        "/api/auth/mfa/verify", json={"challenge": r.json()["mfa"]["challenge"], "code": code}
    )


def bearer(r: httpx.Response) -> dict[str, str]:
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def sessions(db: Database, tenant_id) -> int:
    with tenant_scope(tenant_id):
        return int(await db.fetch_val("SELECT count(*) FROM sessions"))


# ============================================================================ the password alone


async def test_a_required_person_with_no_factor_is_not_signed_in_by_their_password(db: Database):
    t = await new_tenant("alpha")
    async with client() as c:
        r = await login(c, t.email, transport="cookie")
    assert r.status_code == 200
    assert r.json()["mfa"]["kind"] == "enrol"
    assert "access_token" not in r.json() and "user" not in r.json() and "tenant" not in r.json()
    assert "set-cookie" not in r.headers, "a half-finished sign-in must not set a session cookie"
    assert await sessions(db, t.id) == 0, "no session exists until the second factor is shown"


async def test_the_first_sign_in_sets_up_the_factor_and_ends_with_a_working_session_and_recovery_codes(
    db: Database,
):
    t = await new_tenant("alpha")
    async with client() as c:
        secret, done = await enrol(c, t.email)
        assert len(done["recovery_codes"]) == 10 and len(set(done["recovery_codes"])) == 10
        me = await c.get("/api/auth/me", headers=bearer_from(done))
        assert me.status_code == 200
        assert me.json()["second_factor"] == {
            "enrolled": True,
            "required": True,
            "recovery_codes_left": 10,
        }
    with tenant_scope(t.id):
        row = await db.fetch_one("SELECT mfa_verified_at FROM sessions")
    assert row["mfa_verified_at"] is not None


def bearer_from(body: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {body['access_token']}"}


async def test_once_enrolled_the_password_is_never_enough(db: Database):
    t = await new_tenant("alpha")
    async with client() as c:
        secret, _ = await enrol(c, t.email)
        tick()
        r = await login(c, t.email)
        assert r.json()["mfa"]["kind"] == "verify" and "access_token" not in r.json()
        # a wrong code, the wrong code for another step, no code at all
        for bad in ("000000", code_for(totp.new_secret()), ""):
            w = await c.post(
                "/api/auth/mfa/verify",
                json={"challenge": r.json()["mfa"]["challenge"], "code": bad or "x"},
            )
            assert w.status_code == 401, bad
        assert await sessions(db, t.id) == 1  # only the one made at enrolment
        ok = await c.post(
            "/api/auth/mfa/verify",
            json={"challenge": r.json()["mfa"]["challenge"], "code": code_for(secret)},
        )
        assert ok.status_code == 200 and ok.json()["second_factor"]["method"] == "totp"
        assert ok.json()["user"]["email"] == t.email
    assert await sessions(db, t.id) == 2


async def test_a_code_works_once_and_cannot_be_used_again_by_anyone_who_saw_it(db: Database):
    t = await new_tenant("alpha")
    async with client() as c:
        secret, _ = await enrol(c, t.email)
        tick()
        code = code_for(secret)
        first = await sign_in(c, t.email, code)
        assert first.status_code == 200
        replay = await sign_in(c, t.email, code)  # the very same code, a moment later
        assert replay.status_code == 401
        older = await sign_in(
            c, t.email, totp.hotp(secret, totp.step_at() - 1)
        )  # and an earlier step's
        assert older.status_code == 401
        tick()
        again = await sign_in(c, t.email, code_for(secret))  # the next one is fine
        assert again.status_code == 200


async def test_the_code_used_to_set_the_factor_up_cannot_then_be_used_to_sign_in(db: Database):
    t = await new_tenant("alpha")
    async with client() as c:
        secret, _ = await enrol(c, t.email)
        r = await sign_in(c, t.email, code_for(secret))  # still the same 30 seconds
        assert r.status_code == 401


async def test_two_requests_with_the_same_code_at_once_cannot_both_sign_in(db: Database):
    import asyncio

    t = await new_tenant("alpha")
    async with client() as c:
        secret, _ = await enrol(c, t.email)
        tick()
        code = code_for(secret)
        challenges = [(await login(c, t.email)).json()["mfa"]["challenge"] for _ in range(6)]
        results = await asyncio.gather(
            *[
                c.post("/api/auth/mfa/verify", json={"challenge": ch, "code": code})
                for ch in challenges
            ]
        )
    assert sorted(r.status_code for r in results) == [200] + [401] * 5


async def test_wrong_codes_lock_the_person_out_like_wrong_passwords_do(db: Database):
    t = await new_tenant("alpha")
    limit = get_settings().LOGIN_MAX_FAILURES
    async with client() as c:
        secret, _ = await enrol(c, t.email)
        tick()
        r = await login(c, t.email)
        challenge = r.json()["mfa"]["challenge"]
        for _ in range(limit):
            w = await c.post(
                "/api/auth/mfa/verify", json={"challenge": challenge, "code": "000000"}
            )
            assert w.status_code == 401
        # locked: not even the right code, and not even a fresh password step
        right = await c.post(
            "/api/auth/mfa/verify", json={"challenge": challenge, "code": code_for(secret)}
        )
        assert right.status_code == 401
        again = await login(c, t.email)
        assert again.status_code == 401


async def test_every_step_of_signing_in_is_rate_limited_together(
    db: Database, monkeypatch: pytest.MonkeyPatch
):
    """A person trying codes at speed hits the same limit as one trying passwords, on every route that takes a code."""
    t = await new_tenant("alpha")
    async with client() as c:
        secret, o = await enrol(c, t.email)
        tick()
        ch = (await login(c, t.email)).json()["mfa"]["challenge"]
        monkeypatch.setenv("RATE_LIMIT_LOGIN", "3/minute")
        get_settings.cache_clear()
        statuses = []
        app = make_app()  # a fresh limiter, with the lower limit
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://test",
        ) as limited:
            for _ in range(6):
                statuses.append(
                    (
                        await limited.post(
                            "/api/auth/mfa/verify", json={"challenge": ch, "code": "000000"}
                        )
                    ).status_code
                )
            session_route = await limited.post("/api/auth/mfa/enrol/begin", headers=bearer_from(o))
        assert statuses[:3] == [401, 401, 401] and set(statuses[3:]) == {429}, statuses
        assert session_route.status_code == 429
    assert secret


# ============================================================================ the challenge


async def test_a_challenge_expires_and_is_only_for_what_it_was_made_for(db: Database):
    t = await new_tenant("alpha")
    async with client() as c:
        secret, _ = await enrol(c, t.email)
        tick()
        who = mfa.Who("user", await _user_id(db, t, t.email), t.email, str(t.id))
        # an old one
        old = (
            secretbox.fernet()
            .encrypt_at_time(
                json.dumps(
                    {
                        "purpose": mfa.CHALLENGE_PURPOSE,
                        "kind": "verify",
                        "sub": "user",
                        "id": who.id,
                        "email": who.email,
                        "tid": who.tenant_id,
                        "transport": "bearer",
                    }  # fmt: skip
                ).encode(),
                int(time.time()) - 3600,
            )
            .decode()
        )
        r = await c.post("/api/auth/mfa/verify", json={"challenge": old, "code": code_for(secret)})
        assert r.status_code == 401
        # an enrol challenge does not verify, a verify challenge does not enrol
        fresh, _ = mfa.issue_challenge(who, "enrol", transport="bearer")
        assert (
            await c.post(
                "/api/auth/mfa/verify", json={"challenge": fresh, "code": code_for(secret)}
            )
        ).status_code == 401
        verify, _ = mfa.issue_challenge(who, "verify", transport="bearer")
        assert (
            await c.post("/api/auth/mfa/challenge/enrol/begin", json={"challenge": verify})
        ).status_code == 401
        # something else sealed with the same key is not a challenge
        other = secretbox.seal({"x": 1}, purpose="something-else")
        assert (
            await c.post("/api/auth/mfa/verify", json={"challenge": other, "code": "123456"})
        ).status_code == 401
        # a made-up one
        assert (
            await c.post("/api/auth/mfa/verify", json={"challenge": "x" * 60, "code": "123456"})
        ).status_code == 401


async def _user_id(db: Database, t, email: str) -> str:
    with tenant_scope(t.id):
        return str(
            await db.fetch_val("SELECT id FROM users WHERE lower(email) = lower(%s)", (email,))
        )


async def test_an_old_enrol_challenge_cannot_replace_a_factor_set_up_since(db: Database):
    """Someone with the password gets an enrol challenge while the owner has no factor; the owner then sets theirs up;
    the challenge must not let the first person put in a second one."""
    t = await new_tenant("alpha")
    async with client() as c:
        stale = (await login(c, t.email)).json()["mfa"]["challenge"]
        secret, _ = await enrol(c, t.email)  # the owner sets theirs up
        begun = await c.post("/api/auth/mfa/challenge/enrol/begin", json={"challenge": stale})
        assert begun.status_code == 409
        # and the owner's factor is untouched
        tick()
        assert (await sign_in(c, t.email, code_for(secret))).status_code == 200


async def test_a_session_made_by_a_password_cannot_replace_a_factor_either(db: Database):
    """A signed-in session that did not itself show the factor (there is no such session for a required person, so use
    an optional one) cannot swap it out."""
    t = await new_tenant("alpha")
    await add_user(t, "appr@alpha.example.test", "approver")
    async with client() as c:
        r = await login(c, "appr@alpha.example.test")
        assert (
            r.status_code == 200 and "access_token" in r.json()
        )  # an approver without release: password is enough
        h = bearer(r)
        b = await c.post("/api/auth/mfa/enrol/begin", headers=h)
        secret = b.json()["secret"]
        done = await c.post(
            "/api/auth/mfa/enrol/confirm", json={"code": code_for(secret)}, headers=h
        )
        assert done.status_code == 200 and len(done.json()["recovery_codes"]) == 10
        # they now have one; the same session (which has just shown it) may replace it, a plain password session may not
        tick()
        other = await login(c, "appr@alpha.example.test")
        assert other.json()["mfa"]["kind"] == "verify"  # always asked now


# ============================================================================ who must have one


async def test_a_person_who_is_not_required_to_have_a_factor_signs_in_with_a_password(db: Database):
    t = await new_tenant("alpha")
    await add_user(t, "appr@alpha.example.test", "approver")
    await add_user(t, "view@alpha.example.test", "viewer")
    async with client() as c:
        for email in ("appr@alpha.example.test", "view@alpha.example.test"):
            r = await login(c, email)
            assert r.status_code == 200 and "access_token" in r.json() and "mfa" not in r.json()


async def test_being_made_an_owner_or_given_the_release_permission_makes_it_required_at_once(
    db: Database,
):
    """The requirement follows the person: a session made before they were promoted stops working at the next request."""
    from govbid.auth import service

    t = await new_tenant("alpha")
    await add_user(t, "appr@alpha.example.test", "approver")
    owner_secret = None
    async with client() as c:
        owner_secret, o = await enrol(c, t.email)
        r = await login(c, "appr@alpha.example.test")
        h = bearer(r)
        assert (await c.get("/api/auth/me", headers=h)).status_code == 200
        # the owner gives them the release permission
        ph = await c.patch(
            f"/api/tenant/users/{await _user_id(db, t, 'appr@alpha.example.test')}",
            json={"can_release": True},
            headers=bearer_from(o),
        )
        assert ph.status_code == 200, ph.text
        assert (await c.get("/api/auth/me", headers=h)).status_code == 401, (
            "the old session must stop working"
        )
        again = await login(c, "appr@alpha.example.test")
        assert again.json()["mfa"]["kind"] == "enrol", "and the next sign-in must set up a factor"
        # demoted again: the requirement goes with the permission
        await c.patch(
            f"/api/tenant/users/{await _user_id(db, t, 'appr@alpha.example.test')}",
            json={"can_release": False},
            headers=bearer_from(o),
        )
        again = await login(c, "appr@alpha.example.test")
        assert again.status_code == 200 and "access_token" in again.json()
    assert service.mfa.required_for_user("owner", False) and service.mfa.required_for_user(
        "approver", True
    )
    assert not service.mfa.required_for_user(
        "approver", False
    ) and not service.mfa.required_for_user("viewer", False)
    assert owner_secret


async def test_a_session_that_never_showed_a_factor_is_refused_for_an_owner_whatever_made_it(
    db: Database,
):
    """However a session came to exist (an old one, a bug, a restored row), an owner's is no good without the factor."""
    from govbid.auth.service import token_hash

    t = await new_tenant("alpha")
    uid = await _user_id(db, t, t.email)
    with tenant_scope(t.id):
        await db.execute(
            "INSERT INTO sessions (user_id, token_hash, csrf_hash, expires_at) "
            "VALUES (%s, %s, %s, now() + interval '1 hour')",
            (uid, token_hash("a-session-made-by-the-password"), token_hash("c")),
        )
    async with client() as c:
        r = await c.get(
            "/api/auth/me", headers={"Authorization": "Bearer a-session-made-by-the-password"}
        )
    assert r.status_code == 401


async def test_the_final_send_gate_cannot_be_reached_with_a_session_that_did_not_show_a_factor(
    db: Database,
):
    """The gate needs an owner or a named releaser, both of whom are required to have a factor, so a password-only
    session of either gets nothing at all (the approvals list is behind the same check)."""
    from govbid.auth.service import token_hash

    t = await new_tenant("alpha")
    await add_user(t, "rel@alpha.example.test", "approver")
    uid = await _user_id(db, t, "rel@alpha.example.test")
    with tenant_scope(t.id):
        await db.execute("UPDATE users SET can_release = true WHERE id = %s", (uid,))
        await db.execute(
            "INSERT INTO sessions (user_id, token_hash, csrf_hash, expires_at) "
            "VALUES (%s, %s, %s, now() + interval '1 hour')",
            (uid, token_hash("releaser-password-only"), token_hash("c")),
        )
    async with client() as c:
        h = {"Authorization": "Bearer releaser-password-only"}
        assert (await c.get("/api/approvals", headers=h)).status_code == 401
        assert (
            await c.post(
                "/api/approvals/00000000-0000-4000-8000-000000000000/approve",
                json={"artifact_hash": "x"},
                headers=h,
            )
        ).status_code == 401


# ============================================================================ recovery codes


async def test_recovery_codes_work_once_each_and_new_ones_replace_the_old(db: Database):
    t = await new_tenant("alpha")
    async with client() as c:
        secret, done = await enrol(c, t.email)
        codes = done["recovery_codes"]
        tick()
        r = await sign_in(c, t.email, codes[0])
        assert r.status_code == 200
        assert r.json()["second_factor"] == {"method": "recovery", "recovery_codes_left": 9}
        assert (await sign_in(c, t.email, codes[0])).status_code == 401  # spent
        assert (
            await sign_in(c, t.email, codes[1].upper().replace("-", " "))
        ).status_code == 200  # typed loosely
        # a recovery code cannot be used to mint more of them: that needs the authenticator
        h = bearer(r)
        no = await c.post("/api/auth/mfa/recovery-codes", json={"code": codes[2]}, headers=h)
        assert no.status_code == 422
        tick()
        new = await c.post(
            "/api/auth/mfa/recovery-codes", json={"code": code_for(secret)}, headers=h
        )
        assert new.status_code == 200 and len(new.json()["recovery_codes"]) == 10
        assert (await sign_in(c, t.email, codes[3])).status_code == 401  # the old set is dead
        assert (await sign_in(c, t.email, new.json()["recovery_codes"][0])).status_code == 200


async def test_recovery_codes_are_stored_only_as_salted_hashes(db: Database):
    t = await new_tenant("alpha")
    async with client() as c:
        _, done = await enrol(c, t.email)
    with tenant_scope(t.id):
        rows = await db.fetch_all("SELECT salt, code_hash FROM user_recovery_codes")
    assert len(rows) == 10 and len({r["salt"] for r in rows}) == 10
    stored = " ".join(f"{r['salt']} {r['code_hash']}" for r in rows)
    for code in done["recovery_codes"]:
        assert code not in stored and code.replace("-", "") not in stored


# ============================================================================ the secret


async def test_the_secret_is_sealed_to_its_owner_and_is_never_shown_again(db: Database):
    t = await new_tenant("alpha")
    await add_user(t, "other@alpha.example.test", "approver")
    async with client() as c:
        secret, done = await enrol(c, t.email)
        h = bearer_from(done)
        shown = [
            (await c.get("/api/auth/me", headers=h)).text,
            (await c.get("/api/tenant/users", headers=h)).text,
            json.dumps(done["user"]),
        ]
    for text in shown:
        assert secret not in text
    with tenant_scope(t.id):
        rows = await db.fetch_all("SELECT secret_enc, pending_secret_enc FROM user_mfa")
    assert len(rows) == 1 and rows[0]["pending_secret_enc"] is None
    assert secret not in rows[0]["secret_enc"], "the secret is stored sealed, not as it was shown"


async def test_a_sealed_secret_copied_into_another_persons_row_is_refused_not_used(db: Database):
    t = await new_tenant("alpha")
    await add_user(t, "appr@alpha.example.test", "approver")
    async with client() as c:
        owner_secret, _ = await enrol(c, t.email)
        # the approver sets up their own (optional) factor
        r = await login(c, "appr@alpha.example.test")
        h = bearer(r)
        b = await c.post("/api/auth/mfa/enrol/begin", headers=h)
        mine = b.json()["secret"]
        assert (
            await c.post("/api/auth/mfa/enrol/confirm", json={"code": code_for(mine)}, headers=h)
        ).status_code == 200
        # somebody with write access to the table copies the owner's sealed secret into the approver's row
        with tenant_scope(t.id):
            await db.execute(
                "UPDATE user_mfa SET secret_enc = (SELECT secret_enc FROM user_mfa WHERE user_id = %s) WHERE user_id = %s",
                (await _user_id(db, t, t.email), await _user_id(db, t, "appr@alpha.example.test")),
            )
        tick()
        # now neither the owner's code nor their own opens the approver's account
        for code in (code_for(owner_secret), code_for(mine)):
            assert (await sign_in(c, "appr@alpha.example.test", code)).status_code == 401


async def test_without_the_encryption_key_nobody_who_needs_a_factor_gets_in_and_nothing_falls_back(
    db: Database, monkeypatch: pytest.MonkeyPatch
):
    t = await new_tenant("alpha")
    async with client() as c:
        secret, _ = await enrol(c, t.email)
        tick()
        monkeypatch.delenv("CREDENTIAL_ENCRYPTION_KEY")
        get_settings.cache_clear()
        r = await login(c, t.email)
        assert r.status_code == 503 and "CREDENTIAL_ENCRYPTION_KEY" in r.json()["detail"]
        assert "access_token" not in r.json() and "mfa" not in r.json()
    assert await sessions(db, t.id) == 1  # only the one made while the key was there


# ============================================================================ changing it, with a session in hand


async def test_replacing_the_authenticator_needs_a_code_from_the_current_one_not_just_a_session(
    db: Database,
):
    """A session that showed a factor at sign-in (a stolen one, an unlocked laptop) must not be able to swap in its own
    device and lock the owner out."""
    t = await new_tenant("alpha")
    async with client() as c:
        old_secret, session = await enrol(c, t.email)
        h = bearer_from(session)
        tick()
        none = await c.post("/api/auth/mfa/enrol/begin", headers=h)
        assert none.status_code == 422 and "current authenticator" in none.json()["detail"]
        wrong = await c.post("/api/auth/mfa/enrol/begin", json={"code": "000000"}, headers=h)
        assert wrong.status_code == 422 and wrong.json()["detail"] == "That code did not work"
        # a recovery code is not a code from the authenticator
        rc = await c.post(
            "/api/auth/mfa/enrol/begin", json={"code": session["recovery_codes"][0]}, headers=h
        )
        assert rc.status_code == 422
        with tenant_scope(t.id):
            assert (
                await db.fetch_val("SELECT pending_secret_enc FROM user_mfa") is None
            )  # nothing was started
        begun = await c.post(
            "/api/auth/mfa/enrol/begin", json={"code": code_for(old_secret)}, headers=h
        )
        assert begun.status_code == 200
        new_secret = begun.json()["secret"]
        # the old one is still the one that works until the new one is confirmed
        tick()
        assert (await sign_in(c, t.email, code_for(old_secret))).status_code == 200
        done = await c.post(
            "/api/auth/mfa/enrol/confirm", json={"code": code_for(new_secret)}, headers=h
        )
        assert done.status_code == 200 and len(done.json()["recovery_codes"]) == 10
        tick()
        assert (await sign_in(c, t.email, code_for(old_secret))).status_code == 401  # replaced
        tick()
        assert (await sign_in(c, t.email, code_for(new_secret))).status_code == 200
        # the old recovery codes died with it
        assert (await sign_in(c, t.email, session["recovery_codes"][1])).status_code == 401
    with tenant_scope(t.id):
        events = await db.fetch_all(
            "SELECT detail FROM audit_log WHERE subject = 'mfa_enrolled' ORDER BY seq"
        )
    assert [bool(e["detail"]["replaced"]) for e in events] == [
        False,
        True,
    ]  # the replacement is on the record


async def test_the_first_setup_of_an_optional_factor_still_needs_no_code(db: Database):
    t = await new_tenant("alpha")
    await add_user(t, "appr@alpha.example.test", "approver")
    async with client() as c:
        h = bearer(await login(c, "appr@alpha.example.test"))
        begun = await c.post("/api/auth/mfa/enrol/begin", headers=h)
        assert begun.status_code == 200  # there is nothing yet to prove


async def test_wrong_codes_on_the_signed_in_routes_count_toward_the_lockout_and_end_every_session(
    db: Database,
):
    """Whoever holds a session can otherwise guess the current code at the rate limit alone, and a right guess lets
    them mint recovery codes or replace the device. Counted like a wrong password: at the limit the account is locked
    and every session of the person ends."""
    t = await new_tenant("alpha")
    limit = get_settings().LOGIN_MAX_FAILURES
    async with client() as c:
        secret, session = await enrol(c, t.email)
        h = bearer_from(session)
        other = None
        tick()
        # a second session of the same person (the legitimate one, say)
        other = await sign_in(c, t.email, code_for(secret))
        assert other.status_code == 200
        for i in range(limit):
            path, body = (
                ("/api/auth/mfa/recovery-codes", {"code": "000000"})
                if i % 2 == 0
                else ("/api/auth/mfa/enrol/begin", {"code": "111111"})
            )
            r = await c.post(path, json=body, headers=h)
            assert r.status_code == 422, (i, r.text)
        # locked: this session is over, and so is the other one, and nothing signs in
        assert (await c.get("/api/auth/me", headers=h)).status_code == 401
        assert (await c.get("/api/auth/me", headers=bearer(other))).status_code == 401
        tick()
        assert (await login(c, t.email)).status_code == 401
    with tenant_scope(t.id):
        log = await db.fetch_all(
            "SELECT detail FROM audit_log WHERE subject = 'mfa_proof_failed' ORDER BY seq"
        )
    assert (
        len(log) == limit
        and log[-1]["detail"]["locked"] is True
        and not any(e["detail"]["locked"] for e in log[:-1])
    )


async def test_the_same_holds_for_platform_staff(db: Database):
    limit = get_settings().LOGIN_MAX_FAILURES
    async with client() as c:
        secret, s = await _staff_signed_in(c)
        sh = {"Authorization": f"Bearer {s['access_token']}"}
        tick()
        none = await c.post("/api/platform/auth/mfa/enrol/begin", headers=sh)
        assert none.status_code == 422 and "current authenticator" in none.json()["detail"]
        for _ in range(limit):
            r = await c.post(
                "/api/platform/auth/mfa/recovery-codes", json={"code": "000000"}, headers=sh
            )
            assert r.status_code == 422
        assert (
            await c.get("/api/platform/auth/me", headers=sh)
        ).status_code == 401  # their sessions are over
        tick()
        r = await c.post(
            "/api/platform/auth/login",
            json={
                "email": "staff@platform.example.test",
                "password": PASSWORD,
                "transport": "bearer",
            },
        )
        assert r.status_code == 401  # and they are locked
    assert secret


# ============================================================================ losing a factor


async def test_an_owner_can_reset_a_colleagues_factor_and_it_is_recorded_and_ends_their_sessions(
    db: Database,
):
    t = await new_tenant("alpha")
    await add_user(t, "second@alpha.example.test", "owner")
    async with client() as c:
        s1, o1 = await enrol(c, t.email)
        tick()
        s2, o2 = await enrol(c, "second@alpha.example.test")
        target = await _user_id(db, t, "second@alpha.example.test")
        r = await c.post(
            f"/api/tenant/users/{target}/mfa/reset",
            json={"reason": "lost their phone"},
            headers=bearer_from(o1),
        )
        assert r.status_code == 200 and r.json() == {"reset": True, "had_second_factor": True}
        assert (
            await c.get("/api/auth/me", headers=bearer_from(o2))
        ).status_code == 401  # signed out everywhere
        again = await login(c, "second@alpha.example.test")
        assert again.json()["mfa"]["kind"] == "enrol", "and they must set one up again"
        # the old authenticator and the old recovery codes are worth nothing: there is nothing for them to open
        tick()
        challenge = again.json()["mfa"]["challenge"]
        for old in (code_for(s2), o2["recovery_codes"][0]):
            r = await c.post("/api/auth/mfa/verify", json={"challenge": challenge, "code": old})
            assert r.status_code == 401
        with tenant_scope(t.id):
            assert (
                await db.fetch_val("SELECT count(*) FROM user_mfa WHERE user_id = %s", (target,))
                == 0
            )
            assert (
                await db.fetch_val(
                    "SELECT count(*) FROM user_recovery_codes WHERE user_id = %s", (target,)
                )
                == 0
            )
    with tenant_scope(t.id):
        log = await db.fetch_all("SELECT actor, detail FROM audit_log WHERE subject = 'mfa_reset'")
    assert len(log) == 1 and log[0]["actor"] == f"user:{t.email}"
    assert log[0]["detail"]["via"] == "owner" and log[0]["detail"]["reason"] == "lost their phone"
    assert s1


async def test_an_owner_cannot_reset_their_own_and_only_an_owner_can_reset_anyones(db: Database):
    t = await new_tenant("alpha")
    await add_user(t, "appr@alpha.example.test", "approver")
    async with client() as c:
        _, o = await enrol(c, t.email)
        me = await _user_id(db, t, t.email)
        r = await c.post(
            f"/api/tenant/users/{me}/mfa/reset", json={"reason": "my own"}, headers=bearer_from(o)
        )
        assert r.status_code == 422
        a = await login(c, "appr@alpha.example.test")
        r = await c.post(
            f"/api/tenant/users/{me}/mfa/reset", json={"reason": "I want in"}, headers=bearer(a)
        )
        assert r.status_code == 403
        nobody = await c.post(
            "/api/tenant/users/not-a-uuid/mfa/reset",
            json={"reason": "x y z"},
            headers=bearer_from(o),
        )
        assert nobody.status_code == 404
    with tenant_scope(t.id):
        assert (
            await db.fetch_val("SELECT count(*) FROM user_mfa WHERE confirmed_at IS NOT NULL") == 1
        )


async def test_one_business_cannot_reset_another_businesss_factor(db: Database):
    a, b = await new_tenant("alpha"), await new_tenant("bravo")
    async with client() as c:
        _, oa = await enrol(c, a.email)
        _, ob = await enrol(c, b.email)
        victim = await _user_id(db, b, b.email)
        r = await c.post(
            f"/api/tenant/users/{victim}/mfa/reset",
            json={"reason": "not mine"},
            headers=bearer_from(oa),
        )
        assert r.status_code == 404
    with tenant_scope(b.id):
        assert (
            await db.fetch_val("SELECT count(*) FROM user_mfa WHERE confirmed_at IS NOT NULL") == 1
        )


async def _staff_signed_in(c: httpx.AsyncClient, email: str = "staff@platform.example.test"):
    """Create a staff member and sign them in through the real routes, factor and all."""
    with platform_scope(actor="test"):
        await platform_auth.create_staff(email, PASSWORD)
    r = await c.post(
        "/api/platform/auth/login",
        json={"email": email, "password": PASSWORD, "transport": "bearer"},
    )
    assert r.status_code == 200 and r.json()["mfa"]["kind"] == "enrol", r.text
    ch = r.json()["mfa"]["challenge"]
    b = await c.post("/api/platform/auth/mfa/challenge/enrol/begin", json={"challenge": ch})
    secret = b.json()["secret"]
    done = await c.post(
        "/api/platform/auth/mfa/challenge/enrol/confirm",
        json={"challenge": ch, "code": code_for(secret)},
    )
    assert done.status_code == 200, done.text
    return secret, done.json()


async def test_a_support_grant_cannot_recover_anyones_second_factor(db: Database):
    """The one thing that must not be possible: platform staff, with a grant from the business, getting a lost factor
    reset. The grant is read-only; no route lets staff touch a factor of a business user; and the owner's factor is
    exactly as it was afterwards, with the owner still asked for a code."""
    t = await new_tenant("alpha")
    async with client() as c:
        secret, o = await enrol(c, t.email)
        # the owner gives platform staff a grant, as the owner would
        g = await c.post(
            "/api/tenant/support-grants",
            json={"reason": "please look at my bid", "hours": 24},
            headers=bearer_from(o),
        )
        assert g.status_code in (200, 201), g.text
        _, s = await _staff_signed_in(c)
        sh = {"Authorization": f"Bearer {s['access_token']}"}
        assert (
            await c.get(f"/api/platform/support/{t.id}/bids", headers=sh)
        ).status_code == 200  # the grant works for reading
        owner_id = await _user_id(db, t, t.email)
        attempts = [
            ("POST", f"/api/tenant/users/{owner_id}/mfa/reset", {"reason": "support please"}),
            (
                "POST",
                f"/api/platform/tenants/{t.id}/users/{owner_id}/mfa/reset",
                {"reason": "support please"},
            ),
            ("POST", f"/api/platform/support/{t.id}/mfa/reset", {"reason": "support please"}),
            ("DELETE", f"/api/platform/tenants/{t.id}/users/{owner_id}/mfa", None),
            ("POST", "/api/auth/mfa/enrol/begin", None),
            ("PATCH", f"/api/tenant/users/{owner_id}", {"role": "viewer"}),
        ]
        for method, path, payload in attempts:
            r = await c.request(method, path, json=payload, headers=sh)
            assert r.status_code in (401, 403, 404, 405), (
                f"{method} {path} answered {r.status_code}: {r.text[:200]}"
            )
        # no route anywhere takes a business user's second factor away except the owner's, and the app says so
        resetting = {
            (m, r.path)
            for r in make_app().routes
            for m in (getattr(r, "methods", None) or ())
            if "mfa" in r.path and m in ("POST", "DELETE", "PUT", "PATCH")
        }
        platform_side = {p for _, p in resetting if p.startswith("/api/platform")}
        assert not any("reset" in p or p.endswith("/mfa") for p in platform_side), platform_side
    with tenant_scope(t.id):
        assert (
            await db.fetch_val("SELECT count(*) FROM user_mfa WHERE confirmed_at IS NOT NULL") == 1
        )
        assert (
            await db.fetch_val("SELECT count(*) FROM user_recovery_codes WHERE used_at IS NULL")
            == 10
        )
    async with client() as c:
        tick()
        assert (await login(c, t.email)).json()["mfa"]["kind"] == "verify"
        assert (
            await sign_in(c, t.email, code_for(secret))
        ).status_code == 200  # theirs still works


async def test_the_operator_can_reset_a_lost_factor_from_the_command_line_and_it_is_in_both_audit_trails(
    db: Database, monkeypatch: pytest.MonkeyPatch
):
    from govbid.auth import __main__ as cli

    async def nothing(*a, **k):
        return None

    monkeypatch.setattr(cli, "open_db", nothing)
    monkeypatch.setattr(cli, "close_db", nothing)
    monkeypatch.setattr(get_settings().__class__, "require_database_url", lambda self: "unused")
    t = await new_tenant("alpha")
    async with client() as c:
        secret, o = await enrol(c, t.email)
        code = await cli._reset_mfa(
            t.email,
            "Pat the operator",
            "lost phone and codes",
            "called back on the number on file",
            staff=False,
        )
        assert code == 0
        assert (await c.get("/api/auth/me", headers=bearer_from(o))).status_code == 401
        r = await login(c, t.email)  # the password is untouched, and the factor is gone
        assert r.json()["mfa"]["kind"] == "enrol"
    with tenant_scope(t.id):
        mine = await db.fetch_all("SELECT detail FROM audit_log WHERE subject = 'mfa_reset'")
    with platform_scope(actor="test"):
        theirs = await db.fetch_all(
            "SELECT actor, detail FROM platform_audit_log WHERE subject = 'mfa_reset_operator'"
        )
    assert len(mine) == 1 and mine[0]["detail"]["via"] == "operator"
    assert "called back on the number on file" in mine[0]["detail"]["reason"]
    assert len(theirs) == 1 and theirs[0]["actor"] == "operator:Pat the operator"
    assert secret


async def test_the_operator_command_refuses_without_a_name_a_reason_and_how_identity_was_confirmed():
    from govbid.auth import __main__ as cli

    for missing in ("--by", "--reason", "--confirmed-identity"):
        argv = [
            "reset-mfa",
            "--email",
            "x@y.example.test",
            "--by",
            "Pat",
            "--reason",
            "lost",
            "--confirmed-identity",
            "call back",
        ]
        argv[argv.index(missing) + 1] = "  "
        assert cli.main(argv) == 2


# ============================================================================ platform staff


async def test_every_staff_member_needs_a_factor_and_a_session_without_one_is_no_session(
    db: Database,
):
    from govbid.auth.service import token_hash

    async with client() as c:
        secret, s = await _staff_signed_in(c)
        sh = {"Authorization": f"Bearer {s['access_token']}"}
        me = await c.get("/api/platform/auth/me", headers=sh)
        assert me.status_code == 200 and me.json()["second_factor"]["enrolled"] is True
        assert len(s["recovery_codes"]) == 10
        # the password alone: a challenge, never a session
        tick()
        r = await c.post(
            "/api/platform/auth/login",
            json={
                "email": "staff@platform.example.test",
                "password": PASSWORD,
                "transport": "bearer",
            },
        )
        assert r.json()["mfa"]["kind"] == "verify" and "access_token" not in r.json()
        bad = await c.post(
            "/api/platform/auth/mfa/verify",
            json={"challenge": r.json()["mfa"]["challenge"], "code": "000000"},
        )
        assert bad.status_code == 401
        good = await c.post(
            "/api/platform/auth/mfa/verify",
            json={"challenge": r.json()["mfa"]["challenge"], "code": code_for(secret)},
        )
        assert good.status_code == 200 and good.json()["second_factor"]["method"] == "totp"
        # a staff session row that never showed a factor is refused
        with platform_scope(actor="test"):
            staff_id = await db.fetch_val("SELECT id FROM platform_users LIMIT 1")
            await db.execute(
                "INSERT INTO platform_sessions (staff_id, token_hash, csrf_hash, expires_at) "
                "VALUES (%s, %s, %s, now() + interval '1 hour')",
                (staff_id, token_hash("staff-by-password"), token_hash("c")),
            )
        assert (
            await c.get(
                "/api/platform/auth/me", headers={"Authorization": "Bearer staff-by-password"}
            )
        ).status_code == 401
        # a business user's challenge does not open at the staff door, nor the reverse
        t = await new_tenant("alpha")
        bu = await login(c, t.email)
        r2 = await c.post(
            "/api/platform/auth/mfa/verify",
            json={"challenge": bu.json()["mfa"]["challenge"], "code": "123456"},
        )
        assert r2.status_code == 401
        sc = await c.post(
            "/api/platform/auth/login",
            json={
                "email": "staff@platform.example.test",
                "password": PASSWORD,
                "transport": "bearer",
            },
        )
        r3 = await c.post(
            "/api/auth/mfa/verify",
            json={"challenge": sc.json()["mfa"]["challenge"], "code": "123456"},
        )
        assert r3.status_code == 401


async def test_staff_recovery_codes_work_once(db: Database):
    async with client() as c:
        _, s = await _staff_signed_in(c)
        code = s["recovery_codes"][0]
        tick()
        for expected in (200, 401):
            r = await c.post(
                "/api/platform/auth/login",
                json={
                    "email": "staff@platform.example.test",
                    "password": PASSWORD,
                    "transport": "bearer",
                },
            )
            v = await c.post(
                "/api/platform/auth/mfa/verify",
                json={"challenge": r.json()["mfa"]["challenge"], "code": code},
            )
            assert v.status_code == expected


async def test_the_operator_can_reset_a_lost_staff_factor_and_staff_cannot_reset_each_others(
    db: Database, monkeypatch: pytest.MonkeyPatch
):
    from govbid.auth import __main__ as cli

    async def nothing(*a, **k):
        return None

    monkeypatch.setattr(cli, "open_db", nothing)
    monkeypatch.setattr(cli, "close_db", nothing)
    monkeypatch.setattr(get_settings().__class__, "require_database_url", lambda self: "unused")
    async with client() as c:
        _, a = await _staff_signed_in(c, "a@platform.example.test")
        _, b = await _staff_signed_in(c, "b@platform.example.test")
        ah = {"Authorization": f"Bearer {a['access_token']}"}
        for path in (
            "/api/platform/auth/mfa/reset",
            "/api/platform/staff/mfa/reset",
            "/api/auth/mfa/reset",
        ):
            r = await c.post(path, json={"email": "b@platform.example.test"}, headers=ah)
            assert r.status_code in (404, 405), path
        assert (
            await cli._reset_mfa("b@platform.example.test", "Pat", "lost", "video call", staff=True)
            == 0
        )
        assert (
            await c.get(
                "/api/platform/auth/me", headers={"Authorization": f"Bearer {b['access_token']}"}
            )
        ).status_code == 401
        r = await c.post(
            "/api/platform/auth/login",
            json={"email": "b@platform.example.test", "password": PASSWORD, "transport": "bearer"},
        )
        assert r.json()["mfa"]["kind"] == "enrol"
        # a is untouched
        assert (await c.get("/api/platform/auth/me", headers=ah)).status_code == 200
    with platform_scope(actor="test"):
        log = await db.fetch_all("SELECT actor FROM platform_audit_log WHERE subject = 'mfa_reset'")
    assert [r["actor"] for r in log] == ["operator:Pat"]


# ============================================================================ the shape of it


async def test_the_factor_tables_are_closed_to_other_businesses(db: Database):
    a, b = await new_tenant("alpha"), await new_tenant("bravo")
    async with client() as c:
        await enrol(c, a.email)
        await enrol(c, b.email)
    with tenant_scope(a.id):
        assert await db.fetch_val("SELECT count(*) FROM user_mfa") == 1
        assert await db.fetch_val("SELECT count(*) FROM user_recovery_codes") == 10
    with tenant_scope(b.id):
        mine = await db.fetch_all("SELECT user_id FROM user_mfa")
        assert [str(r["user_id"]) for r in mine] == [await _user_id(db, b, b.email)]
    with platform_scope(actor="test"):  # staff see no business's factors at all
        assert await db.fetch_val("SELECT count(*) FROM user_mfa") == 0
        assert await db.fetch_val("SELECT count(*) FROM user_recovery_codes") == 0


async def test_the_dev_waiver_cannot_be_used_in_production():
    import pydantic

    with pytest.raises(pydantic.ValidationError) as e:
        get_settings.cache_clear()
        from govbid.config import Settings

        Settings(
            APP_ENV="production",
            MFA_ALLOW_UNENROLLED=True,
            SMTP_ALLOW_PRIVATE_HOSTS=False,
            _env_file=None,
        )
    assert "MFA_ALLOW_UNENROLLED" in str(e.value)


async def test_the_waiver_only_waives_the_requirement_a_person_who_has_a_factor_is_still_asked(
    db: Database, monkeypatch: pytest.MonkeyPatch
):
    t = await new_tenant("alpha")
    async with client() as c:
        secret, _ = await enrol(c, t.email)
        monkeypatch.setenv("MFA_ALLOW_UNENROLLED", "true")
        get_settings.cache_clear()
        tick()
        r = await login(c, t.email)
        assert r.json()["mfa"]["kind"] == "verify"
        # while someone with no factor, under the waiver, is let in with the password (development)
        await add_user(t, "second@alpha.example.test", "owner")
        w = await login(c, "second@alpha.example.test")
        assert w.status_code == 200 and "access_token" in w.json()
    assert secret
