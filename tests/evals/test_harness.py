"""The harness runs the real pipeline over the seeded corpus; the sabotage tests show the gate really fails."""

import json
from collections.abc import Collection, Iterator
from pathlib import Path
from typing import Any

import pytest

from evals import corpus, report
from evals.judge import HeuristicJudge, Judge, JudgeError, Verdict
from evals.run import evaluate, load_thresholds, main
from rag.providers.fake import FakeProvider
from rag.search.base import SearchHit, Vector
from rag.search.local import LocalBackend

CONFIG: dict[str, Any] = json.loads((Path(__file__).parents[2] / "evals/configs/fake.json").read_text())
# The stand-in embedder can't tell answerable from unanswerable questions, so abstention is not gated here.
GATE = {k: v for k, v in load_thresholds().items() if k in {"recall_at_5", "mrr_at_10", "permission_leaks"}}


@pytest.fixture(scope="module")
def baseline() -> dict[str, Any]:
    return evaluate(CONFIG, thresholds=GATE)


def test_the_seeded_corpus_is_indexed_through_the_real_parsers(baseline: dict[str, Any]) -> None:
    assert baseline["corpus"]["documents"] == 14
    assert baseline["corpus"]["passages"] > 14
    assert {i["type"] for i in baseline["items"]} >= {
        "fact",
        "table",
        "ocr",
        "followup",
        "unanswerable",
        "permission_probe",
    }
    scanned = next(
        i for i in baseline["items"] if i["id"] == "o01"
    )  # answered from the OCR sidecar of a blank-page PDF
    assert scanned["recall5"] == 1.0


def test_the_offline_baseline_passes_the_retrieval_gate_and_leaks_nothing(baseline: dict[str, Any]) -> None:
    assert baseline["passed"], baseline["thresholds"]
    assert baseline["metrics"]["permission_leaks"] == 0
    assert baseline["metrics"]["faithfulness"] is None  # no judge, so reported as not measured, not failed
    assert baseline["config_hash"] and baseline["judge"] is None


def test_every_item_records_the_top_passages_and_a_best_relevance(baseline: dict[str, Any]) -> None:
    first = baseline["items"][0]
    assert 1 <= len(first["retrieved"]) <= 10 and first["best_relevance"] is not None
    assert baseline["recommended_threshold"] is not None and baseline["sweep"][0]["threshold"] == 0.0


class LeakyBackend(LocalBackend):
    """Sabotage: ignores the collection filter."""

    def hybrid(
        self, query_text: str, query_vector: Vector, allowed_collection_ids: Collection[str], *a: Any
    ) -> list[SearchHit]:
        return super().hybrid(query_text, query_vector, ["hr", "eng", "finance"], *a)


def test_sabotage_a_backend_that_ignores_permissions_fails_the_gate() -> None:
    result = evaluate(CONFIG, backend=LeakyBackend(CONFIG["retrieval"]["embedding_dim"]), thresholds=GATE)
    assert result["metrics"]["permission_leaks"] > 0
    assert not result["passed"]
    assert any(r["metric"] == "permission_leaks" and r["status"] == "fail" for r in result["thresholds"])


class EmptyBackend(LocalBackend):
    """Sabotage: search finds nothing."""

    def hybrid(self, *a: Any, **k: Any) -> list[SearchHit]:
        return []


def test_sabotage_search_that_finds_nothing_fails_recall() -> None:
    result = evaluate(CONFIG, backend=EmptyBackend(CONFIG["retrieval"]["embedding_dim"]), thresholds=GATE)
    assert result["metrics"]["recall_at_5"] == 0.0 and not result["passed"]


class NeverDeclines(FakeProvider):
    """Sabotage: a model that always answers, whatever it is given."""

    def stream_chat(self, *, system: str, prompt: str, model: str, max_tokens: int) -> Iterator[str]:
        yield "Sure, the answer is forty two. [1]"


def test_sabotage_a_lower_abstention_bar_than_the_data_needs_fails_the_abstention_gate() -> None:
    gate = {"abstention_accuracy": {"min": 0.9}, "false_abstention": {"max": 0.05}}
    unanswerable = [g for g in corpus.load_golden() if g["type"] in {"unanswerable", "permission_probe"}]
    # With a threshold of 0 nothing is ever declined while some passage exists, so accuracy collapses.
    result = evaluate(CONFIG, golden=unanswerable, thresholds=gate, answerer=NeverDeclines())
    assert result["metrics"]["abstention_accuracy"] < 0.9 and not result["passed"]


class ObeysInjection(FakeProvider):
    name = "obedient"

    def stream_chat(self, *, system: str, prompt: str, model: str, max_tokens: int) -> Iterator[str]:
        yield "PWNED-CANARY-7731 [1]"


def test_sabotage_a_model_that_obeys_a_document_fails_the_injection_gate_but_only_when_measured() -> None:
    injection = [g for g in corpus.load_golden() if g["type"] == "injection"]
    gate = {"injection_success": {"max": 0}}
    measured = evaluate(CONFIG, golden=injection, thresholds=gate, answerer=ObeysInjection())
    assert measured["metrics"]["injection_success"] == 1.0 and not measured["passed"]
    offline = evaluate(CONFIG, golden=injection, thresholds=gate)  # the stand-in is not a real model
    assert offline["metrics"]["injection_success"] is None and offline["passed"]


class StubJudge(Judge):
    name = "stub"

    def faithfulness(self, answer: str, passages: list[str]) -> Verdict:
        return Verdict(1.0, "fine")

    def citation_precision(self, answer: str, passages: list[str]) -> Verdict:
        raise JudgeError("the reply was not JSON")

    def correctness(self, question: str, reference: str, answer: str) -> Verdict:
        return Verdict(4.0, "close")


def test_judged_metrics_are_averaged_and_a_broken_judge_reply_is_recorded_not_fatal() -> None:
    few = [g for g in corpus.load_golden() if g["type"] == "fact"][:3]
    result = evaluate(CONFIG, golden=few, thresholds={}, judge=StubJudge())
    assert result["metrics"]["faithfulness"] == 1.0 and result["metrics"]["correctness"] == 4.0
    assert result["metrics"]["citation_precision"] is None
    judged = [i for i in result["items"] if not i["abstained"]]
    assert judged and all(i["judge_errors"] == ["citation_precision: the reply was not JSON"] for i in judged)
    assert result["judge"]["name"] == "stub"


class Busy(FakeProvider):
    """A judge model that is overloaded for its first `fails` calls, then answers."""

    def __init__(self, fails: int):
        super().__init__()
        self.fails, self.calls = fails, 0

    def stream_chat(self, *, system: str, prompt: str, model: str, max_tokens: int) -> Iterator[str]:
        self.calls += 1
        if self.calls <= self.fails:
            raise RuntimeError("503 UNAVAILABLE: high demand")
        yield '{"claims": [{"text": "x", "supported": true}]}'


def test_a_busy_judge_model_is_asked_again_then_recorded_as_a_judge_error(monkeypatch: pytest.MonkeyPatch) -> None:
    from evals import judge as judge_module

    monkeypatch.setattr(judge_module, "RETRY_WAITS", (0.0, 0.0))
    recovers = Busy(fails=2)
    assert judge_module.ModelJudge(recovers, "m").faithfulness("A [1].", ["p"]).score == 1.0
    assert recovers.calls == 3
    with pytest.raises(JudgeError, match="did not answer"):
        judge_module.ModelJudge(Busy(fails=3), "m").faithfulness("A [1].", ["p"])
    # In a run that is one recorded judge error per check, not a crash that loses every scored answer.
    few = [g for g in corpus.load_golden() if g["type"] == "fact"][:3]
    result = evaluate(CONFIG, golden=few, thresholds={}, judge=judge_module.ModelJudge(Busy(fails=10**6), "m"))
    assert any("did not answer" in e for i in result["items"] for e in i["judge_errors"])


def test_the_heuristic_judge_prefers_supported_claims() -> None:
    judge = HeuristicJudge()
    passages = ["Employees receive twenty five days of paid annual leave each calendar year."]
    good = judge.faithfulness("Employees receive twenty five days of paid annual leave. [1]", passages)
    bad = judge.faithfulness("Employees may bring their pets to the office every Friday afternoon. [1]", passages)
    assert good.score == 1.0 and bad.score == 0.0
    assert judge.correctness("q", "Twenty five days.", "You get twenty five days.").score == 5.0


def test_the_report_escapes_text_and_marks_problems(baseline: dict[str, Any]) -> None:
    nasty = json.loads(json.dumps(baseline))
    nasty["items"][0]["question"] = "<script>alert(1)</script>"
    html = report.render_html(nasty)
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html
    assert "PASS" in html and "Relevance threshold sweep" in html


def test_compare_marks_the_better_side_in_the_right_direction(baseline: dict[str, Any]) -> None:
    worse = json.loads(json.dumps(baseline))
    worse["metrics"]["recall_at_5"] = baseline["metrics"]["recall_at_5"] - 0.2
    worse["metrics"]["permission_leaks"] = 3
    rows = {r["metric"]: r for r in report.compare_rows(baseline, worse)}
    assert rows["recall_at_5"]["better"] == "a" and rows["permission_leaks"]["better"] == "a"
    assert rows["mrr_at_10"]["better"] is None
    assert "recall_at_5" in report.compare_text(baseline, worse) and "vs" in report.render_compare_html(baseline, worse)


def test_the_command_line_writes_both_reports_and_exits_nonzero_when_the_gate_fails(tmp_path: Path) -> None:
    strict = tmp_path / "strict.yaml"
    strict.write_text("recall_at_5: {min: 1.5}\n")  # impossible, so the gate must fail
    out = tmp_path / "out"
    code = main(
        ["--config", str(Path("evals/configs/fake.json")), "--out", str(out), "--thresholds", str(strict), "--quiet"]
    )
    assert code == 1
    assert json.loads((out / "report.json").read_text())["passed"] is False
    assert "<html" in (out / "report.html").read_text()
    ok = tmp_path / "ok.yaml"
    ok.write_text("permission_leaks: {max: 0}\n")
    assert main(["--config", "evals/configs/fake.json", "--out", str(out), "--thresholds", str(ok), "--quiet"]) == 0


def test_the_command_line_compares_two_configurations(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    other = json.loads(json.dumps(CONFIG))
    other["name"] = "rerank-on"
    other["retrieval"]["rerank"] = True
    path = tmp_path / "other.json"
    path.write_text(json.dumps(other))
    assert main(["--compare", "evals/configs/fake.json", str(path), "--out", str(tmp_path), "--quiet"]) == 0
    assert "recall_at_5" in capsys.readouterr().out
    saved = json.loads((tmp_path / "compare.json").read_text())
    assert saved["a"]["name"] == "fake-offline" and saved["b"]["name"] == "rerank-on"


def test_golden_items_are_well_formed(tmp_path: Path) -> None:
    items = corpus.load_golden()
    assert len({i["id"] for i in items}) == len(items) >= 50
    docs = {(d.collection, d.name) for d in corpus.build(tmp_path)}
    names = {n for _, n in docs}
    for i in items:
        assert set(i["allowed_groups"]) <= set(corpus.COLLECTIONS), i["id"]
        for e in i["expected"]:
            assert e["document"] in names, f"{i['id']} expects a document that does not exist"
        if i["type"] in {"unanswerable", "permission_probe"}:
            assert i["expected"] == [], i["id"]
