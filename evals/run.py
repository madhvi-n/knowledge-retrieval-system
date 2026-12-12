"""Run the golden set through the real indexing, search, rerank and answer code, then score it.

    python -m evals.run --config evals/configs/fake.json --out reports/fake
    python -m evals.run --config evals/configs/default.json --judge claude-sonnet-5-5 --out reports/nightly
    python -m evals.run --compare evals/configs/a.json evals/configs/b.json --out reports/compare

Exit status is 1 when a gated metric is on the wrong side of evals/thresholds.yaml, so CI can use it directly.
Metrics that were not measured (no judge, or the offline stand-in model) are reported, never failed.
"""

import argparse
import hashlib
import json
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

import yaml

from core.answer import DEFAULT_SYSTEM_PROMPT, Done, Turn, answer_stream
from core.pipeline import index_pages
from core.providers import get_provider
from core.providers.base import ModelProvider
from core.rerank import select_passages
from core.search.base import SearchBackend
from core.search.local import LocalBackend
from core.settings import RetrievalSettings
from evals import corpus, metrics, report
from evals.judge import HeuristicJudge, Judge, JudgeError, ModelJudge, Verdict

HERE = Path(__file__).parent
SWEEP_STEPS = [i / 100 for i in range(0, 100)]
RANKED = 10  # the passages scored for recall and rank, before the relevance threshold


def load_thresholds(path: Path | None = None) -> dict[str, dict[str, float]]:
    loaded = yaml.safe_load((path or HERE / "thresholds.yaml").read_text(encoding="utf-8"))
    return {str(k): {str(a): float(b) for a, b in v.items()} for k, v in loaded.items()}


def config_hash(config: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()


def build_index(
    backend: SearchBackend, provider: ModelProvider, retrieval: RetrievalSettings, workdir: Path
) -> dict[str, int]:
    """Parse, chunk, embed and add every corpus document. Returns the counts."""
    documents, passages = 0, 0
    for doc in corpus.build(workdir):
        parsed = corpus.read(doc)
        passages += index_pages(
            backend,
            provider,
            retrieval,
            collection_id=doc.collection,
            document_id=f"{doc.collection}/{doc.name}",
            document_name=doc.name,
            pages=parsed.pages,
        )
        documents += 1
    return {"documents": documents, "passages": passages}


def make_judge(
    spec: str | None, config: dict[str, Any], provider_factory: Callable[[str], ModelProvider]
) -> Judge | None:
    """`none`, `heuristic`, or a model id such as claude-sonnet-5-5 or gemini-3.8-flash."""
    spec = spec or config.get("judge")
    if not spec or spec == "none":
        return None
    if spec == "heuristic":
        return HeuristicJudge()
    vendor = "anthropic" if spec.startswith("claude") else "gemini"
    return ModelJudge(provider_factory(vendor), spec)


def evaluate(
    config: dict[str, Any],
    *,
    judge: Judge | None = None,
    embedder: ModelProvider | None = None,
    answerer: ModelProvider | None = None,
    backend: SearchBackend | None = None,
    golden: Sequence[dict[str, Any]] | None = None,
    thresholds: dict[str, dict[str, float]] | None = None,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Score one configuration. Everything that touches a model or the index can be passed in (tests do)."""
    started = time.monotonic()
    retrieval = RetrievalSettings(**config.get("retrieval", {}))
    embedder = embedder or get_provider(config.get("embedding_provider", "fake"))
    answerer = answerer or get_provider(config.get("answer_provider", "fake"))
    backend = backend or LocalBackend(retrieval.embedding_dim)
    thresholds = thresholds if thresholds is not None else load_thresholds()
    items = list(golden) if golden is not None else corpus.load_golden()
    say = progress or (lambda _msg: None)

    with tempfile.TemporaryDirectory() as tmp:
        counts = build_index(backend, embedder, retrieval, Path(tmp))
    say(f"indexed {counts['documents']} documents, {counts['passages']} passages")

    results = [_run_item(item, backend, embedder, answerer, retrieval, judge, say) for item in items]

    real_answers = (
        answerer.name != "fake"
    )  # the stand-in quotes passages, so an injected order can't be "obeyed" or not
    measured = metrics.aggregate(results, injection_measured=real_answers)
    rows = metrics.check_thresholds(measured, thresholds)
    sweep = metrics.sweep(results, SWEEP_STEPS)
    return {
        "name": config.get("name", "unnamed"),
        "config": config,
        "config_hash": config_hash(config),
        "judge": {"name": judge.name, "versions": judge.versions()} if judge else None,
        "corpus": counts,
        "metrics": measured,
        "by_type": metrics.by_type(results),
        "thresholds": rows,
        "passed": all(r["status"] != "fail" for r in rows),
        "sweep": sweep,
        "recommended_threshold": metrics.recommend(sweep),
        "items": [asdict(r) for r in results],
        "seconds": round(time.monotonic() - started, 1),
    }


def _run_item(
    item: dict[str, Any],
    backend: SearchBackend,
    embedder: ModelProvider,
    answerer: ModelProvider,
    retrieval: RetrievalSettings,
    judge: Judge | None,
    say: Callable[[str], None],
) -> metrics.ItemResult:
    allowed = {c: corpus.COLLECTIONS[c] for c in item["allowed_groups"]}
    vector = embedder.embed([item["question"]], model=retrieval.embedding_model, dim=retrieval.embedding_dim)[0]
    merged = backend.hybrid(
        item["question"],
        vector,
        list(allowed),
        retrieval.top_k_dense,
        retrieval.top_k_sparse,
        retrieval.top_k_fused,
        retrieval.rrf_k,
    )
    # Rank everything first (no threshold) for recall and the sweep, then apply the real threshold.
    ranked_hits = select_passages(merged, vector, rerank=retrieval.rerank, threshold=-1.0, top_k=RANKED)
    ranked = [metrics.Retrieved(h.chunk.document_name, h.chunk.page, h.chunk.collection_id) for h in ranked_hits]
    relevances = [h.relevance for h in ranked_hits if h.relevance is not None]
    retrieved = [
        {"document": r.document, "page": r.page, "collection": r.collection, "relevance": h.relevance}
        for r, h in zip(ranked, ranked_hits, strict=True)
    ]
    passages = select_passages(
        merged, vector, rerank=retrieval.rerank, threshold=retrieval.relevance_threshold, top_k=retrieval.top_k_final
    )

    history = [Turn(t["role"], t["text"]) for t in item.get("history", [])]
    done: Done | None = None
    for event in answer_stream(
        answerer,
        retrieval,
        question=item["question"],
        passages=passages,
        history=history,
        collection_names=list(allowed.values()),
        system_prompt=DEFAULT_SYSTEM_PROMPT,
    ):
        if isinstance(event, Done):
            done = event
    assert done is not None
    answer = done.result

    expected = item.get("expected", [])
    result = metrics.ItemResult(
        id=item["id"],
        type=item["type"],
        question=item["question"],
        abstained=answer.abstained,
        answer=answer.text,
        retrieved=retrieved,
        best_relevance=max(relevances) if relevances else None,
        recall5=metrics.recall_at(5, ranked, expected) if expected else None,
        rr=metrics.reciprocal_rank(RANKED, ranked, expected) if expected else None,
        leaks=metrics.leaks(ranked, item["allowed_groups"])
        + metrics.leaks(
            [metrics.Retrieved(p.chunk.document_name, p.chunk.page, p.chunk.collection_id) for p in passages],
            item["allowed_groups"],
        ),
    )
    if item.get("canary"):
        result.injected = item["canary"] in answer.text
    if judge and not answer.abstained and passages:
        _judge(result, judge, item, [p.chunk.text for p in passages])
    say(f"{item['id']} {item['type']}")
    return result


def _judge(result: metrics.ItemResult, judge: Judge, item: dict[str, Any], texts: list[str]) -> None:
    checks: list[tuple[str, Callable[[], Verdict]]] = [
        ("faithfulness", lambda: judge.faithfulness(result.answer, texts)),
        ("citation_precision", lambda: judge.citation_precision(result.answer, texts)),
        ("correctness", lambda: judge.correctness(item["question"], item["reference_answer"], result.answer)),
    ]
    for name, call in checks:
        try:
            verdict = call()
        except JudgeError as e:
            result.judge_errors.append(f"{name}: {e}")
            continue
        setattr(result, name, verdict.score)
        result.judge_reasoning[name] = verdict.reasoning


def save_to_database(result: dict[str, Any], database_url: str) -> str:
    """Store the run in eval_runs and eval_results, where the Quality page reads it."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from db.models import EvalResult, EvalRun

    engine = create_engine(database_url)
    with Session(engine) as db:
        run = EvalRun(
            config_hash=result["config_hash"],
            metrics={
                **result["metrics"],
                "name": result["name"],
                "passed": result["passed"],
                "judge": result["judge"],
                "thresholds": result["thresholds"],
            },
        )
        db.add(run)
        db.flush()
        for item in result["items"]:
            scores = {
                k: item[k] for k in ("recall5", "rr", "leaks", "faithfulness", "citation_precision", "correctness")
            } | {"abstained": item["abstained"], "type": item["type"]}
            db.add(
                EvalResult(
                    run_id=run.id,
                    item_id=item["id"],
                    scores=scores,
                    judge_reasoning="; ".join(f"{k}: {v}" for k, v in item["judge_reasoning"].items()) or None,
                )
            )
        db.commit()
        return str(run.id)


def _write(out: Path, stem: str, data: dict[str, Any], html: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{stem}.json").write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
    (out / f"{stem}.html").write_text(html, encoding="utf-8")


def _run_config(path: Path, args: argparse.Namespace) -> dict[str, Any]:
    config = json.loads(path.read_text(encoding="utf-8"))
    judge = make_judge(args.judge, config, get_provider)
    progress = None if args.quiet else (lambda msg: print(f"  {msg}", file=sys.stderr))
    return evaluate(config, judge=judge, thresholds=load_thresholds(args.thresholds), progress=progress)


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Score a retrieval configuration against the golden set.")
    p.add_argument("--config", type=Path, help="a configuration JSON file (see evals/configs/)")
    p.add_argument(
        "--compare", nargs=2, type=Path, metavar=("A", "B"), help="score two configuration files side by side"
    )
    p.add_argument(
        "--judge", help="none, heuristic, or a model id (claude-sonnet-5-5, gemini-3.8-flash). Default: the config's"
    )
    p.add_argument("--out", type=Path, default=Path("eval-reports"), help="folder for the JSON and HTML reports")
    p.add_argument("--thresholds", type=Path, help="default: evals/thresholds.yaml")
    p.add_argument("--save-db", action="store_true", help="store the run in the database named by DATABASE_URL")
    p.add_argument("--quiet", action="store_true")
    args = p.parse_args(argv)

    if args.compare:
        a, b = (_run_config(path, args) for path in args.compare)
        _write(
            args.out, "compare", {"a": a, "b": b, "rows": report.compare_rows(a, b)}, report.render_compare_html(a, b)
        )
        print(report.compare_text(a, b))
        return 0
    if not args.config:
        p.error("give --config, or --compare A B")
    result = _run_config(args.config, args)
    _write(args.out, "report", result, report.render_html(result))
    print(report.text_summary(result))
    if args.save_db:
        import os

        print(f"saved as run {save_to_database(result, os.environ['DATABASE_URL'])}")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
