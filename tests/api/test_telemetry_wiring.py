"""Spans and metrics through the real API and worker: every named stage appears, and no text ever does."""

import json
from collections.abc import Iterator

import pytest
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from core import telemetry
from tests import files
from tests.api.asking import ask, kinds
from tests.api.site import Site

QUESTION = "How many days of annual leave do employees receive?"


@pytest.fixture
def traced() -> Iterator[tuple[InMemorySpanExporter, InMemoryMetricReader]]:
    spans, reader = InMemorySpanExporter(), InMemoryMetricReader()
    telemetry.setup("retriv-test", span_exporter=spans, metric_reader=reader)
    yield spans, reader
    telemetry.shutdown()


def test_ingestion_has_a_span_for_each_stage(
    site: Site, traced: tuple[InMemorySpanExporter, InMemoryMetricReader]
) -> None:
    spans, _ = traced
    site.one("policy.docx", files.docx_bytes())
    site.world.work()
    names = {s.name for s in spans.get_finished_spans()}
    assert {"parse", "chunk", "embed", "index"} <= names


def test_an_answer_has_a_span_for_each_stage_and_none_of_them_holds_text(
    site: Site, traced: tuple[InMemorySpanExporter, InMemoryMetricReader]
) -> None:
    site.one("policy.docx", files.docx_bytes())
    site.world.work()
    spans, reader = traced
    reader_session = site.as_(site.reader)  # signing in is a request of its own, so do it before measuring
    spans.clear()
    events = ask(reader_session, QUESTION)
    assert "done" in kinds(events)
    finished = spans.get_finished_spans()
    names = {s.name for s in finished}
    assert {
        "http.request", "auth", "permissions", "cache", "embed", "search", "search.dense", "search.sparse",
        "search.fused", "rerank", "generate", "citation_check",
    } <= names  # fmt: skip
    answer_text = next(e["text"] for e in events if e["event"] == "done")
    everything = json.dumps(
        [[(k, v) for k, v in (s.attributes or {}).items()] for s in finished]
        + [[(e.name, dict(e.attributes or {})) for e in s.events] for s in finished],
        default=str,
    )
    assert QUESTION not in everything and "annual leave" not in everything.lower()
    assert answer_text[:30] not in everything
    generate = next(s for s in finished if s.name == "generate")
    attrs = dict(generate.attributes or {})
    assert attrs["provider"] == "fake" and attrs["abstained"] is False and attrs["fallback"] is False
    root = next(s for s in finished if s.name == "http.request")
    assert dict(root.attributes or {})["http.status_code"] == 200
    # everything in one request shares one trace
    traces: dict[int, list[str]] = {}
    for s in finished:
        traces.setdefault(s.context.trace_id, []).append(s.name)
    assert len(traces) == 1, traces


def test_metrics_count_the_answer_its_cost_and_its_speed(
    site: Site, traced: tuple[InMemorySpanExporter, InMemoryMetricReader]
) -> None:
    site.one("policy.docx", files.docx_bytes())
    site.world.work()
    _, reader = traced
    ask(site.as_(site.reader), QUESTION)
    data = reader.get_metrics_data()
    assert data is not None
    found = {m.name: m for rm in data.resource_metrics for sm in rm.scope_metrics for m in sm.metrics}
    assert sum(p.value for p in found["retriv.answers"].data.data_points) == 1
    assert found["retriv.time_to_first_token"].data.data_points[0].count == 1
    assert found["retriv.answer_time"].data.data_points[0].count == 1
    for point in found["retriv.answers"].data.data_points:
        assert set(dict(point.attributes)) <= {"provider", "cached", "abstained"}


def test_every_response_carries_a_request_id_that_matches_the_trace(
    site: Site, traced: tuple[InMemorySpanExporter, InMemoryMetricReader]
) -> None:
    spans, _ = traced
    session = site.as_(site.reader)
    spans.clear()
    r = session.get("/me")
    rid = r.headers["x-request-id"]
    (root,) = [s for s in spans.get_finished_spans() if s.name == "http.request"]
    assert rid == f"{root.context.trace_id:032x}"


def test_without_telemetry_a_request_still_gets_an_id(site: Site) -> None:
    r = site.as_(site.reader).get("/me")
    assert len(r.headers["x-request-id"]) == 32
