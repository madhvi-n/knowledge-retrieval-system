"""The API's view of the search index. The worker writes it; the API reloads it when it changes."""

import logging
import threading
from abc import ABC, abstractmethod
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

from rag.search.base import SearchBackend
from rag.search.local import LocalBackend

log = logging.getLogger("retriv.index")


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
    """Reads the index folder the worker saves, and reloads when `chunks.json` changes.

    Only the first load happens on a request. Later ones run in a background thread that
    also builds BM25 for the collection sets searched most recently, and searches keep using
    the previous index (and its token) until the new one is ready.
    """

    def __init__(self, directory: Path | str, dim: Callable[[], int]):
        """`dim` says how long a vector is when there is no saved index yet; it is asked only then."""
        self._file = Path(directory) / "chunks.json"
        self._directory, self._dim = Path(directory), dim
        self._backend: LocalBackend | None = None
        self._stamp = 0
        self._lock = threading.Lock()
        self._reloading: threading.Thread | None = None

    def current(self) -> tuple[SearchBackend, str]:
        stamp = self._read_stamp()
        with self._lock:
            if self._backend is None:
                self._backend, self._stamp = self._load(stamp), stamp
            elif stamp != self._stamp and self._reloading is None:
                scopes = self._backend.recent_scopes()
                self._reloading = threading.Thread(
                    target=self._reload, args=(stamp, scopes), name="index-reload", daemon=True
                )
                self._reloading.start()
            return self._backend, str(self._stamp)

    def wait_for_reload(self, timeout: float | None = None) -> None:
        """Block until a background reload, if one is running, has finished (for tests)."""
        thread = self._reloading
        if thread is not None:
            thread.join(timeout)

    def _read_stamp(self) -> int:
        try:
            return self._file.stat().st_mtime_ns
        except FileNotFoundError:
            return 0

    def _load(self, stamp: int) -> LocalBackend:
        return LocalBackend.load(self._directory) if stamp else LocalBackend(self._dim())

    def _reload(self, stamp: int, scopes: list[frozenset[str]]) -> None:
        try:
            backend = self._load(stamp)
            backend.warm(scopes)  # nobody else can see this backend yet, so no lock is needed
        except Exception:
            log.exception("reloading the search index failed; still serving the previous one")
            with self._lock:
                self._reloading = None
            return
        with self._lock:
            self._backend, self._stamp, self._reloading = backend, stamp, None

    @property
    def lock(self) -> threading.Lock:
        return self._lock
