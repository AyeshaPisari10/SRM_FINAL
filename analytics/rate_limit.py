"""Simple in-memory sliding-window rate limiting (per process)."""

from __future__ import annotations

import time
from collections import defaultdict, deque

_buckets: dict[str, deque] = defaultdict(deque)


def check_rate_limit(bucket_key: str, limit: int, window_sec: float = 60.0) -> bool:
    """Return True if request is allowed. limit<=0 disables."""
    if limit <= 0:
        return True
    now = time.time()
    dq = _buckets[bucket_key]
    while dq and now - dq[0] > window_sec:
        dq.popleft()
    if len(dq) >= limit:
        return False
    dq.append(now)
    return True
