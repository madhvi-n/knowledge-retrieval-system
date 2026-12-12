"""Fixed-window rate limits. Redis in production, in memory for tests and single-process runs."""

import logging
import time
from abc import ABC, abstractmethod
from typing import Any

log = logging.getLogger("retriv.ratelimit")


class RateLimiter(ABC):
    @abstractmethod
    def allow(self, name: str, key: str, limit: int, window_seconds: int) -> bool:
        """Count one hit; False once `limit` hits were seen in the current window."""


class MemoryRateLimiter(RateLimiter):
    def __init__(self, clock: Any = time.time):
        self._clock = clock
        # (name, key, window number) -> [hits, time after which the counter can be forgotten]
        self._counts: dict[tuple[str, str, int], list[float]] = {}

    def allow(self, name: str, key: str, limit: int, window_seconds: int) -> bool:
        now = self._clock()
        window = int(now // window_seconds)
        # Each counter lives for its own window (and one more), whatever the other windows are: a daily
        # counter must survive the per-minute checks that happen in between.
        for stale in [k for k, (_, expires) in self._counts.items() if expires < now]:
            del self._counts[stale]
        entry = self._counts.setdefault((name, key, window), [0, (window + 2) * window_seconds])
        entry[0] += 1
        return entry[0] <= limit


class RedisRateLimiter(RateLimiter):
    def __init__(self, client: Any, clock: Any = time.time):
        self._redis = client
        self._clock = clock

    def allow(self, name: str, key: str, limit: int, window_seconds: int) -> bool:
        window = int(self._clock() // window_seconds)
        redis_key = f"rl:{name}:{key}:{window}"
        try:
            pipe = self._redis.pipeline()
            pipe.incr(redis_key)
            pipe.expire(redis_key, window_seconds * 2)
            count = pipe.execute()[0]
        except Exception:  # noqa: BLE001 - if Redis is down, fail open; lockout still applies
            log.warning("rate limiter unavailable; allowing the request")
            return True
        return int(count) <= limit
