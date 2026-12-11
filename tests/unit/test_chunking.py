import pytest

from core.chunking import MIN_TOKENS, chunk_pages, chunk_text, count_tokens
from core.parsing.basic import read_pages
from tests.helpers import FIXTURE_PDF


def sentences(n: int) -> str:
    return " ".join(f"Sentence number {i} talks about topic {i} in some detail." for i in range(n))


def test_token_count_counts_words_and_punctuation() -> None:
    assert count_tokens("Hello, world!") == 4


def test_every_chunk_fits_the_size() -> None:
    chunks = chunk_text(sentences(200), size=128, overlap=16)
    assert len(chunks) > 3
    assert all(c.token_count <= 128 for c in chunks)
    assert all(c.token_count == count_tokens(c.text) for c in chunks)


def test_overlap_repeats_the_end_of_the_previous_chunk() -> None:
    chunks = chunk_text(sentences(120), size=128, overlap=32)
    for before, after in zip(chunks, chunks[1:], strict=False):
        tail = before.text.split(". ")[-1]
        assert tail.rstrip(".") in after.text


def test_zero_overlap_repeats_nothing() -> None:
    """The prototype once repeated all earlier text when overlap was 0."""
    text = sentences(120)
    chunks = chunk_text(text, size=128, overlap=0)
    joined = " ".join(c.text for c in chunks)
    assert joined.split() == text.split()


def test_a_sentence_longer_than_the_size_is_cut_by_tokens() -> None:
    long = " ".join(f"word{i}" for i in range(300)) + "."
    chunks = chunk_text(long, size=128, overlap=16)
    assert len(chunks) >= 3
    assert all(c.token_count <= 128 for c in chunks)
    covered = {w.strip(".") for c in chunks for w in c.text.split()}
    assert covered == {f"word{i}" for i in range(300)}


def test_markdown_headings_become_a_path() -> None:
    body = "This paragraph has enough words to be kept as a passage of its own."
    chunks = chunk_text(f"# Policies\n{body}\n\n## Leave\n{body}\n\n## Travel\n{body}")
    assert [c.heading_path for c in chunks] == ["Policies", "Policies > Leave", "Policies > Travel"]


def test_headings_stay_open_across_pages() -> None:
    body = "This paragraph has enough words to be kept as a passage of its own."
    chunks = chunk_pages([(1, f"1. Overview\n{body}"), (2, body)], size=128, overlap=0)
    assert [(c.page, c.heading_path) for c in chunks] == [(1, "1. Overview"), (2, "1. Overview")]


def test_tiny_fragments_are_dropped() -> None:
    assert chunk_text("Too short.") == []
    assert MIN_TOKENS == 10


def test_ordinals_are_sequential_and_output_is_deterministic() -> None:
    a = chunk_text(sentences(80), size=128, overlap=16)
    assert [c.ordinal for c in a] == list(range(len(a)))
    assert a == chunk_text(sentences(80), size=128, overlap=16)


@pytest.mark.parametrize("size,overlap", [(0, 0), (100, 100), (100, -1)])
def test_bad_sizes_are_refused(size: int, overlap: int) -> None:
    with pytest.raises(ValueError):
        chunk_text("text", size=size, overlap=overlap)


def test_sample_pdf_keeps_pages_and_headings() -> None:
    chunks = chunk_pages(read_pages(FIXTURE_PDF), size=128, overlap=16)
    assert {c.page for c in chunks} == {1, 2, 3}
    paths = {c.heading_path for c in chunks}
    assert "1. Overview of Artificial Intelligence" in paths
    assert "2. AI in Practice" in paths
    assert all(c.token_count <= 128 for c in chunks)
