"""Time-based one-time passwords (RFC 6238, built on RFC 4226) and recovery codes. Pure functions: no database.

A TOTP is what an authenticator app shows: six digits that change every 30 seconds, derived from a secret the
service and the person's device share and the current time. Nothing here is clever: HMAC-SHA1, 6 digits, a 30
second step, which every authenticator app understands. (SHA-1 is fine for HMAC; this is not a signature.)

What matters is what is built around the arithmetic:

* a code is accepted only for the current step or the one either side of it (a person's clock is never exact),
  and **a step is accepted once**: the caller records the step it accepted and passes it back, so a code that was
  seen, shoulder-surfed or phished cannot be used a second time;
* the comparison does not stop at the first match or the first wrong digit;
* a recovery code is 80 bits of randomness, stored only as a salted hash, shown to the person once, and good once.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import struct
import time
from urllib.parse import quote

DIGITS = 6
STEP_SECONDS = 30
WINDOW = 1  # steps either side of now that are still accepted

# Recovery codes: no look-alike letters, grouped for reading aloud: "k7m2-9qfx-n4hv-3tbw".
_RECOVERY_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
RECOVERY_GROUPS = 4
RECOVERY_GROUP_LEN = 4
RECOVERY_COUNT = 10
_RECOVERY_SHAPE = re.compile(rf"^[{_RECOVERY_ALPHABET}]{{{RECOVERY_GROUPS * RECOVERY_GROUP_LEN}}}$")


def new_secret() -> str:
    """A new shared secret: 160 random bits as base32 (what authenticator apps take), 32 characters."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _key(secret_b32: str) -> bytes:
    cleaned = re.sub(r"[\s-]", "", secret_b32).upper()
    return base64.b32decode(cleaned + "=" * (-len(cleaned) % 8), casefold=True)


def hotp(secret_b32: str, counter: int, digits: int = DIGITS) -> str:
    """RFC 4226."""
    digest = hmac.new(_key(secret_b32), struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(number % (10**digits)).zfill(digits)


def step_at(now: float | None = None, step_seconds: int = STEP_SECONDS) -> int:
    return int((time.time() if now is None else now) // step_seconds)


def code_at(
    secret_b32: str,
    now: float | None = None,
    *,
    digits: int = DIGITS,
    step_seconds: int = STEP_SECONDS,
) -> str:
    """RFC 6238: the code an authenticator shows at ``now``."""
    return hotp(secret_b32, step_at(now, step_seconds), digits)


def check(
    secret_b32: str,
    code: str,
    *,
    last_used_step: int = 0,
    now: float | None = None,
    window: int = WINDOW,
    step_seconds: int = STEP_SECONDS,
) -> int | None:
    """The time step this code is for, or None if it is not acceptable.

    Not acceptable: not six digits, not the code for any step within the window, or for a step that is not later
    than ``last_used_step`` (a code is single use). The caller must store the returned step, atomically, before it
    lets anyone in.
    """
    code = re.sub(r"\s", "", code or "")
    # ASCII digits only: `\d` also matches digits of other scripts, which the constant-time comparison rejects with an error
    if not re.fullmatch(rf"[0-9]{{{DIGITS}}}", code):
        return None
    current = step_at(now, step_seconds)
    accepted: int | None = None
    for step in range(current - window, current + window + 1):
        # every candidate is compared, whatever the earlier ones did
        if hmac.compare_digest(hotp(secret_b32, step), code) and step > last_used_step:
            accepted = step if accepted is None else max(accepted, step)
    return accepted


def provisioning_uri(secret_b32: str, account: str, issuer: str) -> str:
    """The otpauth:// address an authenticator app reads (as a link, or from a QR code)."""
    label = f"{quote(issuer, safe='')}:{quote(account, safe='')}"
    return f"otpauth://totp/{label}?secret={secret_b32}&issuer={quote(issuer, safe='')}&digits={DIGITS}&period={STEP_SECONDS}&algorithm=SHA1"


# ------------------------------------------------------------------------------- recovery codes


def new_recovery_code() -> str:
    raw = "".join(
        secrets.choice(_RECOVERY_ALPHABET) for _ in range(RECOVERY_GROUPS * RECOVERY_GROUP_LEN)
    )
    return "-".join(raw[i : i + RECOVERY_GROUP_LEN] for i in range(0, len(raw), RECOVERY_GROUP_LEN))


def normalise_recovery_code(value: str) -> str | None:
    """What a person typed, reduced to the 16 characters, or None if it cannot be a recovery code."""
    cleaned = re.sub(r"[\s-]", "", (value or "")).lower()
    return cleaned if _RECOVERY_SHAPE.fullmatch(cleaned) else None


def looks_like_recovery_code(value: str) -> bool:
    return normalise_recovery_code(value) is not None


def hash_recovery_code(normalised: str, salt: str) -> str:
    return hashlib.sha256(f"{salt}:{normalised}".encode()).hexdigest()


def new_salt() -> str:
    return secrets.token_hex(16)
