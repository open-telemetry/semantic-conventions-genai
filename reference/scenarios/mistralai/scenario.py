"""Reference implementation for Mistral.

Exercises: chat, chat_streaming, embeddings, create_agent
against a mock server, with manual OTel spans.
"""

import os
import time

from opentelemetry._logs import SeverityNumber
from opentelemetry.sdk.metrics import Histogram
from opentelemetry.sdk.metrics.export import AggregationTemporality, InMemoryMetricReader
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
# The Mistral and Anthropic mocks both serve /v1/agents; this one is prefixed.
MOCK_AGENTS_BASE_URL = MOCK_BASE_URL + "/mistral"

_reference_tracer = reference_tracer()
_reference_meter = reference_meter()

_TOKEN_BUCKET_BOUNDARIES = (1, 4, 16, 64, 256, 1024, 4096, 16384, 65536, 262144, 1048576, 4194304, 16777216, 67108864)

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


def _disable_sdk_tracing(client) -> None:
    hooks = client.sdk_configuration._hooks

    from mistralai.client._hooks.tracing import TracingHook

    hooks.before_request_hooks = [hook for hook in hooks.before_request_hooks if not isinstance(hook, TracingHook)]
    hooks.after_success_hooks = [hook for hook in hooks.after_success_hooks if not isinstance(hook, TracingHook)]
    hooks.after_error_hooks = [hook for hook in hooks.after_error_hooks if not isinstance(hook, TracingHook)]


def run_chat(client):
    """Scenario: basic chat completion with reference implementation."""
    print("  [chat] basic chat completion (reference implementation)")
    request_model = "mistral-large-latest"
    host, port = mock_server_host_port(MOCK_BASE_URL)
    messages = [{"role": "user", "content": "Say hello."}]
    span_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "mistral",
        "gen_ai.request.model": request_model,
    }
    if host:
        span_attributes["server.address"] = host
    if port is not None:
        span_attributes["server.port"] = port
    with _reference_tracer.start_as_current_span(
        "chat mistral-large-latest", kind=SpanKind.CLIENT, attributes=span_attributes
    ) as span:
        span.set_attribute(
            "gen_ai.input.messages",
            [{"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in messages],
        )
        response_model = None
        input_tokens = None
        output_tokens = None
        metric_attributes = dict(span_attributes)
        try:
            resp = client.chat.complete(
                model=request_model,
                messages=messages,
            )
            response_model = resp.model
            if resp.usage:
                input_tokens = resp.usage.prompt_tokens
                output_tokens = resp.usage.completion_tokens
        except Exception as e:
            error_type = f"{type(e).__module__}.{type(e).__qualname__}"
            span.set_attribute("error.type", error_type)
            metric_attributes["error.type"] = error_type
            raise
        finally:
            if response_model:
                metric_attributes["gen_ai.response.model"] = response_model
            _operation_input_tokens.record(input_tokens or 0, metric_attributes)
            _operation_output_tokens.record(output_tokens or 0, metric_attributes)
        if resp.model:
            span.set_attribute("gen_ai.response.model", resp.model)
        if resp.id:
            span.set_attribute("gen_ai.response.id", resp.id)
        if resp.choices:
            span.set_attribute("gen_ai.response.finish_reasons", [c.finish_reason or "error" for c in resp.choices])
        if resp.usage:
            span.set_attribute("gen_ai.usage.input_tokens", resp.usage.prompt_tokens)
            span.set_attribute("gen_ai.usage.output_tokens", resp.usage.completion_tokens)

        # Emit inference operation details event
        event_attrs = {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "mistral",
            "gen_ai.request.model": request_model,
            "gen_ai.input.messages": [
                {"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in messages
            ],
            "gen_ai.output.messages": [
                {
                    "role": "assistant",
                    "parts": [{"type": "text", "content": c.message.content}],
                }
                for c in resp.choices
            ],
        }
        if resp.model:
            event_attrs["gen_ai.response.model"] = resp.model
        if resp.id:
            event_attrs["gen_ai.response.id"] = resp.id
        if resp.choices:
            event_attrs["gen_ai.response.finish_reasons"] = [c.finish_reason or "error" for c in resp.choices]
        if resp.usage:
            event_attrs["gen_ai.usage.input_tokens"] = resp.usage.prompt_tokens
            event_attrs["gen_ai.usage.output_tokens"] = resp.usage.completion_tokens
        reference_event_logger().emit(
            event_name="gen_ai.client.inference.operation.details",
            body="Inference operation details",
            attributes=event_attrs,
        )

        print(f"    -> {resp.choices[0].message.content[:60]}")
    return input_tokens or 0, output_tokens or 0


def run_chat_tool_call(client):
    """Scenario: chat with tool calling with reference implementation."""
    print("  [chat_tool_call] chat with tool calling (reference implementation)")
    request_model = "mistral-large-latest"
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
    messages = [{"role": "user", "content": "What's the weather in Seattle?"}]
    span_attributes_2 = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "mistral",
        "gen_ai.request.model": request_model,
    }
    if host:
        span_attributes_2["server.address"] = host
    if port is not None:
        span_attributes_2["server.port"] = port
    with _reference_tracer.start_as_current_span(
        "chat mistral-large-latest", kind=SpanKind.CLIENT, attributes=span_attributes_2
    ) as span:
        span.set_attribute("gen_ai.tool.definitions", [{"type": t["type"], **t["function"]} for t in tools])
        span.set_attribute(
            "gen_ai.input.messages",
            [{"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in messages],
        )
        response_model = None
        input_tokens = None
        output_tokens = None
        metric_attributes = dict(span_attributes_2)
        try:
            resp = client.chat.complete(
                model=request_model,
                messages=messages,
                tools=tools,
            )
            response_model = resp.model
            if resp.usage:
                input_tokens = resp.usage.prompt_tokens
                output_tokens = resp.usage.completion_tokens
        except Exception as e:
            error_type = f"{type(e).__module__}.{type(e).__qualname__}"
            span.set_attribute("error.type", error_type)
            metric_attributes["error.type"] = error_type
            raise
        finally:
            if response_model:
                metric_attributes["gen_ai.response.model"] = response_model
            _operation_input_tokens.record(input_tokens or 0, metric_attributes)
            _operation_output_tokens.record(output_tokens or 0, metric_attributes)
        if resp.model:
            span.set_attribute("gen_ai.response.model", resp.model)
        if resp.id:
            span.set_attribute("gen_ai.response.id", resp.id)
        if resp.choices:
            span.set_attribute("gen_ai.response.finish_reasons", [c.finish_reason or "error" for c in resp.choices])
        if resp.usage:
            span.set_attribute("gen_ai.usage.input_tokens", resp.usage.prompt_tokens)
            span.set_attribute("gen_ai.usage.output_tokens", resp.usage.completion_tokens)
        choice = resp.choices[0]
        if choice.message.tool_calls:
            # The client returns the tool call; running it is app code the client
            # never sees, so there is no execute_tool span to emit here.
            print(f"    -> tool_call: {choice.message.tool_calls[0].function.name}")
        else:
            print(f"    -> {choice.message.content[:60]}")
    return input_tokens or 0, output_tokens or 0


def run_chat_streaming(client):
    """Scenario: streaming chat completion with reference implementation."""
    print("  [chat_streaming] streaming chat completion (reference implementation)")
    request_model = "mistral-large-latest"
    host, port = mock_server_host_port(MOCK_BASE_URL)
    messages = [{"role": "user", "content": "Tell me a joke."}]
    span_attributes_3 = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "mistral",
        "gen_ai.request.model": request_model,
    }
    if host:
        span_attributes_3["server.address"] = host
    if port is not None:
        span_attributes_3["server.port"] = port
    with _reference_tracer.start_as_current_span(
        "chat mistral-large-latest", kind=SpanKind.CLIENT, attributes=span_attributes_3
    ) as span:
        span.set_attribute(
            "gen_ai.input.messages",
            [{"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in messages],
        )
        text = ""
        response_model = None
        response_id = None
        seen_choice_indexes = set()
        finish_reasons_by_index = {}
        input_tokens = None
        output_tokens = None
        metric_attributes = dict(span_attributes_3)
        try:
            stream = client.chat.stream(
                model=request_model,
                messages=messages,
            )
            for event in stream:
                data = getattr(event, "data", None)
                if data is None:
                    continue
                response_model = response_model or getattr(data, "model", None)
                response_id = response_id or getattr(data, "id", None)
                usage = getattr(data, "usage", None)
                if usage is not None:
                    # Mistral defaults omitted counts to zero. Keep earlier counts unless explicitly updated.
                    if "prompt_tokens" in usage.model_fields_set and usage.prompt_tokens is not None:
                        input_tokens = usage.prompt_tokens
                    if "completion_tokens" in usage.model_fields_set and usage.completion_tokens is not None:
                        output_tokens = usage.completion_tokens
                for choice in data.choices:
                    seen_choice_indexes.add(choice.index)
                    if choice.index == 0 and choice.delta.content:
                        text += choice.delta.content
                    if choice.finish_reason is not None:
                        finish_reasons_by_index[choice.index] = choice.finish_reason
        except Exception as e:
            error_type = f"{type(e).__module__}.{type(e).__qualname__}"
            span.set_attribute("error.type", error_type)
            metric_attributes["error.type"] = error_type
            raise
        finally:
            if response_model:
                span.set_attribute("gen_ai.response.model", response_model)
                metric_attributes["gen_ai.response.model"] = response_model
            if input_tokens is not None:
                span.set_attribute("gen_ai.usage.input_tokens", input_tokens)
            if output_tokens is not None:
                span.set_attribute("gen_ai.usage.output_tokens", output_tokens)
            _operation_input_tokens.record(input_tokens or 0, metric_attributes)
            _operation_output_tokens.record(output_tokens or 0, metric_attributes)
        if response_id:
            span.set_attribute("gen_ai.response.id", response_id)
        if seen_choice_indexes:
            finish_reasons = [
                finish_reasons_by_index.get(index, "error") for index in range(max(seen_choice_indexes) + 1)
            ]
            span.set_attribute("gen_ai.response.finish_reasons", finish_reasons)
        if text:
            span.set_attribute(
                "gen_ai.output.messages",
                [
                    {
                        "role": "assistant",
                        "parts": [{"type": "text", "content": text}],
                    }
                ],
            )
        print(f"    -> {text[:60]}")
    return input_tokens or 0, output_tokens or 0


def run_embeddings(client):
    """Scenario: embedding generation with reference implementation."""
    print("  [embeddings] embedding generation (reference implementation)")
    request_model = "mistral-embed"
    host, port = mock_server_host_port(MOCK_BASE_URL)
    encoding_format = "float"
    span_attributes_4 = {
        "gen_ai.operation.name": "embeddings",
        "gen_ai.provider.name": "mistral",
        "gen_ai.request.model": request_model,
    }
    if host:
        span_attributes_4["server.address"] = host
    if port is not None:
        span_attributes_4["server.port"] = port
    start_time = time.perf_counter()
    metric_attributes = dict(span_attributes_4)
    input_token_count = 0
    with _reference_tracer.start_as_current_span(
        "embeddings mistral-embed",
        kind=SpanKind.CLIENT,
        attributes=span_attributes_4,
        record_exception=False,
    ) as span:
        try:
            span.set_attribute("gen_ai.request.encoding_formats", [encoding_format])
            resp = client.embeddings.create(
                model=request_model,
                inputs=["Hello, world!"],
                encoding_format=encoding_format,
            )
            if getattr(resp, "model", None):
                span.set_attribute("gen_ai.response.model", resp.model)
                metric_attributes["gen_ai.response.model"] = resp.model
            if resp.data and resp.data[0].embedding:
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


def run_create_agent(client):
    """Scenario: create a remote agent via the hosted Agents API (`beta.agents.create`).

    The agent runs server-side, so only the client operation is instrumentable here.
    """
    print("  [create_agent] Mistral Agents: create agent")
    request_model = "mistral-medium-latest"
    agent_name = "reference-agent"
    agent_description = "Reference Mistral agent."
    agent_instructions = "You are a helpful assistant. Answer the user's questions accurately and concisely."
    host, port = mock_server_host_port(MOCK_AGENTS_BASE_URL)

    span_attributes = {
        "gen_ai.operation.name": "create_agent",
        "gen_ai.provider.name": "mistral",
        "gen_ai.request.model": request_model,
        "gen_ai.agent.name": agent_name,
    }
    if host:
        span_attributes["server.address"] = host
    if port is not None:
        span_attributes["server.port"] = port
    with _reference_tracer.start_as_current_span(
        f"create_agent {agent_name}", kind=SpanKind.CLIENT, attributes=span_attributes
    ) as span:
        span.set_attribute("gen_ai.agent.description", agent_description)
        span.set_attribute("gen_ai.system_instructions", [{"type": "text", "content": agent_instructions}])
        try:
            agent = client.beta.agents.create(
                model=request_model,
                name=agent_name,
                description=agent_description,
                instructions=agent_instructions,
            )
            span.set_attribute("gen_ai.agent.id", agent.id)
            span.set_attribute("gen_ai.agent.version", str(agent.version))
            print(f"    -> {agent.id}")
        except Exception as e:
            span.set_status(StatusCode.ERROR, str(e))
            raise


def _assert_chat_histograms(
    reader: InMemoryMetricReader, operation: str, input_tokens: int, output_tokens: int
) -> None:
    data = reader.get_metrics_data()
    assert data is not None, f"{operation}: no metrics recorded"
    for name, expected in (
        ("gen_ai.client.inference.operation.input_tokens", input_tokens),
        ("gen_ai.client.inference.operation.output_tokens", output_tokens),
    ):
        points = [
            point
            for resource in data.resource_metrics
            for scope in resource.scope_metrics
            for metric in scope.metrics
            if metric.name == name
            for point in metric.data.data_points
        ]
        count = sum(point.count for point in points)
        total = sum(point.sum for point in points)
        assert count == 1, f"{operation}: expected one {name} observation, got {count}"
        assert total == expected, f"{operation}: expected {name} sum {expected}, got {total}"


def main():
    print("=== Reference Implementation: Mistral ===")

    # Delta collection isolates each call even when all three share the same metric attributes.
    reader = InMemoryMetricReader(preferred_temporality={Histogram: AggregationTemporality.DELTA})
    tp, lp, mp = setup_otel(metric_readers=(reader,))
    # NO instrument() call - reference implementation only

    from mistralai.client import Mistral

    client = Mistral(
        api_key="mock-key",
        server_url=MOCK_BASE_URL,
    )
    _disable_sdk_tracing(client)

    for operation in (run_chat, run_chat_tool_call, run_chat_streaming):
        input_tokens, output_tokens = operation(client)
        _assert_chat_histograms(reader, operation.__name__, input_tokens, output_tokens)

    run_embeddings(client)

    agents_client = Mistral(api_key="mock-key", server_url=MOCK_AGENTS_BASE_URL)
    _disable_sdk_tracing(agents_client)
    run_create_agent(agents_client)

    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()
