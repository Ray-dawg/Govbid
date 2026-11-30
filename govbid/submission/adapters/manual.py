"""The manual adapter: a person submits the bid themselves.

For SAP Ariba, Canada Post Connect or epost, any other portal, post, courier and hand delivery. It sends
nothing and signs in nowhere: it records that the finished package was handed to a person, who submits it
and then tells the system (with the confirmation they were given) that they did.
"""

from __future__ import annotations

from govbid.submission import LIVE, MANUAL
from govbid.submission.adapters.base import Adapter, Authorization, OutboundMessage, Receipt


class ManualHandoffAdapter(Adapter):
    channel = MANUAL
    mode = LIVE

    async def _deliver(self, auth: Authorization, message: OutboundMessage | None) -> Receipt:
        return Receipt(
            "handoff",
            {
                "note": "handed to a person to submit; the system does not submit this bid",
                "package_sha256": auth.package_sha256,
            },
        )
