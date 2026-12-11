"""Fixed-window rate limits. Redis in production, in memory for tests and single-process runs."""

import logging
import time
from abc import ABC, abstractmethod
from collections import defaultdict
from typing import Any

log = logging.getLogger("retriv.ratelimit")


class RateLimiter(ABC):
    @abstractmethod
    def allow(self, name: str, key: str, limit: int, window_seconds: int) -> bool:
        """Count one hit; False once `limit` hits were seen in the current window."""


class MemoryRateLimiter(RateLimiter):
    def __init__(self, clock: Any = time.time):
        self._clock = clock
        self._counts: dict[tuple[str, str, int], int] = defaultdict(int)

    def allow(self, name: str, key: str, limit: int, window_seconds: int) -> bool:
        window = int(self._clock() // window_seconds)
        for old in [k for k in self._counts if k[2] < window - 1]:
            del self._counts[old]
        self._counts[(name, key, window)] += 1
        return self._counts[(name, key, window)] <= limit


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
