"""Local search backend for development and tests: FAISS (meaning) + BM25 (keywords) + RRF.

The collection filter runs before ranking on both sides: FAISS only scores allowed rows,
and BM25 is built from the allowed passages alone so other collections cannot change the
scores. That BM25 model is cached per set of allowed collections, keeping only the most
recently used few: each one holds term counts for every passage it covers. Indexes are
saved as JSON plus a .npy file; nothing is pickled.
"""

import json
import re
from collections import OrderedDict
from collections.abc import Callable, Collection, Sequence
from dataclasses import asdict
from pathlib import Path

import faiss
import numpy as np
from rank_bm25 import BM25Okapi

from core import telemetry
from rag.search.base import Chunk, SearchBackend, SearchHit, Vector
from rag.search.fusion import reciprocal_rank_fusion

_WORD = re.compile(r"[a-z0-9]+")
_FORMAT = 1
BM25_CACHE_SIZE = 8


def tokenize(text: str) -> list[str]:
    return _WORD.findall(text.lower())


class LocalBackend(SearchBackend):
    def __init__(self, dim: int, bm25_cache_size: int = BM25_CACHE_SIZE):
        self.dim = dim
        self._bm25_cache_size = bm25_cache_size
        self._chunks: list[Chunk] = []
        self._tokens: list[list[str]] = []
        self._vectors: Vector = np.zeros((0, dim), dtype=np.float32)
        self._version = 0
        self._faiss: faiss.IndexFlatIP | None = None
        self._bm25_cache: OrderedDict[frozenset[str], tuple[list[int], BM25Okapi]] = OrderedDict()

    @property
    def index_version(self) -> int:
        return self._version

    # ---------------------------------------------------------------- writes

    def add(self, chunks: Sequence[Chunk], vectors: Vector) -> None:
        vectors = np.asarray(vectors, dtype=np.float32)
        if vectors.shape != (len(chunks), self.dim):
            raise ValueError(f"expected vectors of shape {(len(chunks), self.dim)}, got {vectors.shape}")
        if not chunks:
            return
        self._chunks.extend(chunks)
        self._tokens.extend(tokenize(c.text) for c in chunks)
        self._vectors = np.vstack([self._vectors, vectors])
        self._changed()

    def delete_document(self, document_id: str) -> int:
        return self._remove(lambda c: c.document_id == document_id)

    def delete_version(self, version_id: str) -> int:
        return self._remove(lambda c: c.version_id == version_id)

    def _remove(self, matches: Callable[[Chunk], bool]) -> int:
        keep = [i for i, c in enumerate(self._chunks) if not matches(c)]
        removed = len(self._chunks) - len(keep)
        if removed:
            self._chunks = [self._chunks[i] for i in keep]
            self._tokens = [self._tokens[i] for i in keep]
            self._vectors = self._vectors[keep]
            self._changed()
        return removed

    def _changed(self) -> None:
        self._version += 1
        self._faiss = None
        self._bm25_cache.clear()

    # ----------------------------------------------------------------- reads

    def _rows(self, allowed: Collection[str]) -> list[int]:
        allowed_set = set(allowed)
        return [i for i, c in enumerate(self._chunks) if c.collection_id in allowed_set]

    def get_chunks(self, chunk_ids: Sequence[str]) -> dict[str, Chunk]:
        wanted = set(chunk_ids)
        return {c.id: c for c in self._chunks if c.id in wanted}

    def count(self, allowed_collection_ids: Collection[str]) -> int:
        return len(self._rows(allowed_collection_ids))

    def _dense(self, query_vector: Vector, rows: list[int], k: int) -> list[tuple[int, float]]:
        if not rows:
            return []
        if self._faiss is None:
            self._faiss = faiss.IndexFlatIP(self.dim)
            self._faiss.add(self._vectors)
        params = faiss.SearchParameters()
        params.sel = faiss.IDSelectorBatch(np.asarray(rows, dtype=np.int64))
        q = np.asarray(query_vector, dtype=np.float32).reshape(1, -1)
        scores, ids = self._faiss.search(q, min(k, len(rows)), params=params)
        return [(int(i), float(s)) for s, i in zip(scores[0], ids[0], strict=True) if i != -1]

    def _bm25(self, allowed: Collection[str], rows: list[int]) -> tuple[list[int], BM25Okapi]:
        key = frozenset(allowed)
        if key in self._bm25_cache:
            self._bm25_cache.move_to_end(key)
        else:
            self._bm25_cache[key] = (rows, BM25Okapi([self._tokens[i] for i in rows]))
            while len(self._bm25_cache) > self._bm25_cache_size:
                self._bm25_cache.popitem(last=False)
        return self._bm25_cache[key]

    def recent_scopes(self) -> list[frozenset[str]]:
        """The collection sets BM25 is cached for, most recently searched first."""
        return list(reversed(self._bm25_cache))

    def warm(self, scopes: Sequence[Collection[str]]) -> None:
        """Build BM25 for these collection sets now, so the next search does not pay for it.
        Give them most recent first; only as many as the cache holds are built."""
        for allowed in reversed(scopes[: self._bm25_cache_size]):
            rows = self._rows(allowed)
            if rows:
                self._bm25(allowed, rows)

    def _sparse(self, query_text: str, allowed: Collection[str], rows: list[int], k: int) -> list[tuple[int, float]]:
        query = tokenize(query_text)
        if not rows or not query:
            return []
        bm25_rows, bm25 = self._bm25(allowed, rows)
        scores = bm25.get_scores(query)
        wanted = set(query)
        # Only passages sharing a word with the query are candidates; BM25 scores can be
        # zero or negative in tiny corpora, so the score alone cannot say "no match".
        matching = [n for n, i in enumerate(bm25_rows) if wanted & set(self._tokens[i])]
        matching.sort(key=lambda n: -scores[n])  # stable: ties keep index order
        return [(bm25_rows[n], float(scores[n])) for n in matching[:k]]

    def hybrid(
        self,
        query_text: str,
        query_vector: Vector,
        allowed_collection_ids: Collection[str],
        k_dense: int,
        k_sparse: int,
        k_fused: int,
        rrf_k: int = 60,
    ) -> list[SearchHit]:
        rows = self._rows(allowed_collection_ids)
        with telemetry.span("search.dense", candidates=len(rows)):
            dense = self._dense(query_vector, rows, k_dense)
        with telemetry.span("search.sparse"):
            sparse = self._sparse(query_text, allowed_collection_ids, rows, k_sparse)
        dense_info = {self._chunks[i].id: (rank, s, i) for rank, (i, s) in enumerate(dense, 1)}
        sparse_info = {self._chunks[i].id: (rank, s, i) for rank, (i, s) in enumerate(sparse, 1)}
        with telemetry.span("search.fused"):
            fused = reciprocal_rank_fusion(
                [self._chunks[i].id for i, _ in dense],
                [self._chunks[i].id for i, _ in sparse],
                k=rrf_k,
                top_n=k_fused,
            )
        hits = []
        for fused_rank, (cid, rrf_score) in enumerate(fused, start=1):
            d, s = dense_info.get(cid), sparse_info.get(cid)
            row = (d or s)[2]  # type: ignore[index]
            hits.append(
                SearchHit(
                    chunk=self._chunks[row],
                    vector=self._vectors[row].copy(),
                    fused_rank=fused_rank,
                    rrf_score=rrf_score,
                    dense_rank=d[0] if d else None,
                    dense_score=d[1] if d else None,
                    sparse_rank=s[0] if s else None,
                    sparse_score=s[1] if s else None,
                )
            )
        return hits

    # ----------------------------------------------------------- persistence

    def save(self, directory: Path | str) -> None:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        payload = {"format": _FORMAT, "dim": self.dim, "chunks": [asdict(c) for c in self._chunks]}
        (directory / "chunks.json").write_text(json.dumps(payload), encoding="utf-8")
        np.save(directory / "vectors.npy", self._vectors, allow_pickle=False)

    @classmethod
    def load(cls, directory: Path | str) -> "LocalBackend":
        directory = Path(directory)
        payload = json.loads((directory / "chunks.json").read_text(encoding="utf-8"))
        if payload.get("format") != _FORMAT:
            raise ValueError("unsupported index format")
        vectors = np.load(directory / "vectors.npy", allow_pickle=False)
        backend = cls(int(payload["dim"]))
        backend.add([Chunk(**c) for c in payload["chunks"]], vectors)
        return backend
