"""Content-addressed storage of original documents, kept apart per tenant.

A document is stored under the SHA-256 of its bytes, so the same bytes are kept once per owner, a stored
copy can be proven unchanged, and a path is never derived from anything a tender controls (a file name
inside a zip cannot escape the store: names are metadata, never paths).

Where the bytes live depends on who owns them, and the owner is taken from the SCOPE the code runs in, never
from an argument a client could set:

  shared/ab/cd/<sha>             public tender documents, fetched by the platform
  tenants/<tenant>/ab/cd/<sha>   everything a business owns: its uploads, its packages, its evidence

A business reading the shared directory must say so (``shared=True``, which only code that has already read
a shared database row does). Nothing can address another business's directory at all: the tenant in the path
is the current scope's. There is no URL to a file; downloads go through the API, which finds the row under
row-level security first.

This is the local-disk implementation. Production object storage replaces this module behind the same
three functions (``put``, ``get``, ``exists``); nothing else knows where the bytes live.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile
import uuid
from pathlib import Path

from govbid.config import get_settings
from govbid.db.scope import current_tenant_id

_KEY = re.compile(r"^[0-9a-f]{64}$")


class StorageError(Exception):
    """A stored document is missing or does not match its checksum."""


def _root() -> Path:
    return Path(get_settings().DOCUMENT_STORE_DIR).resolve()


def _owner_dir(shared: bool | None) -> Path:
    """The directory of the caller's own documents (or of the shared ones, when asked for explicitly)."""
    tenant = current_tenant_id()
    if shared is None:
        shared = tenant is None
    if shared:
        return _root() / "shared"
    if tenant is None:
        raise StorageError("a business's documents need a business, and none is set")
    return _root() / "tenants" / str(tenant)


def _path_for(key: str, shared: bool | None = None) -> Path:
    if not _KEY.fullmatch(key):
        raise StorageError(f"not a storage key: {key!r}")
    return _owner_dir(shared) / key[:2] / key[2:4] / key


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def put(data: bytes, *, shared: bool | None = None) -> str:
    """Store ``data`` for the caller (shared when the caller is platform work) and return its key (its
    SHA-256). Storing the same bytes twice is a no-op."""
    key = sha256_of(data)
    target = _path_for(key, shared)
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


def exists(key: str, *, shared: bool | None = None) -> bool:
    return _path_for(key, shared).is_file()


def get(key: str, *, shared: bool | None = None) -> bytes:
    """Return the stored bytes, verified against the key. A mismatch is an error, never data."""
    path = _path_for(key, shared)
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        raise StorageError(f"document {key} is not in the store") from None
    if sha256_of(data) != key:
        raise StorageError(f"document {key} is damaged: its bytes no longer match its checksum")
    return data


def count_tenant_files(tenant_id: uuid.UUID | str) -> dict[str, int]:
    """How many files and bytes one business has stored (nothing is removed)."""
    tid = tenant_id if isinstance(tenant_id, uuid.UUID) else uuid.UUID(str(tenant_id))
    target = _root() / "tenants" / str(tid)
    if target.is_symlink() or not target.is_dir():
        return {"files": 0, "bytes": 0}
    files = size = 0
    for item in target.rglob("*"):
        if item.is_file() and not item.is_symlink():
            files += 1
            size += item.stat().st_size
    return {"files": files, "bytes": size}


def tenant_directories() -> list[uuid.UUID]:
    """The ids of the businesses that have a storage directory (names that are not an id, such as a restore's
    staging directory, are ignored)."""
    base = _root() / "tenants"
    out = []
    if base.is_dir():
        for p in sorted(base.iterdir()):
            try:
                out.append(uuid.UUID(p.name))
            except ValueError:
                continue
    return out


def delete_tenant_files(tenant_id: uuid.UUID | str) -> dict[str, int]:
    """Delete EVERYTHING stored for one business, for good. Returns how many files and bytes went.

    Only ``tenants/<that id>`` can be removed (the id is parsed as a UUID, the path is checked to sit directly
    under ``tenants/``, and a link is never followed), so this cannot reach the shared store or another
    business. Safe to repeat: a business with nothing stored reports zero.
    """
    tid = tenant_id if isinstance(tenant_id, uuid.UUID) else uuid.UUID(str(tenant_id))
    base = _root() / "tenants"
    target = base / str(tid)
    if target.is_symlink():
        raise StorageError(f"{target} is a link: refusing to follow it")
    if not target.exists():
        return {"files": 0, "bytes": 0}
    if target.resolve().parent != base.resolve():
        raise StorageError("refusing to delete outside the businesses' own storage")
    files = size = 0
    for item in target.rglob("*"):
        if item.is_file() and not item.is_symlink():
            files += 1
            size += item.stat().st_size
    shutil.rmtree(target)
    return {"files": files, "bytes": size}
