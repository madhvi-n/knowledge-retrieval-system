import numpy as np
import pytest
from pydantic import ValidationError

from core.rerank import select_passages
from core.search.base import SearchHit
from core.search.fusion import reciprocal_rank_fusion
from core.settings import RetrievalSettings
from tests.helpers import make_chunk


def test_rrf_adds_one_over_k_plus_rank_per_list() -> None:
    fused = dict(reciprocal_rank_fusion(["a", "b", "c"], ["c", "x"], k=60))
    assert fused["a"] == pytest.approx(1 / 61)
    assert fused["c"] == pytest.approx(1 / 63 + 1 / 61)
    assert fused["x"] == pytest.approx(1 / 62)


def test_rrf_orders_best_first_and_cuts_to_top_n() -> None:
    fused = reciprocal_rank_fusion(["a", "b", "c"], ["c", "x"], k=60, top_n=2)
    assert [cid for cid, _ in fused] == ["c", "a"]


def test_rrf_ties_keep_first_seen_order() -> None:
    assert [c for c, _ in reciprocal_rank_fusion(["a"], ["b"])] == ["a", "b"]


def test_rrf_handles_empty_lists() -> None:
    assert reciprocal_rank_fusion([], []) == []
    assert [c for c, _ in reciprocal_rank_fusion(["a"], [])] == ["a"]


def test_defaults_match_the_spec() -> None:
    s = RetrievalSettings()
    assert (s.embedding_model, s.embedding_dim) == ("gemini-embedding-001", 1536)
    assert (s.chunk_size, s.chunk_overlap) == (512, 64)
    assert (s.top_k_dense, s.top_k_sparse, s.top_k_fused, s.top_k_final, s.rrf_k) == (10, 10, 10, 5, 60)
    assert s.rerank is True
    assert (s.answer_model, s.max_answer_tokens, s.memory_window) == ("gemini-3.5-flash-lite", 1024, 6)


@pytest.mark.parametrize(
    "bad",
    [
        {"top_k_dense": 0},
        {"top_k_dense": 51},
        {"top_k_fused": 101},
        {"top_k_final": 21},
        {"rrf_k": 201},
        {"chunk_size": 127},
        {"chunk_size": 2049},
        {"chunk_overlap": 257},
        {"chunk_size": 128, "chunk_overlap": 128},
        {"relevance_threshold": 1.1},
        {"max_answer_tokens": 255},
        {"memory_window": 21},
        {"embedding_dim": 64},
    ],
)
def test_out_of_range_settings_are_refused(bad: dict[str, int | float]) -> None:
    with pytest.raises(ValidationError):
        RetrievalSettings(**bad)


def hit(cid: str, vec: list[float], fused_rank: int) -> SearchHit:
    v = np.array(vec, dtype=np.float32)
    return SearchHit(make_chunk(cid, "c", "d", "t"), v / np.linalg.norm(v), fused_rank, 0.0)


QUERY = np.array([1, 0], dtype=np.float32)


def test_rerank_orders_by_cosine_and_sets_ranks() -> None:
    hits = [hit("far", [0, 1], 1), hit("near", [1, 0.1], 2), hit("mid", [1, 1], 3)]
    kept = select_passages(hits, QUERY, rerank=True, threshold=0.0, top_k=5)
    assert [h.chunk.id for h in kept] == ["near", "mid", "far"]
    assert [h.final_rank for h in kept] == [1, 2, 3]
    assert kept[0].relevance == pytest.approx(0.995, abs=1e-3)


def test_rerank_off_keeps_merged_order_but_still_scores() -> None:
    hits = [hit("far", [0, 1], 1), hit("near", [1, 0.1], 2)]
    kept = select_passages(hits, QUERY, rerank=False, threshold=0.0, top_k=5)
    assert [h.chunk.id for h in kept] == ["far", "near"]
    assert all(h.relevance is not None for h in kept)


def test_threshold_drops_weak_passages_before_the_cut() -> None:
    hits = [hit("far", [0, 1], 1), hit("near", [1, 0.1], 2)]
    assert [h.chunk.id for h in select_passages(hits, QUERY, rerank=True, threshold=0.5, top_k=5)] == ["near"]
    assert select_passages(hits, QUERY, rerank=True, threshold=1.0, top_k=5) == []


def test_top_k_cuts_the_list() -> None:
    hits = [hit(f"h{i}", [1, i], i + 1) for i in range(5)]
    assert len(select_passages(hits, QUERY, rerank=True, threshold=0.0, top_k=2)) == 2


def test_hits_without_a_stored_vector_are_refused() -> None:
    with pytest.raises(ValueError):
        select_passages(
            [SearchHit(make_chunk("a", "c", "d", "t"), None, 1, 0.0)], QUERY, rerank=True, threshold=0.0, top_k=5
        )
