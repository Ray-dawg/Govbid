"""The lock a draft section is edited under.

A person's save and an agent's save of one section take the same lock, so the version check and the write cannot
interleave with another writer's. The key names the BUSINESS as well as the bid and the section: a shared tender has
the same id for every business, and two businesses editing their own drafts of it must never wait on each other
(that wait would be a small timing signal between them).
"""

from __future__ import annotations

from typing import Any


def section_lock_key(tenant_id: Any, rfp_id: Any, section_number: str) -> str:
    return f"section:{tenant_id}:{rfp_id}:{section_number}"
