"""OpenTelemetry for the API and the worker: spans, metrics and a request id that matches the trace.

It does nothing unless OTEL_EXPORTER_OTLP_ENDPOINT is set (or an exporter is passed in by a test), so a local run
needs no collector. Question, answer and passage text must never leave the process through here: attribute
names that could carry text are dropped, and only numbers, booleans and short identifiers are accepted.
"""

import json
import logging
import os
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from opentelemetry import trace
from opentelemetry.metrics import CallbackOptions, Observation
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import MetricExporter, MetricReader, PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor, SpanExporter

# Names that would carry user text. Dropped, never exported.
FORBIDDEN = frozenset({"text", "question", "answer", "passage", "prompt", "query", "title", "comment", "history"})
MAX_VALUE_CHARS = 100

request_id: ContextVar[str] = ContextVar("request_id", default="-")
_enabled = False
# Kept here, not set globally: the global providers can only be set once per process, which makes tests awkward.
_tracer_provider: TracerProvider | None = None
_meter_provider: MeterProvider | None = None


def enabled() -> bool:
    return _enabled


def shutdown() -> None:
    """Turn telemetry off again (tests) and flush what is pending."""
    global _enabled, _tracer_provider, _meter_provider
    if _tracer_provider:
        _tracer_provider.shutdown()
    if _meter_provider:
        _meter_provider.shutdown()
    _enabled, _tracer_provider, _meter_provider = False, None, None
    _instruments_made.clear()


def setup(
    service: str,
    *,
    span_exporter: SpanExporter | None = None,
    metric_reader: MetricReader | None = None,
    queue_depth: Callable[[], int] | None = None,
) -> bool:
    """Turn telemetry on. Returns False (and does nothing) when there is nowhere to send it."""
    global _enabled, _tracer_provider, _meter_provider
    endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")
    if not (endpoint or span_exporter or metric_reader):
        return False
    resource = Resource.create(
        {
            "service.name": service,
            "service.version": os.environ.get("APP_VERSION", "dev"),
            "deployment.environment": os.environ.get("APP_ENV", "development"),
        }
    )
    tracer_provider = TracerProvider(resource=resource)
    if span_exporter is not None:
        tracer_provider.add_span_processor(SimpleSpanProcessor(span_exporter))
    elif endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        tracer_provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    _tracer_provider = tracer_provider

    readers: list[MetricReader] = []
    if metric_reader is not None:
        readers.append(metric_reader)
    elif endpoint:
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter

        exporter: MetricExporter = OTLPMetricExporter()
        readers.append(PeriodicExportingMetricReader(exporter, export_interval_millis=30_000))
    _meter_provider = MeterProvider(resource=resource, metric_readers=readers)
    _build_instruments(queue_depth)
    _enabled = True
    return True


def _clean(attrs: dict[str, Any]) -> dict[str, str | int | float | bool]:
    out: dict[str, str | int | float | bool] = {}
    for key, value in attrs.items():
        if key in FORBIDDEN or value is None:
            continue
        if isinstance(value, bool | int | float):
            out[key] = value
        elif isinstance(value, str) and len(value) <= MAX_VALUE_CHARS:
            out[key] = value
    return out


@contextmanager
def span(name: str, **attrs: Any) -> Iterator[Any]:
    """A span with safe attributes. A no-op when telemetry is off. Errors are recorded by type only."""
    tracer = _tracer_provider.get_tracer("retriv") if _tracer_provider else trace.get_tracer("retriv")
    with tracer.start_as_current_span(name, attributes=_clean(attrs)) as current:
        try:
            yield current
        except Exception as e:
            current.set_attribute("error.type", type(e).__name__)
            current.set_status(trace.StatusCode.ERROR)
            raise


class _Open:
    """A span that is not the current one, for work that yields in between (a streamed answer)."""

    def __init__(self, started: Any):
        self._span = started

    def set(self, **attrs: Any) -> None:
        for key, value in _clean(attrs).items():
            self._span.set_attribute(key, value)

    def end(self, error: str | None = None) -> None:
        if error:
            self._span.set_attribute("error.type", error)
            self._span.set_status(trace.StatusCode.ERROR)
        self._span.end()


def start(name: str, **attrs: Any) -> _Open:
    """Start a span without making it current; call .end() when done. Safe across generator yields."""
    tracer = _tracer_provider.get_tracer("retriv") if _tracer_provider else trace.get_tracer("retriv")
    return _Open(tracer.start_span(name, attributes=_clean(attrs)))


def annotate(**attrs: Any) -> None:
    """Add safe attributes to the current span."""
    current = trace.get_current_span()
    for key, value in _clean(attrs).items():
        current.set_attribute(key, value)


def trace_id() -> str | None:
    ctx = trace.get_current_span().get_span_context()
    return f"{ctx.trace_id:032x}" if ctx.is_valid else None


def new_request_id() -> str:
    """The id for one request: the trace id when tracing is on, so a log line and its trace share one number."""
    return trace_id() or uuid.uuid4().hex


# ------------------------------------------------------------------------------ metrics

_instruments_made: dict[str, Any] = {}


def _build_instruments(queue_depth: Callable[[], int] | None) -> None:
    assert _meter_provider is not None
    meter = _meter_provider.get_meter("retriv")
    _instruments_made.clear()
    _instruments_made.update(
        answers=meter.create_counter("retriv.answers", description="Answers finished"),
        errors=meter.create_counter("retriv.errors", description="Failed requests by error code"),
        fallbacks=meter.create_counter("retriv.fallbacks", description="Answers written by the backup model"),
        abstentions=meter.create_counter("retriv.abstentions", description="Questions the documents did not cover"),
        cost=meter.create_counter("retriv.cost_usd", unit="USD", description="Estimated model cost"),
        citation_invalid=meter.create_counter("retriv.citation_invalid", description="Citations to missing passages"),
        ingestion_failures=meter.create_counter("retriv.ingestion_failures", description="Documents that failed"),
        ttft=meter.create_histogram("retriv.time_to_first_token", unit="ms"),
        answer_time=meter.create_histogram("retriv.answer_time", unit="ms"),
    )
    if queue_depth is not None:

        def observe(_: CallbackOptions) -> Iterator[Observation]:
            try:
                yield Observation(queue_depth())
            except Exception:  # noqa: BLE001 - a failed count must not break the export
                return

        meter.create_observable_gauge("retriv.queue_depth", callbacks=[observe], description="Jobs waiting")


def count(name: str, value: float = 1, **attrs: Any) -> None:
    inst = _instruments_made.get(name)
    if inst is not None:
        inst.add(value, _clean(attrs))


def record(name: str, value: float, **attrs: Any) -> None:
    inst = _instruments_made.get(name)
    if inst is not None:
        inst.record(value, _clean(attrs))


# ---------------------------------------------------------------------------------- logs


class JsonFormatter(logging.Formatter):
    """One JSON object per line, with the request id (equal to the trace id when tracing is on)."""

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": self.formatTime(record),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": request_id.get(),
        }
        if record.exc_info:
            entry["error"] = record.exc_info[0].__name__ if record.exc_info[0] else "Error"  # type only, no text
        return json.dumps(entry)


def configure_logging(level: int = logging.INFO) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
