"""End to end on the sample PDF with the offline provider: index, ask, cite, abstain."""

import pytest

from core.answer import Delta, Done
from core.cli import main
from core.parsing.basic import read_pages
from core.pipeline import Retrieved, ask, index_pages
from core.search.local import LocalBackend
from core.settings import RetrievalSettings
from tests.helpers import DIM, FIXTURE_PDF, PROVIDER, SETTINGS


@pytest.fixture(scope="module")
def backend() -> LocalBackend:
    b = LocalBackend(DIM)
    n = index_pages(
        b,
        PROVIDER,
        SETTINGS,
        collection_id="ai",
        document_id="guide",
        document_name="AI_QnA_Guide_Extended.pdf",
        pages=read_pages(FIXTURE_PDF),
    )
    assert n >= 3
    return b


def run(backend: LocalBackend, question: str, allowed: dict[str, str], settings: RetrievalSettings = SETTINGS):
    events = list(ask(backend, PROVIDER, settings, question=question, allowed_collections=allowed))
    retrieved = next(e for e in events if isinstance(e, Retrieved))
    done = next(e for e in events if isinstance(e, Done)).result
    return retrieved, done, "".join(e.text for e in events if isinstance(e, Delta))


def test_answer_comes_from_the_right_page_with_citations(backend: LocalBackend) -> None:
    retrieved, done, streamed = run(backend, "What does computer vision allow machines to do?", {"ai": "AI guide"})
    # The question sits at the end of page 1 and its answer at the top of page 2, so both pages
    # must reach the model.
    assert any(h.chunk.page == 2 and "interpret" in h.chunk.text for h in retrieved.passages)
    assert not done.abstained and done.cited and "[1]" in done.text
    assert streamed == done.text  # fake provider cites only valid numbers
    assert [h.final_rank for h in retrieved.passages] == list(range(1, len(retrieved.passages) + 1))
    assert all(h.dense_rank or h.sparse_rank for h in retrieved.passages)


def test_a_user_with_no_collections_gets_an_abstention_and_no_search(backend: LocalBackend) -> None:
    retrieved, done, _ = run(backend, "What is AI?", {})
    assert retrieved.merged == [] and done.abstained


def test_a_collection_without_the_document_abstains(backend: LocalBackend) -> None:
    retrieved, done, _ = run(backend, "What is Artificial Intelligence?", {"other": "Other"})
    assert retrieved.merged == [] and done.abstained and "Other" in done.text


def test_nothing_above_the_threshold_abstains(backend: LocalBackend) -> None:
    strict = RetrievalSettings(embedding_dim=DIM, relevance_threshold=1.0)
    retrieved, done, _ = run(backend, "What is robotics?", {"ai": "AI guide"}, strict)
    assert retrieved.merged and retrieved.passages == [] and done.abstained


def test_cli_indexes_answers_and_reloads(tmp_path, capsys: pytest.CaptureFixture[str]) -> None:  # type: ignore[no-untyped-def]
    args = ["--provider", "fake", "--index-dir", str(tmp_path / "idx")]
    assert main([FIXTURE_PDF, *args, "--question", "What is robotics?"]) == 0
    out = capsys.readouterr().out
    assert "Indexed AI_QnA_Guide_Extended.pdf:" in out and "Answer:" in out
    assert "[1]" in out and "AI_QnA_Guide_Extended.pdf p." in out
    # second run: no files, loads the saved index
    assert main([*args, "--question", "What is robotics?"]) == 0
    assert "Answer:" in capsys.readouterr().out
    assert main(["--provider", "fake", "--index-dir", str(tmp_path / "empty")]) == 1
