"""Content-addressed storage of original tender documents.

A document is stored under the SHA-256 of its bytes, so the same bytes are kept once, a stored copy
can be proven unchanged, and a path is never derived from anything a tender controls (a file name
inside a zip cannot escape the store: names are metadata, never paths).

This is the local-disk implementation. Production object storage replaces this module behind the same
three functions (``put``, ``get``, ``exists``); nothing else knows where the bytes live.
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from pathlib import Path

from govbid.config import get_settings

_KEY = re.compile(r"^[0-9a-f]{64}$")


class StorageError(Exception):
    """A stored document is missing or does not match its checksum."""


def _root() -> Path:
    return Path(get_settings().DOCUMENT_STORE_DIR).resolve()


def _path_for(key: str) -> Path:
    if not _KEY.fullmatch(key):
        raise StorageError(f"not a storage key: {key!r}")
    return _root() / key[:2] / key[2:4] / key


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def put(data: bytes) -> str:
    """Store ``data`` and return its key (its SHA-256). Storing the same bytes twice is a no-op."""
    key = sha256_of(data)
    target = _path_for(key)
    if target.exists():
        return key
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".part-")
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, target)  # atomic: a reader never sees half a file
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return key


def exists(key: str) -> bool:
    return _path_for(key).is_file()


def get(key: str) -> bytes:
    """Return the stored bytes, verified against the key. A mismatch is an error, never data."""
    path = _path_for(key)
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        raise StorageError(f"document {key} is not in the store") from None
    if sha256_of(data) != key:
        raise StorageError(f"document {key} is damaged: its bytes no longer match its checksum")
    return data
