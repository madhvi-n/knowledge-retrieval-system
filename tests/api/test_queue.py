"""The Postgres job queue: due jobs, exclusive claims, retries and leases."""

import uuid

from db.models import Document, DocumentVersion, IngestionJob
from db.queue import LEASE_SECONDS, PostgresJobQueue
from tests.api.conftest import World


def make_jobs(world: World, count: int) -> tuple[PostgresJobQueue, list[uuid.UUID]]:
    queue = PostgresJobQueue(world.app.state.sessionmaker, world.clock)
    collection = world.add_collection("Queue test")
    ids = []
    with world.db() as db:
        for i in range(count):
            doc = Document(collection_id=collection, name=f"d{i}.txt", status="queued")
            db.add(doc)
            db.flush()
            version = DocumentVersion(
                document_id=doc.id, file_key=f"k/{i}", sha256="0" * 64, size_bytes=1, mime_type="text/plain"
            )
            db.add(version)
            db.flush()
            queue.enqueue(db, version.id)
            ids.append(version.id)
        db.commit()
    return queue, ids


def job_row(world: World, version_id: uuid.UUID) -> IngestionJob:
    with world.db() as db:
        return db.query(IngestionJob).filter_by(document_version_id=version_id).one()


def test_jobs_are_taken_oldest_first_and_only_once(world: World) -> None:
    queue, versions = make_jobs(world, 2)
    first, second = queue.claim(), queue.claim()
    assert first and second and {first.document_version_id, second.document_version_id} == set(versions)
    assert queue.claim() is None
    assert first.attempts == 1


def test_two_workers_never_get_the_same_job(world: World) -> None:
    queue, _ = make_jobs(world, 1)
    other = PostgresJobQueue(world.app.state.sessionmaker, world.clock)
    got = [queue.claim(), other.claim()]
    assert sum(g is not None for g in got) == 1


def test_a_claim_skips_a_job_another_worker_has_locked(world: World) -> None:
    queue, versions = make_jobs(world, 2)
    with world.db() as holder:
        locked = holder.query(IngestionJob).order_by(IngestionJob.created_at).with_for_update().first()
        assert locked is not None
        claimed = queue.claim()  # must not wait for the lock
        assert claimed is not None and claimed.id != locked.id
        assert queue.claim() is None


def test_progress_and_finish_are_recorded(world: World) -> None:
    queue, (version,) = make_jobs(world, 1)
    job = queue.claim()
    assert job
    queue.progress(job.id, "embedding", 60)
    row = job_row(world, version)
    assert (row.state, row.stage, row.progress) == ("processing", "embedding", 60)
    queue.finish(job.id)
    row = job_row(world, version)
    assert (row.state, row.stage, row.progress, row.finished_at is not None) == ("done", "ready", 100, True)


def test_a_retry_waits_for_its_delay(world: World) -> None:
    queue, (version,) = make_jobs(world, 1)
    job = queue.claim()
    assert job
    queue.retry_later(job.id, "try later", 120)
    assert queue.claim() is None
    world.clock.advance(seconds=119)
    assert queue.claim() is None
    world.clock.advance(seconds=2)
    again = queue.claim()
    assert again and again.attempts == 2
    assert job_row(world, version).error is None  # cleared while it runs again


def test_a_failed_job_is_not_handed_out_again(world: World) -> None:
    queue, (version,) = make_jobs(world, 1)
    job = queue.claim()
    assert job
    queue.fail(job.id, "The file is damaged.")
    world.clock.advance(days=1)
    assert queue.claim() is None
    row = job_row(world, version)
    assert (row.state, row.error) == ("failed", "The file is damaged.")


def test_a_job_whose_worker_died_is_handed_out_again_after_the_lease(world: World) -> None:
    queue, _ = make_jobs(world, 1)
    assert queue.claim()
    world.clock.advance(seconds=LEASE_SECONDS - 5)
    assert queue.claim() is None  # still leased
    world.clock.advance(seconds=10)
    again = queue.claim()
    assert again and again.attempts == 2


def test_progress_renews_the_lease(world: World) -> None:
    queue, _ = make_jobs(world, 1)
    job = queue.claim()
    assert job
    world.clock.advance(seconds=LEASE_SECONDS - 5)
    queue.progress(job.id, "embedding", 50)
    world.clock.advance(seconds=LEASE_SECONDS - 5)
    assert queue.claim() is None


def test_enqueue_is_part_of_the_callers_transaction(world: World) -> None:
    queue = PostgresJobQueue(world.app.state.sessionmaker, world.clock)
    collection = world.add_collection("Rollback test")
    with world.db() as db:
        doc = Document(collection_id=collection, name="x.txt", status="queued")
        db.add(doc)
        db.flush()
        version = DocumentVersion(
            document_id=doc.id, file_key="k/x", sha256="0" * 64, size_bytes=1, mime_type="text/plain"
        )
        db.add(version)
        db.flush()
        queue.enqueue(db, version.id)
        db.rollback()
    assert queue.claim() is None
