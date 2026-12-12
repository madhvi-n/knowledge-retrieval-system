"""Every SearchBackend must pass this suite. Add new backends to BACKENDS."""

from collections.abc import Sequence
from dataclasses import replace

import numpy as np
import pytest

from core.search.azure_search import AzureSearchBackend
from core.search.base import SearchBackend
from core.search.local import LocalBackend
from tests.fake_azure_search import FakeAzureSearch
from tests.helpers import CORPUS, DIM, PROVIDER, build_local, embed, make_chunk


def build_azure(rows: Sequence[tuple[str, str, str, str]] = CORPUS) -> AzureSearchBackend:
    backend = AzureSearchBackend(
        "https://fake.search.windows.net", "t", DIM, api_key="test-key", client=FakeAzureSearch().client()
    )
    backend.ensure_index()
    chunks = [make_chunk(*r) for r in rows]
    backend.add(chunks, PROVIDER.embed([c.text for c in chunks], model="m", dim=DIM))
    return backend


BACKENDS = {"local": build_local, "azure-fake": build_azure}


@pytest.fixture(params=BACKENDS)
def make(request: pytest.FixtureRequest):  # type: ignore[no-untyped-def]
    return BACKENDS[request.param]


def search(backend: SearchBackend, query: str, allowed, k: int = 10):  # type: ignore[no-untyped-def]
    return backend.hybrid(query, embed(query), allowed, k, k, k)


def test_only_allowed_collections_come_back(make) -> None:  # type: ignore[no-untyped-def]
    backend = make()
    for query in ["annual leave", "deployment pipeline", "budget cloud spend", "the"]:
        hits = search(backend, query, {"hr"})
        assert hits and {h.chunk.collection_id for h in hits} == {"hr"}


def test_restricted_text_is_not_found_by_exact_query(make) -> None:  # type: ignore[no-untyped-def]
    """Permission leak probe: the user asks with the restricted passage's own words."""
    backend = make()
    restricted = next(r for r in CORPUS if r[0] == "fin-1")
    assert search(backend, restricted[3], {"hr", "eng"}) != []  # other passages may match...
    assert all(h.chunk.id != "fin-1" for h in search(backend, restricted[3], {"hr", "eng"}))


def test_no_allowed_collections_returns_nothing(make) -> None:  # type: ignore[no-untyped-def]
    assert search(make(), "annual leave", set()) == []
    assert search(make(), "annual leave", {"does-not-exist"}) == []


def test_count_respects_the_filter(make) -> None:  # type: ignore[no-untyped-def]
    backend = make()
    assert backend.count({"hr"}) == 3
    assert backend.count({"hr", "eng"}) == 5
    assert backend.count(set()) == 0


def test_other_collections_do_not_change_scores(make) -> None:  # type: ignore[no-untyped-def]
    """Keyword statistics must come from the allowed passages only."""
    if make is build_azure:
        pytest.skip("Azure AI Search computes BM25 statistics over the whole index; see docs/decisions.md")
    hr_only = make([r for r in CORPUS if r[1] == "hr"])
    everything = make()
    for query in ["annual leave policy", "escalation form people"]:
        a, b = search(hr_only, query, {"hr"}), search(everything, query, {"hr"})
        assert [h.chunk.id for h in a] == [h.chunk.id for h in b]
        assert [h.sparse_score for h in a] == pytest.approx([h.sparse_score for h in b])
        assert [h.rrf_score for h in a] == pytest.approx([h.rrf_score for h in b])


def test_hits_explain_themselves(make) -> None:  # type: ignore[no-untyped-def]
    hits = search(make(), "annual leave", {"hr", "eng", "fin"})
    assert [h.fused_rank for h in hits] == list(range(1, len(hits) + 1))
    assert [h.rrf_score for h in hits] == sorted((h.rrf_score for h in hits), reverse=True)
    for h in hits:
        assert h.dense_rank is not None or h.sparse_rank is not None
        assert (h.dense_rank is None) == (h.dense_score is None)
        assert (h.sparse_rank is None) == (h.sparse_score is None)
        assert h.vector is not None and h.vector.shape == (DIM,)
    assert hits[0].chunk.id == "hr-1"


def test_keyword_only_match_is_found(make) -> None:  # type: ignore[no-untyped-def]
    """A rare exact term has no meaning-vector help but BM25 must still find it."""
    backend = make()
    hits = backend.hybrid("zyxwv", embed("completely unrelated words"), {"hr"}, 3, 3, 3)
    top = next(h for h in hits if h.chunk.id == "hr-3")
    assert top.sparse_rank == 1


def test_limits_are_respected(make) -> None:  # type: ignore[no-untyped-def]
    backend = make()
    hits = backend.hybrid("leave", embed("leave"), {"hr", "eng", "fin"}, 1, 1, 10)
    assert sum(h.dense_rank is not None for h in hits) == 1
    assert sum(h.sparse_rank is not None for h in hits) <= 1
    assert len(backend.hybrid("leave", embed("leave"), {"hr", "eng", "fin"}, 10, 10, 2)) == 2


def test_delete_document_removes_its_passages(make) -> None:  # type: ignore[no-untyped-def]
    backend = make()
    before = backend.index_version
    assert backend.delete_document("leave.pdf") == 2
    assert backend.index_version > before
    assert backend.count({"hr"}) == 1
    assert all(h.chunk.document_id != "leave.pdf" for h in search(backend, "annual leave", {"hr"}))
    assert backend.delete_document("leave.pdf") == 0


def test_delete_version_removes_only_that_version(make) -> None:  # type: ignore[no-untyped-def]
    backend = make()
    old = replace(make_chunk("old-1", "hr", "policy.pdf", "Remote work is allowed two days a week."), version_id="v1")
    new = replace(make_chunk("new-1", "hr", "policy.pdf", "Remote work is allowed three days a week."), version_id="v2")
    backend.add([old, new], PROVIDER.embed([old.text, new.text], model="m", dim=DIM))
    before = backend.index_version
    assert backend.delete_version("v1") == 1
    assert backend.index_version > before
    ids = {h.chunk.id for h in search(backend, "remote work days", {"hr"})}
    assert "new-1" in ids and "old-1" not in ids
    assert backend.delete_version("v1") == 0


def test_chunks_can_be_read_back_by_id(make) -> None:  # type: ignore[no-untyped-def]
    backend = make()
    found = backend.get_chunks(["hr-1", "fin-1", "nope"])
    assert set(found) == {"hr-1", "fin-1"} and found["hr-1"].collection_id == "hr"
    assert backend.get_chunks([]) == {}


def test_index_version_changes_on_add(make) -> None:  # type: ignore[no-untyped-def]
    backend = make()
    before = backend.index_version
    c = make_chunk("x", "hr", "new.pdf", "new text here")
    backend.add([c], PROVIDER.embed([c.text], model="m", dim=DIM))
    assert backend.index_version > before


def test_wrong_vector_shape_is_refused() -> None:
    backend = LocalBackend(DIM)
    with pytest.raises(ValueError):
        backend.add([make_chunk("a", "hr", "d", "t")], np.zeros((1, DIM + 1), dtype=np.float32))


def test_save_and_load_round_trip_without_pickle(tmp_path) -> None:  # type: ignore[no-untyped-def]
    backend = build_local()
    backend.save(tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["chunks.json", "vectors.npy"]
    np.load(tmp_path / "vectors.npy", allow_pickle=False)  # raises if it were a pickle
    loaded = LocalBackend.load(tmp_path)
    a, b = search(backend, "annual leave", {"hr", "eng"}), search(loaded, "annual leave", {"hr", "eng"})
    assert [h.chunk.id for h in a] == [h.chunk.id for h in b]
    assert [h.dense_score for h in a] == pytest.approx([h.dense_score for h in b])
