"""Small secrets the service must keep or hand out, sealed with ``CREDENTIAL_ENCRYPTION_KEY`` (a Fernet key).

Two uses, both authenticated encryption, so a changed byte is a refusal and not a different answer:

* **at rest**: a person's TOTP secret, sealed together with *who it belongs to* ("this is the secret of user X in
  business Y"). A sealed secret copied into another person's row opens as a refusal, not as that person's factor;
* **in flight**: the short-lived token that carries a half-finished sign-in (the password was right, the second factor
  has not been shown yet) from one request to the next, without the server keeping any state for it. It names its
  purpose and expires; one made for a different purpose never opens as this one.

Fail closed: no key, or a key that is not a Fernet key, is a :class:`ConfigError` and nothing is sealed or opened.
"""

from __future__ import annotations

import json
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from govbid.config import ConfigError, get_settings


class Unsealable(ValueError):
    """The token is damaged, expired, made with another key, or made for something else."""


def fernet(what: str = "a secret") -> Fernet:
    key = get_settings().CREDENTIAL_ENCRYPTION_KEY.strip()
    if not key:
        raise ConfigError(
            f"CREDENTIAL_ENCRYPTION_KEY is not set, so {what} cannot be stored or used."
        )
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        raise ConfigError("CREDENTIAL_ENCRYPTION_KEY is not a valid Fernet key.") from None


def seal(payload: dict[str, Any], *, purpose: str) -> str:
    body = json.dumps({"purpose": purpose, **payload}, separators=(",", ":"), sort_keys=True)
    return fernet().encrypt(body.encode("utf-8")).decode("ascii")


def unseal(token: str, *, purpose: str, max_age_seconds: int | None = None) -> dict[str, Any]:
    """The payload, or :class:`Unsealable`. ``max_age_seconds`` refuses a token older than that."""
    box = fernet()
    try:
        raw = box.decrypt(
            (token or "").encode("ascii"),
            ttl=max_age_seconds,
        )
        data = json.loads(raw.decode("utf-8"))
    except (InvalidToken, ValueError, UnicodeError):
        raise Unsealable("the token cannot be opened") from None
    if not isinstance(data, dict) or data.get("purpose") != purpose:
        raise Unsealable("the token was made for something else")
    return data
