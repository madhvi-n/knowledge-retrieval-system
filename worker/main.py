"""Ingestion worker: takes jobs from the queue and indexes uploaded files."""

import logging
import signal
import time
from datetime import UTC, datetime

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from api.backends import build_file_store, build_queue, build_worker_backend
from api.config import get_settings
from api.settings_store import current, default_retrieval
from core import telemetry
from core.parsing.ocr import DocumentIntelligenceOcr, OcrEngine
from core.providers import get_provider
from core.settings import RetrievalSettings
from db.models import IngestionJob
from worker.ingest import Ingestor

POLL_SECONDS = 2
PURGE_EVERY_SECONDS = 3600

log = logging.getLogger("retriv.worker")


def build_ingestor() -> Ingestor:
    settings = get_settings()
    settings.check_startup()
    sessions = sessionmaker(create_engine(settings.database_url, pool_pre_ping=True), expire_on_commit=False)

    def load_retrieval() -> RetrievalSettings:
        with sessions() as db:
            return current(db, default_retrieval(settings.embedder_name, settings.answerer_name))[0]

    retrieval = load_retrieval()
    backend, new_backend, save = build_worker_backend(settings, retrieval.embedding_dim)
    ocr: OcrEngine | None = None
    if settings.document_intelligence_endpoint and settings.document_intelligence_key:
        ocr = DocumentIntelligenceOcr(settings.document_intelligence_endpoint, settings.document_intelligence_key)
    ingestor = Ingestor(
        sessions=sessions,
        queue=build_queue(settings, sessions, lambda: datetime.now(UTC)),
        store=build_file_store(settings),
        backend=backend,
        provider=get_provider(settings.embedder_name),
        retrieval=retrieval,
        config=settings,
        load_retrieval=load_retrieval,
        ocr=ocr,
        persist=lambda: save(ingestor.backend),  # the backend is replaced if the vector size changes
        new_backend=new_backend,
    )
    return ingestor


def _queue_depth(ingestor: Ingestor) -> int:
    with ingestor.sessions() as db:
        return db.scalar(select(func.count(IngestionJob.id)).where(IngestionJob.state == "queued")) or 0


def main() -> None:
    telemetry.configure_logging()
    ingestor = build_ingestor()
    telemetry.setup("retriv-worker", queue_depth=lambda: _queue_depth(ingestor))
    stopping = False

    def stop(*_: object) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    log.info("worker started")
    last_purge = 0.0
    while not stopping:
        if ingestor.run_next():
            continue
        ingestor.drop_removed_from_index()
        if time.monotonic() - last_purge > PURGE_EVERY_SECONDS:
            last_purge = time.monotonic()
            removed = ingestor.purge_deleted()
            if removed:
                log.info("purged %d documents past the retention period", removed)
        ingestor.queue.wait(POLL_SECONDS)
    log.info("worker stopped")


if __name__ == "__main__":
    main()
