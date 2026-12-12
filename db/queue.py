"""The job queue behind ingestion.

`PostgresJobQueue` is for development and tests; `ServiceBusJobQueue` (db/queue_servicebus.py) adds Azure Service Bus.

A job is a row in `ingestion_jobs`. Workers take the oldest row whose `run_after` has passed,
using SELECT ... FOR UPDATE SKIP LOCKED so two workers never get the same job. While a job is
processing, `run_after` is a lease: a worker that dies stops renewing it, and the job is
handed out again.
"""

import time
import uuid
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from db.models import IngestionJob

LEASE_SECONDS = 15 * 60  # renewed by every progress update


@dataclass(frozen=True)
class ClaimedJob:
    id: uuid.UUID
    document_version_id: uuid.UUID
    attempts: int  # including this one


class JobQueue(ABC):
    @abstractmethod
    def enqueue(self, db: Session, document_version_id: uuid.UUID) -> uuid.UUID:
        """Add a job inside the caller's transaction, so it exists only if the upload does."""

    @abstractmethod
    def claim(self) -> ClaimedJob | None:
        """Take the next job that is due, or None."""

    @abstractmethod
    def progress(self, job_id: uuid.UUID, stage: str, percent: int) -> None:
        """Record where the job is; also renews its lease."""

    def wait(self, seconds: float) -> None:
        """Rest between polls. A queue that can be woken early overrides this."""
        time.sleep(seconds)

    @abstractmethod
    def finish(self, job_id: uuid.UUID) -> None: ...

    @abstractmethod
    def retry_later(self, job_id: uuid.UUID, error: str, delay_seconds: int) -> None: ...

    @abstractmethod
    def fail(self, job_id: uuid.UUID, error: str) -> None: ...


class PostgresJobQueue(JobQueue):
    def __init__(self, sessions: sessionmaker[Session], clock: Callable[[], datetime] = lambda: datetime.now(UTC)):
        self._sessions = sessions
        self._clock = clock

    def enqueue(self, db: Session, document_version_id: uuid.UUID) -> uuid.UUID:
        job = IngestionJob(document_version_id=document_version_id, state="queued", run_after=self._clock())
        db.add(job)
        db.flush()
        return job.id

    def claim(self) -> ClaimedJob | None:
        now = self._clock()
        with self._sessions() as db:
            job = db.scalars(
                select(IngestionJob)
                .where(IngestionJob.state.in_(("queued", "processing")), IngestionJob.run_after <= now)
                .order_by(IngestionJob.run_after)
                .limit(1)
                .with_for_update(skip_locked=True)
            ).first()
            if job is None:
                return None
            job.state = "processing"
            job.attempts += 1
            job.started_at = now
            job.finished_at = None
            job.error = None
            job.stage = "reading"
            job.progress = 0
            job.run_after = now + timedelta(seconds=LEASE_SECONDS)
            db.commit()
            return ClaimedJob(job.id, job.document_version_id, job.attempts)

    def _update(self, job_id: uuid.UUID, **values: object) -> None:
        with self._sessions() as db:
            db.execute(update(IngestionJob).where(IngestionJob.id == job_id).values(**values))
            db.commit()

    def progress(self, job_id: uuid.UUID, stage: str, percent: int) -> None:
        self._update(
            job_id,
            stage=stage,
            progress=max(0, min(100, percent)),
            run_after=self._clock() + timedelta(seconds=LEASE_SECONDS),
        )

    def finish(self, job_id: uuid.UUID) -> None:
        self._update(job_id, state="done", stage="ready", progress=100, error=None, finished_at=self._clock())

    def retry_later(self, job_id: uuid.UUID, error: str, delay_seconds: int) -> None:
        self._update(
            job_id,
            state="queued",
            error=error,
            run_after=self._clock() + timedelta(seconds=delay_seconds),
        )

    def fail(self, job_id: uuid.UUID, error: str) -> None:
        self._update(job_id, state="failed", error=error, finished_at=self._clock())
