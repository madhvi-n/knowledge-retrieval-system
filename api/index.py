"""The API's view of the search index. The worker writes it; the API reloads it when it changes."""

import threading
from abc import ABC, abstractmethod
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

from core.search.base import SearchBackend
from core.search.local import LocalBackend


class IndexView(ABC):
    @abstractmethod
    def current(self) -> tuple[SearchBackend, str]:
        """The backend and a token that changes whenever the index content does."""

    @property
    @abstractmethod
    def lock(self) -> AbstractContextManager[Any]:
        """Held while searching: the local backend builds caches lazily and is not thread-safe.
        A hosted index does its own locking, so its view hands out a lock that never waits."""


class StaticIndex(IndexView):
    """A backend that is already in memory (tests, or a hosted index)."""

    def __init__(self, backend: SearchBackend):
        self._backend, self._lock = backend, threading.Lock()

    def current(self) -> tuple[SearchBackend, str]:
        return self._backend, str(self._backend.index_version)

    @property
    def lock(self) -> threading.Lock:
        return self._lock


class LocalFileIndex(IndexView):
    """Reads the index folder the worker saves, and reloads when `chunks.json` changes."""

    def __init__(self, directory: Path | str, dim: Callable[[], int]):
        """`dim` says how long a vector is when there is no saved index yet; it is asked only then."""
        self._file = Path(directory) / "chunks.json"
        self._directory, self._dim = Path(directory), dim
        self._backend: SearchBackend | None = None
        self._stamp = 0
        self._lock = threading.Lock()

    def current(self) -> tuple[SearchBackend, str]:
        try:
            stamp = self._file.stat().st_mtime_ns
        except FileNotFoundError:
            stamp = 0
        with self._lock:
            if self._backend is None or stamp != self._stamp:
                self._backend = LocalBackend.load(self._directory) if stamp else LocalBackend(self._dim())
                self._stamp = stamp
            return self._backend, str(stamp)

    @property
    def lock(self) -> threading.Lock:
        return self._lock
