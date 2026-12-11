"""The search interface every backend implements (local FAISS + BM25, Azure AI Search)."""

from abc import ABC, abstractmethod
from collections.abc import Collection, Sequence
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

Vector = npt.NDArray[np.float32]


@dataclass(frozen=True)
class Chunk:
    id: str
    collection_id: str
    document_id: str
    document_name: str
    page: int | None
    heading_path: str
    ordinal: int
    text: str
    token_count: int
    version_id: str = ""  # the document version this passage came from


@dataclass
class SearchHit:
    """A passage with why it was found: each list's rank and score, then the merged rank."""

    chunk: Chunk
    vector: Vector | None
    fused_rank: int
    rrf_score: float
    dense_rank: int | None = None
    dense_score: float | None = None
    sparse_rank: int | None = None
    sparse_score: float | None = None
    relevance: float | None = None  # cosine to the query, set by core.rerank
    final_rank: int | None = None  # rank after reranking and the threshold


class SearchBackend(ABC):
    @property
    @abstractmethod
    def index_version(self) -> int:
        """Changes whenever the index changes; part of the answer cache key."""

    @abstractmethod
    def add(self, chunks: Sequence[Chunk], vectors: Vector) -> None:
        """Add passages. `vectors` is one L2-normalised row per chunk."""

    @abstractmethod
    def delete_document(self, document_id: str) -> int:
        """Remove every passage of a document; returns how many were removed."""

    @abstractmethod
    def delete_version(self, version_id: str) -> int:
        """Remove the passages of one document version; returns how many were removed."""

    @abstractmethod
    def get_chunks(self, chunk_ids: Sequence[str]) -> dict[str, Chunk]:
        """Passages by id, for showing the sources of an earlier answer. Missing ids are left out.
        The caller must check the collection against the user's access before showing the text."""

    @abstractmethod
    def count(self, allowed_collection_ids: Collection[str]) -> int:
        """Passages in the given collections only."""

    @abstractmethod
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
        """Dense + keyword search merged with Reciprocal Rank Fusion.

        The collection filter is applied before any ranking. An empty
        `allowed_collection_ids` returns nothing; there is no "all collections" default.
        """
