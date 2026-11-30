"""OCR for scanned pages: an engine behind a one-method interface, absent by default.

The engine is RapidOCR (ONNX models bundled in the wheel, no system packages). It is optional: with
it missing, or ``DOCUMENT_OCR_ENABLED=false``, a scanned document is recorded as unreadable and the
tender goes to a human. Nothing here guesses at text.

Known limit, verified on rendered French text: this engine's models drop accents (``être`` comes out
``etre``) and may misread punctuation. So OCR text is always marked as OCR, and the classifier never
rests a DIRECT decision (where an email address decides where a bid goes) on OCR text alone.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Protocol

from govbid.config import get_settings

logger = logging.getLogger(__name__)


class OcrEngine(Protocol):
    def recognize(self, png: bytes) -> str:
        """Return the text found in one page image (PNG bytes), top to bottom."""


class _RapidOcr:
    def __init__(self) -> None:
        from rapidocr_onnxruntime import RapidOCR  # heavy: loaded on first use only

        self._engine = RapidOCR()
        self._lock = threading.Lock()  # the engine is not documented as thread-safe

    def recognize(self, png: bytes) -> str:
        with self._lock:
            result, _ = self._engine(png)
        if not result:
            return ""
        # Each item is [box, text, confidence]; boxes come in reading order, top to bottom.
        return "\n".join(str(item[1]) for item in result)


_UNSET = object()
_engine: object = _UNSET


def get_engine() -> OcrEngine | None:
    """The OCR engine, or ``None`` when OCR is disabled or no engine is installed."""
    global _engine
    if not get_settings().DOCUMENT_OCR_ENABLED:
        return None
    if _engine is _UNSET:
        try:
            _engine = _RapidOcr()
        except Exception as exc:  # missing package, broken model files
            logger.warning("[ocr] no OCR engine available (%s: %s)", type(exc).__name__, exc)
            _engine = None
    return _engine  # type: ignore[return-value]


@contextmanager
def use_engine(engine: OcrEngine | None) -> Iterator[None]:
    """Replace the engine (tests, or to switch OCR off) for the duration of a block."""
    global _engine
    previous = _engine
    _engine = engine
    try:
        yield
    finally:
        _engine = previous
