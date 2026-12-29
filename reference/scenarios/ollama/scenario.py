"""Reference implementation for Ollama.

Exercises: chat (basic, tool call, formatted, streaming, and the span content
capture modes), embeddings, and text completion (against a scenario-local
/api/generate mock), plus a cached prompt-token chat, a streaming tool call,
and a mid-stream failure against scenario-local /api/chat mocks, with manual
OTel spans and metrics.
"""

import json
import math
import os
import threading
import traceback
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from time import perf_counter
from urllib.parse import urlsplit

import httpx
import ollama
from opentelemetry._logs import SeverityNumber
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.metrics.view import ExplicitBucketHistogramAggregation, View
from opentelemetry.trace import SpanKind, StatusCode
from reference_shared import (
    flush_and_shutdown,
    mock_server_host_port,
    reference_event_logger,
    reference_meter,
    reference_tracer,
    setup_otel,
)

MOCK_BASE_URL = os.environ["MOCK_LLM_URL"]

# A host that accepts no connections, used to exercise the SDK failure paths.
UNREACHABLE_BASE_URL = "http://127.0.0.1:1"

# Message content capture is configured through
# OTEL_INSTRUMENTATION_GENAI_CAPTURE_CONTENT; see _capture_mode below. The
# scenario configuration enables EVENT_ONLY, so the operation details events
# carry the gen_ai.input.messages and gen_ai.output.messages payloads, and
# the span capture modes are exercised with per-call overrides.

# gen_ai.tool.definitions records the schemas of the tools offered in the
# request: tool schemas can be large and may contain sensitive information,
# so whether an instrumentation records them is Opt-In, per the attribute's
# registry note. They are content, so the scenario records them per the
# content capture configuration: on the span when a span-enabled mode is
# active and on the operation details event when an event-enabled mode is
# active. The SPAN_AND_EVENT tool-call runs let the conformance runner
# assert the definitions are recorded on the span, the operation details
# events carry them as well, and the default EVENT_ONLY tool-call runs
# assert they stay off the span while the events still carry them.

# The weather tool used by the tool-call scenarios: the ollama SDK takes
# OpenAI-style tool definitions, while gen_ai.tool.definitions records the
# flat semantic-convention shape. Both scenarios share the same definitions,
# so the recorded values stay identical.
_WEATHER_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "Get the current weather for a given location.",
            "parameters": {
                "type": "object",
                "properties": {"location": {"type": "string"}},
                "required": ["location"],
            },
        },
    }
]
_WEATHER_TOOL_DEFINITIONS = [
    {
        "type": tool["type"],
        "name": tool["function"]["name"],
        "description": tool["function"]["description"],
        "parameters": tool["function"]["parameters"],
    }
    for tool in _WEATHER_TOOLS
]

# The ollama SDK raises ollama.ResponseError when the server reports an error
# status, a builtin ConnectionError on connection failures, and httpx
# exceptions for other transport failures; every failure keeps the same error
# recording and re-raise.
_SDK_FAILURES = (httpx.HTTPError, ConnectionError, ollama.ResponseError)

# error.type values reported by this scenario: the canonical exception type
# name for SDK failures, and _PREMATURE_STREAM_CLOSE when a stream ends
# without its final frame. The finish-reason guidance classifies a stream
# that ends unexpectedly as ending in "error", so the operation ended in an
# error, but no exception or provider error code exists to name: the
# documented low-cardinality identifier stands in, per the error.type note.
_PREMATURE_STREAM_CLOSE = "premature_stream_close"

# Explicit bucket boundaries recommended by docs/gen-ai/client-inference.md,
# docs/gen-ai/client-embeddings.md, and docs/gen-ai/gen-ai-token-metrics.md
# for the duration, streaming chunk, and per-operation token histograms:
# decimal 1/2.5/5 subdivisions aligned with minutes, hours, and days.
_DURATION_BOUNDARIES = [0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60]
_TOKEN_BOUNDARIES = [1, 4, 16, 64, 256, 1024, 4096, 16384, 65536, 262144, 1048576, 4194304, 16777216, 67108864]
_LOAD_DURATION_BOUNDARIES = [
    0.001,
    0.0025,
    0.005,
    0.01,
    0.025,
    0.05,
    0.1,
    0.25,
    0.5,
    1,
    2.5,
    5,
    10,
    30,
    60,
    120,
    300,
    600,
]

_reference_tracer = reference_tracer()
_reference_meter = reference_meter()

_inference_duration = _reference_meter.create_histogram(
    "gen_ai.client.inference.duration",
    unit="s",
    description="GenAI client inference operation duration.",
)
_operation_input_tokens = _reference_meter.create_histogram(
    "gen_ai.client.inference.operation.input_tokens",
    unit="{token}",
    description="The number of input (prompt) tokens used per inference operation.",
)
_operation_output_tokens = _reference_meter.create_histogram(
    "gen_ai.client.inference.operation.output_tokens",
    unit="{token}",
    description="The number of output (completion) tokens used per inference operation.",
)
_time_to_first_chunk = _reference_meter.create_histogram(
    "gen_ai.client.inference.time_to_first_chunk",
    unit="s",
    description="Time from the start of a logical inference operation to the first chunk in its streaming response.",
)
_time_per_output_chunk = _reference_meter.create_histogram(
    "gen_ai.client.inference.time_per_output_chunk",
    unit="s",
    description="Time per output chunk, recorded for each chunk received after the first one.",
)
_input_tokens = _reference_meter.create_counter(
    "gen_ai.client.inference.usage.input_tokens",
    unit="{token}",
    description="The number of input (prompt) tokens used, including cached tokens.",
)
_output_tokens = _reference_meter.create_counter(
    "gen_ai.client.inference.usage.output_tokens",
    unit="{token}",
    description="The number of output (completion) tokens used, including reasoning tokens.",
)
_cache_read_input_tokens = _reference_meter.create_counter(
    "gen_ai.client.inference.usage.cache_read.input_tokens",
    unit="{token}",
    description="The number of input tokens served from a provider-managed cache.",
)
_embeddings_duration = _reference_meter.create_histogram(
    "gen_ai.client.embeddings.duration",
    unit="s",
    description="GenAI client embeddings operation duration.",
)
_embeddings_input_tokens = _reference_meter.create_histogram(
    "gen_ai.client.embeddings.operation.input_tokens",
    unit="{token}",
    description="The number of input tokens used per embeddings operation.",
)
_load_duration = _reference_meter.create_histogram(
    "ollama.client.model.load.duration",
    unit="s",
    description="The time in seconds the model took to load, as reported by the Ollama response.",
)


def _load_duration_attributes(metric_attributes):
    """Return attributes for the model load duration metric.

    The load duration metric only records when a successful response
    includes a load duration, so error.type is never applicable. Per
    maintainer feedback, includes gen_ai.request.model, gen_ai.response.model,
    server.address, and server.port so users can tell which model and server
    took long to load.
    """
    required = {
        "gen_ai.operation.name",
        "gen_ai.provider.name",
        "gen_ai.request.model",
        "gen_ai.response.model",
        "server.address",
        "server.port",
    }
    return {k: v for k, v in metric_attributes.items() if k in required}


def _bucket_view(instrument_name, boundaries):
    """Return a metric view pinning the recommended explicit bucket boundaries."""
    return View(instrument_name=instrument_name, aggregation=ExplicitBucketHistogramAggregation(boundaries=boundaries))


def _metric_views():
    """Explicit bucket boundaries for the duration and token histograms."""
    return (
        _bucket_view("gen_ai.client.inference.duration", _DURATION_BOUNDARIES),
        _bucket_view("gen_ai.client.inference.operation.input_tokens", _TOKEN_BOUNDARIES),
        _bucket_view("gen_ai.client.inference.operation.output_tokens", _TOKEN_BOUNDARIES),
        _bucket_view("gen_ai.client.inference.time_to_first_chunk", _DURATION_BOUNDARIES),
        _bucket_view("gen_ai.client.inference.time_per_output_chunk", _DURATION_BOUNDARIES),
        _bucket_view("gen_ai.client.embeddings.duration", _DURATION_BOUNDARIES),
        _bucket_view("gen_ai.client.embeddings.operation.input_tokens", _TOKEN_BOUNDARIES),
        _bucket_view("ollama.client.model.load.duration", _LOAD_DURATION_BOUNDARIES),
    )


def _capture_mode():
    """Return the configured message-content capture mode.

    Message content is only recorded when the user explicitly opts in, per
    the "Content capture configuration" section of docs/gen-ai/gen-ai-spans.md.
    Unrecognized values fall back to the default NO_CONTENT mode.
    """
    mode = os.environ.get("OTEL_INSTRUMENTATION_GENAI_CAPTURE_CONTENT", "NO_CONTENT").strip().upper()
    if mode not in ("NO_CONTENT", "SPAN_ONLY", "EVENT_ONLY", "SPAN_AND_EVENT"):
        return "NO_CONTENT"
    return mode


def _record_span_messages(mode):
    """Whether the capture mode records the input and output messages on the span."""
    return mode in ("SPAN_ONLY", "SPAN_AND_EVENT")


def _record_event_messages(mode):
    """Whether the capture mode records the input and output messages on the event."""
    return mode in ("EVENT_ONLY", "SPAN_AND_EVENT")


def _chunk_has_output(message):
    """Whether a stream chunk carries new, non-empty output.

    The chunk definition of gen_ai.response.time_to_first_chunk covers every
    decoded stream event with new output: text, reasoning, and tool-call
    names or arguments. Roles, usage, and end-of-stream markers do not count.
    """
    if message is None:
        return False
    if getattr(message, "content", None):
        return True
    if getattr(message, "thinking", None):
        return True
    for call in getattr(message, "tool_calls", None) or []:
        function = getattr(call, "function", None)
        if function is not None and (getattr(function, "name", None) or getattr(function, "arguments", None)):
            return True
    return False


def _record_inference_timing(elapsed, metric_attributes, load_duration_ns=None, embeddings=False):
    """Record inference or embeddings duration and optional load duration."""
    if embeddings:
        _embeddings_duration.record(elapsed, metric_attributes)
    else:
        _inference_duration.record(elapsed, metric_attributes)
    if load_duration_ns is not None:
        _load_duration.record(load_duration_ns / 1e9, _load_duration_attributes(metric_attributes))


def _record_operation_tokens(input_tokens, output_tokens, metric_attributes):
    """Record per-operation token histograms (0 when count is None)."""
    _operation_input_tokens.record(input_tokens if input_tokens is not None else 0, metric_attributes)
    _operation_output_tokens.record(output_tokens if output_tokens is not None else 0, metric_attributes)


def _record_token_counters(input_tokens, output_tokens, metric_attributes):
    """Record token usage counters (only positive values, unknown modality)."""
    if input_tokens:
        _input_tokens.add(input_tokens, {**metric_attributes, "gen_ai.token.modality": "unknown"})
    if output_tokens:
        _output_tokens.add(output_tokens, {**metric_attributes, "gen_ai.token.modality": "unknown"})


def _set_error_span(span, exc):
    """Set error.type attribute and ERROR status on a span."""
    span.set_attribute("error.type", type(exc).__name__)
    span.set_status(StatusCode.ERROR, str(exc))


def _emit_exception_event(exc):
    """Emit the gen_ai.client.inference.exception event."""
    reference_event_logger().emit(
        event_name="gen_ai.client.inference.exception",
        severity_number=SeverityNumber.WARN,
        body="Inference operation failed",
        attributes={
            "exception.type": f"{type(exc).__module__}.{type(exc).__qualname__}",
            "exception.message": str(exc),
            "exception.stacktrace": traceback.format_exc(),
        },
    )


def _require_failure(operation, client, base_url):
    """Run `operation` against `base_url`, which accepts no connections.

    The failure path is only exercised when the SDK call actually raises: a
    silent success would leave the error span, the exception event, and the
    zero-valued metrics unrecorded, so the run fails instead of continuing.
    """
    try:
        operation(client, base_url, expect_error=True)
    except _SDK_FAILURES as exc:
        print(f"    -> failed as expected ({type(exc).__name__})")
        return exc
    raise RuntimeError(f"{operation.__name__} unexpectedly succeeded against {base_url}")


class _JsonMockHandler(BaseHTTPRequestHandler):
    """Data-driven JSON mock handler. Subclasses configure mock_path, mock_status, mock_body."""

    mock_path = None
    mock_status = 200
    mock_body = {}

    def do_POST(self):
        if self.path != self.mock_path:
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length", 0))
        self.rfile.read(length)
        body = json.dumps(self.mock_body).encode()
        self.send_response(self.mock_status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        # Silence per-request stderr output; the scenario prints its own lines.
        return


class _GenerateMockHandler(_JsonMockHandler):
    """Serve a canned /api/generate response.

    The shared conformance mock server implements /api/chat and /api/embed
    only, so the text completion demonstration serves /api/generate from this
    in-process HTTP server with a deterministic response, following the
    scenario-local mock technique of reference/scenarios/gemini-live.
    """

    mock_path = "/api/generate"
    mock_body = {
        "model": "llama3.2",
        "created_at": "2026-01-01T00:00:00Z",
        "response": "Hello!",
        "done": True,
        "done_reason": "stop",
        "load_duration": 100000000,
        "prompt_eval_count": 42,
        "eval_count": 17,
    }


class _StreamingToolsMockHandler(BaseHTTPRequestHandler):
    """Serve a canned /api/chat tool-call stream.

    The streaming tool-call demonstration serves an ndjson chunk sequence
    from this in-process HTTP server with a deterministic tool call,
    following the scenario-local mock technique of reference/scenarios/gemini-live:
    the first chunk carries only the role, the second reasoning, the third
    the tool call, and the final chunk the done marker with the usage counts.
    """

    def do_POST(self):
        if self.path != "/api/chat":
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length", 0))
        self.rfile.read(length)
        chunks = [
            {
                "model": "llama3.2",
                "created_at": "2026-01-01T00:00:00Z",
                "message": {"role": "assistant", "content": ""},
                "done": False,
            },
            {
                "model": "llama3.2",
                "created_at": "2026-01-01T00:00:01Z",
                "message": {"role": "assistant", "content": "", "thinking": "Thinking about the weather in Paris."},
                "done": False,
            },
            {
                "model": "llama3.2",
                "created_at": "2026-01-01T00:00:02Z",
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{"function": {"name": "get_weather", "arguments": {"location": "Paris"}}}],
                },
                "done": False,
            },
            {
                "model": "llama3.2",
                "created_at": "2026-01-01T00:00:03Z",
                "message": {"role": "assistant", "content": ""},
                "done": True,
                "done_reason": "stop",
                "load_duration": 100000000,
                "prompt_eval_count": 11,
                "eval_count": 5,
            },
        ]
        body = ("".join(json.dumps(chunk) + "\n" for chunk in chunks)).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        # Silence per-request stderr output; the scenario prints its own lines.
        return


class _StreamingFailureMockHandler(BaseHTTPRequestHandler):
    """Serve a /api/chat stream that drops mid-stream.

    The response promises one ndjson chunk more than it delivers, then
    closes the connection, so the SDK raises a transport error after a chunk
    arrived: the failure path where the stream delivered output but did not
    complete.
    """

    def do_POST(self):
        if self.path != "/api/chat":
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length", 0))
        self.rfile.read(length)
        first_chunk = {
            "model": "llama3.2",
            "created_at": "2026-01-01T00:00:00Z",
            "message": {"role": "assistant", "content": "Hel"},
            "done": False,
        }
        first = (json.dumps(first_chunk) + "\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        # The content length promises a second chunk that is never delivered.
        self.send_header("Content-Length", str(len(first) + 64))
        self.end_headers()
        self.wfile.write(first)
        self.wfile.flush()
        # Closing the connection with the promised body undelivered makes
        # the SDK raise a transport error mid-stream.
        self.close_connection = True

    def log_message(self, format, *args):
        # Silence per-request stderr output; the scenario prints its own lines.
        return


class _PrematureCloseMockHandler(BaseHTTPRequestHandler):
    """Serve a /api/chat stream that ends cleanly without its final frame.

    The response is a complete HTTP response delivering two ndjson chunks
    with output, but the final done chunk is never sent, so the SDK finishes
    iteration without raising and without a finish reason: no exception path
    runs, yet the generation ends unexpectedly.
    """

    def do_POST(self):
        if self.path != "/api/chat":
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length", 0))
        self.rfile.read(length)
        chunks = [
            {
                "model": "llama3.2",
                "created_at": "2026-01-01T00:00:00Z",
                "message": {"role": "assistant", "content": "Hel"},
                "done": False,
            },
            {
                "model": "llama3.2",
                "created_at": "2026-01-01T00:00:01Z",
                "message": {"role": "assistant", "content": "lo!"},
                "done": False,
            },
        ]
        body = ("".join(json.dumps(chunk) + "\n" for chunk in chunks)).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        # Silence per-request stderr output; the scenario prints its own lines.
        return


class _ErrorResponseMockHandler(_JsonMockHandler):
    """Service a /api/chat request that the server rejects with an HTTP error status.

    The ollama SDK raises ollama.ResponseError when the server reports a
    non-2xx status, so this mock exercises that exception type: the
    connection-refused runs fail before any HTTP exchange, and the mid-stream
    and premature-close runs fail inside an otherwise successful response.
    """

    mock_path = "/api/chat"
    mock_status = 500
    mock_body = {"error": "internal server error"}


class _CachedPromptChatMockHandler(_JsonMockHandler):
    """Serve a canned non-streaming /api/chat response with cached prompt tokens.

    The shared conformance mock server does not report the server-side
    prompt_eval_cached_count field, so the cached prompt-token demonstration
    serves /api/chat from this in-process HTTP server: 23 of the 100 prompt
    tokens were served from the prompt cache, a subset relationship the
    gen_ai.usage.cache_read.input_tokens mapping relies on.
    """

    mock_path = "/api/chat"
    mock_body = {
        "model": "llama3.2",
        "created_at": "2026-01-01T00:00:00Z",
        "message": {"role": "assistant", "content": "Hello!"},
        "done": True,
        "done_reason": "stop",
        "load_duration": 100000000,
        "prompt_eval_count": 100,
        "prompt_eval_cached_count": 23,
        "eval_count": 17,
    }


class _StreamingCachedPromptMockHandler(BaseHTTPRequestHandler):
    """Serve a /api/chat stream with prompt_eval_cached_count in the final chunk.

    The shared conformance mock server does not report the server-side
    prompt_eval_cached_count field, so the streaming cached prompt-token
    demonstration serves /api/chat from this in-process HTTP server: the
    final chunk carries 23 of the 100 prompt tokens served from the prompt
    cache, a subset relationship the gen_ai.usage.cache_read.input_tokens
    mapping relies on.
    """

    def do_POST(self):
        if self.path != "/api/chat":
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length", 0))
        self.rfile.read(length)
        chunks = [
            {
                "model": "llama3.2",
                "created_at": "2026-01-01T00:00:00Z",
                "message": {"role": "assistant", "content": "Hel"},
                "done": False,
            },
            {
                "model": "llama3.2",
                "created_at": "2026-01-01T00:00:01Z",
                "message": {"role": "assistant", "content": "lo!"},
                "done": False,
            },
            {
                "model": "llama3.2",
                "created_at": "2026-01-01T00:00:02Z",
                "message": {"role": "assistant", "content": ""},
                "done": True,
                "done_reason": "stop",
                "load_duration": 100000000,
                "prompt_eval_count": 100,
                "prompt_eval_cached_count": 23,
                "eval_count": 17,
            },
        ]
        body = ("".join(json.dumps(chunk) + "\n" for chunk in chunks)).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        # Silence per-request stderr output; the scenario prints its own lines.
        return


class _CacheReadCaptureTransport(httpx.BaseTransport):
    """Capture prompt_eval_cached_count from the raw /api/chat response.

    ollama-python parses responses into models that do not declare the
    server's prompt_eval_cached_count field, so the field is silently dropped
    (ollama/ollama-python#773). This transport wraps the HTTP transport and
    reads the field from the raw response, as an instrumentation with raw API
    access would, for mapping to gen_ai.usage.cache_read.input_tokens. The
    SDK forwards keyword arguments to its httpx client, so the transport is
    injected through the supported transport argument. For non-streaming
    responses the body is read into memory; for streaming responses the
    `iter_lines` method is wrapped so the field is captured from the final
    chunk as it arrives, without buffering the stream. Once an SDK release
    exposes the field, the transport is removed and the value is read from
    the parsed response.
    """

    def __init__(self, transport):
        self._transport = transport
        self.cached_prompt_tokens = None

    def handle_request(self, request):
        response = self._transport.handle_request(request)
        if request.url.path != "/api/chat":
            return response
        payload = json.loads(request.content)
        if payload.get("stream"):
            # Wrap iter_lines to capture prompt_eval_cached_count from the
            # final chunk as it arrives, without buffering the stream.
            original_iter_lines = response.iter_lines
            transport = self

            def wrapped_iter_lines(*args, **kwargs):
                for line in original_iter_lines(*args, **kwargs):
                    try:
                        obj = json.loads(line)
                        cached = obj.get("prompt_eval_cached_count")
                        if cached:
                            transport.cached_prompt_tokens = int(cached)
                    except (json.JSONDecodeError, ValueError, TypeError):
                        pass
                    yield line

            response.iter_lines = wrapped_iter_lines
            return response
        body = json.loads(response.read())
        cached = body.get("prompt_eval_cached_count")
        if cached:
            self.cached_prompt_tokens = int(cached)
        return response


def run_chat(client, base_url, *, expect_error=False, capture_mode=None, seed=42, num_predict=100, label=None):
    """Scenario: chat completion with reference implementation.

    When `expect_error` is set the client points at an unreachable server, so
    the SDK call raises after the error attributes, the exception event, the
    duration, and the zero-valued token histograms have been recorded; the
    failed span also carries `gen_ai.response.finish_reasons = ["error"]`,
    per the finish-reason guidance for operations that fail before any
    generation exists. The exception is re-raised once the span has closed, so
    the OTel SDK does not add exception attributes the GenAI registry does not
    define. The `seed` option and the `capture_mode` override parameterize the
    run for the conformance assertions and exercise the span content capture
    modes. The `num_predict` override exercises the sentinel rule: a negative
    value requests unlimited generation, so gen_ai.request.max_tokens stays
    unset on the span and the operation details event.
    """
    if label is None:
        if expect_error:
            label = "chat failure (unreachable server)"
        elif capture_mode is not None:
            label = f"chat completion with {capture_mode} content capture"
        else:
            label = "basic chat completion (reference implementation)"
    print(f"  [chat] {label}")
    mode = _capture_mode() if capture_mode is None else capture_mode
    request_model = "llama3.2"
    host, port = mock_server_host_port(base_url)
    # One options object handed to the SDK call; the ollama.request.* and
    # gen_ai.request.* span attributes read their values from it.
    request_options = {
        "num_predict": num_predict,
        "temperature": 0.5,
        "top_p": 0.9,
        "top_k": 40,
        "frequency_penalty": 1.0,
        "presence_penalty": 0.5,
        "stop": ["\n\n"],
        "seed": seed,
        "num_ctx": 2048,
    }
    span_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "ollama",
        "gen_ai.request.model": request_model,
        "gen_ai.request.temperature": request_options["temperature"],
        "gen_ai.request.top_p": request_options["top_p"],
        "gen_ai.request.top_k": request_options["top_k"],
        "gen_ai.request.frequency_penalty": request_options["frequency_penalty"],
        "gen_ai.request.presence_penalty": request_options["presence_penalty"],
        "gen_ai.request.stop_sequences": request_options["stop"],
        "gen_ai.request.seed": request_options["seed"],
        "ollama.request.num_ctx": request_options["num_ctx"],
    }
    # Ollama uses negative num_predict values as sentinels (-1 requests
    # unlimited generation), so gen_ai.request.max_tokens is only recorded
    # when the option is a non-negative token limit.
    if request_options["num_predict"] >= 0:
        span_attributes["gen_ai.request.max_tokens"] = request_options["num_predict"]
    if host:
        span_attributes["server.address"] = host
    if port is not None:
        span_attributes["server.port"] = port
    messages = [
        {"role": "system", "content": "You are a helpful assistant."},
        {"role": "user", "content": "Say hello."},
    ]
    # Message content is recorded on the span when the SPAN_ONLY or
    # SPAN_AND_EVENT capture mode is enabled, per the content capture
    # configuration section of docs/gen-ai/gen-ai-spans.md.
    if _record_span_messages(mode):
        span_attributes["gen_ai.input.messages"] = [
            {"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in messages
        ]
    input_tokens = None
    output_tokens = None
    response_model = None
    content = None
    failure = None
    with _reference_tracer.start_as_current_span(
        "chat llama3.2", kind=SpanKind.CLIENT, attributes=span_attributes
    ) as span:
        started_at = perf_counter()
        try:
            resp = client.chat(
                model=request_model,
                messages=messages,
                stream=False,
                options=request_options,
            )
        except _SDK_FAILURES as exc:
            failure = exc
            elapsed = perf_counter() - started_at
            error_type = type(exc).__name__
            _set_error_span(span, exc)
            # The operation ended before any generation existed, so the
            # finish-reason guidance requires an "error" entry.
            span.set_attribute("gen_ai.response.finish_reasons", ["error"])
            metric_attributes = {
                "gen_ai.operation.name": "chat",
                "gen_ai.provider.name": "ollama",
                "gen_ai.request.model": request_model,
                "error.type": error_type,
            }
            if host:
                metric_attributes["server.address"] = host
            if port is not None:
                metric_attributes["server.port"] = port
            load_ns = resp.load_duration if "resp" in locals() and resp is not None else None
            _record_inference_timing(elapsed, metric_attributes, load_ns)
            # The per-operation histograms are recorded for every operation,
            # so a failure records zero tokens.
            _record_operation_tokens(0, 0, metric_attributes)
            _emit_exception_event(exc)
        else:
            elapsed = perf_counter() - started_at
            if resp.model:
                span.set_attribute("gen_ai.response.model", resp.model)
                response_model = resp.model
            # A finish reason is expected for every generation; the registry
            # fallback reports "error" when the response omits it.
            span.set_attribute("gen_ai.response.finish_reasons", [resp.done_reason] if resp.done_reason else ["error"])
            if resp.prompt_eval_count is not None:
                input_tokens = int(resp.prompt_eval_count)
                span.set_attribute("gen_ai.usage.input_tokens", input_tokens)
            if resp.eval_count is not None:
                output_tokens = int(resp.eval_count)
                span.set_attribute("gen_ai.usage.output_tokens", output_tokens)

            metric_attributes = {
                "gen_ai.operation.name": "chat",
                "gen_ai.provider.name": "ollama",
                "gen_ai.request.model": request_model,
            }
            if response_model:
                metric_attributes["gen_ai.response.model"] = response_model
            if host:
                metric_attributes["server.address"] = host
            if port is not None:
                metric_attributes["server.port"] = port
            load_ns = resp.load_duration if "resp" in locals() and resp is not None else None
            _record_inference_timing(elapsed, metric_attributes, load_ns)
            # The per-operation histograms are recorded for every inference
            # operation: the value is the token count returned by the
            # provider, or 0 when the response contains no token usage.
            _record_operation_tokens(input_tokens, output_tokens, metric_attributes)
            # Ollama reports no per-modality token breakdown, so every counter
            # point goes to the unknown modality, and the usage counters are
            # only incremented for known positive counts.
            _record_token_counters(input_tokens, output_tokens, metric_attributes)

            content = resp.message.content
            if _record_span_messages(mode):
                span.set_attribute(
                    "gen_ai.output.messages",
                    [{"role": "assistant", "parts": [{"type": "text", "content": content}]}],
                )
            event_attrs = {
                "gen_ai.operation.name": "chat",
                "gen_ai.provider.name": "ollama",
                "gen_ai.request.model": request_model,
                "gen_ai.request.temperature": request_options["temperature"],
                "gen_ai.request.top_p": request_options["top_p"],
                "gen_ai.request.top_k": request_options["top_k"],
                "gen_ai.request.frequency_penalty": request_options["frequency_penalty"],
                "gen_ai.request.presence_penalty": request_options["presence_penalty"],
                "gen_ai.request.stop_sequences": request_options["stop"],
                "gen_ai.request.seed": request_options["seed"],
            }
            if _record_event_messages(mode):
                event_attrs["gen_ai.input.messages"] = [
                    {"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in messages
                ]
                event_attrs["gen_ai.output.messages"] = [
                    {
                        "role": "assistant",
                        "parts": [{"type": "text", "content": content}],
                    }
                ]
            if request_options["num_predict"] >= 0:
                event_attrs["gen_ai.request.max_tokens"] = request_options["num_predict"]
            if resp.model:
                event_attrs["gen_ai.response.model"] = resp.model
            event_attrs["gen_ai.response.finish_reasons"] = [resp.done_reason] if resp.done_reason else ["error"]
            if input_tokens is not None:
                event_attrs["gen_ai.usage.input_tokens"] = input_tokens
            if output_tokens is not None:
                event_attrs["gen_ai.usage.output_tokens"] = output_tokens
            if host:
                event_attrs["server.address"] = host
            if port is not None:
                event_attrs["server.port"] = port
            reference_event_logger().emit(
                event_name="gen_ai.client.inference.operation.details",
                severity_number=SeverityNumber.DEBUG,
                body="Inference operation details",
                attributes=event_attrs,
            )

    if failure is not None:
        raise failure
    if content:
        print(f"    -> {content[:60]}")


def run_chat_with_tools(client, base_url, *, capture_mode=None, seed=43):
    """Scenario: chat completion offering a tool and receiving a tool call.

    The request offers a weather tool through the SDK `tools` argument, and
    the mock server answers with a tool call. The span records the offered
    tools as `gen_ai.tool.definitions`, recorded on the span and the event
    only on the capture sides the content capture configuration enables;
    the SPAN_AND_EVENT runs exercise both sides, and the default
    EVENT_ONLY runs keep the definitions off the span while the events
    carry them. The event records
    the model's answer as `tool_call` parts of the output message, keeping any
    text of the same response as an independent part. The Ollama API defines
    an optional tool-call identifier (`ToolCall.ID`); the mock omits it and
    the current SDK release does not expose the field, so the part is
    recorded without an id, which the output message parts permit.
    """
    print("  [chat] tool call (reference implementation)")
    mode = _capture_mode() if capture_mode is None else capture_mode
    request_model = "llama3.2"
    host, port = mock_server_host_port(base_url)
    # One options object handed to the SDK call; the ollama.request.* and
    # gen_ai.request.* span attributes read their values from it.
    request_options = {
        "num_predict": 100,
        "temperature": 0.5,
        "top_p": 0.9,
        "top_k": 40,
        "frequency_penalty": 1.0,
        "presence_penalty": 0.5,
        "stop": ["\n\n"],
        "seed": seed,
        "num_ctx": 2048,
    }
    tools = _WEATHER_TOOLS
    tool_definitions = _WEATHER_TOOL_DEFINITIONS
    span_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "ollama",
        "gen_ai.request.model": request_model,
        "gen_ai.request.temperature": request_options["temperature"],
        "gen_ai.request.top_p": request_options["top_p"],
        "gen_ai.request.top_k": request_options["top_k"],
        "gen_ai.request.frequency_penalty": request_options["frequency_penalty"],
        "gen_ai.request.presence_penalty": request_options["presence_penalty"],
        "gen_ai.request.stop_sequences": request_options["stop"],
        "gen_ai.request.seed": request_options["seed"],
        "ollama.request.num_ctx": request_options["num_ctx"],
    }
    # Tool definitions are content: they are recorded on the span when the
    # SPAN_ONLY or SPAN_AND_EVENT capture mode is enabled, per the content
    # capture configuration section of docs/gen-ai/gen-ai-spans.md.
    if _record_span_messages(mode):
        span_attributes["gen_ai.tool.definitions"] = tool_definitions
    if request_options["num_predict"] >= 0:
        span_attributes["gen_ai.request.max_tokens"] = request_options["num_predict"]
    if host:
        span_attributes["server.address"] = host
    if port is not None:
        span_attributes["server.port"] = port
    messages = [
        {"role": "system", "content": "You are a helpful assistant."},
        {"role": "user", "content": "What is the weather in Paris?"},
    ]
    # Message content is recorded on the span when the SPAN_ONLY or
    # SPAN_AND_EVENT capture mode is enabled, per the content capture
    # configuration section of docs/gen-ai/gen-ai-spans.md.
    if _record_span_messages(mode):
        span_attributes["gen_ai.input.messages"] = [
            {"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in messages
        ]
    input_tokens = None
    output_tokens = None
    response_model = None
    output_parts = []
    failure = None
    with _reference_tracer.start_as_current_span(
        "chat llama3.2", kind=SpanKind.CLIENT, attributes=span_attributes
    ) as span:
        started_at = perf_counter()
        try:
            resp = client.chat(
                model=request_model,
                messages=messages,
                tools=tools,
                stream=False,
                options=request_options,
            )
        except _SDK_FAILURES as exc:
            failure = exc
            elapsed = perf_counter() - started_at
            error_type = type(exc).__name__
            exception_type = f"{type(exc).__module__}.{type(exc).__qualname__}"
            span.set_attribute("error.type", error_type)
            span.set_attribute("gen_ai.response.finish_reasons", ["error"])
            span.set_status(StatusCode.ERROR, str(exc))
            metric_attributes = {
                "gen_ai.operation.name": "chat",
                "gen_ai.provider.name": "ollama",
                "gen_ai.request.model": request_model,
                "error.type": error_type,
            }
            if host:
                metric_attributes["server.address"] = host
            if port is not None:
                metric_attributes["server.port"] = port
            _inference_duration.record(elapsed, metric_attributes)
            if "resp" in locals() and resp is not None and resp.load_duration is not None:
                _load_duration.record(resp.load_duration / 1e9, _load_duration_attributes(metric_attributes))
            _operation_input_tokens.record(0, metric_attributes)
            _operation_output_tokens.record(0, metric_attributes)
            reference_event_logger().emit(
                event_name="gen_ai.client.inference.exception",
                severity_number=SeverityNumber.WARN,
                body="Inference operation failed",
                attributes={
                    "exception.type": exception_type,
                    "exception.message": str(exc),
                    "exception.stacktrace": traceback.format_exc(),
                },
            )
        else:
            elapsed = perf_counter() - started_at
            if resp.model:
                span.set_attribute("gen_ai.response.model", resp.model)
                response_model = resp.model
            # A finish reason is expected for every generation; the registry
            # fallback reports "error" when the response omits it.
            span.set_attribute("gen_ai.response.finish_reasons", [resp.done_reason] if resp.done_reason else ["error"])
            if resp.prompt_eval_count is not None:
                input_tokens = int(resp.prompt_eval_count)
                span.set_attribute("gen_ai.usage.input_tokens", input_tokens)
            if resp.eval_count is not None:
                output_tokens = int(resp.eval_count)
                span.set_attribute("gen_ai.usage.output_tokens", output_tokens)

            metric_attributes = {
                "gen_ai.operation.name": "chat",
                "gen_ai.provider.name": "ollama",
                "gen_ai.request.model": request_model,
            }
            if response_model:
                metric_attributes["gen_ai.response.model"] = response_model
            if host:
                metric_attributes["server.address"] = host
            if port is not None:
                metric_attributes["server.port"] = port
            _inference_duration.record(elapsed, metric_attributes)
            if "resp" in locals() and resp is not None and resp.load_duration is not None:
                _load_duration.record(resp.load_duration / 1e9, _load_duration_attributes(metric_attributes))
            _operation_input_tokens.record(input_tokens if input_tokens is not None else 0, metric_attributes)
            _operation_output_tokens.record(output_tokens if output_tokens is not None else 0, metric_attributes)
            if input_tokens:
                _input_tokens.add(input_tokens, {**metric_attributes, "gen_ai.token.modality": "unknown"})
            if output_tokens:
                _output_tokens.add(output_tokens, {**metric_attributes, "gen_ai.token.modality": "unknown"})

            # A response can carry text and tool calls at the same time, so
            # both are captured as independent parts of the output message.
            if resp.message.content:
                output_parts.append({"type": "text", "content": resp.message.content})
            for call in resp.message.tool_calls or []:
                # The Ollama API defines an optional tool-call identifier
                # (ToolCall.ID); the mock omits it and the current SDK release
                # does not expose the field, so the part is recorded without an
                # id, which the output message parts permit.
                output_parts.append(
                    {
                        "type": "tool_call",
                        "name": call.function.name,
                        "arguments": call.function.arguments,
                    }
                )
            if _record_span_messages(mode):
                span.set_attribute("gen_ai.output.messages", [{"role": "assistant", "parts": output_parts}])
            event_attrs = {
                "gen_ai.operation.name": "chat",
                "gen_ai.provider.name": "ollama",
                "gen_ai.request.model": request_model,
                "gen_ai.request.temperature": request_options["temperature"],
                "gen_ai.request.top_p": request_options["top_p"],
                "gen_ai.request.top_k": request_options["top_k"],
                "gen_ai.request.frequency_penalty": request_options["frequency_penalty"],
                "gen_ai.request.presence_penalty": request_options["presence_penalty"],
                "gen_ai.request.stop_sequences": request_options["stop"],
                "gen_ai.request.seed": request_options["seed"],
            }
            if _record_event_messages(mode):
                event_attrs["gen_ai.tool.definitions"] = tool_definitions
                event_attrs["gen_ai.input.messages"] = [
                    {"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in messages
                ]
                event_attrs["gen_ai.output.messages"] = [
                    {
                        "role": "assistant",
                        "parts": output_parts,
                    }
                ]
            if request_options["num_predict"] >= 0:
                event_attrs["gen_ai.request.max_tokens"] = request_options["num_predict"]
            if resp.model:
                event_attrs["gen_ai.response.model"] = resp.model
            event_attrs["gen_ai.response.finish_reasons"] = [resp.done_reason] if resp.done_reason else ["error"]
            if input_tokens is not None:
                event_attrs["gen_ai.usage.input_tokens"] = input_tokens
            if output_tokens is not None:
                event_attrs["gen_ai.usage.output_tokens"] = output_tokens
            if host:
                event_attrs["server.address"] = host
            if port is not None:
                event_attrs["server.port"] = port
            reference_event_logger().emit(
                event_name="gen_ai.client.inference.operation.details",
                severity_number=SeverityNumber.DEBUG,
                body="Inference operation details",
                attributes=event_attrs,
            )

    if failure is not None:
        raise failure
    for part in output_parts:
        if part["type"] == "tool_call":
            print(f"    -> tool call: {part['name']}({part['arguments']})")
        elif part["type"] == "text" and part["content"]:
            print(f"    -> {part['content'][:60]}")


def run_chat_formatted(client, base_url):
    """Scenario: chat completion requesting JSON output.

    The request passes `format="json"`, so the span and the operation details
    event carry `gen_ai.output.type = "json"`, per the conditionally required
    `gen_ai.output.type` attribute for requests that include an output format.
    """
    print("  [chat] formatted JSON completion (reference implementation)")
    mode = _capture_mode()
    request_model = "llama3.2"
    host, port = mock_server_host_port(base_url)
    # One options object handed to the SDK call; the ollama.request.* and
    # gen_ai.request.* span attributes read their values from it.
    request_options = {
        "num_predict": 100,
        "temperature": 0.5,
        "top_p": 0.9,
        "top_k": 40,
        "frequency_penalty": 1.0,
        "presence_penalty": 0.5,
        "stop": ["\n\n"],
        "seed": 45,
        "num_ctx": 2048,
    }
    span_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "ollama",
        "gen_ai.request.model": request_model,
        "gen_ai.request.temperature": request_options["temperature"],
        "gen_ai.request.top_p": request_options["top_p"],
        "gen_ai.request.top_k": request_options["top_k"],
        "gen_ai.request.frequency_penalty": request_options["frequency_penalty"],
        "gen_ai.request.presence_penalty": request_options["presence_penalty"],
        "gen_ai.request.stop_sequences": request_options["stop"],
        "gen_ai.request.seed": request_options["seed"],
        "gen_ai.output.type": "json",
        "ollama.request.num_ctx": request_options["num_ctx"],
    }
    if request_options["num_predict"] >= 0:
        span_attributes["gen_ai.request.max_tokens"] = request_options["num_predict"]
    if host:
        span_attributes["server.address"] = host
    if port is not None:
        span_attributes["server.port"] = port
    messages = [
        {"role": "system", "content": "You are a helpful assistant."},
        {"role": "user", "content": "Reply with a JSON object."},
    ]
    # Message content is recorded on the span when the SPAN_ONLY or
    # SPAN_AND_EVENT capture mode is enabled, per the content capture
    # configuration section of docs/gen-ai/gen-ai-spans.md.
    if _record_span_messages(mode):
        span_attributes["gen_ai.input.messages"] = [
            {"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in messages
        ]
    input_tokens = None
    output_tokens = None
    response_model = None
    content = None
    failure = None
    with _reference_tracer.start_as_current_span(
        "chat llama3.2", kind=SpanKind.CLIENT, attributes=span_attributes
    ) as span:
        started_at = perf_counter()
        try:
            resp = client.chat(
                model=request_model,
                messages=messages,
                stream=False,
                format="json",
                options=request_options,
            )
        except _SDK_FAILURES as exc:
            failure = exc
            elapsed = perf_counter() - started_at
            error_type = type(exc).__name__
            exception_type = f"{type(exc).__module__}.{type(exc).__qualname__}"
            span.set_attribute("error.type", error_type)
            span.set_attribute("gen_ai.response.finish_reasons", ["error"])
            span.set_status(StatusCode.ERROR, str(exc))
            metric_attributes = {
                "gen_ai.operation.name": "chat",
                "gen_ai.provider.name": "ollama",
                "gen_ai.request.model": request_model,
                "error.type": error_type,
            }
            if host:
                metric_attributes["server.address"] = host
            if port is not None:
                metric_attributes["server.port"] = port
            _inference_duration.record(elapsed, metric_attributes)
            if "resp" in locals() and resp is not None and resp.load_duration is not None:
                _load_duration.record(resp.load_duration / 1e9, _load_duration_attributes(metric_attributes))
            _operation_input_tokens.record(0, metric_attributes)
            _operation_output_tokens.record(0, metric_attributes)
            reference_event_logger().emit(
                event_name="gen_ai.client.inference.exception",
                severity_number=SeverityNumber.WARN,
                body="Inference operation failed",
                attributes={
                    "exception.type": exception_type,
                    "exception.message": str(exc),
                    "exception.stacktrace": traceback.format_exc(),
                },
            )
        else:
            elapsed = perf_counter() - started_at
            if resp.model:
                span.set_attribute("gen_ai.response.model", resp.model)
                response_model = resp.model
            # A finish reason is expected for every generation; the registry
            # fallback reports "error" when the response omits it.
            span.set_attribute("gen_ai.response.finish_reasons", [resp.done_reason] if resp.done_reason else ["error"])
            if resp.prompt_eval_count is not None:
                input_tokens = int(resp.prompt_eval_count)
                span.set_attribute("gen_ai.usage.input_tokens", input_tokens)
            if resp.eval_count is not None:
                output_tokens = int(resp.eval_count)
                span.set_attribute("gen_ai.usage.output_tokens", output_tokens)

            metric_attributes = {
                "gen_ai.operation.name": "chat",
                "gen_ai.provider.name": "ollama",
                "gen_ai.request.model": request_model,
            }
            if response_model:
                metric_attributes["gen_ai.response.model"] = response_model
            if host:
                metric_attributes["server.address"] = host
            if port is not None:
                metric_attributes["server.port"] = port
            _inference_duration.record(elapsed, metric_attributes)
            if "resp" in locals() and resp is not None and resp.load_duration is not None:
                _load_duration.record(resp.load_duration / 1e9, _load_duration_attributes(metric_attributes))
            _operation_input_tokens.record(input_tokens if input_tokens is not None else 0, metric_attributes)
            _operation_output_tokens.record(output_tokens if output_tokens is not None else 0, metric_attributes)
            if input_tokens:
                _input_tokens.add(input_tokens, {**metric_attributes, "gen_ai.token.modality": "unknown"})
            if output_tokens:
                _output_tokens.add(output_tokens, {**metric_attributes, "gen_ai.token.modality": "unknown"})

            content = resp.message.content
            if _record_span_messages(mode):
                span.set_attribute(
                    "gen_ai.output.messages",
                    [{"role": "assistant", "parts": [{"type": "text", "content": content}]}],
                )
            event_attrs = {
                "gen_ai.operation.name": "chat",
                "gen_ai.provider.name": "ollama",
                "gen_ai.request.model": request_model,
                "gen_ai.request.temperature": request_options["temperature"],
                "gen_ai.request.top_p": request_options["top_p"],
                "gen_ai.request.top_k": request_options["top_k"],
                "gen_ai.request.frequency_penalty": request_options["frequency_penalty"],
                "gen_ai.request.presence_penalty": request_options["presence_penalty"],
                "gen_ai.request.stop_sequences": request_options["stop"],
                "gen_ai.request.seed": request_options["seed"],
                "gen_ai.output.type": "json",
            }
            if _record_event_messages(mode):
                event_attrs["gen_ai.input.messages"] = [
                    {"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in messages
                ]
                event_attrs["gen_ai.output.messages"] = [
                    {
                        "role": "assistant",
                        "parts": [{"type": "text", "content": content}],
                    }
                ]
            if request_options["num_predict"] >= 0:
                event_attrs["gen_ai.request.max_tokens"] = request_options["num_predict"]
            if resp.model:
                event_attrs["gen_ai.response.model"] = resp.model
            event_attrs["gen_ai.response.finish_reasons"] = [resp.done_reason] if resp.done_reason else ["error"]
            if input_tokens is not None:
                event_attrs["gen_ai.usage.input_tokens"] = input_tokens
            if output_tokens is not None:
                event_attrs["gen_ai.usage.output_tokens"] = output_tokens
            if host:
                event_attrs["server.address"] = host
            if port is not None:
                event_attrs["server.port"] = port
            reference_event_logger().emit(
                event_name="gen_ai.client.inference.operation.details",
                severity_number=SeverityNumber.DEBUG,
                body="Inference operation details",
                attributes=event_attrs,
            )

    if failure is not None:
        raise failure
    if content:
        print(f"    -> {content[:60]}")


@dataclass
class _StreamingChatRun:
    """Mutable state for a single streaming chat scenario run."""

    client: object
    request_model: str
    request_options: dict
    host: str
    port: int
    tools: list
    mode: str
    messages: list
    caller_close_after: int
    span: object = None
    started_at: float = 0.0
    chunk_times: list = field(default_factory=list)
    final_chunk: object = None
    stream_model: str = None
    content_parts: list = field(default_factory=list)
    thinking_parts: list = field(default_factory=list)
    output_tool_calls: list = field(default_factory=list)
    caller_closed: bool = False
    premature_end: bool = False
    input_tokens: int = None
    output_tokens: int = None
    response_model: str = None
    cache_transport: object = None


def _build_streaming_span_attributes(request_model, request_options, host, port, tools, mode, messages):
    """Build initial span attributes for a streaming chat request."""
    span_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "ollama",
        "gen_ai.request.model": request_model,
        "gen_ai.request.stream": True,
        "gen_ai.request.temperature": request_options["temperature"],
        "gen_ai.request.top_p": request_options["top_p"],
        "gen_ai.request.top_k": request_options["top_k"],
        "gen_ai.request.frequency_penalty": request_options["frequency_penalty"],
        "gen_ai.request.presence_penalty": request_options["presence_penalty"],
        "gen_ai.request.stop_sequences": request_options["stop"],
        "gen_ai.request.seed": request_options["seed"],
        "ollama.request.num_ctx": request_options["num_ctx"],
    }
    if tools and _record_span_messages(mode):
        span_attributes["gen_ai.tool.definitions"] = _WEATHER_TOOL_DEFINITIONS
    if request_options["num_predict"] >= 0:
        span_attributes["gen_ai.request.max_tokens"] = request_options["num_predict"]
    if host:
        span_attributes["server.address"] = host
    if port is not None:
        span_attributes["server.port"] = port
    if _record_span_messages(mode):
        span_attributes["gen_ai.input.messages"] = [
            {"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in messages
        ]
    return span_attributes


def _consume_chat_stream(run):
    """Consume the chat stream, mutating run state. Raises SDK failures."""
    stream = run.client.chat(
        model=run.request_model,
        messages=run.messages,
        tools=run.tools,
        stream=True,
        options=run.request_options,
    )
    for chunk in stream:
        if getattr(chunk, "model", None):
            run.stream_model = chunk.model
        message = getattr(chunk, "message", None)
        if _chunk_has_output(message):
            run.chunk_times.append(perf_counter())
            chunk_metric_attributes = {
                "gen_ai.operation.name": "chat",
                "gen_ai.provider.name": "ollama",
                "gen_ai.request.model": run.request_model,
            }
            if run.host:
                chunk_metric_attributes["server.address"] = run.host
            if run.port is not None:
                chunk_metric_attributes["server.port"] = run.port
            if run.stream_model:
                chunk_metric_attributes["gen_ai.response.model"] = run.stream_model
            if len(run.chunk_times) == 1:
                run.span.set_attribute("gen_ai.response.time_to_first_chunk", run.chunk_times[0] - run.started_at)
                _time_to_first_chunk.record(run.chunk_times[0] - run.started_at, chunk_metric_attributes)
            else:
                _time_per_output_chunk.record(run.chunk_times[-1] - run.chunk_times[-2], chunk_metric_attributes)
            if message.content:
                run.content_parts.append(message.content)
            thinking = getattr(message, "thinking", None)
            if thinking:
                run.thinking_parts.append(thinking)
            for call in message.tool_calls or []:
                run.output_tool_calls.append(
                    {
                        "type": "tool_call",
                        "name": call.function.name,
                        "arguments": call.function.arguments,
                    }
                )
            if run.caller_close_after and len(run.chunk_times) >= run.caller_close_after:
                run.caller_closed = True
                stream.close()
                break
        if chunk.done:
            run.final_chunk = chunk


def _handle_streaming_error(run, exc):
    """Record error telemetry for a failed stream."""
    elapsed = perf_counter() - run.started_at
    error_type = type(exc).__name__
    exception_type = f"{type(exc).__module__}.{type(exc).__qualname__}"
    run.span.set_attribute("error.type", error_type)
    run.span.set_attribute("gen_ai.response.finish_reasons", ["error"])
    if run.stream_model:
        run.span.set_attribute("gen_ai.response.model", run.stream_model)
    if run.chunk_times:
        run.span.set_attribute("gen_ai.response.time_to_first_chunk", run.chunk_times[0] - run.started_at)
    run.span.set_status(StatusCode.ERROR, str(exc))
    metric_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "ollama",
        "gen_ai.request.model": run.request_model,
        "error.type": error_type,
    }
    if run.host:
        metric_attributes["server.address"] = run.host
    if run.port is not None:
        metric_attributes["server.port"] = run.port
    if run.stream_model:
        metric_attributes["gen_ai.response.model"] = run.stream_model
    load_ns = run.final_chunk.load_duration if run.final_chunk is not None else None
    _record_inference_timing(elapsed, metric_attributes, load_ns)
    _record_operation_tokens(0, 0, metric_attributes)
    partial_parts = []
    partial_content = "".join(run.content_parts)
    if partial_content:
        partial_parts.append({"type": "text", "content": partial_content})
    partial_reasoning = "".join(run.thinking_parts)
    if partial_reasoning:
        partial_parts.append({"type": "reasoning", "content": partial_reasoning})
    partial_parts.extend(run.output_tool_calls)
    if _record_span_messages(run.mode) and partial_parts:
        run.span.set_attribute("gen_ai.output.messages", [{"role": "assistant", "parts": partial_parts}])
    exception_event_attributes = {
        "exception.type": exception_type,
        "exception.message": str(exc),
        "exception.stacktrace": traceback.format_exc(),
    }
    if _record_span_messages(run.mode) and _record_event_messages(run.mode) and partial_parts:
        exception_event_attributes["gen_ai.output.messages"] = [
            {"role": "assistant", "parts": partial_parts}
        ]
    reference_event_logger().emit(
        event_name="gen_ai.client.inference.exception",
        severity_number=SeverityNumber.WARN,
        body="Inference operation failed",
        attributes=exception_event_attributes,
    )


def _build_streaming_event_attributes(run, output_parts, first_chunk_at, finish_reasons):
    """Build the operation details event attributes for a streaming chat."""
    event_attrs = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "ollama",
        "gen_ai.request.model": run.request_model,
        "gen_ai.request.stream": True,
        "gen_ai.request.temperature": run.request_options["temperature"],
        "gen_ai.request.top_p": run.request_options["top_p"],
        "gen_ai.request.top_k": run.request_options["top_k"],
        "gen_ai.request.frequency_penalty": run.request_options["frequency_penalty"],
        "gen_ai.request.presence_penalty": run.request_options["presence_penalty"],
        "gen_ai.request.stop_sequences": run.request_options["stop"],
        "gen_ai.request.seed": run.request_options["seed"],
    }
    if run.tools and _record_event_messages(run.mode):
        event_attrs["gen_ai.tool.definitions"] = _WEATHER_TOOL_DEFINITIONS
    if _record_event_messages(run.mode):
        event_attrs["gen_ai.input.messages"] = [
            {"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in run.messages
        ]
        event_attrs["gen_ai.output.messages"] = [{"role": "assistant", "parts": output_parts}]
    if run.request_options["num_predict"] >= 0:
        event_attrs["gen_ai.request.max_tokens"] = run.request_options["num_predict"]
    if first_chunk_at is not None:
        event_attrs["gen_ai.response.time_to_first_chunk"] = first_chunk_at - run.started_at
    if run.response_model:
        event_attrs["gen_ai.response.model"] = run.response_model
    if run.premature_end:
        event_attrs["error.type"] = _PREMATURE_STREAM_CLOSE
    event_attrs["gen_ai.response.finish_reasons"] = finish_reasons
    if run.input_tokens is not None:
        event_attrs["gen_ai.usage.input_tokens"] = run.input_tokens
    if run.output_tokens is not None:
        event_attrs["gen_ai.usage.output_tokens"] = run.output_tokens
    if run.cache_transport is not None and run.cache_transport.cached_prompt_tokens:
        event_attrs["gen_ai.usage.cache_read.input_tokens"] = run.cache_transport.cached_prompt_tokens
    if run.host:
        event_attrs["server.address"] = run.host
    if run.port is not None:
        event_attrs["server.port"] = run.port
    return event_attrs


def _finalize_streaming_success(run):
    """Record success telemetry for a completed stream."""
    elapsed = perf_counter() - run.started_at
    first_chunk_at = run.chunk_times[0] if run.chunk_times else None
    if first_chunk_at is not None:
        run.span.set_attribute("gen_ai.response.time_to_first_chunk", first_chunk_at - run.started_at)
    if run.final_chunk is not None:
        if run.final_chunk.model:
            run.span.set_attribute("gen_ai.response.model", run.final_chunk.model)
            run.response_model = run.final_chunk.model
        if run.final_chunk.prompt_eval_count is not None:
            run.input_tokens = int(run.final_chunk.prompt_eval_count)
            run.span.set_attribute("gen_ai.usage.input_tokens", run.input_tokens)
        if run.final_chunk.eval_count is not None:
            run.output_tokens = int(run.final_chunk.eval_count)
            run.span.set_attribute("gen_ai.usage.output_tokens", run.output_tokens)
    if run.response_model is None and run.stream_model:
        run.response_model = run.stream_model
        run.span.set_attribute("gen_ai.response.model", run.stream_model)
    if run.cache_transport is not None and run.cache_transport.cached_prompt_tokens:
        run.span.set_attribute(
            "gen_ai.usage.cache_read.input_tokens", run.cache_transport.cached_prompt_tokens
        )
    if run.caller_closed:
        finish_reasons = ["interrupted"]
    else:
        run.premature_end = not (run.final_chunk is not None and run.final_chunk.done_reason)
        if run.premature_end:
            finish_reasons = ["error"]
            run.span.set_status(StatusCode.ERROR, "stream ended without a finish reason")
            run.span.set_attribute("error.type", _PREMATURE_STREAM_CLOSE)
        else:
            finish_reasons = [run.final_chunk.done_reason]
    run.span.set_attribute("gen_ai.response.finish_reasons", finish_reasons)

    metric_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "ollama",
        "gen_ai.request.model": run.request_model,
    }
    if run.response_model:
        metric_attributes["gen_ai.response.model"] = run.response_model
    if run.premature_end:
        metric_attributes["error.type"] = _PREMATURE_STREAM_CLOSE
    if run.host:
        metric_attributes["server.address"] = run.host
    if run.port is not None:
        metric_attributes["server.port"] = run.port
    load_ns = run.final_chunk.load_duration if run.final_chunk is not None else None
    _record_inference_timing(elapsed, metric_attributes, load_ns)
    _record_operation_tokens(run.input_tokens, run.output_tokens, metric_attributes)
    _record_token_counters(run.input_tokens, run.output_tokens, metric_attributes)
    if run.cache_transport is not None and run.cache_transport.cached_prompt_tokens:
        _cache_read_input_tokens.add(
            run.cache_transport.cached_prompt_tokens,
            {**metric_attributes, "gen_ai.token.modality": "unknown"},
        )

    content = "".join(run.content_parts)
    output_parts = []
    if content:
        output_parts.append({"type": "text", "content": content})
    reasoning = "".join(run.thinking_parts)
    if reasoning:
        output_parts.append({"type": "reasoning", "content": reasoning})
    output_parts.extend(run.output_tool_calls)
    if run.caller_close_after and not output_parts:
        raise RuntimeError("run_chat_streaming caller-close buffered no output parts before closing the stream")
    if _record_span_messages(run.mode):
        run.span.set_attribute("gen_ai.output.messages", [{"role": "assistant", "parts": output_parts}])
    event_attrs = _build_streaming_event_attributes(run, output_parts, first_chunk_at, finish_reasons)
    reference_event_logger().emit(
        event_name="gen_ai.client.inference.operation.details",
        severity_number=SeverityNumber.DEBUG,
        body="Inference operation details",
        attributes=event_attrs,
    )


def run_chat_streaming(
    client,
    base_url,
    *,
    expect_error=False,
    expect_premature_end=False,
    caller_close_after=0,
    tools=None,
    seed=44,
    capture_mode=None,
    mock_host=None,
    mock_port=None,
    cache_transport=None,
):
    """Scenario: streaming chat completion with reference implementation.

    Delegates to `_consume_chat_stream`, `_handle_streaming_error`, and
    `_finalize_streaming_success` via the `_StreamingChatRun` state object.
    See those helpers for the telemetry recording details.
    """
    if expect_error:
        label = "streaming failure (connection dropped mid-stream)"
    elif expect_premature_end:
        label = "streaming premature close (no final frame)"
    elif caller_close_after:
        label = "streaming caller close (interrupted)"
    elif tools:
        label = "streaming tool call"
    else:
        label = "streaming completion"
    print(f"  [chat] {label} (reference implementation)")
    mode = _capture_mode() if capture_mode is None else capture_mode
    request_model = "llama3.2"
    host, port = mock_server_host_port(base_url)
    if mock_host is not None:
        host = mock_host
    if mock_port is not None:
        port = mock_port
    request_options = {
        "num_predict": 100,
        "temperature": 0.5,
        "top_p": 0.9,
        "top_k": 40,
        "frequency_penalty": 1.0,
        "presence_penalty": 0.5,
        "stop": ["\n\n"],
        "seed": seed,
        "num_ctx": 2048,
    }
    messages = [
        {"role": "system", "content": "You are a helpful assistant."},
        {"role": "user", "content": "Say hello."},
    ]
    span_attributes = _build_streaming_span_attributes(
        request_model, request_options, host, port, tools, mode, messages
    )
    run = _StreamingChatRun(
        client=client,
        request_model=request_model,
        request_options=request_options,
        host=host,
        port=port,
        tools=tools,
        mode=mode,
        messages=messages,
        caller_close_after=caller_close_after,
        cache_transport=cache_transport,
    )
    failure = None
    with _reference_tracer.start_as_current_span(
        "chat llama3.2", kind=SpanKind.CLIENT, attributes=span_attributes
    ) as span:
        run.span = span
        run.started_at = perf_counter()
        try:
            _consume_chat_stream(run)
        except _SDK_FAILURES as exc:
            failure = exc
            _handle_streaming_error(run, exc)
        else:
            _finalize_streaming_success(run)

    if expect_premature_end and not run.premature_end:
        raise RuntimeError(
            "run_chat_streaming expected a premature stream end, but the stream reported a finish reason"
        )
    if caller_close_after and not run.caller_closed:
        raise RuntimeError("run_chat_streaming expected a caller-closed stream, but the stream ran to completion")
    if failure is not None:
        raise failure
    for part in run.output_tool_calls:
        print(f"    -> tool call: {part['name']}({part['arguments']})")
    if run.content_parts:
        print(f"    -> {''.join(run.content_parts)[:60]}")


def run_embed(client, base_url, *, expect_error=False):
    """Scenario: embedding generation with reference implementation.

    When `expect_error` is set the client points at an unreachable server, so
    the SDK call raises after the error attributes, the exception event, the
    duration, and the zero-valued input-token histogram have been recorded. The
    exception is re-raised once the span has closed, so the OTel SDK does not
    add exception attributes the GenAI registry does not define.
    """
    label = (
        "embeddings failure (unreachable server)" if expect_error else "embedding generation (reference implementation)"
    )
    print(f"  [embeddings] {label}")
    request_model = "nomic-embed-text"
    host, port = mock_server_host_port(base_url)
    # One options object handed to the SDK call; the ollama.request.* span
    # attributes read their values from it. The embeddings refinement records
    # num_ctx with the same condition as the inference refinement.
    request_options = {
        "num_ctx": 2048,
    }
    span_attributes = {
        "gen_ai.operation.name": "embeddings",
        "gen_ai.provider.name": "ollama",
        "gen_ai.request.model": request_model,
        "ollama.request.num_ctx": request_options["num_ctx"],
    }
    if host:
        span_attributes["server.address"] = host
    if port is not None:
        span_attributes["server.port"] = port
    input_text = "Hello, world!"
    input_token_count = 0
    dimension = 0
    failure = None
    with _reference_tracer.start_as_current_span(
        "embeddings nomic-embed-text", kind=SpanKind.CLIENT, attributes=span_attributes
    ) as span:
        started_at = perf_counter()
        try:
            resp = client.embed(model=request_model, input=input_text, options=request_options)
        except _SDK_FAILURES as exc:
            failure = exc
            elapsed = perf_counter() - started_at
            error_type = type(exc).__name__
            exception_type = f"{type(exc).__module__}.{type(exc).__qualname__}"
            span.set_attribute("error.type", error_type)
            span.set_status(StatusCode.ERROR, str(exc))
            metric_attributes = {
                "gen_ai.operation.name": "embeddings",
                "gen_ai.provider.name": "ollama",
                "gen_ai.request.model": request_model,
                "error.type": error_type,
            }
            if host:
                metric_attributes["server.address"] = host
            if port is not None:
                metric_attributes["server.port"] = port
            _embeddings_duration.record(elapsed, metric_attributes)
            if "resp" in locals() and resp is not None and resp.load_duration is not None:
                _load_duration.record(resp.load_duration / 1e9, _load_duration_attributes(metric_attributes))
            # The input-token histogram is recorded for every operation, so
            # a failure records zero tokens.
            _embeddings_input_tokens.record(0, metric_attributes)
            reference_event_logger().emit(
                event_name="gen_ai.client.embeddings.exception",
                severity_number=SeverityNumber.WARN,
                body="Embeddings operation failed",
                attributes={
                    "exception.type": exception_type,
                    "exception.message": str(exc),
                    "exception.stacktrace": traceback.format_exc(),
                },
            )
        else:
            elapsed = perf_counter() - started_at
            metric_attributes = {
                "gen_ai.operation.name": "embeddings",
                "gen_ai.provider.name": "ollama",
                "gen_ai.request.model": request_model,
            }
            if resp.model:
                metric_attributes["gen_ai.response.model"] = resp.model
                span.set_attribute("gen_ai.response.model", resp.model)
            if host:
                metric_attributes["server.address"] = host
            if port is not None:
                metric_attributes["server.port"] = port
            if resp.embeddings:
                dimension = len(resp.embeddings[0])
                span.set_attribute("gen_ai.embeddings.dimension.count", dimension)
            if resp.prompt_eval_count is not None:
                input_token_count = int(resp.prompt_eval_count)
                span.set_attribute("gen_ai.usage.input_tokens", input_token_count)
            _embeddings_duration.record(elapsed, metric_attributes)
            if "resp" in locals() and resp is not None and resp.load_duration is not None:
                _load_duration.record(resp.load_duration / 1e9, _load_duration_attributes(metric_attributes))
            _embeddings_input_tokens.record(input_token_count, metric_attributes)

    if failure is not None:
        raise failure
    print(f"    -> embedding dim: {dimension}")


def run_text_completion(client=None, base_url=None, *, expect_error=False):
    """Scenario: text completion with reference implementation.

    The Ollama SDK exposes `client.generate` for the `/api/generate` endpoint,
    which maps to a `gen_ai.client.inference` span with
    `gen_ai.operation.name = "text_completion"`. The shared conformance mock
    server implements `/api/chat` and `/api/embed` only, so this scenario
    serves a canned `/api/generate` response from an in-process HTTP server
    and makes a real SDK call against it. The endpoint supplies no message
    roles, so the recorded messages carry parts only, per the message role
    guidance that instrumentations do not invent roles.

    When `expect_error` is set the client points at an unreachable server, so
    the SDK call raises after the error attributes, the exception event, the
    duration, and the zero-valued token histograms have been recorded; the
    failed span also carries `gen_ai.response.finish_reasons = ["error"]`,
    per the finish-reason guidance for operations that fail before any
    generation exists. The exception is re-raised once the span has closed,
    mirroring the chat failure path.
    """
    print("  [generate] text completion (reference implementation, local /api/generate mock)")
    mode = _capture_mode()
    local_server = None
    if client is None or base_url is None:
        local_server = ThreadingHTTPServer(("127.0.0.1", 0), _GenerateMockHandler)
        port = local_server.server_address[1]
        server_thread = threading.Thread(target=local_server.serve_forever, daemon=True)
        server_thread.start()
        base_url = f"http://127.0.0.1:{port}"
        client = ollama.Client(host=base_url)
    # The server address and port are read from the base URL the client
    # actually uses, so the failure-path run against the unreachable server
    # records its own endpoint.
    parsed_base_url = urlsplit(base_url)
    server_host = parsed_base_url.hostname or "127.0.0.1"
    server_port = parsed_base_url.port
    try:
        request_model = "llama3.2"
        request_options = {
            "num_ctx": 2048,
        }
        prompt = "Say hello."
        span_attributes = {
            "gen_ai.operation.name": "text_completion",
            "gen_ai.provider.name": "ollama",
            "gen_ai.request.model": request_model,
            "ollama.request.num_ctx": request_options["num_ctx"],
            "server.address": server_host,
            "server.port": server_port,
        }
        # Message content is recorded on the span when the SPAN_ONLY or
        # SPAN_AND_EVENT capture mode is enabled, per the content capture
        # configuration section of docs/gen-ai/gen-ai-spans.md.
        if _record_span_messages(mode):
            span_attributes["gen_ai.input.messages"] = [
                # /api/generate supplies no message roles, so the
                # recorded messages carry parts only.
                {"parts": [{"type": "text", "content": prompt}]}
            ]
        input_tokens = None
        output_tokens = None
        response_model = None
        content = None
        failure = None
        with _reference_tracer.start_as_current_span(
            "text_completion llama3.2", kind=SpanKind.CLIENT, attributes=span_attributes
        ) as span:
            started_at = perf_counter()
            try:
                resp = client.generate(model=request_model, prompt=prompt, options=request_options)
            except _SDK_FAILURES as exc:
                failure = exc
                elapsed = perf_counter() - started_at
                error_type = type(exc).__name__
                exception_type = f"{type(exc).__module__}.{type(exc).__qualname__}"
                span.set_attribute("error.type", error_type)
                # The operation ended before any generation existed, so the
                # finish-reason guidance requires an "error" entry.
                span.set_attribute("gen_ai.response.finish_reasons", ["error"])
                span.set_status(StatusCode.ERROR, str(exc))
                metric_attributes = {
                    "gen_ai.operation.name": "text_completion",
                    "gen_ai.provider.name": "ollama",
                    "gen_ai.request.model": request_model,
                    "error.type": error_type,
                }
                metric_attributes["server.address"] = server_host
                metric_attributes["server.port"] = server_port
                _inference_duration.record(elapsed, metric_attributes)
                if "resp" in locals() and resp is not None and resp.load_duration is not None:
                    _load_duration.record(resp.load_duration / 1e9, _load_duration_attributes(metric_attributes))
                # The per-operation histograms are recorded for every
                # operation, so a failure records zero tokens.
                _operation_input_tokens.record(0, metric_attributes)
                _operation_output_tokens.record(0, metric_attributes)
                reference_event_logger().emit(
                    event_name="gen_ai.client.inference.exception",
                    severity_number=SeverityNumber.WARN,
                    body="Inference operation failed",
                    attributes={
                        "exception.type": exception_type,
                        "exception.message": str(exc),
                        "exception.stacktrace": traceback.format_exc(),
                    },
                )
            else:
                elapsed = perf_counter() - started_at
                if resp.model:
                    span.set_attribute("gen_ai.response.model", resp.model)
                    response_model = resp.model
                # A finish reason is expected for every generation; the registry
                # fallback reports "error" when the response omits it.
                span.set_attribute(
                    "gen_ai.response.finish_reasons", [resp.done_reason] if resp.done_reason else ["error"]
                )
                if resp.prompt_eval_count is not None:
                    input_tokens = int(resp.prompt_eval_count)
                    span.set_attribute("gen_ai.usage.input_tokens", input_tokens)
                if resp.eval_count is not None:
                    output_tokens = int(resp.eval_count)
                    span.set_attribute("gen_ai.usage.output_tokens", output_tokens)

                metric_attributes = {
                    "gen_ai.operation.name": "text_completion",
                    "gen_ai.provider.name": "ollama",
                    "gen_ai.request.model": request_model,
                }
                if response_model:
                    metric_attributes["gen_ai.response.model"] = response_model
                metric_attributes["server.address"] = server_host
                metric_attributes["server.port"] = server_port
                _inference_duration.record(elapsed, metric_attributes)
                if "resp" in locals() and resp is not None and resp.load_duration is not None:
                    _load_duration.record(resp.load_duration / 1e9, _load_duration_attributes(metric_attributes))
                _operation_input_tokens.record(input_tokens if input_tokens is not None else 0, metric_attributes)
                _operation_output_tokens.record(output_tokens if output_tokens is not None else 0, metric_attributes)
                if input_tokens:
                    _input_tokens.add(input_tokens, {**metric_attributes, "gen_ai.token.modality": "unknown"})
                if output_tokens:
                    _output_tokens.add(output_tokens, {**metric_attributes, "gen_ai.token.modality": "unknown"})

                content = resp.response
                if _record_span_messages(mode):
                    span.set_attribute(
                        "gen_ai.output.messages",
                        [{"parts": [{"type": "text", "content": content}]}],
                    )
                event_attrs = {
                    "gen_ai.operation.name": "text_completion",
                    "gen_ai.provider.name": "ollama",
                    "gen_ai.request.model": request_model,
                    "gen_ai.response.finish_reasons": [resp.done_reason] if resp.done_reason else ["error"],
                }
                if _record_event_messages(mode):
                    event_attrs["gen_ai.input.messages"] = [{"parts": [{"type": "text", "content": prompt}]}]
                    event_attrs["gen_ai.output.messages"] = [
                        {
                            "parts": [{"type": "text", "content": content}],
                        }
                    ]
                if resp.model:
                    event_attrs["gen_ai.response.model"] = resp.model
                if input_tokens is not None:
                    event_attrs["gen_ai.usage.input_tokens"] = input_tokens
                if output_tokens is not None:
                    event_attrs["gen_ai.usage.output_tokens"] = output_tokens
                event_attrs["server.address"] = server_host
                event_attrs["server.port"] = server_port
                reference_event_logger().emit(
                    event_name="gen_ai.client.inference.operation.details",
                    severity_number=SeverityNumber.DEBUG,
                    body="Inference operation details",
                    attributes=event_attrs,
                )
    finally:
        if local_server is not None:
            local_server.shutdown()
            local_server.server_close()
    if failure is not None:
        raise failure
    if content:
        print(f"    -> {content[:60]}")


def run_chat_cached_prompt(seed=50):
    """Scenario: chat completion with a cached prompt-token demonstration.

    The Ollama server reports the number of prompt tokens served from the
    prompt cache as prompt_eval_cached_count, a subset of prompt_eval_count,
    which maps to gen_ai.usage.cache_read.input_tokens. ollama-python drops
    the field when parsing the response (ollama/ollama-python#773), so the
    scenario-local mock returns a non-zero cached count and the capture
    transport reads it from the raw response, as an instrumentation with raw
    API access would. Once an SDK release exposes the field, the transport is
    removed and the value is read from the parsed response.

    The cached count is also recorded on the
    gen_ai.client.inference.usage.cache_read.input_tokens counter, a subset
    of the usage input-token counter, per the generic token metrics.
    """
    print("  [chat] cached prompt tokens (local /api/chat mock, raw-response capture)")
    mode = _capture_mode()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _CachedPromptChatMockHandler)
    port = server.server_address[1]
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    try:
        base_url = f"http://127.0.0.1:{port}"
        # The SDK forwards keyword arguments to its httpx client, so the
        # capture transport is injected through the supported transport
        # argument.
        transport = _CacheReadCaptureTransport(httpx.HTTPTransport())
        client = ollama.Client(host=base_url, transport=transport)
        request_model = "llama3.2"
        # The same request options as the other chats, so the span carries the
        # Ollama refinement attributes asserted once for all successful chats.
        request_options = {
            "seed": seed,
            "num_ctx": 2048,
        }
        messages = [{"role": "user", "content": "Say hello."}]
        span_attributes = {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "ollama",
            "gen_ai.request.model": request_model,
            "gen_ai.request.seed": request_options["seed"],
            "ollama.request.num_ctx": request_options["num_ctx"],
            "server.address": "127.0.0.1",
            "server.port": port,
        }
        # Message content is recorded on the span when the SPAN_ONLY or
        # SPAN_AND_EVENT capture mode is enabled, per the content capture
        # configuration section of docs/gen-ai/gen-ai-spans.md.
        if _record_span_messages(mode):
            span_attributes["gen_ai.input.messages"] = [
                {"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in messages
            ]
        input_tokens = None
        output_tokens = None
        response_model = None
        content = None
        with _reference_tracer.start_as_current_span(
            "chat llama3.2", kind=SpanKind.CLIENT, attributes=span_attributes
        ) as span:
            started_at = perf_counter()
            resp = client.chat(model=request_model, messages=messages, stream=False, options=request_options)
            elapsed = perf_counter() - started_at
            if resp.model:
                span.set_attribute("gen_ai.response.model", resp.model)
                response_model = resp.model
            # A finish reason is expected for every generation; the registry
            # fallback reports "error" when the response omits it.
            span.set_attribute("gen_ai.response.finish_reasons", [resp.done_reason] if resp.done_reason else ["error"])
            if resp.prompt_eval_count is not None:
                input_tokens = int(resp.prompt_eval_count)
                span.set_attribute("gen_ai.usage.input_tokens", input_tokens)
            if resp.eval_count is not None:
                output_tokens = int(resp.eval_count)
                span.set_attribute("gen_ai.usage.output_tokens", output_tokens)
            # The cached count is a subset of the prompt evaluation count, and
            # the SDK drops the field, so the value comes from the raw-response
            # capture and is only recorded when the server reports a non-zero
            # value, per the requirement level of the generic attribute.
            if transport.cached_prompt_tokens:
                span.set_attribute("gen_ai.usage.cache_read.input_tokens", transport.cached_prompt_tokens)

            metric_attributes = {
                "gen_ai.operation.name": "chat",
                "gen_ai.provider.name": "ollama",
                "gen_ai.request.model": request_model,
            }
            if response_model:
                metric_attributes["gen_ai.response.model"] = response_model
            metric_attributes["server.address"] = "127.0.0.1"
            metric_attributes["server.port"] = port
            _inference_duration.record(elapsed, metric_attributes)
            if "resp" in locals() and resp is not None and resp.load_duration is not None:
                _load_duration.record(resp.load_duration / 1e9, _load_duration_attributes(metric_attributes))
            _operation_input_tokens.record(input_tokens if input_tokens is not None else 0, metric_attributes)
            _operation_output_tokens.record(output_tokens if output_tokens is not None else 0, metric_attributes)
            # Ollama reports no per-modality token breakdown, so every counter
            # point goes to the unknown modality, and the usage counters are
            # only incremented for known positive counts.
            if input_tokens:
                _input_tokens.add(input_tokens, {**metric_attributes, "gen_ai.token.modality": "unknown"})
            if output_tokens:
                _output_tokens.add(output_tokens, {**metric_attributes, "gen_ai.token.modality": "unknown"})

            # The cached count is a subset of the input usage, so it is also
            # counted by the cache-read usage counter, next to the total.
            if transport.cached_prompt_tokens:
                _cache_read_input_tokens.add(
                    transport.cached_prompt_tokens, {**metric_attributes, "gen_ai.token.modality": "unknown"}
                )

            content = resp.message.content
            if _record_span_messages(mode):
                span.set_attribute(
                    "gen_ai.output.messages",
                    [{"role": "assistant", "parts": [{"type": "text", "content": content}]}],
                )
            event_attrs = {
                "gen_ai.operation.name": "chat",
                "gen_ai.provider.name": "ollama",
                "gen_ai.request.model": request_model,
                "gen_ai.request.seed": request_options["seed"],
            }
            if _record_event_messages(mode):
                event_attrs["gen_ai.input.messages"] = [
                    {"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in messages
                ]
                event_attrs["gen_ai.output.messages"] = [
                    {
                        "role": "assistant",
                        "parts": [{"type": "text", "content": content}],
                    }
                ]
            if resp.model:
                event_attrs["gen_ai.response.model"] = resp.model
            event_attrs["gen_ai.response.finish_reasons"] = [resp.done_reason] if resp.done_reason else ["error"]
            if input_tokens is not None:
                event_attrs["gen_ai.usage.input_tokens"] = input_tokens
            if output_tokens is not None:
                event_attrs["gen_ai.usage.output_tokens"] = output_tokens
            if transport.cached_prompt_tokens:
                event_attrs["gen_ai.usage.cache_read.input_tokens"] = transport.cached_prompt_tokens
            event_attrs["server.address"] = "127.0.0.1"
            event_attrs["server.port"] = port
            reference_event_logger().emit(
                event_name="gen_ai.client.inference.operation.details",
                severity_number=SeverityNumber.DEBUG,
                body="Inference operation details",
                attributes=event_attrs,
            )
    finally:
        server.shutdown()
        server.server_close()
    if content:
        print(f"    -> {content[:60]}")


def run_chat_streaming_cached_prompt(seed=57):
    """Scenario: streaming chat completion with cached prompt tokens.

    The request is made with `stream=True` against a scenario-local /api/chat
    mock whose final chunk carries `prompt_eval_cached_count`. The SDK drops
    the field (ollama/ollama-python#773), so the `_CacheReadCaptureTransport`
    wraps the response `iter_lines` method to capture the value from the
    final chunk as it arrives, without buffering the stream. The captured
    count is recorded as `gen_ai.usage.cache_read.input_tokens` on the span,
    the operation details event, and the cache-read usage counter, a subset
    of the usage input-token counter.
    """
    print("  [chat] streaming cached prompt tokens (local /api/chat mock, iter_lines capture)")
    server = ThreadingHTTPServer(("127.0.0.1", 0), _StreamingCachedPromptMockHandler)
    port = server.server_address[1]
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    try:
        base_url = f"http://127.0.0.1:{port}"
        transport = _CacheReadCaptureTransport(httpx.HTTPTransport())
        client = ollama.Client(host=base_url, transport=transport)
        run_chat_streaming(
            client,
            base_url,
            seed=seed,
            mock_host="127.0.0.1",
            mock_port=port,
            cache_transport=transport,
        )
        if transport.cached_prompt_tokens != 23:
            raise RuntimeError(
                f"Expected cached_prompt_tokens=23, got {transport.cached_prompt_tokens}"
            )
        print(f"    -> cached prompt tokens captured: {transport.cached_prompt_tokens}")
    finally:
        server.shutdown()
        server.server_close()


def run_chat_streaming_tools(seed=48, capture_mode="SPAN_AND_EVENT"):
    """Scenario: streaming chat completion offering a tool.

    The request offers the weather tool through the SDK `tools` argument
    against a scenario-local /api/chat mock that answers with reasoning
    followed by a tool call, so the first chunk with output carries the
    reasoning payload and the stream also exercises the reasoning capture:
    the chunk arrival times, and with them time_to_first_chunk, are driven
    by the reasoning chunk, per the chunk definition. The default run uses
    the SPAN_AND_EVENT capture mode, so the offered tool definitions are
    also recorded on the span; a second run with the default EVENT_ONLY
    mode asserts the span stays free of them, per the content capture
    configuration.
    """
    server = ThreadingHTTPServer(("127.0.0.1", 0), _StreamingToolsMockHandler)
    port = server.server_address[1]
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    try:
        base_url = f"http://127.0.0.1:{port}"
        client = ollama.Client(host=base_url)
        run_chat_streaming(
            client,
            base_url,
            tools=_WEATHER_TOOLS,
            seed=seed,
            capture_mode=capture_mode,
            mock_host="127.0.0.1",
            mock_port=port,
        )
    finally:
        server.shutdown()
        server.server_close()


def run_chat_streaming_premature_close():
    """Scenario: streaming chat completion whose stream ends without its final frame.

    A scenario-local /api/chat mock delivers output chunks and ends the HTTP
    response cleanly without the final done chunk, so the SDK finishes
    iteration without raising: no exception path runs, but the generation
    ended unexpectedly, so per the finish-reason guidance the finish reason
    falls back to "error", and since the operation ended in an error the span
    status is set to ERROR and error.type records the documented
    premature-close identifier on the span, the duration and per-operation
    token histograms, and the operation details event. The run fails if the
    stream reports a finish reason.
    """
    server = ThreadingHTTPServer(("127.0.0.1", 0), _PrematureCloseMockHandler)
    port = server.server_address[1]
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    try:
        base_url = f"http://127.0.0.1:{port}"
        client = ollama.Client(host=base_url)
        run_chat_streaming(
            client,
            base_url,
            expect_premature_end=True,
            seed=53,
            mock_host="127.0.0.1",
            mock_port=port,
        )
    finally:
        server.shutdown()
        server.server_close()


def run_chat_response_error():
    """Scenario: chat completion whose server rejects the request with an HTTP error status.

    A scenario-local /api/chat mock responds with HTTP 500, so the SDK raises
    ollama.ResponseError: the failure path records the canonical exception
    type name on error.type, the "error" finish reason, the ERROR span
    status, the duration and zero-valued token histograms, and the exception
    event, and re-raises. The run fails unless ollama.ResponseError is the
    exception the SDK raised.
    """
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ErrorResponseMockHandler)
    port = server.server_address[1]
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    try:
        base_url = f"http://127.0.0.1:{port}"
        client = ollama.Client(host=base_url)
        try:
            run_chat(client, base_url, expect_error=True, seed=54, label="chat failure (HTTP 500 response error)")
        except _SDK_FAILURES as exc:
            if not isinstance(exc, ollama.ResponseError):
                raise RuntimeError(
                    f"run_chat_response_error expected ollama.ResponseError, got {type(exc).__name__}"
                ) from exc
            print("    -> failed as expected (ResponseError)")
        else:
            raise RuntimeError("run_chat_response_error unexpectedly succeeded against the 500 mock")
    finally:
        server.shutdown()
        server.server_close()


def run_chat_streaming_failure():
    """Scenario: streaming chat completion that fails mid-stream.

    A scenario-local /api/chat mock serves the first chunk of the stream and
    then drops the connection, so the SDK raises a transport error after a
    chunk arrived: the failed span preserves gen_ai.response.time_to_first_chunk,
    the model and the partial output delivered before the failure, the
    finish reason falls back to "error", and the streaming chunk histograms
    are still recorded from the chunk that arrived, per their requirements.
    The run uses the SPAN_AND_EVENT capture mode, so the partial output is
    recorded on the span and, since the exception event may only copy
    attributes captured on the span, also carried by the exception event.
    The run fails if the call does not raise.
    """
    server = ThreadingHTTPServer(("127.0.0.1", 0), _StreamingFailureMockHandler)
    port = server.server_address[1]
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    try:
        base_url = f"http://127.0.0.1:{port}"
        client = ollama.Client(host=base_url)
        try:
            run_chat_streaming(
                client,
                base_url,
                expect_error=True,
                seed=49,
                capture_mode="SPAN_AND_EVENT",
                mock_host="127.0.0.1",
                mock_port=port,
            )
        except _SDK_FAILURES as exc:
            print(f"    -> failed as expected ({type(exc).__name__})")
        else:
            raise RuntimeError("run_chat_streaming unexpectedly succeeded against the mid-stream failure mock")
    finally:
        server.shutdown()
        server.server_close()


def main():
    print("=== Reference Implementation: Ollama ===")

    metric_reader = InMemoryMetricReader()
    tp, lp, mp = setup_otel(metric_views=_metric_views(), metric_readers=(metric_reader,))
    # NO instrument() call - reference implementation only

    client = ollama.Client(host=MOCK_BASE_URL)

    run_chat(client, MOCK_BASE_URL)
    # The tool-call scenarios run in both directions of the content capture
    # configuration: SPAN_AND_EVENT records the definitions on the span (and
    # on the event), while the default EVENT_ONLY runs prove the span stays
    # free of them while the operation details events carry them.
    run_chat_with_tools(client, MOCK_BASE_URL, capture_mode="SPAN_AND_EVENT")
    run_chat_with_tools(client, MOCK_BASE_URL, seed=51)
    run_chat_formatted(client, MOCK_BASE_URL)
    run_chat_streaming(client, MOCK_BASE_URL)
    # The span content capture modes are exercised with explicit per-call
    # overrides: SPAN_ONLY records the messages on the span only, and
    # SPAN_AND_EVENT on both the span and the operation details event; the
    # mid-stream failure run below also uses SPAN_AND_EVENT, so its partial
    # output is captured on the span and copied to the exception event.
    run_chat(client, MOCK_BASE_URL, capture_mode="SPAN_ONLY", seed=46)
    run_chat(client, MOCK_BASE_URL, capture_mode="SPAN_AND_EVENT", seed=47)
    run_embed(client, MOCK_BASE_URL)
    run_text_completion()
    run_chat_cached_prompt()
    run_chat_streaming_cached_prompt()
    run_chat_streaming_tools()
    run_chat_streaming_tools(seed=52, capture_mode=None)
    run_chat_streaming_failure()
    # The premature-close run covers the no-exception end of the streaming
    # failure spectrum: the mock ends the HTTP response cleanly without the
    # final done chunk, so the finish reason falls back to "error" and the
    # span is marked ERROR with error.type, without any exception path.
    run_chat_streaming_premature_close()
    # The caller-close run covers the interrupted end of the streaming
    # spectrum: the caller stops consuming the stream after the first chunk
    # with output, so per the finish-reason guidance the generation ends in
    # the "interrupted" state without being marked as a failure.
    run_chat_streaming(client, MOCK_BASE_URL, caller_close_after=1, seed=55)
    # The response-error run covers the HTTP error status of the failure
    # spectrum: the scenario-local mock rejects the request with a 500, so
    # the SDK raises ollama.ResponseError and error.type records its
    # canonical exception type name.
    run_chat_response_error()
    # The negative-num_predict run covers the sentinel rule: Ollama uses
    # negative num_predict values as sentinels (-1 requests unlimited
    # generation), so gen_ai.request.max_tokens stays unset on the span and
    # the operation details event while the other request options are still
    # recorded.
    run_chat(client, MOCK_BASE_URL, num_predict=-1, seed=56, label="chat completion with negative num_predict sentinel")

    # The failure paths point the SDK at a server that accepts no
    # connections: error spans, exception events, and zero-valued metrics are
    # recorded and the SDK exception is re-raised; text completion exercises
    # the same path.
    failing_client = ollama.Client(host=UNREACHABLE_BASE_URL)
    for operation in (run_chat, run_embed, run_text_completion):
        _require_failure(operation, failing_client, UNREACHABLE_BASE_URL)

    # Verify the load_duration metric: the mock server returns
    # load_duration=100000000 ns (0.1 s), and the scenario records the
    # converted value in seconds. Assert the metric was recorded for all
    # three operations (chat, embeddings, text_completion) with the expected
    # value and attributes, and that error.type is absent.
    metrics_data = metric_reader.get_metrics_data()
    load_duration_points = []
    if metrics_data is not None:
        for resource in metrics_data.resource_metrics:
            for scope in resource.scope_metrics:
                for metric in scope.metrics:
                    if metric.name == "ollama.client.model.load.duration":
                        load_duration_points.extend(metric.data.data_points)
    assert load_duration_points, "load_duration metric was not recorded"

    total_count = sum(point.count for point in load_duration_points)

    # Group data points by operation name and verify all three operations
    # are represented.
    operations_seen = set()
    for point in load_duration_points:
        attrs = point.attributes
        op_name = attrs.get("gen_ai.operation.name")
        assert op_name is not None, f"Missing gen_ai.operation.name in {attrs}"
        operations_seen.add(op_name)

        assert point.count >= 1, f"Expected at least 1 sample for {op_name}, got {point.count}"
        # Each mock response returns 100000000 ns = 0.1 s
        expected_sum = point.count * 0.1
        assert math.isclose(point.sum, expected_sum, abs_tol=1e-9), f"Expected sum~={expected_sum}, got {point.sum}"
        assert attrs.get("gen_ai.provider.name") == "ollama", (
            f"Expected provider.name=ollama, got {attrs.get('gen_ai.provider.name')}"
        )
        assert "error.type" not in attrs, f"error.type should not be on load_duration metric: {attrs}"

    expected_operations = {"chat", "embeddings", "text_completion"}
    assert expected_operations.issubset(operations_seen), (
        f"Expected operations {expected_operations}, got {operations_seen}"
    )

    # Ensure streaming operations contribute: if all streaming load_duration
    # recordings were removed, the total count would drop below this minimum.
    assert total_count >= 13, f"Expected at least 13 load_duration recordings (including streaming), got {total_count}"
    print(
        f"load_duration metric verified: {len(load_duration_points)} data point(s) across operations {sorted(operations_seen)}"
    )

    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()
