"""Password hashing with the standard library's scrypt (no extra dependency).

Stored format: ``scrypt$<n>$<r>$<p>$<salt-hex>$<hash-hex>``. Parameters are stored with each
hash so they can be raised later without invalidating existing users.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

_N, _R, _P = 2**14, 8, 1
_KEYLEN = 32
MIN_PASSWORD_LENGTH = 12


class WeakPassword(ValueError):
    pass


def check_strength(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise WeakPassword(f"password must be at least {MIN_PASSWORD_LENGTH} characters")
    if password.lower() == password.upper():  # no letters at all
        raise WeakPassword("password must contain letters")
    if len(set(password)) < 5:
        raise WeakPassword("password is too repetitive")


def _derive(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=_KEYLEN, maxmem=64 * 1024 * 1024
    )


def hash_password(password: str) -> str:
    check_strength(password)
    salt = secrets.token_bytes(16)
    digest = _derive(password, salt, _N, _R, _P)
    return f"scrypt${_N}${_R}${_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """Constant-time check. Any malformed hash verifies as False (never raises)."""
    try:
        scheme, n, r, p, salt_hex, hash_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        digest = _derive(password, bytes.fromhex(salt_hex), int(n), int(r), int(p))
        return hmac.compare_digest(digest, bytes.fromhex(hash_hex))
    except (ValueError, TypeError):
        return False


# A real hash of a random password, computed once, so unknown-user logins cost the same time as
# known-user logins (no username enumeration by timing).
_DUMMY_HASH = hash_password(secrets.token_urlsafe(24) + "aA")


def burn_equivalent_work(password: str) -> None:
    verify_password(password, _DUMMY_HASH)
