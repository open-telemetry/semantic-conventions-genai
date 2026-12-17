"""Shared OTel SDK setup for all Python reference implementation tests."""

import json
import os
import re
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlparse

from opentelemetry import context, metrics, trace
from opentelemetry._logs import get_logger_provider, set_logger_provider
from opentelemetry.exporter.otlp.proto.grpc._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import MetricReader, PeriodicExportingMetricReader
from opentelemetry.sdk.metrics.view import DropAggregation, View
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

# Instrumentation scope name shared by every reference scenario. Emitting
# attribute *names* still happens inline at each call site; only the tracer /
# logger handle itself is centralized here.
GENAI_REFERENCE_INSTRUMENTATION = "gen_ai.reference"


def _registry_schema_url() -> str:
    manifest = Path(__file__).resolve().parents[2] / "model" / "manifest.yaml"
    match = re.search(r"^schema_url:\s*(\S+)", manifest.read_text(encoding="utf-8"), re.MULTILINE)
    if match is None:
        raise RuntimeError(f"No top-level schema_url in {manifest}")
    return match.group(1)


_SCHEMA_URL = _registry_schema_url()


def reference_tracer(name: str = GENAI_REFERENCE_INSTRUMENTATION) -> trace.Tracer:
    """Return the tracer used by reference scenarios to emit gen_ai.* spans."""
    return trace.get_tracer(name, schema_url=_SCHEMA_URL)


def reference_event_logger(name: str = GENAI_REFERENCE_INSTRUMENTATION):
    """Return the Logger used by reference scenarios to emit gen_ai.* events."""
    return get_logger_provider().get_logger(name, schema_url=_SCHEMA_URL)


def reference_meter(name: str = GENAI_REFERENCE_INSTRUMENTATION) -> metrics.Meter:
    """Return the Meter used by reference scenarios to emit gen_ai.* metrics."""
    return metrics.get_meter(name, schema_url=_SCHEMA_URL)


# Active invoke_* invocations, tracked independently of span recording.
_INVOCATION_KEY = context.create_key("gen_ai.invocation")
_AGENT_NAME_KEY = context.create_key("gen_ai.agent.name")
_MAIN_AGENT_NAME_KEY = context.create_key("gen_ai.main_agent.name")


def get_agent_name(ctx: context.Context | None = None) -> str | None:
    """Return the active agent name from OpenTelemetry Context, if any."""
    value = context.get_value(_AGENT_NAME_KEY, context=ctx)
    return value if isinstance(value, str) else None


def get_main_agent_name(ctx: context.Context | None = None) -> str | None:
    """Return the top-level (main) agent name from OpenTelemetry Context, if any."""
    value = context.get_value(_MAIN_AGENT_NAME_KEY, context=ctx)
    return value if isinstance(value, str) else None


def set_agent_name(agent_name: str | None, ctx: context.Context | None = None) -> context.Context:
    """Return a Context with ``gen_ai.agent.name`` set or cleared.

    If no main agent name is set yet and ``agent_name`` is non-empty, also
    sets ``gen_ai.main_agent.name`` to it.
    """
    base = context.get_current() if ctx is None else ctx
    normalized = agent_name or None
    updated = context.set_value(_AGENT_NAME_KEY, normalized, context=base)
    if normalized and get_main_agent_name(base) is None:
        updated = context.set_value(_MAIN_AGENT_NAME_KEY, normalized, context=updated)
    return updated


@contextmanager
def agent_context(agent_name: str | None):
    """Attach the active agent name to Context."""
    token = context.attach(set_agent_name(agent_name))
    try:
        yield
    finally:
        context.detach(token)


@contextmanager
def invocation_scope():
    """Mark an invoke_* invocation as active for the code it runs."""
    token = context.attach(context.set_value(_INVOCATION_KEY, True))
    try:
        yield
    finally:
        context.detach(token)


def is_root_invocation() -> bool:
    """Return whether no tracked invoke_* invocation is active in the current context.

    Callers set ``gen_ai.agent.invocation.root`` inline when this returns ``True``.
    """
    return not context.get_value(_INVOCATION_KEY)


def inference_duration_view() -> View:
    """Publish inference-only client duration measurements under their semantic name."""
    return View(
        instrument_name="gen_ai.client.operation.duration",
        name="gen_ai.client.inference.duration",
    )


def _parse_int64(digits):
    number = int(digits)
    if not -(2**63) <= number < 2**63:
        raise ValueError(f"{digits} doesn't fit in an AnyValue integer")
    return number


def _reject_constant(name):
    raise ValueError(f"{name} is not valid JSON")


def deserialize_tool_result(value):
    """Deserializes a string tool call result.

    Returns it unchanged when it's not valid JSON or can't be recorded as an AnyValue.
    """
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value, parse_int=_parse_int64, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        return value


def to_plain(value):
    """Converts a recorded attribute value to plain dicts and lists, for assertions."""
    if isinstance(value, Mapping):
        return {key: to_plain(item) for key, item in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, str | bytes):
        return [to_plain(item) for item in value]
    return value


def mock_server_host_port(url: str) -> tuple[str | None, int | None]:
    """Return ``(hostname, port)`` parsed from ``url``.

    Callers set ``server.address`` / ``server.port`` span attributes inline
    using these values; this helper only does the URL parsing. Pass the same
    URL the SDK client connects to (typically the scenario's ``MOCK_BASE_URL``)
    so the connection is visible at the call site.
    """
    parsed = urlparse(url)
    return parsed.hostname, parsed.port


def setup_otel(
    resource: Resource | None = None,
    *,
    metric_views: tuple[View, ...] = (),
    metric_readers: tuple[MetricReader, ...] = (),
):
    """Configure OTel SDK with OTLP exporters.

    Returns (TracerProvider, LoggerProvider, MeterProvider).
    """
    if resource is None:
        resource = Resource.get_empty()
    endpoint = os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"]

    tp = TracerProvider(resource=resource)
    tp.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, insecure=True)))
    trace.set_tracer_provider(tp)

    lp = LoggerProvider(resource=resource)
    lp.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter(endpoint=endpoint, insecure=True)))
    set_logger_provider(lp)

    reader = PeriodicExportingMetricReader(
        OTLPMetricExporter(endpoint=endpoint, insecure=True),
        export_interval_millis=5000,
    )
    mp = MeterProvider(
        metric_readers=[reader, *metric_readers],
        resource=resource,
        views=[
            *metric_views,
            View(
                instrument_name="otel.sdk.span.*",
                meter_name="opentelemetry-sdk",
                aggregation=DropAggregation(),
            ),
            # Instrumentation libraries still emit the removed
            # `gen_ai.client.token.usage` histogram; scenarios that wrap one record
            # the inference usage instruments themselves.
            View(
                instrument_name="gen_ai.client.token.usage",
                aggregation=DropAggregation(),
            ),
        ],
    )
    metrics.set_meter_provider(mp)

    return tp, lp, mp


def flush_and_shutdown(tp, lp, mp):
    """Flush and shut down all OTel providers."""
    print("Flushing telemetry...")
    tp.force_flush(timeout_millis=5000)
    lp.force_flush(timeout_millis=5000)
    mp.force_flush(timeout_millis=5000)
    tp.shutdown()
    lp.shutdown()
    mp.shutdown()
    print("Done.")


class ObservedStream:
    """Observe SDK iteration and closure without relying on the caller's loop."""

    def __init__(self, manager):
        self._manager = manager
        self.exhausted = False
        self.closed_early = False
        self.error = None

    def __enter__(self):
        try:
            self._stream = self._manager.__enter__()
        except Exception as exc:
            self.error = exc
            raise
        return self

    def __iter__(self):
        yield from self._stream
        self.exhausted = True

    def __exit__(self, exc_type, exc, tb):
        self.closed_early = not self.exhausted
        if exc is not None:
            self.error = exc
        try:
            return self._manager.__exit__(exc_type, exc, tb)
        except Exception as error:
            self.error = error
            raise

    @property
    def finish_reason(self):
        if self.error is not None or self.exhausted:
            return "error"
        if self.closed_early:
            return "interrupted"
        return None
