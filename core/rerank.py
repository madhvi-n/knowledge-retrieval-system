"""Rerank with the vectors already stored in the index: no embedding call per candidate."""

from collections.abc import Sequence

import numpy as np

from core.search.base import SearchHit, Vector


def select_passages(
    hits: Sequence[SearchHit],
    query_vector: Vector,
    *,
    rerank: bool,
    threshold: float,
    top_k: int,
) -> list[SearchHit]:
    """Score every hit by cosine to the query, optionally reorder, drop weak ones, cut to top_k.

    Vectors are L2-normalised, so the dot product is the cosine. With rerank off the merged
    order is kept, but the score still decides whether a passage clears the threshold.
    Sets `relevance` on every hit and `final_rank` on the ones returned.
    """
    q = np.asarray(query_vector, dtype=np.float32)
    for hit in hits:
        if hit.vector is None:
            raise ValueError("search hits must carry their stored vector")
        hit.relevance = float(hit.vector @ q)
    ordered = sorted(hits, key=lambda h: -(h.relevance or 0.0)) if rerank else list(hits)
    kept = [h for h in ordered if (h.relevance or 0.0) >= threshold][:top_k]
    for rank, hit in enumerate(kept, start=1):
        hit.final_rank = rank
    return kept
