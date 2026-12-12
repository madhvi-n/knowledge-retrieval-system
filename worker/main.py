"""Ingestion worker: takes jobs from the queue and indexes uploaded files."""

import logging
import signal
import time
from pathlib import Path
from typing import cast

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from api.config import get_settings
from api.settings_store import current, default_retrieval
from core.files import LocalFileStore
from core.parsing.ocr import DocumentIntelligenceOcr, OcrEngine
from core.providers import get_provider
from core.search.local import LocalBackend
from core.settings import RetrievalSettings
from db.queue import PostgresJobQueue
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
    index_dir = Path(settings.index_dir)
    backend = (
        LocalBackend.load(index_dir) if (index_dir / "chunks.json").exists() else LocalBackend(retrieval.embedding_dim)
    )
    ocr: OcrEngine | None = None
    if settings.document_intelligence_endpoint and settings.document_intelligence_key:
        ocr = DocumentIntelligenceOcr(settings.document_intelligence_endpoint, settings.document_intelligence_key)
    ingestor = Ingestor(
        sessions=sessions,
        queue=PostgresJobQueue(sessions),
        store=LocalFileStore(settings.file_store_dir),
        backend=backend,
        provider=get_provider(settings.embedder_name),
        retrieval=retrieval,
        config=settings,
        load_retrieval=load_retrieval,
        ocr=ocr,
        persist=lambda: cast(LocalBackend, ingestor.backend).save(
            index_dir
        ),  # the backend is replaced if the vector size changes
    )
    return ingestor


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format='{"time":"%(asctime)s","level":"%(levelname)s","message":"%(message)s"}'
    )
    ingestor = build_ingestor()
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
        time.sleep(POLL_SECONDS)
    log.info("worker stopped")


if __name__ == "__main__":
    main()
