from collections.abc import Sequence


def reciprocal_rank_fusion(
    dense_ids: Sequence[str], sparse_ids: Sequence[str], *, k: int = 60, top_n: int = 10
) -> list[tuple[str, float]]:
    """Merge two ranked id lists. Each list adds 1 / (k + rank) to an id's score.

    Returns (id, score) best first. Ties keep first-seen order (dense list first), so the
    result is deterministic.
    """
    scores: dict[str, float] = {}
    for ranked in (dense_ids, sparse_ids):
        for rank, cid in enumerate(ranked, start=1):
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
    order = sorted(scores.items(), key=lambda item: -item[1])  # sorted() is stable
    return order[:top_n]
