"""Reference implementation for Cohere.

Exercises: chat, embeddings
against a mock Cohere server, with manual OTel spans.
"""

import os
import time

from opentelemetry._logs import SeverityNumber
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

_COHERE_FINISH_REASON_MAP = {
    "COMPLETE": "completed",
    "STOP_SEQUENCE": "completed",
    "TOOL_CALL": "tool_call",
    "MAX_TOKENS": "limit_reached",
    "ERROR": "failed",
    "TIMEOUT": "failed",
}

_reference_tracer = reference_tracer()
_reference_meter = reference_meter()

_embeddings_duration = _reference_meter.create_histogram(
    "gen_ai.client.embeddings.duration",
    unit="s",
    description="GenAI client embeddings operation duration.",
    explicit_bucket_boundaries_advisory=[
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
    ],
)
_embeddings_input_tokens = _reference_meter.create_histogram(
    "gen_ai.client.embeddings.operation.input_tokens",
    unit="{token}",
    description="The number of input tokens used per embeddings operation.",
    explicit_bucket_boundaries_advisory=[
        1,
        4,
        16,
        64,
        256,
        1024,
        4096,
        16384,
        65536,
        262144,
        1048576,
        4194304,
        16777216,
        67108864,
    ],
)


def run_chat(client):
    """Scenario: basic chat completion with reference implementation."""
    print("  [chat] basic chat completion (reference implementation)")
    request_model = "command-r-plus"
    host, port = mock_server_host_port(MOCK_BASE_URL)
    span_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "cohere",
        "gen_ai.request.model": request_model,
    }
    if host:
        span_attributes["server.address"] = host
    if port is not None:
        span_attributes["server.port"] = port
    with _reference_tracer.start_as_current_span(
        "chat command-r-plus", kind=SpanKind.CLIENT, attributes=span_attributes
    ) as span:
        messages = [{"role": "user", "content": "Say hello."}]
        resp = client.chat(
            model=request_model,
            messages=messages,
        )
        if hasattr(resp, "id") and resp.id:
            span.set_attribute("gen_ai.response.id", resp.id)
        finish_reason = getattr(resp, "finish_reason", None)
        status_code = _COHERE_FINISH_REASON_MAP.get(finish_reason, "_OTHER") if finish_reason else None
        if status_code:
            span.set_attribute("gen_ai.response.status_code", status_code)
            span.set_attribute("gen_ai.response.status_reason", finish_reason)
            if status_code == "failed":
                span.set_status(StatusCode.ERROR)
                span.set_attribute("error.type", finish_reason)
        if hasattr(resp, "usage") and resp.usage and hasattr(resp.usage, "billed_units") and resp.usage.billed_units:
            if hasattr(resp.usage.billed_units, "input_tokens"):
                span.set_attribute("gen_ai.usage.input_tokens", int(resp.usage.billed_units.input_tokens))
            if hasattr(resp.usage.billed_units, "output_tokens"):
                span.set_attribute("gen_ai.usage.output_tokens", int(resp.usage.billed_units.output_tokens))

        # Emit inference operation details event
        content = resp.message.content[0].text
        event_attrs = {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "cohere",
            "gen_ai.request.model": request_model,
            "gen_ai.input.messages": [
                {"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in messages
            ],
            "gen_ai.output.messages": [
                {
                    "role": "assistant",
                    "parts": [{"type": "text", "content": content}],
                }
            ],
        }
        if hasattr(resp, "id") and resp.id:
            event_attrs["gen_ai.response.id"] = resp.id
        if status_code:
            event_attrs["gen_ai.response.status_code"] = status_code
            event_attrs["gen_ai.response.status_reason"] = finish_reason
            if status_code == "failed":
                event_attrs["error.type"] = finish_reason
        if hasattr(resp, "usage") and resp.usage and hasattr(resp.usage, "billed_units") and resp.usage.billed_units:
            if hasattr(resp.usage.billed_units, "input_tokens"):
                event_attrs["gen_ai.usage.input_tokens"] = int(resp.usage.billed_units.input_tokens)
            if hasattr(resp.usage.billed_units, "output_tokens"):
                event_attrs["gen_ai.usage.output_tokens"] = int(resp.usage.billed_units.output_tokens)
        reference_event_logger().emit(
            event_name="gen_ai.client.inference.operation.details",
            body="Inference operation details",
            attributes=event_attrs,
        )

        print(f"    -> {content[:60]}")


def run_chat_tool_call(client):
    """Scenario: chat with tool calling with reference implementation."""
    print("  [chat_tool_call] chat with tool calling (reference implementation)")
    request_model = "command-r-plus"
    request_tool = {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "Get the current weather",
            "parameters": {
                "type": "object",
                "properties": {
                    "location": {"type": "string", "description": "City name"},
                },
                "required": ["location"],
            },
        },
    }
    tools = [request_tool]
    host, port = mock_server_host_port(MOCK_BASE_URL)
    span_attributes_2 = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "cohere",
        "gen_ai.request.model": request_model,
    }
    if host:
        span_attributes_2["server.address"] = host
    if port is not None:
        span_attributes_2["server.port"] = port
    with _reference_tracer.start_as_current_span(
        "chat command-r-plus", kind=SpanKind.CLIENT, attributes=span_attributes_2
    ) as span:
        span.set_attribute("gen_ai.tool.definitions", [{"type": t["type"], **t["function"]} for t in tools])
        resp = client.chat(
            model=request_model,
            messages=[{"role": "user", "content": "What's the weather in Seattle?"}],
            tools=tools,
        )
        if hasattr(resp, "id") and resp.id:
            span.set_attribute("gen_ai.response.id", resp.id)
        finish_reason = getattr(resp, "finish_reason", None)
        status_code = _COHERE_FINISH_REASON_MAP.get(finish_reason, "_OTHER") if finish_reason else None
        if status_code:
            span.set_attribute("gen_ai.response.status_code", status_code)
            span.set_attribute("gen_ai.response.status_reason", finish_reason)
            if status_code == "failed":
                span.set_status(StatusCode.ERROR)
                span.set_attribute("error.type", finish_reason)
        if hasattr(resp, "usage") and resp.usage and hasattr(resp.usage, "billed_units") and resp.usage.billed_units:
            if hasattr(resp.usage.billed_units, "input_tokens"):
                span.set_attribute("gen_ai.usage.input_tokens", int(resp.usage.billed_units.input_tokens))
            if hasattr(resp.usage.billed_units, "output_tokens"):
                span.set_attribute("gen_ai.usage.output_tokens", int(resp.usage.billed_units.output_tokens))
        if hasattr(resp.message, "tool_calls") and resp.message.tool_calls:
            # The client returns the tool call; running it is app code the client
            # never sees, so there is no execute_tool span to emit here.
            print(f"    -> tool_call: {resp.message.tool_calls[0].function.name}")
        else:
            print(f"    -> {resp.message.content[0].text[:60]}")


def run_embeddings(client):
    """Scenario: embedding generation with reference implementation."""
    print("  [embeddings] embedding generation (reference implementation)")
    request_model = "embed-v4.0"
    encoding_formats = ["float"]
    host, port = mock_server_host_port(MOCK_BASE_URL)
    span_attributes_3 = {
        "gen_ai.operation.name": "embeddings",
        "gen_ai.provider.name": "cohere",
        "gen_ai.request.model": request_model,
    }
    if host:
        span_attributes_3["server.address"] = host
    if port is not None:
        span_attributes_3["server.port"] = port
    start_time = time.perf_counter()
    metric_attributes = dict(span_attributes_3)
    input_token_count = 0
    with _reference_tracer.start_as_current_span(
        "embeddings embed-v4.0",
        kind=SpanKind.CLIENT,
        attributes=span_attributes_3,
        record_exception=False,
    ) as span:
        try:
            span.set_attribute("gen_ai.request.encoding_formats", encoding_formats)
            resp = client.embed(
                model=request_model,
                texts=["Hello, world!"],
                input_type="search_document",
                embedding_types=encoding_formats,
            )
            if hasattr(resp, "meta") and resp.meta and hasattr(resp.meta, "billed_units") and resp.meta.billed_units:
                input_tokens = getattr(resp.meta.billed_units, "input_tokens", None)
                if input_tokens is not None:
                    span.set_attribute("gen_ai.usage.input_tokens", int(input_tokens))
                    input_token_count = int(input_tokens)
            if resp.embeddings and resp.embeddings.float_ and resp.embeddings.float_[0]:
                span.set_attribute("gen_ai.embeddings.dimension.count", len(resp.embeddings.float_[0]))
            print(f"    -> embedding dim: {len(resp.embeddings.float_[0])}")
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
    print("=== Reference Implementation: Cohere ===")

    tp, lp, mp = setup_otel()
    # NO instrument() call - reference implementation only

    import cohere

    client = cohere.ClientV2(
        api_key="mock-key",
        base_url=MOCK_BASE_URL,
    )

    run_chat(client)
    run_chat_tool_call(client)
    run_embeddings(client)

    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()
