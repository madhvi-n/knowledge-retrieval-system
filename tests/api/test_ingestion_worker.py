"""The worker end to end: upload through the API, process with the worker, look at the results."""

import logging
import uuid
from collections.abc import Sequence
from typing import Any

import pytest

from core.parsing.ocr import OcrEngine, OcrError
from db.models import Chunk, Document, DocumentVersion, IngestionJob
from db.queue import PostgresJobQueue
from tests import files
from tests.api.conftest import EMBED_DIM, World
from tests.api.site import Site, attach
from worker.ingest import EMBED_DOWN, NO_OCR, UNEXPECTED, Ingestor


def search(world: World, query: str, *collections: uuid.UUID) -> list[Any]:
    vector = world.provider.embed([query], model="m", dim=EMBED_DIM)[0]
    return world.backend.hybrid(query, vector, [str(c) for c in collections], 10, 10, 10)


def passages(world: World, doc_id: uuid.UUID) -> int:
    with world.db() as db:
        return db.query(Chunk).join(DocumentVersion).filter(DocumentVersion.document_id == doc_id).count()


def job_of(world: World, doc_id: uuid.UUID) -> IngestionJob:
    with world.db() as db:
        return (
            db.query(IngestionJob)
            .join(DocumentVersion)
            .filter(DocumentVersion.document_id == doc_id)
            .order_by(IngestionJob.created_at.desc())
            .first()
        )


def doc(world: World, doc_id: uuid.UUID) -> Document:
    with world.db() as db:
        d = db.get(Document, doc_id)
        assert d
        return d


class FakeOcr(OcrEngine):
    def __init__(self, text: dict[int, str] | None = None, fail: bool = False):
        self.text, self.fail = text or {}, fail
        self.asked: list[Sequence[int]] = []

    def read_pages(self, pdf: bytes, pages: Sequence[int]) -> dict[int, str]:
        self.asked.append(list(pages))
        if self.fail:
            raise OcrError("down")
        return {p: self.text[p] for p in pages if p in self.text}


# ------------------------------------------------------------------ each type


@pytest.mark.parametrize("name", list(files.ALL_TYPES))
def test_every_file_type_becomes_searchable(site: Site, name: str) -> None:
    doc_id = site.one(name, files.ALL_TYPES[name]())
    assert site.world.work() == 1
    d = doc(site.world, doc_id)
    assert (d.status, d.error) == ("ready", None)
    (version,) = site.versions(doc_id)
    assert d.current_version_id == version.id and version.chunks and version.chunks == passages(site.world, doc_id)
    assert site.world.backend.count({str(site.collection)}) == version.chunks
    job = job_of(site.world, doc_id)
    assert (job.state, job.stage, job.progress) == ("done", "ready", 100)


def test_pages_are_recorded_and_cited_per_page(site: Site) -> None:
    pdf = site.one("guide.pdf", files.pdf_bytes())
    deck = site.one("deck.pptx", files.pptx_bytes())
    word = site.one("policy.docx", files.docx_bytes())
    site.world.work()
    assert site.versions(pdf)[0].pages and site.versions(pdf)[0].pages > 1
    assert site.versions(deck)[0].pages == 2
    assert site.versions(word)[0].pages is None
    hits = search(site.world, "mobile app launches third quarter", site.collection)
    assert hits[0].chunk.document_name == "deck.pptx" and hits[0].chunk.page == 1


def test_a_question_finds_the_passage_with_its_collection_tag(site: Site) -> None:
    site.one("policy.docx", files.docx_bytes())
    site.world.work()
    top = search(site.world, "annual leave days carry over", site.collection)[0].chunk
    assert "twenty five days" in top.text and top.collection_id == str(site.collection)
    assert top.heading_path.startswith("Leave policy")
    assert search(site.world, "annual leave days carry over", site.other) == []


def test_the_search_index_is_saved_after_each_document(site: Site) -> None:
    saved: list[int] = []
    site.one("a.txt", files.text_bytes())
    world = site.world
    worker = world.ingestor()
    worker.persist = lambda: saved.append(world.backend.count({str(site.collection)}))
    worker.run_next()
    assert saved and saved[-1] > 0


# ------------------------------------------------------------------- progress


def test_progress_moves_forward_through_named_stages(site: Site) -> None:
    class Recording(PostgresJobQueue):
        seen: list[tuple[str, int]] = []

        def progress(self, job_id: uuid.UUID, stage: str, percent: int) -> None:
            self.seen.append((stage, percent))
            super().progress(job_id, stage, percent)

    site.one("handbook.md", files.markdown_bytes())
    world = site.world
    queue = Recording(world.app.state.sessionmaker, world.clock)
    Ingestor(
        sessions=world.app.state.sessionmaker,
        queue=queue,
        store=world.store,
        backend=world.backend,
        provider=world.provider,
        retrieval=world.retrieval,
        config=world.settings,
        clock=world.clock,
    ).run_next()
    stages = [s for s, _ in queue.seen]
    assert stages[0] == "reading" and stages[-1] == "indexing"
    assert [s for s in dict.fromkeys(stages)] == ["reading", "splitting", "embedding", "indexing"]
    percents = [p for _, p in queue.seen]
    assert percents == sorted(percents) and percents[-1] == 95


# ----------------------------------------------------------------- failures


def test_a_damaged_pdf_fails_at_once_with_a_plain_reason(site: Site) -> None:
    doc_id = site.one("broken.pdf", b"%PDF-1.7\n1 0 obj\n<< /Broken")
    assert site.world.work() == 1
    d, job = doc(site.world, doc_id), job_of(site.world, doc_id)
    assert d.status == "failed" and d.error == "This PDF couldn't be read. The file may be damaged."
    assert (job.state, job.attempts, job.error) == ("failed", 1, d.error)
    assert site.world.backend.count({str(site.collection)}) == 0
    listed = site.as_(site.editor).get(f"/collections/{site.collection}/documents").json()
    assert listed[0]["status"] == "failed" and listed[0]["error"] == d.error


def test_a_password_protected_pdf_says_so(site: Site) -> None:
    doc_id = site.one("locked.pdf", files.encrypted_pdf())
    site.world.work()
    assert "password-protected" in (doc(site.world, doc_id).error or "")


def test_too_many_pages_is_reported_with_the_limit(make_world: Any) -> None:
    world: World = make_world(max_pages=2)
    s = Site(world)
    doc_id = s.one("long.pdf", files.blank_pdf(3))  # accepted at upload; the sandboxed reader counts pages
    world.work()
    assert doc(world, doc_id).error == "This file has 3 pages; the limit is 2."


def test_a_file_that_takes_too_long_to_read_is_stopped(make_world: Any) -> None:
    world: World = make_world(parse_timeout_seconds=0)
    s = Site(world)
    doc_id = s.one("slow.pdf", files.pdf_bytes())
    world.work()
    assert "took longer than 0 seconds" in (doc(world, doc_id).error or "")


def test_a_file_without_text_is_reported(site: Site) -> None:
    doc_id = site.one("blank.docx", _empty_docx())
    site.world.work()
    assert doc(site.world, doc_id).error == "No readable text was found in this file."


def _empty_docx() -> bytes:
    import io

    from docx import Document as Word

    out = io.BytesIO()
    Word().save(out)
    return out.getvalue()


def test_a_missing_original_is_reported(site: Site) -> None:
    doc_id = site.one("a.txt", files.text_bytes())
    site.world.store.delete(site.versions(doc_id)[0].file_key)
    site.world.work()
    assert "Upload it again" in (doc(site.world, doc_id).error or "")


# ------------------------------------------------------- retries and recovery


def test_a_flaky_embedding_service_is_retried_with_backoff(site: Site) -> None:
    real, calls = site.world.provider.embed, {"n": 0}

    def flaky(*args: Any, **kwargs: Any) -> Any:
        calls["n"] += 1
        if calls["n"] <= 2:
            raise RuntimeError("503 from the service")
        return real(*args, **kwargs)

    site.world.provider.embed = flaky  # type: ignore[method-assign]
    doc_id = site.one("a.txt", files.text_bytes())
    assert site.world.work() == 1
    assert doc(site.world, doc_id).status == "ready"
    assert site.world.sleeps == [1, 2]


def test_a_failing_job_is_retried_three_times_then_marked_failed(site: Site) -> None:
    def down(*_: Any, **__: Any) -> Any:
        raise RuntimeError("the service is down")

    site.world.provider.embed = down  # type: ignore[method-assign]
    doc_id = site.one("a.txt", files.text_bytes())
    world = site.world

    assert world.work() == 1  # attempt 1 fails; the job waits 30 s
    assert (doc(world, doc_id).status, job_of(world, doc_id).state) == ("queued", "queued")
    assert world.work() == 0
    world.clock.advance(seconds=31)
    assert world.work() == 1  # attempt 2; waits 2 minutes
    world.clock.advance(seconds=100)
    assert world.work() == 0
    world.clock.advance(seconds=30)
    assert world.work() == 1  # attempt 3 is the last
    job, d = job_of(world, doc_id), doc(world, doc_id)
    assert (job.state, job.attempts) == ("failed", 3)
    assert d.status == "failed" and d.error == EMBED_DOWN == job.error
    world.clock.advance(days=1)
    assert world.work() == 0


def test_a_failed_document_can_be_retried_once_the_problem_is_fixed(site: Site) -> None:
    real = site.world.provider.embed

    def down(*_: Any, **__: Any) -> Any:
        raise RuntimeError("down")

    site.world.provider.embed = down  # type: ignore[method-assign]
    doc_id = site.one("a.txt", files.text_bytes())
    for _ in range(3):
        site.world.work()
        site.world.clock.advance(minutes=10)
    assert doc(site.world, doc_id).status == "failed"

    site.world.provider.embed = real  # type: ignore[method-assign]
    r = site.as_(site.editor).post(f"/documents/{doc_id}/reindex")
    assert r.status_code == 200 and r.json()["status"] == "queued"
    assert len(site.versions(doc_id)) == 1  # the failed version is tried again, not duplicated
    site.world.work()
    d = doc(site.world, doc_id)
    assert (d.status, d.error) == ("ready", None)
    assert site.world.backend.count({str(site.collection)}) > 0


def test_a_failed_embedding_batch_leaves_no_half_indexed_document(site: Site) -> None:
    real, calls = site.world.provider.embed, {"n": 0}

    def second_batch_fails(*args: Any, **kwargs: Any) -> Any:
        calls["n"] += 1
        if calls["n"] >= 2:
            raise RuntimeError("down")
        return real(*args, **kwargs)

    site.world.provider.embed = second_batch_fails  # type: ignore[method-assign]
    long_text = " ".join(f"Sentence number {i} says something different about topic {i * 7}." for i in range(900))
    doc_id = site.one("long.txt", long_text.encode())
    site.world.work()
    assert site.world.backend.count({str(site.collection)}) == 0
    assert passages(site.world, doc_id) == 0


def test_a_job_abandoned_by_a_crashed_worker_is_picked_up_again(site: Site) -> None:
    doc_id = site.one("a.txt", files.text_bytes())
    queue = PostgresJobQueue(site.world.app.state.sessionmaker, site.world.clock)
    assert queue.claim()  # a worker takes the job and dies
    assert site.world.work() == 0
    site.world.clock.advance(hours=1)
    assert site.world.work() == 1
    assert (doc(site.world, doc_id).status, job_of(site.world, doc_id).attempts) == ("ready", 2)


def test_a_job_that_keeps_crashing_workers_is_given_up_on(site: Site) -> None:
    doc_id = site.one("a.txt", files.text_bytes())
    queue = PostgresJobQueue(site.world.app.state.sessionmaker, site.world.clock)
    for _ in range(3):
        assert queue.claim()
        site.world.clock.advance(hours=1)
    assert site.world.work() == 1
    assert (doc(site.world, doc_id).status, job_of(site.world, doc_id).state) == ("failed", "failed")
    assert doc(site.world, doc_id).error == UNEXPECTED


def test_unexpected_errors_get_a_plain_message_and_never_log_the_details(
    site: Site, caplog: pytest.LogCaptureFixture
) -> None:
    def boom(key: str) -> bytes:
        raise RuntimeError("the secret contents of the file")

    site.world.store.get = boom  # type: ignore[method-assign]
    doc_id = site.one("a.txt", files.text_bytes())
    with caplog.at_level(logging.INFO):
        site.world.work()
    assert job_of(site.world, doc_id).error == UNEXPECTED
    assert "secret contents" not in caplog.text and "RuntimeError" in caplog.text


# ---------------------------------------------------------------- scanned PDFs


def test_a_scanned_pdf_without_text_recognition_is_explained(site: Site) -> None:
    doc_id = site.one("scan.pdf", files.blank_pdf(2))
    site.world.work()
    assert doc(site.world, doc_id).error == NO_OCR


def test_blank_pages_are_sent_to_text_recognition_and_indexed(site: Site) -> None:
    ocr = FakeOcr({2: "The scanned appendix explains the zyxwv escalation procedure in full detail for staff."})
    site.world.ocr = ocr
    doc_id = site.one("mixed.pdf", files.mixed_pdf())
    site.world.work()
    assert ocr.asked == [[2]]  # only the page with no text layer
    assert doc(site.world, doc_id).status == "ready"
    hit = search(site.world, "zyxwv escalation procedure", site.collection)[0].chunk
    assert hit.page == 2


def test_without_text_recognition_pages_with_text_are_kept_and_the_gap_is_noted(site: Site) -> None:
    doc_id = site.one("mixed.pdf", files.mixed_pdf())
    site.world.work()
    d = doc(site.world, doc_id)
    assert d.status == "ready" and d.error == "1 page had no readable text and was left out."


def test_a_text_recognition_outage_is_retried(site: Site) -> None:
    site.world.ocr = FakeOcr(fail=True)
    doc_id = site.one("scan.pdf", files.blank_pdf(1))
    site.world.work()
    assert job_of(site.world, doc_id).state == "queued"
    site.world.ocr = FakeOcr({1: "Recognised text from the first scanned page of this document, in full."})
    site.world.clock.advance(minutes=1)
    site.world.work()
    assert doc(site.world, doc_id).status == "ready"


# ---------------------------------------------------------------- versioning


def test_a_replacement_takes_over_and_the_old_passages_go(site: Site) -> None:
    doc_id = site.one("policy.txt", b"Remote work is allowed two days every week for all staff members here.")
    site.world.work()
    (v1,) = site.versions(doc_id)
    r = site.as_(site.editor).put(
        f"/documents/{doc_id}",
        files=[attach("p.txt", b"Remote work is allowed four days every week for all staff members here.", "file")],
    )
    assert r.json()["status"] == "queued"
    assert doc(site.world, doc_id).current_version_id == v1.id  # the old version still answers meanwhile
    site.world.work()
    v1, v2 = site.versions(doc_id)
    d = doc(site.world, doc_id)
    assert d.current_version_id == v2.id and d.status == "ready"
    assert v1.replaced_at is not None and v2.replaced_at is None
    texts = [h.chunk.text for h in search(site.world, "remote work days", site.collection)]
    assert texts and all("four days" in t for t in texts)
    with site.world.db() as db:
        assert db.query(Chunk).filter_by(document_version_id=v1.id).count() == 0
        assert db.query(Chunk).filter_by(document_version_id=v2.id).count() == 1


def test_a_replacement_that_fails_leaves_the_old_version_in_place(site: Site) -> None:
    doc_id = site.one("policy.txt", b"Remote work is allowed two days every week for all staff members here.")
    site.world.work()
    before = site.world.backend.count({str(site.collection)})
    r = site.as_(site.editor).put(f"/documents/{doc_id}", files=[attach("p.pdf", b"%PDF-1.7 broken", "file")])
    assert r.status_code == 200
    site.world.work()
    d = doc(site.world, doc_id)
    assert d.status == "ready" and d.error and d.error.startswith("The new version couldn't be processed.")
    v1, v2 = site.versions(doc_id)
    assert d.current_version_id == v1.id and v1.replaced_at is None
    assert site.world.backend.count({str(site.collection)}) == before
    assert any("two days" in h.chunk.text for h in search(site.world, "remote work days", site.collection))
    # the failed version can be tried again, and a good replacement clears the note
    good = b"Remote work is allowed three days a week for everyone."
    ok = site.as_(site.editor).put(f"/documents/{doc_id}", files=[attach("p.txt", good, "file")])
    assert ok.status_code == 200
    site.world.work()
    assert doc(site.world, doc_id).error is None and len(site.versions(doc_id)) == 3


def test_reindexing_rebuilds_the_passages_as_a_new_version_of_the_same_file(site: Site) -> None:
    doc_id = site.one("policies.md", files.markdown_bytes())
    site.world.work()
    count = site.world.backend.count({str(site.collection)})
    r = site.as_(site.editor).post(f"/documents/{doc_id}/reindex")
    assert r.json()["status"] == "queued"
    site.world.work()
    v1, v2 = site.versions(doc_id)
    assert v1.sha256 == v2.sha256 and v1.file_key != v2.file_key
    assert doc(site.world, doc_id).current_version_id == v2.id
    assert site.world.backend.count({str(site.collection)}) == count == passages(site.world, doc_id)
    assert "document_reindexed" in site.world.audit_actions()


# ------------------------------------------------------------------ removal


def test_removed_documents_leave_the_index_and_their_files_are_purged_after_30_days(site: Site) -> None:
    doc_id = site.one("a.txt", files.text_bytes())
    site.world.work()
    (version,) = site.versions(doc_id)
    site.as_(site.editor).delete(f"/documents/{doc_id}")
    worker = site.world.ingestor()
    assert worker.drop_removed_from_index() == 1
    assert site.world.backend.count({str(site.collection)}) == 0 and passages(site.world, doc_id) == 0
    assert worker.drop_removed_from_index() == 0

    site.world.clock.advance(days=29)
    assert worker.purge_deleted() == 0 and site.world.store.exists(version.file_key)
    site.world.clock.advance(days=2)
    assert worker.purge_deleted() == 1
    assert not site.world.store.exists(version.file_key)
    with site.world.db() as db:
        assert db.get(Document, doc_id) is None and db.query(DocumentVersion).filter_by(document_id=doc_id).count() == 0


def test_a_document_removed_while_waiting_is_never_indexed(site: Site) -> None:
    doc_id = site.one("a.txt", files.text_bytes())
    site.as_(site.editor).delete(f"/documents/{doc_id}")
    assert site.world.work() == 1
    assert site.world.backend.count({str(site.collection)}) == 0 and passages(site.world, doc_id) == 0
    assert job_of(site.world, doc_id).state == "done"


def test_a_document_removed_while_processing_is_not_left_in_the_index(site: Site) -> None:
    doc_id = site.one("a.txt", files.text_bytes())
    world = site.world
    real = world.provider.embed

    def embed_then_remove(*args: Any, **kwargs: Any) -> Any:
        out = real(*args, **kwargs)
        site.as_(site.editor).delete(f"/documents/{doc_id}")
        return out

    world.provider.embed = embed_then_remove  # type: ignore[method-assign]
    world.work()
    assert world.backend.count({str(site.collection)}) == 0 and passages(world, doc_id) == 0
