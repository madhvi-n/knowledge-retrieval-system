"""Turn an uploaded file into searchable passages.

Steps, as in the build spec: read the file in a sandbox, run text recognition on scanned
pages, split into passages, embed in batches, write to the search index, and only then make
the new version the document's current one and remove the old version's passages.
"""

import hashlib
import logging
import tempfile
import time
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from api.config import Settings
from core import telemetry
from core.chunking import chunk_pages
from core.files import FileNotInStore, FileStore
from core.parsing.errors import ParseError
from core.parsing.ocr import OcrEngine, OcrError
from core.parsing.sandbox import parse_in_sandbox
from core.pipeline import chunk_id
from core.pricing import cost_usd
from core.providers.base import ModelProvider
from core.search.base import Chunk as IndexChunk
from core.search.base import SearchBackend, Vector
from core.settings import RetrievalSettings
from db.models import Chunk, Document, DocumentVersion, UsageEvent
from db.queue import ClaimedJob, JobQueue

log = logging.getLogger("retriv.worker")

EMBED_BATCH = 32
EMBED_TRIES = 3
RETRY_BASE_SECONDS = 30  # a failed job waits 30 s, then 2 min, then 8 min

UNEXPECTED = "Something went wrong while processing this file. Try again, and ask an admin if it keeps failing."
EMBED_DOWN = "The service that prepares text for searching isn't responding. Try again in a few minutes."
OCR_DOWN = "The service that reads scanned pages isn't responding. Try again in a few minutes."
NO_OCR = "This PDF looks like a scan, and text recognition isn't set up. Ask an admin to turn it on."
NO_TEXT = "No readable text was found in this file."
GONE = "The original file is no longer in storage. Upload it again."


class IngestError(Exception):
    def __init__(self, message: str, *, retry: bool = False):
        super().__init__(message)
        self.message, self.retry = message, retry


class Ingestor:
    def __init__(
        self,
        *,
        sessions: sessionmaker[Session],
        queue: JobQueue,
        store: FileStore,
        backend: SearchBackend,
        provider: ModelProvider,
        retrieval: RetrievalSettings,
        config: Settings,
        load_retrieval: Callable[[], RetrievalSettings] | None = None,
        ocr: OcrEngine | None = None,
        persist: Callable[[], None] = lambda: None,
        new_backend: Callable[[int], SearchBackend] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ):
        self.sessions, self.queue, self.store = sessions, queue, store
        self.backend, self.provider, self.retrieval, self.config = backend, provider, retrieval, config
        self.ocr, self.persist, self.sleep, self.clock = ocr, persist, sleep, clock
        self.load_retrieval = load_retrieval
        self.new_backend = new_backend  # builds an empty backend for a new vector size

    # ------------------------------------------------------------------ loop

    def run_next(self) -> bool:
        """Process one due job. False when there was nothing to do."""
        job = self.queue.claim()
        if job is None:
            return False
        try:
            if job.attempts > self.config.ingest_max_attempts:
                raise IngestError(UNEXPECTED)  # handed out again after a crash too many times
            self._process(job)
        except IngestError as e:
            self._failed(job, e.message, retry=e.retry)
        except ParseError as e:  # the file itself is the problem, so trying again would not help
            self._failed(job, e.message, retry=False)
        except Exception as e:  # noqa: BLE001 - one bad file must not stop the worker
            # Only the error's type is logged: messages from parsers can quote file content.
            log.error("ingestion failed job=%s error=%s", job.id, type(e).__name__)
            self._failed(job, UNEXPECTED, retry=True)
        return True

    # --------------------------------------------------------------- one job

    def _process(self, job: ClaimedJob) -> None:
        if self.load_retrieval is not None:
            self.retrieval = self.load_retrieval()  # admins may have changed chunking or models since the last job
        self._match_index_to_settings()
        with self.sessions() as db:
            version = db.get(DocumentVersion, job.document_version_id)
            document = db.get(Document, version.document_id) if version else None
            if version is None or document is None or document.deleted_at is not None:
                self.queue.finish(job.id)  # removed while waiting: nothing to do
                return
            document.status = "processing"
            db.commit()
            file_key, mime, name = version.file_key, version.mime_type, document.name
            collection_id, document_id, version_id = str(document.collection_id), str(document.id), str(version.id)

        progress = self.queue.progress
        progress(job.id, "reading", 5)
        try:
            data = self.store.get(file_key)
        except FileNotInStore:
            raise IngestError(GONE) from None
        pages, page_count, skipped = self._read(job, data, mime)

        progress(job.id, "splitting", 40)
        with telemetry.span("chunk", pages=len(pages)) as chunk_span:
            pieces = chunk_pages(pages, size=self.retrieval.chunk_size, overlap=self.retrieval.chunk_overlap)
            chunk_span.set_attribute("passages", len(pieces))
        if not pieces:
            raise IngestError(NO_TEXT)

        progress(job.id, "embedding", 45)
        self.backend.delete_version(version_id)  # a retry starts clean
        chunks: list[IndexChunk] = []
        for start in range(0, len(pieces), EMBED_BATCH):
            batch = pieces[start : start + EMBED_BATCH]
            with telemetry.span("embed", model=self.retrieval.embedding_model, passages=len(batch)):
                vectors = self._embed([p.text for p in batch])
            made = [
                IndexChunk(
                    id=chunk_id(version_id, p.ordinal),
                    collection_id=collection_id,
                    document_id=document_id,
                    document_name=name,
                    page=p.page,
                    heading_path=p.heading_path,
                    ordinal=p.ordinal,
                    text=p.text,
                    token_count=p.token_count,
                    version_id=version_id,
                )
                for p in batch
            ]
            with telemetry.span("index", passages=len(made)):
                self.backend.add(made, vectors)
            chunks.extend(made)
            progress(job.id, "embedding", 45 + 50 * len(chunks) // len(pieces))

        progress(job.id, "indexing", 95)
        self.persist()
        old_version_id = self._switch(job, version_id, chunks, page_count, skipped)
        if old_version_id:
            self.backend.delete_version(old_version_id)
        self.persist()
        self.queue.finish(job.id)

    def _match_index_to_settings(self) -> None:
        """If the embedding size changed, the old vectors are useless: start an empty index.

        Every document is queued for processing again when that setting is saved, so the index fills up
        again; until then, questions say the index is being rebuilt.
        """
        dim = getattr(self.backend, "dim", None)
        if dim is not None and dim != self.retrieval.embedding_dim:
            make = self.new_backend or type(self.backend)
            self.backend = make(self.retrieval.embedding_dim)  # type: ignore[call-arg]
            self.persist()

    def _read(self, job: ClaimedJob, data: bytes, mime: str) -> tuple[list[tuple[int | None, str]], int | None, int]:
        from core.parsing.detect import KIND_OF_MIME

        kind = KIND_OF_MIME[mime]
        with tempfile.TemporaryDirectory(prefix="retriv-parse-") as tmp:
            path = Path(tmp) / "upload"
            path.write_bytes(data)
            with telemetry.span("parse", kind=kind, size_bytes=len(data)):
                parsed = parse_in_sandbox(
                    path,
                    kind,
                    max_pages=self.config.max_pages,
                    timeout_seconds=self.config.parse_timeout_seconds,
                    memory_mb=self.config.parse_memory_mb,
                )
        pages = dict(parsed.pages)
        skipped = 0
        if parsed.blank_pages:
            if self.ocr is None:
                if len(parsed.blank_pages) == len(parsed.pages):
                    raise ParseError(NO_OCR, code="no_ocr")
                skipped = len(parsed.blank_pages)
            else:
                self.queue.progress(job.id, "ocr", 15)
                try:
                    with telemetry.span("ocr", pages=len(parsed.blank_pages)):
                        recognised = self.ocr.read_pages(data, parsed.blank_pages)
                except OcrError:
                    raise IngestError(OCR_DOWN, retry=True) from None
                for number, text in recognised.items():
                    if number in pages and text.strip():
                        pages[number] = text
                skipped = sum(1 for n in parsed.blank_pages if not pages[n].strip())
        return sorted(pages.items(), key=lambda p: p[0] or 0), parsed.page_count, skipped

    def _embed(self, texts: Sequence[str]) -> Vector:
        for attempt in range(EMBED_TRIES):
            try:
                return self.provider.embed(
                    texts, model=self.retrieval.embedding_model, dim=self.retrieval.embedding_dim
                )
            except Exception:  # noqa: BLE001 - any provider failure is worth another go
                if attempt < EMBED_TRIES - 1:
                    self.sleep(2**attempt)
        raise IngestError(EMBED_DOWN, retry=True)

    def _switch(
        self, job: ClaimedJob, version_id: str, chunks: list[IndexChunk], page_count: int | None, skipped: int
    ) -> str | None:
        """Make the new version current. Returns the replaced version's id, if there was one."""
        with self.sessions() as db:
            version = db.get(DocumentVersion, job.document_version_id)
            assert version is not None
            document = db.scalars(select(Document).where(Document.id == version.document_id).with_for_update()).one()
            if document.deleted_at is not None:  # removed while it was being processed
                self.backend.delete_version(version_id)
                return None
            old_id = document.current_version_id
            version.pages, version.chunks = page_count, len(chunks)
            db.add_all(
                Chunk(
                    id=uuid.UUID(c.id),
                    document_version_id=version.id,
                    ordinal=c.ordinal,
                    page=c.page,
                    heading_path=c.heading_path or None,
                    token_count=c.token_count,
                    text_hash=hashlib.sha256(c.text.encode()).hexdigest(),
                )
                for c in chunks
            )
            tokens = sum(c.token_count for c in chunks)
            model = self.retrieval.embedding_model
            db.add(
                UsageEvent(
                    user_id=version.uploaded_by,
                    collection_ids=[str(document.collection_id)],
                    kind="embed",
                    provider=self.provider.name,
                    model=model,
                    input_tokens=tokens,
                    output_tokens=0,
                    cost_usd=cost_usd(model, tokens, 0, self.config.model_prices),
                    created_at=self.clock(),
                )
            )
            document.current_version_id = version.id
            document.status = "ready"
            document.error = None
            if skipped:
                document.error = (
                    f"{skipped} pages had no readable text and were left out."
                    if skipped != 1
                    else "1 page had no readable text and was left out."
                )
            if old_id and old_id != version.id:
                db.execute(delete(Chunk).where(Chunk.document_version_id == old_id))
                old = db.get(DocumentVersion, old_id)
                if old:
                    old.replaced_at = self.clock()
            db.commit()
            return str(old_id) if old_id and old_id != version.id else None

    # --------------------------------------------------------------- failure

    def _failed(self, job: ClaimedJob, message: str, *, retry: bool) -> None:
        with self.sessions() as db:
            version = db.get(DocumentVersion, job.document_version_id)
            document = db.get(Document, version.document_id) if version else None
            if version is not None:
                self.backend.delete_version(str(version.id))  # never leave half a version searchable
                self.persist()
            retrying = retry and job.attempts < self.config.ingest_max_attempts
            if not retrying:
                telemetry.count("ingestion_failures")
            if document is not None:
                if retrying:
                    document.status = "queued"
                elif document.current_version_id is None:
                    document.status, document.error = "failed", message
                else:  # an earlier version keeps answering questions
                    document.status = "ready"
                    document.error = f"The new version couldn't be processed. {message}"
                db.commit()
        if retrying:
            self.queue.retry_later(job.id, message, RETRY_BASE_SECONDS * 4 ** (job.attempts - 1))
        else:
            self.queue.fail(job.id, message)

    # ------------------------------------------------- removed documents

    def drop_removed_from_index(self) -> int:
        """Take removed documents out of the search index. Their passage rows are the sign that
        the index still holds them; the API only marks a document as removed."""
        dropped = 0
        with self.sessions() as db:
            removed = db.scalars(
                select(Document)
                .where(Document.deleted_at.is_not(None))
                .where(
                    select(Chunk.id)
                    .join(DocumentVersion, DocumentVersion.id == Chunk.document_version_id)
                    .where(DocumentVersion.document_id == Document.id)
                    .exists()
                )
            ).all()
            for document in removed:
                self.backend.delete_document(str(document.id))
                version_ids = select(DocumentVersion.id).where(DocumentVersion.document_id == document.id)
                db.execute(delete(Chunk).where(Chunk.document_version_id.in_(version_ids)))
                dropped += 1
            db.commit()
        if dropped:
            self.persist()
        return dropped

    # ----------------------------------------------------------------- purge

    def purge_deleted(self) -> int:
        """Remove documents deleted more than the retention period ago, with their files."""
        cutoff = self.clock() - timedelta(days=self.config.deleted_retention_days)
        removed = 0
        with self.sessions() as db:
            for document in db.scalars(select(Document).where(Document.deleted_at < cutoff)):
                keys = db.scalars(select(DocumentVersion.file_key).where(DocumentVersion.document_id == document.id))
                for key in set(keys):
                    self.store.delete(key)
                db.delete(document)
                removed += 1
            db.commit()
        return removed
