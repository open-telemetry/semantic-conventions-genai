"""Reference implementation for Anthropic using opentelemetry-util-genai.

`create_agent` uses a manual span instead: util-genai has no create-agent helper.
"""

import base64
import json
import os
from dataclasses import dataclass
from tempfile import mkdtemp
from time import perf_counter

import anthropic
from anthropic.lib.tools import BetaToolRunner
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode
from opentelemetry.util.genai.completion_hook import load_completion_hook
from opentelemetry.util.genai.handler import get_telemetry_handler
from opentelemetry.util.genai.types import (
    Blob,
    FunctionToolDefinition,
    InputMessage,
    OutputMessage,
    Reasoning,
    Text,
    ToolCallRequest,
    ToolCallResponse,
)
from reference_shared import (
    ObservedStream,
    deserialize_tool_result,
    flush_and_shutdown,
    inference_duration_view,
    mock_server_host_port,
    reference_meter,
    reference_tracer,
    setup_otel,
    to_plain,
)

MOCK_BASE_URL = os.environ["MOCK_LLM_URL"]

_reference_meter = reference_meter()

_time_to_first_chunk = _reference_meter.create_histogram(
    "gen_ai.client.inference.time_to_first_chunk",
    unit="s",
    description="Time to receive the first output chunk of a streaming inference operation.",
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
_cache_write_input_tokens = _reference_meter.create_counter(
    "gen_ai.client.inference.usage.cache_write.input_tokens",
    unit="{token}",
    description="The number of input tokens written to a provider-managed cache.",
)
_reasoning_output_tokens = _reference_meter.create_counter(
    "gen_ai.client.inference.usage.reasoning.output_tokens",
    unit="{token}",
    description="The number of output tokens used for reasoning.",
)


@dataclass()
class ReasoningWithKind(Reasoning):
    """util-genai's reasoning part has no `content_kind` field yet."""

    content_kind: str | None = None


def thinking_to_reasoning(thinking, request_model):
    """Convert a `thinking` block into a util-genai reasoning part.

    Claude returns a summary of its reasoning, so non-empty text from a Claude
    model is `summary`. Compatible servers can return raw reasoning, so the kind
    is unknown there. The base `Reasoning` part serves the unknown case because
    util-genai drops unset fields only from its own types, so a subclass would
    serialize `content_kind: null`.
    """
    if thinking and request_model.startswith("claude-"):
        return ReasoningWithKind(content=thinking, content_kind="summary")
    return Reasoning(content=thinking)


def usage_metric_attributes(inv, request_model, server_address, server_port):
    """Build the attributes shared by every inference usage instrument.

    They mirror what util-genai puts on `gen_ai.client.operation.duration` for the
    same invocation.
    """
    attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "anthropic",
        "gen_ai.request.model": request_model,
    }
    if inv.response_model_name:
        attributes["gen_ai.response.model"] = inv.response_model_name
    if server_address:
        attributes["server.address"] = server_address
    if server_port is not None:
        attributes["server.port"] = server_port
    service_tier = inv.attributes.get("gen_ai.response.service_tier")
    if service_tier is not None:
        attributes["gen_ai.response.service_tier"] = service_tier
    return attributes


def record_inference_usage(inv, request_model, server_address, server_port, *, error=None):
    """Record the usage instruments from the same values the span carries.

    The Messages API reports no per-modality token breakdown - not even for the
    document and image scenarios - so the modality counters record `unknown`.
    The spec defines the reasoning counter without a modality attribute, so it
    records none. Thinking tokens are part of `output_tokens`, and
    `usage.output_tokens_details.thinking_tokens` breaks them out.
    """
    metric_attributes = usage_metric_attributes(inv, request_model, server_address, server_port)
    if error is not None:
        metric_attributes["error.type"] = f"{type(error).__module__}.{type(error).__qualname__}"
    modality_attributes = {**metric_attributes, "gen_ai.token.modality": "unknown"}
    if inv.input_tokens is not None:
        _operation_input_tokens.record(inv.input_tokens, metric_attributes)
        if inv.input_tokens > 0:
            _input_tokens.add(inv.input_tokens, modality_attributes)
    if inv.output_tokens is not None:
        _operation_output_tokens.record(inv.output_tokens, metric_attributes)
        if inv.output_tokens > 0:
            _output_tokens.add(inv.output_tokens, modality_attributes)
    if inv.cache_read_input_tokens is not None and inv.cache_read_input_tokens > 0:
        _cache_read_input_tokens.add(inv.cache_read_input_tokens, modality_attributes)
    cache_write = inv.attributes.get("gen_ai.usage.cache_write.input_tokens")
    if cache_write is not None and cache_write > 0:
        _cache_write_input_tokens.add(cache_write, modality_attributes)
    reasoning = inv.attributes.get("gen_ai.usage.reasoning.output_tokens")
    if reasoning is not None and reasoning > 0:
        _reasoning_output_tokens.add(reasoning, metric_attributes)


def run_chat(handler, client=None):
    """Scenario: basic chat completion with reasoning.level."""
    print("  [chat] basic chat completion (util-genai handler)")
    request_model = "claude-sonnet-4-20250514"
    request_max_tokens = 100
    request_reasoning_level = "medium"
    request_service_tier = "auto"
    system_instruction = "Answer briefly."
    messages = [{"role": "user", "content": "Say hello."}]
    tool = {
        "name": "get_weather",
        "description": "Get the current weather for a location.",
        "input_schema": {
            "type": "object",
            "properties": {"location": {"type": "string"}},
            "required": ["location"],
        },
    }
    client = client or anthropic.Anthropic(base_url=MOCK_BASE_URL, api_key="mock-key")

    host, port = mock_server_host_port(MOCK_BASE_URL)
    with handler.inference(
        provider="anthropic",
        request_model=request_model,
        server_address=host,
        server_port=port,
    ) as inv:
        inv.max_tokens = request_max_tokens  # -> gen_ai.request.max_tokens
        inv.attributes["gen_ai.request.reasoning.level"] = request_reasoning_level  # -> gen_ai.request.reasoning.level
        inv.attributes["gen_ai.request.service_tier"] = request_service_tier  # -> gen_ai.request.service_tier
        inv.system_instruction = [Text(content=system_instruction)]  # -> gen_ai.system_instructions
        inv.tool_definitions = [  # -> gen_ai.tool.definitions
            FunctionToolDefinition(
                name=tool["name"],
                description=tool["description"],
                parameters=tool["input_schema"],
            )
        ]
        (user_message,) = messages
        inv.input_messages = [  # -> gen_ai.input.messages
            InputMessage(role=user_message["role"], parts=[Text(content=user_message["content"])])
        ]

        resp = client.messages.create(
            model=request_model,
            max_tokens=request_max_tokens,
            messages=messages,
            output_config={"effort": request_reasoning_level},
            service_tier=request_service_tier,
            system=system_instruction,
            tools=[tool],
        )

        inv.response_model_name = resp.model  # -> gen_ai.response.model
        inv.response_id = resp.id  # -> gen_ai.response.id
        inv.finish_reasons = [resp.stop_reason]  # -> gen_ai.response.finish_reasons

        if resp.usage:
            service_tier = resp.usage.service_tier
            if service_tier is not None:
                inv.attributes["gen_ai.response.service_tier"] = service_tier  # -> gen_ai.response.service_tier
            cache_creation = getattr(resp.usage, "cache_creation_input_tokens", None) or 0
            cache_read = getattr(resp.usage, "cache_read_input_tokens", None) or 0
            inv.input_tokens = resp.usage.input_tokens + cache_creation + cache_read  # -> gen_ai.usage.input_tokens
            inv.output_tokens = resp.usage.output_tokens  # -> gen_ai.usage.output_tokens
            if cache_creation:
                inv.attributes["gen_ai.usage.cache_write.input_tokens"] = (
                    cache_creation  # -> gen_ai.usage.cache_write.input_tokens
                )
            if cache_read:
                inv.cache_read_input_tokens = cache_read  # -> gen_ai.usage.cache_read.input_tokens
            details = resp.usage.output_tokens_details
            if details is not None and details.thinking_tokens:
                inv.attributes["gen_ai.usage.reasoning.output_tokens"] = (
                    details.thinking_tokens  # -> gen_ai.usage.reasoning.output_tokens
                )

        output_parts = []
        for block in resp.content:
            if hasattr(block, "text"):
                output_parts.append(Text(content=block.text))
            elif block.type == "tool_use":
                output_parts.append(
                    ToolCallRequest(
                        id=block.id,
                        name=block.name,
                        arguments=block.input,
                    )
                )
        if output_parts:
            inv.output_messages = [  # -> gen_ai.output.messages
                OutputMessage(role="assistant", parts=output_parts)
            ]
        record_inference_usage(inv, request_model, host, port)

    first_block = resp.content[0]
    if hasattr(first_block, "text"):
        print(f"    -> {first_block.text[:60]}")
    elif first_block.type == "tool_use":
        print(f"    -> tool_call: {first_block.name}")
    else:
        print(f"    -> {first_block.type}")


def run_chat_with_tool_result(handler):
    """Scenario: tool_result block sent in a `user` message, next to user text."""
    print("  [chat_tool_result] chat with tool_result in a user message (util-genai handler)")
    request_model = "claude-sonnet-4-20250514"
    request_max_tokens = 100
    messages = [
        {"role": "user", "content": "What's the weather in Seattle?"},
        {
            "role": "assistant",
            "content": [
                {"type": "tool_use", "id": "toolu_weather_1", "name": "get_weather", "input": {"location": "Seattle"}}
            ],
        },
        {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "toolu_weather_1", "content": "Rainy, 14 C"},
                {"type": "text", "text": "Should I take an umbrella?"},
            ],
        },
    ]
    client = anthropic.Anthropic(base_url=MOCK_BASE_URL, api_key="mock-key")

    host, port = mock_server_host_port(MOCK_BASE_URL)
    with handler.inference(
        provider="anthropic",
        request_model=request_model,
        server_address=host,
        server_port=port,
    ) as inv:
        inv.max_tokens = request_max_tokens  # -> gen_ai.request.max_tokens
        input_messages = []
        for message in messages:
            content = message["content"]
            if isinstance(content, str):
                content = [{"type": "text", "text": content}]
            parts = []
            for block in content:
                if block["type"] == "text":
                    parts.append(Text(content=block["text"]))
                elif block["type"] == "tool_use":
                    parts.append(ToolCallRequest(id=block["id"], name=block["name"], arguments=block["input"]))
                elif block["type"] == "tool_result":
                    parts.append(ToolCallResponse(id=block["tool_use_id"], response=block["content"]))
            input_messages.append(InputMessage(role=message["role"], parts=parts))
        inv.input_messages = input_messages  # -> gen_ai.input.messages

        resp = client.messages.create(
            model=request_model,
            max_tokens=request_max_tokens,
            messages=messages,
        )

        inv.response_model_name = resp.model  # -> gen_ai.response.model
        inv.response_id = resp.id  # -> gen_ai.response.id
        inv.finish_reasons = [resp.stop_reason]  # -> gen_ai.response.finish_reasons

        if resp.usage:
            cache_creation = getattr(resp.usage, "cache_creation_input_tokens", None) or 0
            cache_read = getattr(resp.usage, "cache_read_input_tokens", None) or 0
            inv.input_tokens = resp.usage.input_tokens + cache_creation + cache_read  # -> gen_ai.usage.input_tokens
            inv.output_tokens = resp.usage.output_tokens  # -> gen_ai.usage.output_tokens
            if cache_creation:
                inv.attributes["gen_ai.usage.cache_write.input_tokens"] = (
                    cache_creation  # -> gen_ai.usage.cache_write.input_tokens
                )
            if cache_read:
                inv.cache_read_input_tokens = cache_read  # -> gen_ai.usage.cache_read.input_tokens

        output_parts = [Text(content=block.text) for block in resp.content if hasattr(block, "text")]
        if output_parts:
            inv.output_messages = [  # -> gen_ai.output.messages
                OutputMessage(role=resp.role, parts=output_parts)
            ]
        record_inference_usage(inv, request_model, host, port)

    print(f"    -> {resp.content[0].type}")


def run_chat_with_thinking_tokens(handler):
    """Scenario: basic chat whose response reports thinking tokens.

    The shared mock server returns no `output_tokens_details`, so a local
    transport answers with a Messages response that carries it.
    """
    import httpx2

    def respond(request):
        assert request.url.path == "/v1/messages"
        return httpx2.Response(
            200,
            json={
                "id": "msg-thinking",
                "type": "message",
                "role": "assistant",
                "model": "claude-sonnet-4-20250514",
                "content": [{"type": "text", "text": "Hello!"}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 10, "output_tokens": 12, "output_tokens_details": {"thinking_tokens": 7}},
            },
        )

    with anthropic.Anthropic(
        api_key="mock-key",
        base_url=MOCK_BASE_URL,
        max_retries=0,
        http_client=httpx2.Client(transport=httpx2.MockTransport(respond)),
    ) as client:
        run_chat(handler, client)


def run_chat_with_thinking_block(
    handler, *, response_id, display, thinking_text, request_model="claude-sonnet-4-20250514"
):
    """Scenario: chat whose response carries a thinking block.

    `display` is the `thinking.display` request value, or None to leave it out.
    The shared mock server returns no thinking blocks, so a local transport
    answers with a Messages response that carries one. A non-Claude
    `request_model` stands for an Anthropic-compatible server (for example vLLM
    `/v1/messages`), where the `thinking` text may be the raw reasoning.
    """
    import httpx2

    print(f"  [chat] thinking block, model={request_model}, display={display} (util-genai handler)")
    request_max_tokens = 2048
    request_thinking = {"type": "enabled", "budget_tokens": 1024}
    if display is not None:
        request_thinking["display"] = display
    messages = [{"role": "user", "content": "What is 17 * 24?"}]

    def respond(request):
        assert request.url.path == "/v1/messages"
        assert json.loads(request.content)["thinking"] == request_thinking
        return httpx2.Response(
            200,
            json={
                "id": response_id,
                "type": "message",
                "role": "assistant",
                "model": request_model,
                "content": [
                    {"type": "thinking", "thinking": thinking_text, "signature": "c2ln"},
                    {"type": "text", "text": "17 * 24 = 408."},
                ],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 14, "output_tokens": 40, "output_tokens_details": {"thinking_tokens": 31}},
            },
        )

    with anthropic.Anthropic(
        api_key="mock-key",
        base_url=MOCK_BASE_URL,
        max_retries=0,
        http_client=httpx2.Client(transport=httpx2.MockTransport(respond)),
    ) as client:
        host, port = mock_server_host_port(MOCK_BASE_URL)
        with handler.inference(
            provider="anthropic",
            request_model=request_model,
            server_address=host,
            server_port=port,
        ) as inv:
            inv.max_tokens = request_max_tokens  # -> gen_ai.request.max_tokens
            if display is not None:
                inv.attributes["anthropic.request.thinking.display"] = display  # -> anthropic.request.thinking.display
            (user_message,) = messages
            inv.input_messages = [  # -> gen_ai.input.messages
                InputMessage(role=user_message["role"], parts=[Text(content=user_message["content"])])
            ]

            resp = client.messages.create(
                model=request_model,
                max_tokens=request_max_tokens,
                messages=messages,
                thinking=request_thinking,
            )

            inv.response_model_name = resp.model  # -> gen_ai.response.model
            inv.response_id = resp.id  # -> gen_ai.response.id
            inv.finish_reasons = [resp.stop_reason]  # -> gen_ai.response.finish_reasons
            inv.input_tokens = resp.usage.input_tokens  # -> gen_ai.usage.input_tokens
            inv.output_tokens = resp.usage.output_tokens  # -> gen_ai.usage.output_tokens
            details = resp.usage.output_tokens_details
            if details is not None and details.thinking_tokens:
                inv.attributes["gen_ai.usage.reasoning.output_tokens"] = (
                    details.thinking_tokens  # -> gen_ai.usage.reasoning.output_tokens
                )

            output_parts = []
            for block in resp.content:
                if block.type == "thinking":
                    output_parts.append(thinking_to_reasoning(block.thinking, request_model))
                elif block.type == "text":
                    output_parts.append(Text(content=block.text))
            inv.output_messages = [  # -> gen_ai.output.messages
                OutputMessage(role="assistant", parts=output_parts)
            ]
            record_inference_usage(inv, request_model, host, port)

    print(f"    -> {resp.content[0].type}")


def run_chat_with_thinking_continuation(
    handler, *, response_id="msg-thinking-continuation", request_model="claude-sonnet-4-20250514", display="summarized"
):
    """Scenario: second turn that passes the prior thinking block back in `messages`.

    A local transport answers the first turn with a thinking block and the
    second with text. Only the second turn is instrumented, so the thinking
    block appears as a reasoning part of `gen_ai.input.messages`. `display` is
    the `thinking.display` request value, or None to leave it out.
    """
    import httpx2

    print(
        f"  [chat] thinking block passed back as input, model={request_model}, display={display} (util-genai handler)"
    )
    request_max_tokens = 2048
    request_thinking = {"type": "enabled", "budget_tokens": 1024}
    if display is not None:
        request_thinking["display"] = display

    def respond(request):
        assert request.url.path == "/v1/messages"
        first_turn = len(json.loads(request.content)["messages"]) == 1
        content = (
            [
                {"type": "thinking", "thinking": "Multiplied 17 by 24 in two steps.", "signature": "c2ln"},
                {"type": "text", "text": "17 * 24 = 408."},
            ]
            if first_turn
            else [{"type": "text", "text": "408 / 24 = 17."}]
        )
        return httpx2.Response(
            200,
            json={
                "id": "msg-thinking-first-turn" if first_turn else response_id,
                "type": "message",
                "role": "assistant",
                "model": request_model,
                "content": content,
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 14, "output_tokens": 40},
            },
        )

    with anthropic.Anthropic(
        api_key="mock-key",
        base_url=MOCK_BASE_URL,
        max_retries=0,
        http_client=httpx2.Client(transport=httpx2.MockTransport(respond)),
    ) as client:
        first = client.messages.create(
            model=request_model,
            max_tokens=request_max_tokens,
            messages=[{"role": "user", "content": "What is 17 * 24?"}],
            thinking=request_thinking,
        )
        messages = [
            {"role": "user", "content": "What is 17 * 24?"},
            {"role": "assistant", "content": first.content},
            {"role": "user", "content": "Now divide that by 24."},
        ]

        host, port = mock_server_host_port(MOCK_BASE_URL)
        with handler.inference(
            provider="anthropic",
            request_model=request_model,
            server_address=host,
            server_port=port,
        ) as inv:
            inv.max_tokens = request_max_tokens  # -> gen_ai.request.max_tokens
            if display is not None:
                inv.attributes["anthropic.request.thinking.display"] = display  # -> anthropic.request.thinking.display
            input_messages = []
            for message in messages:
                if isinstance(message["content"], str):
                    input_messages.append(InputMessage(role=message["role"], parts=[Text(content=message["content"])]))
                    continue
                parts = []
                for block in message["content"]:
                    if block.type == "thinking":
                        parts.append(thinking_to_reasoning(block.thinking, request_model))
                    elif block.type == "text":
                        parts.append(Text(content=block.text))
                input_messages.append(InputMessage(role=message["role"], parts=parts))
            inv.input_messages = input_messages  # -> gen_ai.input.messages

            resp = client.messages.create(
                model=request_model,
                max_tokens=request_max_tokens,
                messages=messages,
                thinking=request_thinking,
            )

            inv.response_model_name = resp.model  # -> gen_ai.response.model
            inv.response_id = resp.id  # -> gen_ai.response.id
            inv.finish_reasons = [resp.stop_reason]  # -> gen_ai.response.finish_reasons
            inv.input_tokens = resp.usage.input_tokens  # -> gen_ai.usage.input_tokens
            inv.output_tokens = resp.usage.output_tokens  # -> gen_ai.usage.output_tokens
            inv.output_messages = [  # -> gen_ai.output.messages
                OutputMessage(role="assistant", parts=[Text(content=block.text) for block in resp.content])
            ]
            record_inference_usage(inv, request_model, host, port)

    print(f"    -> {resp.content[0].type}")


def run_chat_streaming_close(handler, client, *, close_early=True):
    """Scenario: leave the Messages stream context after its first text delta."""
    print("  [chat_streaming_close] caller closes before the final message")
    request_model = "claude-sonnet-4-20250514"
    request_max_tokens = 100
    messages = [{"role": "user", "content": "Tell me a story."}]
    host, port = mock_server_host_port(MOCK_BASE_URL)
    with handler.inference(
        provider="anthropic",
        request_model=request_model,
        server_address=host,
        server_port=port,
    ) as inv:
        inv.attributes["gen_ai.request.stream"] = True
        inv.max_tokens = request_max_tokens
        inv.input_messages = [InputMessage(role="user", parts=[Text(content=messages[0]["content"])])]
        text = ""
        started_at = perf_counter()
        stream = ObservedStream(
            client.messages.stream(model=request_model, max_tokens=request_max_tokens, messages=messages)
        )
        try:
            with stream:
                for event in stream:
                    received_at = perf_counter()
                    if event.type == "message_start":
                        message = event.message
                        inv.response_id = message.id
                        inv.response_model_name = message.model
                        cache_read = message.usage.cache_read_input_tokens or 0
                        cache_write = message.usage.cache_creation_input_tokens or 0
                        inv.input_tokens = message.usage.input_tokens + cache_read + cache_write
                        inv.cache_read_input_tokens = cache_read or None
                        if cache_write:
                            inv.attributes["gen_ai.usage.cache_write.input_tokens"] = cache_write
                        inv.output_tokens = message.usage.output_tokens
                    elif event.type == "message_delta":
                        if event.delta.stop_reason:
                            inv.finish_reasons = [event.delta.stop_reason]
                        inv.output_tokens = event.usage.output_tokens
                        details = event.usage.output_tokens_details
                        if details is not None and details.thinking_tokens:
                            inv.attributes["gen_ai.usage.reasoning.output_tokens"] = details.thinking_tokens
                    elif event.type == "content_block_delta" and event.delta.type == "text_delta" and event.delta.text:
                        if not text:
                            ttfc = received_at - started_at
                            inv.attributes["gen_ai.response.time_to_first_chunk"] = ttfc
                            _time_to_first_chunk.record(ttfc, usage_metric_attributes(inv, request_model, host, port))
                        text += event.delta.text
                        if close_early:
                            break
        finally:
            if not inv.finish_reasons:
                inv.finish_reasons = [stream.finish_reason]
            if text:
                inv.output_messages = [OutputMessage(role="assistant", parts=[Text(content=text)])]
            record_inference_usage(inv, request_model, host, port, error=stream.error)
            print(f"    -> {inv.finish_reasons[0]}, input tokens: {inv.input_tokens}")


def run_chat_streaming_checks():
    """Check stream endings and first-chunk timing through the SDK."""
    from unittest.mock import patch

    import httpx2
    from opentelemetry.sdk._logs import LoggerProvider
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    from opentelemetry.util.genai.handler import TelemetryHandler

    def check_stream(*, close_early=False, stop_reason=None, stream_error=False, include_text=True):
        observed = []
        responses = []
        now = 0.0
        stream_type = ObservedStream

        def observe(manager):
            stream = stream_type(manager)
            observed.append(stream)
            return stream

        def events():
            nonlocal now
            payloads = [
                {
                    "type": "message_start",
                    "message": {
                        "id": "msg-stream",
                        "type": "message",
                        "role": "assistant",
                        "model": "claude-sonnet-4-20250514",
                        "content": [],
                        "stop_reason": None,
                        "usage": {"input_tokens": 10, "output_tokens": 1, "cache_read_input_tokens": 2},
                    },
                },
                {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": ""}},
            ]
            if include_text:
                payloads.extend(
                    {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}}
                    for text in ("Hello", " world")
                )
            payloads.extend(
                (
                    {"type": "content_block_stop", "index": 0},
                    {
                        "type": "message_delta",
                        "delta": {"stop_reason": stop_reason},
                        "usage": {"output_tokens": 3, "output_tokens_details": {"thinking_tokens": 2}},
                    },
                )
            )
            if stream_error:
                payloads.append({"type": "error", "error": {"type": "overloaded_error", "message": "stream failed"}})
            else:
                payloads.append({"type": "message_stop"})
            for payload in payloads:
                now += 0.125
                yield f"event: {payload['type']}\ndata: {json.dumps(payload)}\n\n".encode()

        def respond(request):
            nonlocal now
            assert request.url.path == "/v1/messages"
            request_body = json.loads(request.content)
            assert request_body["stream"] is True
            assert request_body["max_tokens"] == 100
            now += 0.5
            response = httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=events())
            responses.append(response)
            return response

        exporter = InMemorySpanExporter()
        tracer_provider = TracerProvider()
        tracer_provider.add_span_processor(SimpleSpanProcessor(exporter))
        meter_provider = MeterProvider()
        logger_provider = LoggerProvider()
        try:
            handler = TelemetryHandler(
                tracer_provider=tracer_provider, meter_provider=meter_provider, logger_provider=logger_provider
            )
            with (
                patch(f"{__name__}.ObservedStream", side_effect=observe),
                patch(f"{__name__}.perf_counter", side_effect=lambda: now),
                patch(f"{__name__}._time_to_first_chunk") as histogram,
                patch(f"{__name__}._operation_input_tokens") as input_histogram,
                patch(f"{__name__}._operation_output_tokens") as output_histogram,
                patch(f"{__name__}._input_tokens") as input_counter,
                patch(f"{__name__}._output_tokens") as output_counter,
                patch(f"{__name__}._reasoning_output_tokens") as reasoning_counter,
                anthropic.Anthropic(
                    api_key="mock-key",
                    base_url=MOCK_BASE_URL,
                    max_retries=0,
                    http_client=httpx2.Client(transport=httpx2.MockTransport(respond)),
                ) as client,
            ):
                try:
                    run_chat_streaming_close(handler, client, close_early=close_early)
                except anthropic.APIError:
                    if not stream_error:
                        raise
                else:
                    assert not stream_error, "expected the Anthropic SDK to raise"

            (span,) = exporter.get_finished_spans()
            (stream,) = observed
            (http_response,) = responses
            assert stream.closed_early == (close_early or stream_error)
            assert stream.exhausted == (not (close_early or stream_error))
            assert http_response.is_closed
            expected_reason = "interrupted" if close_early else stop_reason or "error"
            assert span.attributes["gen_ai.response.finish_reasons"] == (expected_reason,)
            assert span.attributes["gen_ai.request.max_tokens"] == 100
            if include_text:
                assert span.attributes["gen_ai.response.time_to_first_chunk"] == 1.0
                host, port = mock_server_host_port(MOCK_BASE_URL)
                histogram.record.assert_called_once_with(
                    1.0,
                    {
                        "gen_ai.operation.name": "chat",
                        "gen_ai.provider.name": "anthropic",
                        "gen_ai.request.model": "claude-sonnet-4-20250514",
                        "gen_ai.response.model": "claude-sonnet-4-20250514",
                        "server.address": host,
                        "server.port": port,
                    },
                )
            else:
                assert "gen_ai.response.time_to_first_chunk" not in span.attributes
                histogram.record.assert_not_called()
            assert span.attributes["gen_ai.usage.input_tokens"] == 12
            assert span.attributes["gen_ai.usage.output_tokens"] == (1 if close_early else 3)
            assert span.status.status_code == (StatusCode.ERROR if stream_error else StatusCode.UNSET)
            assert ("error.type" in span.attributes) == stream_error
            host, port = mock_server_host_port(MOCK_BASE_URL)
            attributes = {
                "gen_ai.operation.name": "chat",
                "gen_ai.provider.name": "anthropic",
                "gen_ai.request.model": "claude-sonnet-4-20250514",
                "gen_ai.response.model": "claude-sonnet-4-20250514",
                "server.address": host,
                "server.port": port,
            }
            if stream_error:
                attributes["error.type"] = span.attributes["error.type"]
            counter_attributes = {**attributes, "gen_ai.token.modality": "unknown"}
            input_histogram.record.assert_called_once_with(12, attributes)
            output_histogram.record.assert_called_once_with(1 if close_early else 3, attributes)
            input_counter.add.assert_called_once_with(12, counter_attributes)
            output_counter.add.assert_called_once_with(1 if close_early else 3, counter_attributes)
            if close_early:
                assert "gen_ai.usage.reasoning.output_tokens" not in span.attributes
                reasoning_counter.add.assert_not_called()
            else:
                assert span.attributes["gen_ai.usage.reasoning.output_tokens"] == 2
                reasoning_counter.add.assert_called_once_with(2, attributes)
        finally:
            tracer_provider.shutdown()
            meter_provider.shutdown()
            logger_provider.shutdown()

    check_stream()
    check_stream(close_early=True)
    check_stream(stop_reason="end_turn")
    check_stream(stream_error=True)
    check_stream(stop_reason="end_turn", stream_error=True)
    check_stream(stop_reason="end_turn", include_text=False)
    print("    -> chat streaming checks passed")


def _has_compaction_block_in_input(messages):
    """Return True if any input message contains a compaction content block."""
    for message in messages:
        content = message.get("content") if isinstance(message, dict) else getattr(message, "content", None)
        if isinstance(content, list):
            for block in content:
                block_type = block.get("type") if isinstance(block, dict) else getattr(block, "type", None)
                if block_type == "compaction":
                    return True
    return False


def _has_compaction_block_in_response(response):
    """Return True if the response carries a compaction signal."""
    if getattr(response, "stop_reason", None) == "compaction":
        return True
    for block in getattr(response, "content", []) or []:
        if getattr(block, "type", None) == "compaction":
            return True
    return any(
        getattr(it, "type", None) == "compaction"
        for it in getattr(getattr(response, "usage", None), "iterations", []) or []
    )


def run_compaction(handler):
    """Scenario: server-side compaction via context_management beta.

    gen_ai.conversation.compacted is set via inv.attributes since
    InferenceInvocation does not have a first-class property for it yet.
    Compaction blocks have no util-genai part type (`GenericPart` would serialize
    as `{"type": "generic", ...}`, not the semconv shape), so they are emitted as
    plain dict parts inside `InputMessage`/`OutputMessage`; `dataclasses.asdict`
    recurses into them, so the span and the event carry the same shape. The
    compaction parts stay type-only (no `content`): Anthropic only exposes an
    encrypted, opaque compaction state here, never the unencrypted summary
    CompactionPart.content documents, so it would be dishonest to fabricate one.
    """
    print("  [chat_compaction] chat with server-side compaction (util-genai handler)")
    request_model = "claude-sonnet-4-20250514"
    request_max_tokens = 100
    messages = [
        {
            "role": "assistant",
            "content": [
                {
                    "type": "compaction",
                    "encrypted_content": "opaque encrypted compaction state from a prior turn",
                }
            ],
        },
        {"role": "user", "content": "Continue this long conversation."},
    ]
    client = anthropic.Anthropic(base_url=MOCK_BASE_URL, api_key="mock-key")

    host, port = mock_server_host_port(MOCK_BASE_URL)
    with handler.inference(
        provider="anthropic",
        request_model=request_model,
        server_address=host,
        server_port=port,
    ) as inv:
        inv.max_tokens = request_max_tokens  # -> gen_ai.request.max_tokens

        # Compaction blocks have no util-genai part type, but `dataclasses.asdict`
        # recurses into plain dicts, so a dict part reaches the span and the event
        # in the same semconv shape.
        compaction_message, user_message = messages
        inv.input_messages = [  # -> gen_ai.input.messages
            InputMessage(role=compaction_message["role"], parts=[{"type": "compaction"}]),
            InputMessage(role=user_message["role"], parts=[Text(content=user_message["content"])]),
        ]

        resp = client.beta.messages.create(
            model=request_model,
            max_tokens=request_max_tokens,
            messages=messages,
            context_management={
                "edits": [
                    {
                        "type": "compact_20260112",
                        "trigger": {"type": "input_tokens", "value": 200000},
                        "pause_after_compaction": True,
                    }
                ]
            },
            betas=["context-management-2026-01-12"],
        )

        conversation_compacted = _has_compaction_block_in_input(messages) or _has_compaction_block_in_response(resp)
        inv.attributes["gen_ai.conversation.compacted"] = conversation_compacted  # -> gen_ai.conversation.compacted

        inv.response_model_name = resp.model  # -> gen_ai.response.model
        inv.response_id = resp.id  # -> gen_ai.response.id
        inv.finish_reasons = [resp.stop_reason]  # -> gen_ai.response.finish_reasons

        if resp.usage:
            cache_creation = getattr(resp.usage, "cache_creation_input_tokens", None) or 0
            cache_read = getattr(resp.usage, "cache_read_input_tokens", None) or 0
            inv.input_tokens = resp.usage.input_tokens + cache_creation + cache_read  # -> gen_ai.usage.input_tokens
            inv.output_tokens = resp.usage.output_tokens  # -> gen_ai.usage.output_tokens
            if cache_creation:
                inv.attributes["gen_ai.usage.cache_write.input_tokens"] = (
                    cache_creation  # -> gen_ai.usage.cache_write.input_tokens
                )
            if cache_read:
                inv.cache_read_input_tokens = cache_read  # -> gen_ai.usage.cache_read.input_tokens

        output_parts = []
        for block in getattr(resp, "content", []) or []:
            block_type = getattr(block, "type", None)
            if block_type == "text" and getattr(block, "text", None):
                output_parts.append({"type": "text", "content": block.text})
            elif block_type == "compaction":
                # Anthropic only ever returns `encrypted_content` here, never the
                # unencrypted summary CompactionPart.content documents, so this part
                # stays type-only.
                output_parts.append({"type": "compaction"})
        if output_parts:
            inv.output_messages = [  # -> gen_ai.output.messages
                OutputMessage(role="assistant", parts=output_parts),
            ]
        record_inference_usage(inv, request_model, host, port)

    print(f"    -> compacted: {conversation_compacted}")


def run_chat_with_document_input(handler):
    """Scenario: chat with a PDF document block (document modality)."""
    print("  [chat_document] chat with PDF document block (util-genai handler)")
    request_model = "claude-sonnet-4-20250514"
    request_max_tokens = 100
    instruction = "Summarize the attached document in one sentence."
    pdf_bytes = b"%PDF-1.4\n%mock pdf for reference scenario\n%%EOF\n"
    pdf_b64 = base64.b64encode(pdf_bytes).decode("ascii")
    mime_type = "application/pdf"
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": instruction},
                {
                    "type": "document",
                    "source": {
                        "type": "base64",
                        "media_type": mime_type,
                        "data": pdf_b64,
                    },
                },
            ],
        }
    ]
    client = anthropic.Anthropic(base_url=MOCK_BASE_URL, api_key="mock-key")

    host, port = mock_server_host_port(MOCK_BASE_URL)
    with handler.inference(
        provider="anthropic",
        request_model=request_model,
        server_address=host,
        server_port=port,
    ) as inv:
        inv.max_tokens = request_max_tokens  # -> gen_ai.request.max_tokens
        inv.input_messages = [  # -> gen_ai.input.messages
            InputMessage(
                role="user",
                parts=[
                    Text(content=instruction),
                    Blob(mime_type=mime_type, modality="document", content=pdf_bytes),
                ],
            )
        ]

        resp = client.messages.create(
            model=request_model,
            max_tokens=request_max_tokens,
            messages=messages,
        )

        inv.response_model_name = resp.model  # -> gen_ai.response.model
        inv.response_id = resp.id  # -> gen_ai.response.id
        inv.finish_reasons = [resp.stop_reason]  # -> gen_ai.response.finish_reasons

        if resp.usage:
            cache_creation = getattr(resp.usage, "cache_creation_input_tokens", None) or 0
            cache_read = getattr(resp.usage, "cache_read_input_tokens", None) or 0
            inv.input_tokens = resp.usage.input_tokens + cache_creation + cache_read  # -> gen_ai.usage.input_tokens
            inv.output_tokens = resp.usage.output_tokens  # -> gen_ai.usage.output_tokens
            if cache_creation:
                inv.attributes["gen_ai.usage.cache_write.input_tokens"] = (
                    cache_creation  # -> gen_ai.usage.cache_write.input_tokens
                )
            if cache_read:
                inv.cache_read_input_tokens = cache_read  # -> gen_ai.usage.cache_read.input_tokens

        inv.output_messages = [  # -> gen_ai.output.messages
            OutputMessage(
                role="assistant",
                parts=[Text(content=block.text)],
            )
            for block in resp.content
            if hasattr(block, "text")
        ]
        record_inference_usage(inv, request_model, host, port)

    print(f"    -> {resp.content[0].text[:60]}")


def run_chat_with_image_input(handler):
    """Scenario: chat with an image block (image modality)."""
    print("  [chat_image] chat with image block (util-genai handler)")
    request_model = "claude-sonnet-4-20250514"
    request_max_tokens = 100
    instruction = "Describe the attached image."
    image_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01"
    image_b64 = base64.b64encode(image_bytes).decode("ascii")
    mime_type = "image/png"
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": instruction},
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": mime_type,
                        "data": image_b64,
                    },
                },
            ],
        }
    ]
    client = anthropic.Anthropic(base_url=MOCK_BASE_URL, api_key="mock-key")

    host, port = mock_server_host_port(MOCK_BASE_URL)
    with handler.inference(
        provider="anthropic",
        request_model=request_model,
        server_address=host,
        server_port=port,
    ) as inv:
        inv.max_tokens = request_max_tokens  # -> gen_ai.request.max_tokens
        inv.input_messages = [  # -> gen_ai.input.messages
            InputMessage(
                role="user",
                parts=[
                    Text(content=instruction),
                    Blob(mime_type=mime_type, modality="image", content=image_bytes),
                ],
            )
        ]

        resp = client.messages.create(
            model=request_model,
            max_tokens=request_max_tokens,
            messages=messages,
        )

        inv.response_model_name = resp.model  # -> gen_ai.response.model
        inv.response_id = resp.id  # -> gen_ai.response.id
        inv.finish_reasons = [resp.stop_reason]  # -> gen_ai.response.finish_reasons

        if resp.usage:
            cache_creation = getattr(resp.usage, "cache_creation_input_tokens", None) or 0
            cache_read = getattr(resp.usage, "cache_read_input_tokens", None) or 0
            inv.input_tokens = resp.usage.input_tokens + cache_creation + cache_read  # -> gen_ai.usage.input_tokens
            inv.output_tokens = resp.usage.output_tokens  # -> gen_ai.usage.output_tokens
            if cache_creation:
                inv.attributes["gen_ai.usage.cache_write.input_tokens"] = (
                    cache_creation  # -> gen_ai.usage.cache_write.input_tokens
                )
            if cache_read:
                inv.cache_read_input_tokens = cache_read  # -> gen_ai.usage.cache_read.input_tokens

        inv.output_messages = [  # -> gen_ai.output.messages
            OutputMessage(
                role="assistant",
                parts=[Text(content=block.text)],
            )
            for block in resp.content
            if hasattr(block, "text")
        ]
        record_inference_usage(inv, request_model, host, port)

    print(f"    -> {resp.content[0].text[:60]}")


def run_chat_with_search_result_input(handler):
    """Scenario: chat with a search result block and a built-in web search tool.

    Search result blocks, built-in tools, and server tool use and result blocks
    aren't documented by semantic conventions, so they're recorded as `_OTHER`
    with `type_original`.
    """
    print("  [chat_search_result] chat with search result block (util-genai handler)")
    request_model = "claude-sonnet-4-20250514"
    request_max_tokens = 100
    instruction = "Answer using the attached search result."
    search_result = {
        "type": "search_result",
        "source": "https://example.com/docs/otel",
        "title": "OpenTelemetry overview",
        "content": [{"type": "text", "text": "OpenTelemetry is an observability framework."}],
        "citations": {"enabled": True},
    }
    tools = [{"type": "web_search_20250305", "name": "web_search"}]
    messages = [
        {
            "role": "user",
            "content": [{"type": "text", "text": instruction}, search_result],
        }
    ]
    client = anthropic.Anthropic(base_url=MOCK_BASE_URL, api_key="mock-key")

    host, port = mock_server_host_port(MOCK_BASE_URL)
    with handler.inference(
        provider="anthropic",
        request_model=request_model,
        server_address=host,
        server_port=port,
    ) as inv:
        inv.max_tokens = request_max_tokens  # -> gen_ai.request.max_tokens
        # util-genai has no type for `_OTHER` parts, so pass plain dicts.
        inv.input_messages = [  # -> gen_ai.input.messages
            InputMessage(
                role="user",
                parts=[
                    Text(content=instruction),
                    {"type": "_OTHER", "type_original": search_result["type"]},
                ],
            )
        ]
        inv.tool_definitions = [  # -> gen_ai.tool.definitions
            {"type": "_OTHER", "type_original": t["type"]} for t in tools
        ]

        resp = client.messages.create(
            model=request_model,
            max_tokens=request_max_tokens,
            messages=messages,
            tools=tools,
        )

        inv.response_model_name = resp.model  # -> gen_ai.response.model
        inv.response_id = resp.id  # -> gen_ai.response.id
        inv.finish_reasons = [resp.stop_reason]  # -> gen_ai.response.finish_reasons

        if resp.usage:
            cache_creation = getattr(resp.usage, "cache_creation_input_tokens", None) or 0
            cache_read = getattr(resp.usage, "cache_read_input_tokens", None) or 0
            inv.input_tokens = resp.usage.input_tokens + cache_creation + cache_read  # -> gen_ai.usage.input_tokens
            inv.output_tokens = resp.usage.output_tokens  # -> gen_ai.usage.output_tokens
            if cache_creation:
                inv.attributes["gen_ai.usage.cache_write.input_tokens"] = (
                    cache_creation  # -> gen_ai.usage.cache_write.input_tokens
                )
            if cache_read:
                inv.cache_read_input_tokens = cache_read  # -> gen_ai.usage.cache_read.input_tokens

        output_parts = []
        for block in resp.content:
            if block.type == "text":
                output_parts.append(Text(content=block.text))
            elif block.type == "server_tool_use":
                output_parts.append(
                    {
                        "type": "server_tool_call",
                        "id": block.id,
                        "name": block.name,
                        "server_tool_call": {"type": "_OTHER", "type_original": block.type},
                    }
                )
            elif block.type == "web_search_tool_result":
                output_parts.append(
                    {
                        "type": "server_tool_call_response",
                        "id": block.tool_use_id,
                        "server_tool_call_response": {"type": "_OTHER", "type_original": block.type},
                    }
                )
        if output_parts:
            inv.output_messages = [  # -> gen_ai.output.messages
                OutputMessage(role="assistant", parts=output_parts)
            ]
        record_inference_usage(inv, request_model, host, port)

    print(f"    -> {resp.content[0].type}")


def run_chat_with_content_kind_checks():
    """Check `content_kind` on span and operation details event, output and continuation.

    A Claude model records `content_kind: summary`. An Anthropic-compatible
    server (non-Claude model, no `thinking.display`) can return the raw
    reasoning in a `thinking` block, so its reasoning parts keep the text and
    omit `content_kind`, including in the serialized part that util-genai
    uploads. Runs on in-memory exporters because conformance can only match
    events by name.
    """
    from opentelemetry.sdk._logs import LoggerProvider
    from opentelemetry.sdk._logs.export import InMemoryLogRecordExporter, SimpleLogRecordProcessor
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    from opentelemetry.util.genai.handler import TelemetryHandler

    def reasoning_parts(messages):
        if isinstance(messages, str):
            messages = json.loads(messages)
        return [part for message in messages for part in message["parts"] if part["type"] == "reasoning"]

    os.environ["OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT"] = "SPAN_AND_EVENT"
    os.environ["OTEL_INSTRUMENTATION_GENAI_EMIT_EVENT"] = "true"
    span_exporter = InMemorySpanExporter()
    tracer_provider = TracerProvider()
    tracer_provider.add_span_processor(SimpleSpanProcessor(span_exporter))
    log_exporter = InMemoryLogRecordExporter()
    logger_provider = LoggerProvider()
    logger_provider.add_log_record_processor(SimpleLogRecordProcessor(log_exporter))
    handler = TelemetryHandler(
        tracer_provider=tracer_provider, meter_provider=MeterProvider(), logger_provider=logger_provider
    )
    thinking_text = "The user wants 17 * 24. 17 * 20 = 340 and 17 * 4 = 68, so 408."
    cases = (
        # response id prefix, request model, display, expected content_kind
        ("msg-compatible", "Qwen/Qwen3-8B", None, None),
        ("msg-claude-checks", "claude-sonnet-4-20250514", "summarized", "summary"),
    )
    for prefix, request_model, display, _ in cases:
        run_chat_with_thinking_block(
            handler,
            response_id=f"{prefix}-thinking",
            display=display,
            thinking_text=thinking_text,
            request_model=request_model,
        )
        run_chat_with_thinking_continuation(
            handler, response_id=f"{prefix}-continuation", request_model=request_model, display=display
        )

    spans = {s.attributes["gen_ai.response.id"]: s for s in span_exporter.get_finished_spans()}
    records = {
        r.log_record.attributes["gen_ai.response.id"]: r.log_record.attributes for r in log_exporter.get_finished_logs()
    }
    for prefix, _, _, expected_kind in cases:
        for response_id, key in (
            (f"{prefix}-thinking", "gen_ai.output.messages"),
            (f"{prefix}-continuation", "gen_ai.input.messages"),
        ):
            for source, attributes in (("span", spans[response_id].attributes), ("event", records[response_id])):
                (part,) = reasoning_parts(attributes[key])
                assert part["content"], f"{source} {key}: reasoning text was dropped"
                assert part.get("content_kind") == expected_kind, (
                    f"{source} {response_id} {key}: expected content_kind {expected_kind!r}, got {part}"
                )
                assert ("content_kind" in part) == (expected_kind is not None), f"{source} {response_id}: {part}"

    # The uploaded content goes through util-genai's serializer, which keeps `None`
    # fields of dataclasses it does not define: an unknown kind must not become null.
    from opentelemetry.util.genai.utils import object_to_any_value

    for thinking, model, expected_kind in (
        (thinking_text, "Qwen/Qwen3-8B", None),
        (thinking_text, "claude-sonnet-4-20250514", "summary"),
    ):
        serialized = object_to_any_value(
            [OutputMessage(role="assistant", parts=[thinking_to_reasoning(thinking, model)], finish_reason="stop")]
        )
        (part,) = reasoning_parts(serialized)
        assert ("content_kind" in part) == (expected_kind is not None), f"serialized {model}: {part}"
        assert part.get("content_kind") == expected_kind, f"serialized {model}: {part}"
    print("  [chat] content_kind: summary for Claude, absent for a compatible server, on span, event and upload")


def run_create_agent(completion_hook):
    """Scenario: create a remote agent via the Managed Agents API (`beta.agents.create`).

    The agent runs server-side, so only the client operation is instrumentable here.
    """
    print("  [create_agent] Anthropic Managed Agents: create agent")
    request_model = "claude-sonnet-5"
    agent_name = "reference-agent"
    agent_description = "Reference managed agent."
    agent_system = "You are a helpful assistant. Answer the user's questions accurately and concisely."
    client = anthropic.Anthropic(base_url=MOCK_BASE_URL, api_key="mock-key")

    host, port = mock_server_host_port(MOCK_BASE_URL)
    span_attributes = {
        "gen_ai.operation.name": "create_agent",
        "gen_ai.provider.name": "anthropic",
        "gen_ai.request.model": request_model,
        "gen_ai.agent.name": agent_name,
    }
    if host:
        span_attributes["server.address"] = host
    if port is not None:
        span_attributes["server.port"] = port
    with reference_tracer().start_as_current_span(
        f"create_agent {agent_name}", kind=SpanKind.CLIENT, attributes=span_attributes
    ) as span:
        span.set_attribute("gen_ai.agent.description", agent_description)
        span.set_attribute("gen_ai.system_instructions", [{"type": "text", "content": agent_system}])
        try:
            agent = client.beta.agents.create(
                model=request_model,
                name=agent_name,
                description=agent_description,
                system=agent_system,
            )
            span.set_attribute("gen_ai.agent.id", agent.id)
            span.set_attribute("gen_ai.agent.version", str(agent.version))
            completion_hook.on_completion(
                inputs=[],
                outputs=[],
                system_instruction=[Text(content=agent_system)],
                span=span,
            )
            print(f"    -> {agent.id}")
        except Exception as e:
            span.set_status(StatusCode.ERROR, str(e))
            raise


def _tool_result_block_to_part(block):
    if block["type"] == "text":
        return {"type": "text", "content": block["text"]}
    if block["type"] in ("image", "document"):
        modality, source = block["type"], block["source"]
        if source["type"] == "url":
            return {"type": "uri", "modality": modality, "uri": source["url"]}
        if source["type"] == "file":
            return {"type": "file", "modality": modality, "file_id": source["file_id"]}
        if source["type"] == "base64":
            return {
                "type": "blob",
                "modality": modality,
                "mime_type": source["media_type"],
                "content": base64.b64decode(source["data"]),
            }
    # Blocks that semantic conventions don't document keep their original fields.
    return {**block, "type": "_OTHER", "type_original": block["type"]}


def run_tool_runner(tracer_provider):
    """Scenario: the SDK tool runner executes tools that return serialized JSON and content blocks."""
    print("  [execute_tool] Anthropic tool runner: tools returning serialized JSON and content blocks")

    # Tool results are strings or content blocks, so structured data is returned serialized.
    @anthropic.beta_tool
    def get_weather(location: str):
        """Get the current weather for a location."""
        return json.dumps({"location": location, "temperature": 57, "conditions": "rainy"})

    @anthropic.beta_tool
    def get_weather_map(location: str):
        """Get a weather summary and map for a location."""
        return [
            {"type": "text", "text": "Weather map for " + location},
            {"type": "image", "source": {"type": "url", "url": "https://example.com/weather-map.png"}},
        ]

    png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    search_result = {
        "type": "search_result",
        "source": "https://example.com/weather",
        "title": "Weather report",
        "content": [{"type": "text", "text": "57 degrees and rainy"}],
    }

    @anthropic.beta_tool
    def get_weather_report(location: str):
        """Get a weather chart and search result for a location."""
        return [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": png}},
            search_result,
        ]

    span_exporter = InMemorySpanExporter()
    tracer_provider.add_span_processor(SimpleSpanProcessor(span_exporter))
    original_run_tool = BetaToolRunner._run_tool

    def traced_run_tool(runner, tool, tool_use):
        with reference_tracer().start_as_current_span(
            f"execute_tool {tool.name}",
            attributes={
                "gen_ai.operation.name": "execute_tool",
                "gen_ai.tool.name": tool.name,
                "gen_ai.tool.type": "function",
                "gen_ai.tool.call.id": tool_use.id,
            },
        ) as tool_span:
            tool_span.set_attribute("gen_ai.tool.description", tool.description)
            tool_span.set_attribute("gen_ai.tool.call.arguments", tool_use.input)
            tool_result = original_run_tool(runner, tool, tool_use)
            if tool_result.get("is_error"):
                tool_span.set_status(StatusCode.ERROR)
                tool_span.set_attribute("error.type", "_OTHER")
            content = tool_result["content"]
            if isinstance(content, str):
                tool_span.set_attribute("gen_ai.tool.call.result", {"value": deserialize_tool_result(content)})
            elif content:
                parts = [_tool_result_block_to_part(block) for block in content]
                tool_span.set_attribute("gen_ai.tool.call.result", {"parts": parts})
            else:
                tool_span.set_attribute("gen_ai.tool.call.result", {"value": None})
            return tool_result

    BetaToolRunner._run_tool = traced_run_tool
    try:
        client = anthropic.Anthropic(base_url=MOCK_BASE_URL, api_key="mock-key")
        for tool, prompt in (
            (get_weather, "What is the weather in Seattle?"),
            (get_weather_map, "Show me the weather map for Seattle."),
            (get_weather_report, "Show me the weather report for Seattle."),
        ):
            runner = client.beta.messages.tool_runner(
                model="claude-sonnet-5",
                max_tokens=100,
                tools=[tool],
                messages=[{"role": "user", "content": prompt}],
            )
            print(f"    -> {runner.until_done().content[0].text[:60]}")
    finally:
        BetaToolRunner._run_tool = original_run_tool

    results = {
        span.attributes["gen_ai.tool.name"]: to_plain(span.attributes["gen_ai.tool.call.result"])
        for span in span_exporter.get_finished_spans()
        if "gen_ai.tool.call.result" in span.attributes
    }
    assert results["get_weather"]["value"]["temperature"] == 57, results
    assert [part["type"] for part in results["get_weather_map"]["parts"]] == ["text", "uri"], results
    assert results["get_weather_report"] == {
        "parts": [
            {"type": "blob", "modality": "image", "mime_type": "image/png", "content": base64.b64decode(png)},
            {**search_result, "type": "_OTHER", "type_original": "search_result"},
        ]
    }, results


def main(*, caller_close=False):
    """Run all Anthropic reference scenarios."""
    print("=== Reference Implementation: Anthropic (util-genai) ===")

    # Keep controlled-clock checks separate from the OTLP-exported reference run.
    run_chat_streaming_checks()
    run_chat_with_content_kind_checks()

    os.environ["OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT"] = "SPAN_AND_EVENT"
    os.environ["OTEL_INSTRUMENTATION_GENAI_EMIT_EVENT"] = "true"

    tp, lp, mp = setup_otel(metric_views=(inference_duration_view(),))
    os.environ["OTEL_INSTRUMENTATION_GENAI_COMPLETION_HOOK"] = "upload"
    os.environ["OTEL_INSTRUMENTATION_GENAI_UPLOAD_BASE_PATH"] = mkdtemp()
    completion_hook = load_completion_hook()
    handler = get_telemetry_handler(
        tracer_provider=tp,
        meter_provider=mp,
        logger_provider=lp,
        completion_hook=completion_hook,
    )

    if caller_close:
        with anthropic.Anthropic(base_url=MOCK_BASE_URL, api_key="mock-key") as client:
            run_chat_streaming_close(handler, client)
        flush_and_shutdown(tp, lp, mp)
        return

    run_chat(handler)
    run_chat_with_thinking_tokens(handler)
    run_chat_with_thinking_block(
        handler,
        response_id="msg-thinking-summarized",
        display="summarized",
        thinking_text="Multiplied 17 by 24 in two steps.",
    )
    run_chat_with_thinking_block(
        handler,
        response_id="msg-thinking-default-display",
        display=None,
        thinking_text="Split 24 into 20 and 4.",
    )
    run_chat_with_thinking_block(
        handler,
        response_id="msg-thinking-omitted",
        display="omitted",
        thinking_text="",
    )
    run_chat_with_thinking_continuation(handler)
    run_chat_with_thinking_block(
        handler,
        response_id="msg-compatible-thinking",
        display=None,
        thinking_text="The user wants 17 * 24. 17 * 20 = 340 and 17 * 4 = 68, so 408.",
        request_model="Qwen/Qwen3-8B",
    )
    run_chat_with_thinking_continuation(
        handler, response_id="msg-compatible-continuation", request_model="Qwen/Qwen3-8B", display=None
    )
    run_chat_with_tool_result(handler)
    run_compaction(handler)
    run_chat_with_document_input(handler)
    run_chat_with_image_input(handler)
    run_chat_with_search_result_input(handler)
    run_create_agent(completion_hook)
    run_tool_runner(tp)

    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()
