"""Reference implementation for Azure OpenAI."""

import os
import time
from unittest.mock import patch

from opentelemetry._logs import SeverityNumber
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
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

_reference_tracer = reference_tracer()
_reference_meter = reference_meter()

_DURATION_BUCKET_BOUNDARIES = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60)
_embeddings_duration = _reference_meter.create_histogram(
    "gen_ai.client.embeddings.duration",
    unit="s",
    description="GenAI client embeddings operation duration.",
    explicit_bucket_boundaries_advisory=_DURATION_BUCKET_BOUNDARIES,
)
_inference_duration = _reference_meter.create_histogram(
    "gen_ai.client.inference.duration",
    unit="s",
    description="GenAI client inference operation duration.",
    explicit_bucket_boundaries_advisory=_DURATION_BUCKET_BOUNDARIES,
)

_TOKEN_BUCKET_BOUNDARIES = (1, 4, 16, 64, 256, 1024, 4096, 16384, 65536, 262144, 1048576, 4194304, 16777216, 67108864)
_embeddings_input_tokens = _reference_meter.create_histogram(
    "gen_ai.client.embeddings.operation.input_tokens",
    unit="{token}",
    description="The number of input tokens used per embeddings operation.",
    explicit_bucket_boundaries_advisory=_TOKEN_BUCKET_BOUNDARIES,
)

_operation_input_tokens = _reference_meter.create_histogram(
    "gen_ai.client.inference.operation.input_tokens",
    unit="{token}",
    description="The number of input (prompt) tokens used per inference operation.",
    explicit_bucket_boundaries_advisory=_TOKEN_BUCKET_BOUNDARIES,
)
_operation_output_tokens = _reference_meter.create_histogram(
    "gen_ai.client.inference.operation.output_tokens",
    unit="{token}",
    description="The number of output (completion) tokens used per inference operation.",
    explicit_bucket_boundaries_advisory=_TOKEN_BUCKET_BOUNDARIES,
)


def run_chat_reference(client):
    """Scenario: basic chat completion with reference implementation."""
    print("  [chat] basic chat completion (reference implementation)")
    request_model = "gpt-4o-mini"
    host, port = mock_server_host_port(MOCK_BASE_URL)
    span_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "azure.ai.openai",
        "gen_ai.request.model": request_model,
    }
    if host:
        span_attributes["server.address"] = host
    if port is not None:
        span_attributes["server.port"] = port
    metric_attributes = dict(span_attributes)
    input_token_count = 0
    output_token_count = 0
    messages = [{"role": "user", "content": "Say hello."}]
    start_time = time.time_ns()
    start = time.perf_counter_ns()
    with _reference_tracer.start_as_current_span(
        "chat gpt-4o-mini",
        kind=SpanKind.CLIENT,
        attributes=span_attributes,
        start_time=start_time,
        record_exception=False,
        end_on_exit=False,
    ) as span:
        try:
            try:
                resp = client.chat.completions.create(model=request_model, messages=messages)
            finally:
                # Stop timing before processing the response or recording the error.
                elapsed = time.perf_counter_ns() - start
            span.set_attribute("gen_ai.response.model", resp.model)
            metric_attributes["gen_ai.response.model"] = resp.model
            if resp.service_tier is not None:
                span.set_attribute("gen_ai.response.service_tier", resp.service_tier)
                metric_attributes["gen_ai.response.service_tier"] = resp.service_tier
            span.set_attribute("gen_ai.response.id", resp.id)
            span.set_attribute("gen_ai.response.finish_reasons", [c.finish_reason for c in resp.choices])
            if resp.usage:
                span.set_attribute("gen_ai.usage.input_tokens", resp.usage.prompt_tokens)
                span.set_attribute("gen_ai.usage.output_tokens", resp.usage.completion_tokens)
                if resp.usage.prompt_tokens is not None:
                    input_token_count = resp.usage.prompt_tokens
                if resp.usage.completion_tokens is not None:
                    output_token_count = resp.usage.completion_tokens
        except Exception as e:
            span.set_status(StatusCode.ERROR, str(e))
            span.set_attribute("error.type", type(e).__qualname__)
            metric_attributes["error.type"] = type(e).__qualname__
            raise
        finally:
            span.end(end_time=start_time + elapsed)
            _inference_duration.record(elapsed / 1_000_000_000, metric_attributes)
            _operation_input_tokens.record(input_token_count, metric_attributes)
            _operation_output_tokens.record(output_token_count, metric_attributes)
    print(f"    -> {resp.choices[0].message.content[:60]}")


def run_embeddings_reference(client):
    """Scenario: embedding generation with reference implementation."""
    print("  [embeddings] embedding generation (reference implementation)")
    request_model = "text-embedding-3-small"
    request_encoding_format = "float"
    host, port = mock_server_host_port(MOCK_BASE_URL)
    span_attributes_2 = {
        "gen_ai.operation.name": "embeddings",
        "gen_ai.provider.name": "azure.ai.openai",
        "gen_ai.request.model": request_model,
    }
    if host:
        span_attributes_2["server.address"] = host
    if port is not None:
        span_attributes_2["server.port"] = port
    start_time = time.perf_counter()
    metric_attributes = dict(span_attributes_2)
    input_token_count = 0
    with _reference_tracer.start_as_current_span(
        "embeddings text-embedding-3-small",
        kind=SpanKind.CLIENT,
        attributes=span_attributes_2,
        record_exception=False,
    ) as span:
        try:
            span.set_attribute("gen_ai.request.encoding_formats", [request_encoding_format])
            resp = client.embeddings.create(
                model=request_model,
                input="Hello, world!",
                encoding_format=request_encoding_format,
            )
            span.set_attribute("gen_ai.response.model", resp.model)
            metric_attributes["gen_ai.response.model"] = resp.model
            if resp.data and resp.data[0].embedding is not None:
                span.set_attribute("gen_ai.embeddings.dimension.count", len(resp.data[0].embedding))
            if resp.usage:
                span.set_attribute("gen_ai.usage.input_tokens", resp.usage.prompt_tokens)
                input_token_count = resp.usage.prompt_tokens
            print(f"    -> embedding dim: {len(resp.data[0].embedding)}")
        except Exception as e:
            error_type = f"{type(e).__module__}.{type(e).__qualname__}"
            span.set_status(StatusCode.ERROR, str(e))
            span.set_attribute("error.type", error_type)
            metric_attributes["error.type"] = error_type
            reference_event_logger().emit(
                event_name="gen_ai.client.embeddings.exception",
                severity_number=SeverityNumber.WARN,
                exception=e,
            )
            raise
        finally:
            _embeddings_duration.record(time.perf_counter() - start_time, metric_attributes)
            _embeddings_input_tokens.record(input_token_count, metric_attributes)


def main():
    print("=== Reference Implementation: Azure OpenAI Reference ===")

    tp, lp, mp = setup_otel()

    import openai

    client = openai.AzureOpenAI(
        azure_endpoint=MOCK_BASE_URL,
        api_key="mock-key",
        api_version="2024-06-01",
    )

    span_exporter = InMemorySpanExporter()
    tp.add_span_processor(SimpleSpanProcessor(span_exporter))
    with patch.object(_inference_duration, "record", wraps=_inference_duration.record) as durations:
        run_chat_reference(client)

    (chat_span,) = span_exporter.get_finished_spans()
    durations.assert_called_once()
    duration, attributes = durations.call_args.args
    assert attributes["gen_ai.operation.name"] == "chat"
    assert duration == (chat_span.end_time - chat_span.start_time) / 1_000_000_000

    run_embeddings_reference(client)

    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()
