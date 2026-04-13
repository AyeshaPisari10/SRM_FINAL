"""
Request-scoped correlation ID for structured tracing (overview → snapshot → alert → AI).

Set via Flask middleware; read with get_correlation_id(). Logs include [corr=…] when the filter is attached.
"""

from __future__ import annotations

import logging
import uuid
from contextvars import ContextVar

_correlation_id: ContextVar[str | None] = ContextVar("srm_correlation_id", default=None)


def get_correlation_id() -> str | None:
    return _correlation_id.get()


def set_correlation_id(value: str | None) -> None:
    _correlation_id.set(value)


def new_correlation_id() -> str:
    cid = str(uuid.uuid4())
    set_correlation_id(cid)
    return cid


class CorrelationIdFilter(logging.Filter):
    """Injects correlation_id into LogRecord for formatters."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.correlation_id = get_correlation_id() or "-"
        return True
