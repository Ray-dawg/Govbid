"""The arithmetic, against the published test vectors, and the rules around it (window, single use, shapes)."""

from __future__ import annotations

import base64

import pytest

from govbid.auth import totp

# RFC 6238 appendix B: the SHA-1 secret is the ASCII string "12345678901234567890"; 8-digit codes.
RFC_SECRET = base64.b32encode(b"12345678901234567890").decode().rstrip("=")
RFC_VECTORS = [
    (59, "94287082"),
    (1111111109, "07081804"),
    (1111111111, "14050471"),
    (1234567890, "89005924"),
    (2000000000, "69279037"),
    (20000000000, "65353130"),
]
# RFC 4226 appendix D: the same secret, counters 0..9
HOTP_VECTORS = [
    "755224",
    "287082",
    "359152",
    "969429",
    "338314",
    "254676",
    "287922",
    "162583",
    "399871",
    "520489",
]


@pytest.mark.parametrize(("when", "expected"), RFC_VECTORS)
def test_rfc_6238_vectors(when: int, expected: str):
    assert totp.code_at(RFC_SECRET, when, digits=8) == expected


@pytest.mark.parametrize("counter", range(10))
def test_rfc_4226_vectors(counter: int):
    assert totp.hotp(RFC_SECRET, counter) == HOTP_VECTORS[counter]


def test_a_new_secret_is_random_base32_that_apps_accept():
    a, b = totp.new_secret(), totp.new_secret()
    assert a != b and len(a) == 32 and set(a) <= set("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567")
    assert len(totp._key(a)) == 20  # 160 bits
    assert totp._key(" ".join([a[:8], a[8:16].lower(), a[16:]])) == totp._key(
        a
    )  # spaces and case do not matter


def test_the_code_is_accepted_now_and_one_step_either_side_but_not_further():
    secret, now = totp.new_secret(), 1_700_000_000.0
    here = totp.step_at(now)
    for offset, ok in [(-2, False), (-1, True), (0, True), (1, True), (2, False)]:
        code = totp.hotp(secret, here + offset)
        assert (totp.check(secret, code, now=now) is not None) is ok, offset


def test_a_step_is_accepted_once_and_never_an_earlier_one_afterwards():
    secret, now = totp.new_secret(), 1_700_000_000.0
    here = totp.step_at(now)
    code = totp.hotp(secret, here)
    step = totp.check(secret, code, now=now)
    assert step == here
    assert totp.check(secret, code, last_used_step=step, now=now) is None  # the same code again
    earlier = totp.hotp(secret, here - 1)
    assert (
        totp.check(secret, earlier, last_used_step=step, now=now) is None
    )  # and not a step before it
    later = totp.hotp(secret, here + 1)
    assert (
        totp.check(secret, later, last_used_step=step, now=now) == here + 1
    )  # the next one is fine


@pytest.mark.parametrize("bad", ["", "12345", "1234567", "abcdef", "12 34 5", "٣٣٣٣٣٣", None])
def test_anything_that_is_not_six_digits_is_refused(bad):
    assert totp.check(totp.new_secret(), bad, now=1_700_000_000.0) is None


def test_spaces_inside_a_code_typed_as_123_456_are_tolerated():
    secret, now = totp.new_secret(), 1_700_000_000.0
    code = totp.code_at(secret, now)
    assert totp.check(secret, f"{code[:3]} {code[3:]}", now=now) is not None


def test_the_provisioning_uri_carries_what_an_app_needs_and_escapes_what_it_must():
    uri = totp.provisioning_uri("ABCDEFGH", "ann+test@example.com", "GovBid (Staging)")
    assert uri.startswith("otpauth://totp/GovBid%20%28Staging%29:ann%2Btest%40example.com?")
    assert (
        "secret=ABCDEFGH" in uri
        and "digits=6" in uri
        and "period=30" in uri
        and "algorithm=SHA1" in uri
    )


def test_recovery_codes_are_unique_well_formed_and_hash_with_their_own_salt():
    codes = {totp.new_recovery_code() for _ in range(500)}
    assert len(codes) == 500
    for code in list(codes)[:20]:
        assert len(code) == 19 and code.count("-") == 3
        assert totp.normalise_recovery_code(code) == code.replace("-", "")
    salt = totp.new_salt()
    h = totp.hash_recovery_code("abcd" * 4, salt)
    assert h == totp.hash_recovery_code("abcd" * 4, salt)
    assert h != totp.hash_recovery_code("abcd" * 4, totp.new_salt())  # another salt, another hash
    assert "abcd" not in h


@pytest.mark.parametrize(
    "typed", ["K7M2-9QFX-N4HV-3TBW", " k7m2 9qfx n4hv 3tbw ", "k7m29qfxn4hv3tbw"]
)
def test_a_recovery_code_may_be_typed_loosely(typed):
    assert totp.normalise_recovery_code(typed) == "k7m29qfxn4hv3tbw"


@pytest.mark.parametrize(
    "typed", ["", "123456", "k7m2-9qfx", "k7m2-9qfx-n4hv-3tbw-extra", "l0o1-l0o1-l0o1-l0o1", None]
)
def test_what_cannot_be_a_recovery_code_is_not_treated_as_one(typed):
    assert totp.normalise_recovery_code(typed) is None
    assert not totp.looks_like_recovery_code(typed)
