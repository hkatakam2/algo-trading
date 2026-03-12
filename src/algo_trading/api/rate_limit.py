"""In-memory token bucket rate limiter."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from threading import Lock


@dataclass
class _Bucket:
    tokens: float
    updated_at: float


class RateLimiter:
    """Simple token bucket rate limiter (per key)."""

    def __init__(self, *, per_minute: int, burst: int) -> None:
        if per_minute <= 0:
            msg = "per_minute must be positive"
            raise ValueError(msg)
        if burst < 0:
            msg = "burst must be non-negative"
            raise ValueError(msg)
        self._capacity = per_minute + burst
        self._rate = per_minute / 60.0
        self._lock = Lock()
        self._buckets: dict[str, _Bucket] = {}

    def check(self, key: str) -> tuple[bool, int, int]:
        """Return (allowed, remaining, reset_seconds)."""
        now = time.monotonic()
        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                bucket = _Bucket(tokens=float(self._capacity), updated_at=now)
                self._buckets[key] = bucket

            # Refill tokens
            elapsed = max(0.0, now - bucket.updated_at)
            bucket.tokens = min(self._capacity, bucket.tokens + elapsed * self._rate)
            bucket.updated_at = now

            if bucket.tokens < 1.0:
                reset = int(math.ceil((1.0 - bucket.tokens) / self._rate)) if self._rate else 60
                return False, 0, max(reset, 1)

            bucket.tokens -= 1.0
            remaining = max(int(bucket.tokens), 0)
            return True, remaining, 0
