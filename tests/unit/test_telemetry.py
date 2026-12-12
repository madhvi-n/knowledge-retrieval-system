import json
import logging
from collections.abc import Iterator

import pytest
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from core import telemetry


@pytest.fixture
def on() -> Iterator[tuple[InMemorySpanExporter, InMemoryMetricReader]]:
    spans, reader = InMemorySpanExporter(), InMemoryMetricReader()
    assert telemetry.setup("retriv-test", span_exporter=spans, metric_reader=reader, queue_depth=lambda: 4)
    yield spans, reader
    telemetry.shutdown()


def test_it_does_nothing_without_an_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    assert telemetry.setup("x") is False and not telemetry.enabled()
    with telemetry.span("anything", count=1):  # a no-op, not an error
        telemetry.count("answers")
        telemetry.record("ttft", 12.0)
    assert telemetry.trace_id() is None


def test_spans_carry_numbers_and_identifiers_but_never_text(
    on: tuple[InMemorySpanExporter, InMemoryMetricReader],
) -> None:
    spans, _ = on
    with telemetry.span(
        "generate",
        model="claude-haiku-4-5-20251001",
        provider="anthropic",
        input_tokens=120,
        cache_hit=False,
        question="What is the salary of the CEO?",
        answer="It is confidential.",
        passage="secret text",
        prompt="system prompt",
        long_value="x" * 500,
        nothing=None,
    ):
        telemetry.annotate(abstained=True, text="also hidden", comment="and this")
    (done,) = spans.get_finished_spans()
    attrs = dict(done.attributes or {})
    assert attrs == {
        "model": "claude-haiku-4-5-20251001",
        "provider": "anthropic",
        "input_tokens": 120,
        "cache_hit": False,
        "abstained": True,
    }
    assert "CEO" not in json.dumps(attrs) and "secret" not in json.dumps(attrs)


def test_an_error_is_recorded_by_type_only(on: tuple[InMemorySpanExporter, InMemoryMetricReader]) -> None:
    spans, _ = on
    with pytest.raises(ValueError), telemetry.span("embed"):
        raise ValueError("the question was: what is the salary of the CEO?")
    (done,) = spans.get_finished_spans()
    assert done.attributes is not None and done.attributes["error.type"] == "ValueError"
    assert "CEO" not in json.dumps(dict(done.attributes))


def test_spans_nest_and_the_request_id_can_be_the_trace_id(
    on: tuple[InMemorySpanExporter, InMemoryMetricReader],
) -> None:
    spans, _ = on
    with telemetry.span("ask"):
        outer_id = telemetry.trace_id()
        assert outer_id and len(outer_id) == 32 and telemetry.new_request_id() == outer_id
        with telemetry.span("search"):
            assert telemetry.trace_id() == outer_id
    names = [s.name for s in spans.get_finished_spans()]
    assert names == ["search", "ask"]
    assert len(telemetry.new_request_id()) == 32  # no active trace: a fresh random id


def test_metrics_are_counted_and_the_queue_depth_is_observed(
    on: tuple[InMemorySpanExporter, InMemoryMetricReader],
) -> None:
    _, reader = on
    telemetry.count("answers", provider="anthropic")
    telemetry.count("answers", provider="anthropic")
    telemetry.count("errors", code="rate_limited", question="should be dropped")
    telemetry.record("ttft", 850.0, cached=False)
    data = reader.get_metrics_data()
    assert data is not None
    found = {m.name: m for rm in data.resource_metrics for sm in rm.scope_metrics for m in sm.metrics}
    assert sum(p.value for p in found["retriv.answers"].data.data_points) == 2
    (error_point,) = found["retriv.errors"].data.data_points
    assert dict(error_point.attributes) == {"code": "rate_limited"}
    assert found["retriv.time_to_first_token"].data.data_points[0].sum == 850.0
    assert found["retriv.queue_depth"].data.data_points[0].value == 4


def test_log_lines_are_json_with_the_request_id_and_never_a_traceback_text() -> None:
    record = logging.LogRecord(
        "retriv.test", logging.WARNING, __file__, 1, "answer_failed error=%s", ("Timeout",), None
    )
    token = telemetry.request_id.set("abc123")
    try:
        line = json.loads(telemetry.JsonFormatter().format(record))
    finally:
        telemetry.request_id.reset(token)
    assert (
        line["request_id"] == "abc123"
        and line["message"] == "answer_failed error=Timeout"
        and line["level"] == "WARNING"
    )
    try:
        raise KeyError("a user's question text")
    except KeyError:
        import sys

        err = logging.LogRecord("x", logging.ERROR, __file__, 1, "boom", (), sys.exc_info())
    assert json.loads(telemetry.JsonFormatter().format(err))["error"] == "KeyError"
    assert "question text" not in telemetry.JsonFormatter().format(err)
