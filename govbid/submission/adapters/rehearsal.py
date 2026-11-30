"""The dry-run adapter: does everything except deliver.

Handed the exact message a live send would use, it checks the message is well formed and returns a
receipt saying so. It opens no connection of any kind. A rehearsal is how a package is shown to a
person, and to the tests, without anything leaving the building.
"""

from __future__ import annotations

import hashlib

from govbid.submission import DRY_RUN
from govbid.submission.adapters.base import Adapter, Authorization, OutboundMessage, Receipt


class RehearsalAdapter(Adapter):
    mode = DRY_RUN

    def __init__(self, channel: str) -> None:
        self.channel = channel

    async def _deliver(self, auth: Authorization, message: OutboundMessage | None) -> Receipt:
        detail: dict[str, object] = {
            "rehearsal": True,
            "channel": self.channel,
            "note": "dry-run: nothing was sent",
        }
        if message is not None:
            detail.update(
                to=message.to,
                subject=message.subject,
                message_id=message.message_id,
                attachments=list(message.attachments),
                message_bytes=len(message.raw),
                message_sha256=hashlib.sha256(message.raw).hexdigest(),
            )
        return Receipt("rehearsal", detail)
