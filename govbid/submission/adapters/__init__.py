"""Channel adapters. The registry below is the whole list: there is no adapter for Ariba, Connect or any
other portal, and the tests pin that."""

from __future__ import annotations

from govbid.submission import CHANNELS, DRY_RUN, EMAIL, LIVE, MANUAL
from govbid.submission.adapters.base import Adapter
from govbid.submission.adapters.email import EmailAdapter
from govbid.submission.adapters.manual import ManualHandoffAdapter
from govbid.submission.adapters.rehearsal import RehearsalAdapter


def get_adapter(channel: str, mode: str) -> Adapter:
    if channel not in CHANNELS:
        raise ValueError(f"unknown channel {channel!r}")
    if mode == DRY_RUN:
        return RehearsalAdapter(channel)
    if mode != LIVE:
        raise ValueError(f"unknown mode {mode!r}")
    return EmailAdapter() if channel == EMAIL else ManualHandoffAdapter()


__all__ = [
    "Adapter",
    "EmailAdapter",
    "ManualHandoffAdapter",
    "RehearsalAdapter",
    "get_adapter",
    "MANUAL",
]
