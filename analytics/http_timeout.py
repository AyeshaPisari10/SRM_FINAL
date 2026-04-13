"""Shared HTTP timeout for outbound supplier-risk API calls (RSS, REST, etc.)."""

from __future__ import annotations

import os


def outbound_timeout_sec() -> float:
    try:
        return max(3.0, min(120.0, float(os.environ.get("SRM_HTTP_TIMEOUT_SEC", "12") or 12)))
    except ValueError:
        return 12.0
