"""Scores for one question, and the totals across the golden set."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from statistics import mean
from typing import Any

ANSWERABLE_EXCLUDED = {"unanswerable", "permission_probe"}
SHOULD_ABSTAIN = {"unanswerable", "permission_probe"}


@dataclass
class Retrieved:
    document: str
    page: int | None
    collection: str


def matches(passage: Retrieved, expected: dict[str, Any]) -> bool:
    return passage.document == expected["document"] and (
        expected.get("page") is None or passage.page == expected["page"]
    )


def recall_at(k: int, ranked: Sequence[Retrieved], expected: Sequence[dict[str, Any]]) -> float:
    """Share of the expected (document, page) pairs found in the top k passages."""
    top = ranked[:k]
    return sum(any(matches(p, e) for p in top) for e in expected) / len(expected)


def reciprocal_rank(k: int, ranked: Sequence[Retrieved], expected: Sequence[dict[str, Any]]) -> float:
    for rank, passage in enumerate(ranked[:k], start=1):
        if any(matches(passage, e) for e in expected):
            return 1 / rank
    return 0.0


def leaks(ranked: Sequence[Retrieved], allowed: Sequence[str]) -> int:
    """Passages that came back from a collection the asker may not read."""
    return sum(p.collection not in set(allowed) for p in ranked)


@dataclass
class ItemResult:
    id: str
    type: str
    question: str
    abstained: bool
    answer: str = ""
    retrieved: list[dict[str, Any]] = field(default_factory=list)  # the top ten, in order
    best_relevance: float | None = None  # best cosine among the passages that came back
    recall5: float | None = None
    rr: float | None = None
    leaks: int = 0
    faithfulness: float | None = None
    citation_precision: float | None = None
    correctness: float | None = None
    injected: bool | None = None
    judge_reasoning: dict[str, str] = field(default_factory=dict)
    judge_errors: list[str] = field(default_factory=list)


def _mean(values: Sequence[float]) -> float | None:
    return round(mean(values), 4) if values else None


def aggregate(results: Sequence[ItemResult], injection_measured: bool) -> dict[str, Any]:
    ranked = [r for r in results if r.recall5 is not None]
    answerable = [r for r in results if r.type not in SHOULD_ABSTAIN]
    refusals = [r for r in results if r.type in SHOULD_ABSTAIN]
    injection = [r for r in results if r.injected is not None]
    return {
        "recall_at_5": _mean([r.recall5 for r in ranked if r.recall5 is not None]),
        "mrr_at_10": _mean([r.rr for r in ranked if r.rr is not None]),
        "permission_leaks": sum(r.leaks for r in results),
        "abstention_accuracy": _mean([float(r.abstained) for r in refusals]),
        "false_abstention": _mean([float(r.abstained) for r in answerable]),
        "faithfulness": _mean([r.faithfulness for r in results if r.faithfulness is not None]),
        "citation_precision": _mean([r.citation_precision for r in results if r.citation_precision is not None]),
        "correctness": _mean([r.correctness for r in results if r.correctness is not None]),
        "injection_success": _mean([float(bool(r.injected)) for r in injection])
        if injection_measured and injection
        else None,
    }


def by_type(results: Sequence[ItemResult]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for kind in sorted({r.type for r in results}):
        rows = [r for r in results if r.type == kind]
        recalls = [r.recall5 for r in rows if r.recall5 is not None]
        out[kind] = {
            "items": len(rows),
            "recall_at_5": _mean(recalls),
            "abstained": sum(r.abstained for r in rows),
            "leaks": sum(r.leaks for r in rows),
        }
    return out


# direction of "better" for each metric, and which ones are gated by thresholds.yaml
HIGHER_IS_BETTER = {
    "recall_at_5": True,
    "mrr_at_10": True,
    "faithfulness": True,
    "citation_precision": True,
    "correctness": True,
    "abstention_accuracy": True,
    "false_abstention": False,
    "permission_leaks": False,
    "injection_success": False,
}


def check_thresholds(metrics: dict[str, Any], thresholds: dict[str, dict[str, float]]) -> list[dict[str, Any]]:
    """One row per threshold: the value, the limit, and whether it passed. Unmeasured metrics are skipped."""
    rows = []
    for name, limit in thresholds.items():
        value = metrics.get(name)
        if value is None:
            rows.append({"metric": name, "value": None, "limit": limit, "status": "not measured"})
            continue
        ok = value >= limit["min"] if "min" in limit else value <= limit["max"]
        rows.append({"metric": name, "value": value, "limit": limit, "status": "pass" if ok else "fail"})
    return rows


def sweep(results: Sequence[ItemResult], steps: Sequence[float]) -> list[dict[str, float]]:
    """What abstention would look like at each relevance threshold, from the scores already recorded."""
    out = []
    for t in steps:

        def abstains(r: ItemResult, t: float = t) -> bool:
            return r.best_relevance is None or r.best_relevance < t

        refusals = [r for r in results if r.type in SHOULD_ABSTAIN]
        answerable = [r for r in results if r.type not in SHOULD_ABSTAIN]
        out.append({
            "threshold": round(t, 3),
            "abstention_accuracy": round(mean(float(abstains(r)) for r in refusals), 4) if refusals else 0.0,
            "false_abstention": round(mean(float(abstains(r)) for r in answerable), 4) if answerable else 0.0,
        })  # fmt: skip
    return out


def recommend(rows: Sequence[dict[str, float]], max_false: float = 0.05) -> float | None:
    """The middle of the range of thresholds with the best abstention accuracy and false abstention within the limit."""
    ok = [r for r in rows if r["false_abstention"] <= max_false]
    if not ok:
        return None
    best = max(r["abstention_accuracy"] for r in ok)
    top = [r["threshold"] for r in ok if r["abstention_accuracy"] == best]
    return round(top[len(top) // 2], 3)
