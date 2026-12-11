"""Answer cache. Redis in production, memory in tests."""

import json
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any


class AnswerCache(ABC):
    @abstractmethod
    def get(self, key: str) -> dict[str, Any] | None: ...

    @abstractmethod
    def set(self, key: str, value: dict[str, Any], ttl_seconds: int) -> None: ...


class MemoryCache(AnswerCache):
    def __init__(self, clock: Callable[[], float] = time.time):
        self._clock, self._items = clock, {}

    _items: dict[str, tuple[float, str]]

    def get(self, key: str) -> dict[str, Any] | None:
        entry = self._items.get(key)
        if entry is None or entry[0] <= self._clock():
            return None
        value: dict[str, Any] = json.loads(entry[1])
        return value

    def set(self, key: str, value: dict[str, Any], ttl_seconds: int) -> None:
        self._items[key] = (self._clock() + ttl_seconds, json.dumps(value))


class RedisCache(AnswerCache):
    """If Redis is down the cache is simply skipped: an answer is never refused because of it."""

    def __init__(self, client: Any):
        self._r = client

    def get(self, key: str) -> dict[str, Any] | None:
        try:
            raw = self._r.get(f"answer:{key}")
        except Exception:  # noqa: BLE001
            return None
        value: dict[str, Any] | None = json.loads(raw) if raw else None
        return value

    def set(self, key: str, value: dict[str, Any], ttl_seconds: int) -> None:
        try:
            self._r.set(f"answer:{key}", json.dumps(value), ex=ttl_seconds)
        except Exception:  # noqa: BLE001
            pass
