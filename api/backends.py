"""Builds the file store, job queue and search index the settings ask for (local, or Azure)."""

import hashlib
import threading
import time
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from api.config import Settings
from api.index import IndexView, LocalFileIndex
from core.files import FileStore, LocalFileStore
from core.search.azure_search import AzureSearchBackend
from core.search.base import SearchBackend
from core.search.local import LocalBackend
from db.models import Chunk, Document, DocumentVersion, IngestionJob
from db.queue import JobQueue, PostgresJobQueue

TOKEN_CACHE_SECONDS = 2.0


def build_file_store(settings: Settings) -> FileStore:
    if settings.file_store == "azure_blob":
        from core.files_azure import AzureBlobFileStore

        store = AzureBlobFileStore(
            settings.azure_storage_container,
            account_url=settings.azure_storage_account_url,
            connection_string=settings.azure_storage_connection_string,
        )
        if settings.azure_storage_connection_string:  # the emulator starts empty; in Azure the container already exists
            store.ensure_container()
        return store
    return LocalFileStore(settings.file_store_dir)


def build_queue(settings: Settings, sessions: sessionmaker[Session], clock: Callable[[], datetime]) -> JobQueue:
    if settings.job_queue == "servicebus":
        from db.queue_servicebus import ServiceBusJobQueue

        return ServiceBusJobQueue(
            sessions,
            settings.servicebus_queue,
            namespace=settings.servicebus_namespace,
            connection_string=settings.servicebus_connection_string,
            clock=clock,
        )
    return PostgresJobQueue(sessions, clock)


def index_token(sessions: sessionmaker[Session]) -> str:
    """Changes whenever passages are added or removed, read from Postgres so every replica agrees.

    A hosted index has no file to stat, and the answer cache must not outlive a change to what is searchable."""
    with sessions() as db:
        parts = (
            db.scalar(select(func.count(Chunk.id))),
            db.scalar(select(func.max(DocumentVersion.uploaded_at))),
            db.scalar(select(func.max(Document.deleted_at))),
            db.scalar(select(func.max(IngestionJob.finished_at))),
        )
    return hashlib.sha256(repr(parts).encode()).hexdigest()[:16]


class AzureIndex(IndexView):
    """The API's view of Azure AI Search. One backend per vector size, created (with its index) on first use."""

    def __init__(self, settings: Settings, dim: Callable[[], int], sessions: sessionmaker[Session]):
        self._settings, self._dim, self._sessions = settings, dim, sessions
        self._backends: dict[int, AzureSearchBackend] = {}
        self._token: tuple[float, str] = (0.0, "")
        self._guard = threading.Lock()

    def backend_for(self, dim: int) -> AzureSearchBackend:
        with self._guard:
            if dim not in self._backends:
                backend = azure_backend(self._settings, dim, lambda: int(self._current_token(), 16))
                backend.ensure_index()
                self._backends[dim] = backend
            return self._backends[dim]

    def _current_token(self) -> str:
        now = time.monotonic()
        if now - self._token[0] > TOKEN_CACHE_SECONDS:
            self._token = (now, index_token(self._sessions))
        return self._token[1]

    def current(self) -> tuple[SearchBackend, str]:
        return self.backend_for(self._dim()), self._current_token()

    @property
    def lock(self) -> AbstractContextManager[Any]:
        return nullcontext()  # the HTTP client is thread safe and Azure does the locking


def azure_backend(settings: Settings, dim: int, version: Callable[[], int] | None = None) -> AzureSearchBackend:
    return AzureSearchBackend(
        settings.azure_search_endpoint,
        settings.azure_search_index,
        dim,
        api_key=settings.azure_search_key,
        version=version,
    )


def build_index(settings: Settings, dim: Callable[[], int], sessions: sessionmaker[Session]) -> IndexView:
    if settings.search_backend == "azure_search":
        return AzureIndex(settings, dim, sessions)
    return LocalFileIndex(settings.index_dir, dim)


def build_worker_backend(
    settings: Settings, dim: int
) -> tuple[SearchBackend, Callable[[int], SearchBackend], Callable[[SearchBackend], None]]:
    """(the backend, how to make an empty one for a new vector size, how to save it after a change)."""
    if settings.search_backend == "azure_search":

        def make_azure(d: int) -> SearchBackend:
            backend = azure_backend(settings, d)
            backend.ensure_index()
            return backend

        return make_azure(dim), make_azure, lambda _b: None  # Azure keeps its own data
    index_dir = Path(settings.index_dir)
    loaded: SearchBackend = LocalBackend.load(index_dir) if (index_dir / "chunks.json").exists() else LocalBackend(dim)
    return loaded, LocalBackend, lambda b: cast(LocalBackend, b).save(index_dir)
