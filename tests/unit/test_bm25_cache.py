"""The BM25 cache stays small, and a new index is loaded and warmed off the request path."""

import os
import threading
from pathlib import Path

import pytest

from api.index import LocalFileIndex
from rag.search.local import LocalBackend
from tests.helpers import CORPUS, DIM, build_local, embed, make_chunk


def search(backend: LocalBackend, query: str, allowed: set[str]) -> list[str]:
    return [h.chunk.id for h in backend.hybrid(query, embed(query), allowed, 10, 10, 10)]


def test_the_cache_keeps_only_the_most_recently_used_scopes() -> None:
    backend = LocalBackend(DIM, bm25_cache_size=2)
    other = build_local()
    backend.add([make_chunk(*r) for r in CORPUS], other._vectors)
    search(backend, "leave", {"hr"})
    search(backend, "pipeline", {"eng"})
    search(backend, "leave", {"hr"})  # hr becomes the most recent
    search(backend, "budget", {"fin"})  # evicts eng, the least recent
    assert backend.recent_scopes() == [frozenset({"fin"}), frozenset({"hr"})]


def test_eviction_does_not_change_results() -> None:
    small, big = build_local(), build_local()
    small._bm25_cache_size = 1
    for allowed in [{"hr"}, {"eng"}, {"hr", "fin"}, {"hr"}, {"eng", "fin"}]:
        for query in ["annual leave", "release pipeline", "budget"]:
            assert search(small, query, allowed) == search(big, query, allowed)


def test_a_write_drops_the_cache() -> None:
    backend = build_local()
    search(backend, "leave", {"hr"})
    backend.delete_document("conduct.pdf")
    assert backend.recent_scopes() == []
    assert "hr-3" not in search(backend, "zyxwv escalation", {"hr"})


def test_warm_builds_the_given_scopes_most_recent_first_up_to_the_limit() -> None:
    backend = build_local()
    backend._bm25_cache_size = 2
    backend.warm([frozenset({"fin"}), frozenset({"hr"}), frozenset({"eng"})])
    assert backend.recent_scopes() == [frozenset({"fin"}), frozenset({"hr"})]


def test_warm_skips_scopes_with_no_passages() -> None:
    backend = build_local()
    backend.warm([frozenset({"gone"})])
    assert backend.recent_scopes() == []


def save(backend: LocalBackend, directory: Path, stamp: int) -> None:
    backend.save(directory)
    os.utime(directory / "chunks.json", ns=(stamp, stamp))  # mtime can be coarse; set it explicitly


def test_the_first_load_is_immediate(tmp_path: Path) -> None:
    save(build_local(), tmp_path, 1_000)
    backend, token = LocalFileIndex(tmp_path, lambda: DIM).current()
    assert token == "1000" and backend.count({"hr"}) == 3


def test_a_new_index_is_served_only_once_it_is_loaded_and_warmed(tmp_path: Path) -> None:
    save(build_local(), tmp_path, 1_000)
    index = LocalFileIndex(tmp_path, lambda: DIM)
    old, _ = index.current()
    with index.lock:
        search(old, "leave", {"hr"})  # type: ignore[arg-type]

    save(build_local(CORPUS[:2]), tmp_path, 2_000)
    still, token = index.current()
    assert still is old and token == "1000"  # the search that noticed the change did not wait for it

    index.wait_for_reload(5)
    new, token = index.current()
    assert token == "2000" and new is not old and new.count({"hr"}) == 2
    assert new.recent_scopes() == [frozenset({"hr"})]  # type: ignore[attr-defined]


def test_only_one_reload_runs_at_a_time(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    save(build_local(), tmp_path, 1_000)
    index = LocalFileIndex(tmp_path, lambda: DIM)
    index.current()
    release, loads = threading.Event(), []
    real_load = LocalBackend.load

    def slow_load(directory: Path) -> LocalBackend:
        loads.append(directory)
        release.wait(5)
        return real_load(directory)

    monkeypatch.setattr(LocalBackend, "load", staticmethod(slow_load))
    save(build_local(), tmp_path, 2_000)
    for _ in range(5):
        index.current()
    release.set()
    index.wait_for_reload(5)
    assert len(loads) == 1 and index.current()[1] == "2000"


def test_a_failed_reload_keeps_the_previous_index(tmp_path: Path) -> None:
    save(build_local(), tmp_path, 1_000)
    index = LocalFileIndex(tmp_path, lambda: DIM)
    old, _ = index.current()
    (tmp_path / "chunks.json").write_text("{not json", encoding="utf-8")
    os.utime(tmp_path / "chunks.json", ns=(2_000, 2_000))
    index.current()
    index.wait_for_reload(5)
    again, token = index.current()
    assert again is old and token == "1000"
