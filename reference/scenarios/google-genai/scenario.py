"""Reference implementation for Google GenAI.

Exercises: chat, chat_streaming, embeddings, create_agent, invoke_agent
against a mock Google GenAI server, with manual OTel spans.
"""

import os
import time
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlparse

from opentelemetry._logs import SeverityNumber
from opentelemetry.trace import Link, SpanKind, StatusCode
from reference_shared import (
    flush_and_shutdown,
    reference_event_logger,
    reference_meter,
    reference_tracer,
    setup_otel,
)

MOCK_BASE_URL = os.environ["MOCK_LLM_URL"]
_SERVER_ADDRESS = urlparse(MOCK_BASE_URL).hostname
_SERVER_PORT = urlparse(MOCK_BASE_URL).port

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
_invoke_agent_duration = _reference_meter.create_histogram(
    "gen_ai.client.invoke_agent.duration",
    unit="s",
    description="GenAI client invoke agent operation duration.",
    explicit_bucket_boundaries_advisory=[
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
        1800,
        3600,
        7200,
        21600,
        43200,
        86400,
    ],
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
_reasoning_output_tokens = _reference_meter.create_counter(
    "gen_ai.client.inference.usage.reasoning.output_tokens",
    unit="{token}",
    description="The number of output tokens used for reasoning.",
)


@contextmanager
def _patch_automatic_function_calling(
    tool_definitions=None, emit_event=None, *, tracer=None, record_usage=True, observed_tool_calls=None
):
    """Emit per-generation and execute_tool spans from automatic function calling.

    `_generate_content_with_continuation` is wrapped so each per-generation
    round-trip records its own `generate_content` span, usage attributes, and
    token metrics without double-counting across an outer span, and maps the
    returned response object by identity to its `SpanContext`.

    `_extra_utils.get_function_response_parts` is where the SDK invokes the
    application's callable: the `FunctionCall` (id, name, args) and the callable
    itself are both in scope, so this is the hook generic instrumentation would
    patch. Wrapping the callable instead would lose the tool call id.
    """
    from google.genai import _extra_utils, models

    original_dispatch = _extra_utils.get_function_response_parts
    original_generate = models.Models._generate_content_with_continuation
    generation_contexts = {}
    span_tracer = tracer or _reference_tracer

    def instrumented_generate(self, *, model, contents, config=None):
        gen_attributes = {
            "gen_ai.operation.name": "generate_content",
            "gen_ai.provider.name": "gcp.gemini",
            "gen_ai.request.model": model,
            "server.address": _SERVER_ADDRESS,
        }
        with span_tracer.start_as_current_span(
            f"generate_content {model}", kind=SpanKind.CLIENT, attributes=gen_attributes
        ) as gen_span:
            if tool_definitions:
                gen_span.set_attribute("gen_ai.tool.definitions", tool_definitions)
            request_contents = list(contents) if isinstance(contents, list) else contents
            response = original_generate(self, model=model, contents=contents, config=config)
            if response is not None:
                if response.response_id:
                    gen_span.set_attribute("gen_ai.response.id", response.response_id)
                if response.model_version:
                    gen_span.set_attribute("gen_ai.response.model", response.model_version)
                if response.candidates and response.candidates[0].finish_reason:
                    gen_span.set_attribute(
                        "gen_ai.response.finish_reasons", [str(response.candidates[0].finish_reason)]
                    )
                usage = {}
                if hasattr(response, "usage_metadata") and response.usage_metadata:
                    usage = _usage_attributes(response.usage_metadata)
                    for attr, value in usage.items():
                        gen_span.set_attribute(attr, value)
                    if record_usage:
                        _record_inference_usage(usage, _usage_metric_attributes(model, response))
                generation_contexts[id(response)] = (response, gen_span.get_span_context())
                if observed_tool_calls is not None and response.candidates:
                    candidate = response.candidates[0]
                    for part in (candidate.content.parts if candidate.content else None) or []:
                        call = part.function_call
                        if call and call.name:
                            observed_tool_calls.append((call.id, gen_span.get_span_context()))
                if emit_event is not None:
                    emit_event(model, request_contents, response, usage)
            return response

    def instrumented_dispatch(response, function_map):
        parts = []
        entry = generation_contexts.pop(id(response), None)
        generation_context = entry[1] if entry is not None and entry[0] is response else None
        candidate = response.candidates[0] if response.candidates else None
        for part in (candidate.content.parts if candidate and candidate.content else None) or []:
            call = part.function_call
            if not call or not call.name:
                continue
            func = function_map.get(call.name)
            if func is None:
                continue
            tool_span_attributes = {
                "gen_ai.operation.name": "execute_tool",
                "gen_ai.tool.name": call.name,
                "gen_ai.tool.type": "function",
            }
            if call.id:
                tool_span_attributes["gen_ai.tool.call.id"] = call.id
            description = (getattr(func, "__doc__", "") or "").strip().splitlines()
            if description:
                tool_span_attributes["gen_ai.tool.description"] = description[0]
            links = (
                [Link(generation_context, {"gen_ai.attribution.link_type": "CAUSED_BY_GENERATION"})]
                if generation_context is not None and generation_context.is_valid
                else []
            )
            with span_tracer.start_as_current_span(
                f"execute_tool {call.name}", attributes=tool_span_attributes, links=links, record_exception=False
            ) as tool_span:
                try:
                    if call.id:
                        tool_span.set_attribute("gen_ai.tool.call.id", call.id)
                    tool_span.set_attribute("gen_ai.tool.call.arguments", dict(call.args or {}))
                    single = response.model_copy(deep=True)
                    single.candidates[0].content.parts = [part]
                    result_parts = original_dispatch(single, function_map)
                    for result_part in result_parts:
                        # The SDK wraps what the tool returns in {"result": ...}, or {"error": str(e)} when it raises.
                        func_response = result_part.function_response.response
                        if "result" in func_response:
                            tool_span.set_attribute("gen_ai.tool.call.result", {"value": func_response["result"]})
                        else:
                            tool_span.set_attribute("gen_ai.tool.call.result", {"value": func_response})
                            tool_span.set_attribute("error.type", "_OTHER")
                            tool_span.set_status(StatusCode.ERROR)
                    parts.extend(result_parts)
                except Exception as e:
                    tool_span.set_status(StatusCode.ERROR, str(e))
                    tool_span.set_attribute("error.type", f"{type(e).__module__}.{type(e).__qualname__}")
                    reference_event_logger().emit(
                        event_name="gen_ai.execute_tool.exception",
                        severity_number=SeverityNumber.WARN,
                        exception=e,
                    )
                    raise
        return parts

    models.Models._generate_content_with_continuation = instrumented_generate
    _extra_utils.get_function_response_parts = instrumented_dispatch
    try:
        yield
    finally:
        models.Models._generate_content_with_continuation = original_generate
        _extra_utils.get_function_response_parts = original_dispatch
        generation_contexts.clear()


def _check_tool_call_attribution():
    """Check shared-response and separate-generation attribution in an isolated provider."""
    from google.genai import _extra_utils, models
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    isolated_exporter = InMemorySpanExporter()
    isolated_provider = TracerProvider()
    isolated_provider.add_span_processor(SimpleSpanProcessor(isolated_exporter))
    isolated_tracer = isolated_provider.get_tracer(__name__)

    class FakeResponse:
        def __init__(self, response_id, parts, prompt_tokens, candidate_tokens, text=None):
            self.response_id = response_id
            self.model_version = "gemini-2.0-flash-001"
            self.text = text
            self.candidates = [
                SimpleNamespace(
                    finish_reason="STOP",
                    content=SimpleNamespace(role="model", parts=list(parts)),
                )
            ]
            self.usage_metadata = SimpleNamespace(
                prompt_token_count=prompt_tokens,
                candidates_token_count=candidate_tokens,
                thoughts_token_count=0,
                cached_content_token_count=0,
                tool_use_prompt_token_count=0,
                prompt_tokens_details=[],
                candidates_tokens_details=[],
                cache_tokens_details=[],
            )

        def model_copy(self, deep=False):
            return FakeResponse(
                self.response_id,
                list(self.candidates[0].content.parts),
                self.usage_metadata.prompt_token_count,
                self.usage_metadata.candidates_token_count,
                text=self.text,
            )

    responses = []
    turn = [0]

    def fake_generate(self, *, model, contents, config=None):
        response = responses[turn[0]]
        turn[0] += 1
        return response

    def fake_dispatch(response, function_map):
        result_parts = []
        for part in response.candidates[0].content.parts:
            call = part.function_call
            result = function_map[call.name](**dict(call.args))
            result_parts.append(
                SimpleNamespace(
                    function_response=SimpleNamespace(
                        id=call.id,
                        name=call.name,
                        response={"result": result},
                    )
                )
            )
        return result_parts

    call_seattle = SimpleNamespace(
        function_call=SimpleNamespace(id="call-1", name="get_weather", args={"location": "Seattle"})
    )
    call_boston = SimpleNamespace(
        function_call=SimpleNamespace(id="call-2", name="get_weather", args={"location": "Boston"})
    )
    call_denver = SimpleNamespace(
        function_call=SimpleNamespace(id="call-3", name="get_weather", args={"location": "Denver"})
    )
    responses.extend(
        [
            FakeResponse("resp-1", [call_seattle, call_boston], prompt_tokens=10, candidate_tokens=2),
            FakeResponse("resp-2", [call_denver], prompt_tokens=20, candidate_tokens=2),
        ]
    )

    def get_weather(location: str) -> str:
        """Get the current weather."""
        return f"Sunny in {location}"

    function_map = {"get_weather": get_weather}
    with (
        patch.object(models.Models, "_generate_content_with_continuation", fake_generate),
        patch.object(_extra_utils, "get_function_response_parts", fake_dispatch),
        _patch_automatic_function_calling(tracer=isolated_tracer, record_usage=False),
        isolated_tracer.start_as_current_span("google_genai attribution check") as parent,
    ):
        response_1 = models.Models._generate_content_with_continuation(
            None, model="gemini-2.0-flash", contents="Weather in Seattle and Boston?"
        )
        _extra_utils.get_function_response_parts(response_1, function_map)
        response_2 = models.Models._generate_content_with_continuation(
            None, model="gemini-2.0-flash", contents="Weather in Denver?"
        )
        _extra_utils.get_function_response_parts(response_2, function_map)

    spans = isolated_exporter.get_finished_spans()
    generation_spans = [
        span
        for span in spans
        if span.name.startswith("generate_content ")
        and span.attributes.get("gen_ai.operation.name") == "generate_content"
    ]
    tool_spans = [
        span
        for span in spans
        if span.name.startswith("execute_tool ") and span.attributes.get("gen_ai.operation.name") == "execute_tool"
    ]

    assert len(generation_spans) == 2
    assert len(tool_spans) == 3
    generations_by_response = {span.attributes["gen_ai.response.id"]: span for span in generation_spans}
    expected_response_by_call = {"call-1": "resp-1", "call-2": "resp-1", "call-3": "resp-2"}
    assert {span.attributes.get("gen_ai.tool.call.id") for span in tool_spans} == set(expected_response_by_call)
    for tool_span in tool_spans:
        call_id = tool_span.attributes["gen_ai.tool.call.id"]
        expected_generation = generations_by_response[expected_response_by_call[call_id]]
        assert len(tool_span.links) == 1
        assert tool_span.links[0].context.trace_id == expected_generation.context.trace_id
        assert tool_span.links[0].context.span_id == expected_generation.context.span_id
        assert tool_span.links[0].attributes["gen_ai.attribution.link_type"] == "CAUSED_BY_GENERATION"
    assert all(tool_span.parent.trace_id == parent.context.trace_id for tool_span in tool_spans)
    assert all(tool_span.parent.span_id == parent.context.span_id for tool_span in tool_spans)


def _assert_real_tool_call_attribution(span_exporter, first_span, tool_name, expected_tool_calls):
    """Assert every real Google GenAI tool call links to its originating generation."""
    spans = span_exporter.get_finished_spans()[first_span:]
    parents = [span for span in spans if span.name == "google_genai generate_content"]
    generations = [
        span
        for span in spans
        if span.name.startswith("generate_content ")
        and span.attributes.get("gen_ai.operation.name") == "generate_content"
    ]
    tools = [span for span in spans if span.attributes.get("gen_ai.operation.name") == "execute_tool"]

    assert len(parents) == 1
    assert generations
    assert tools
    expected_by_call = dict(expected_tool_calls)
    assert expected_by_call
    assert None not in expected_by_call
    assert len(expected_by_call) == len(expected_tool_calls)
    actual_by_call = {span.attributes.get("gen_ai.tool.call.id"): span for span in tools}
    assert None not in actual_by_call
    assert len(actual_by_call) == len(tools)
    assert set(actual_by_call) == set(expected_by_call)
    for call_id, tool in actual_by_call.items():
        expected_generation = expected_by_call[call_id]
        assert expected_generation is not None and expected_generation.is_valid
        assert any(
            generation.context.trace_id == expected_generation.trace_id
            and generation.context.span_id == expected_generation.span_id
            for generation in generations
        )
        assert len(tool.links) == 1
        link = tool.links[0]
        assert link.context.trace_id == expected_generation.trace_id
        assert link.context.span_id == expected_generation.span_id
        assert link.attributes["gen_ai.attribution.link_type"] == "CAUSED_BY_GENERATION"
        assert tool.parent.trace_id == parents[0].context.trace_id
        assert tool.parent.span_id == parents[0].context.span_id


# Maps Google `MediaModality` values to the `gen_ai.usage.<modality>.*` suffix.
_MODALITY_MAP = {
    "TEXT": "text",
    "IMAGE": "image",
    "AUDIO": "audio",
}


def _entry_modality(entry):
    raw = getattr(entry, "modality", None)
    name = getattr(raw, "name", str(raw)).split(".")[-1].upper()
    return _MODALITY_MAP.get(name)


def _modality_usage_attributes(usage_metadata):
    """Map Google per-modality token details to `gen_ai.usage.<modality>.*` attributes."""
    attrs = {}
    for details, suffix in (
        (getattr(usage_metadata, "prompt_tokens_details", None), "input_tokens"),
        (getattr(usage_metadata, "candidates_tokens_details", None), "output_tokens"),
        (getattr(usage_metadata, "cache_tokens_details", None), "cache_read.input_tokens"),
    ):
        for entry in details or []:
            modality = _entry_modality(entry)
            count = getattr(entry, "token_count", None)
            if modality and count:
                attrs[f"gen_ai.usage.{modality}.{suffix}"] = count
    return attrs


def _usage_attributes(um):
    """All `gen_ai.usage.*` attributes derivable from Google usage metadata.

    Returned as a dict so the exact same attributes can be set on both the span
    and the inference-details event.
    """
    attrs = {}
    reasoning_tokens = getattr(um, "thoughts_token_count", None) or 0
    cache_read_tokens = getattr(um, "cached_content_token_count", None) or 0
    # Tool-use tokens are reported separately from prompt_token_count, so add
    # them to get the total input token count.
    tool_use_tokens = getattr(um, "tool_use_prompt_token_count", None) or 0
    if um.prompt_token_count:
        # prompt_token_count already includes cached content.
        attrs["gen_ai.usage.input_tokens"] = um.prompt_token_count + tool_use_tokens
    # Google reports "thoughts" (reasoning) tokens separately from the visible
    # candidates, so include them in the output token total.
    output_tokens = (um.candidates_token_count or 0) + reasoning_tokens
    if output_tokens:
        attrs["gen_ai.usage.output_tokens"] = output_tokens
    if cache_read_tokens:
        attrs["gen_ai.usage.cache_read.input_tokens"] = cache_read_tokens
    if reasoning_tokens:
        attrs["gen_ai.usage.reasoning.output_tokens"] = reasoning_tokens
    attrs.update(_modality_usage_attributes(um))
    return attrs


def _usage_metric_attributes(request_model, response):
    """Build the attributes shared by every inference usage instrument."""
    attributes = {
        "gen_ai.operation.name": "generate_content",
        "gen_ai.provider.name": "gcp.gemini",
        "gen_ai.request.model": request_model,
    }
    if response.model_version:
        attributes["gen_ai.response.model"] = response.model_version
    return attributes


def _add_by_modality(counter, total, suffix, usage, metric_attributes):
    """Split `total` across the modalities Google reported for `suffix`.

    Whatever the per-modality entries leave unaccounted for goes to `unknown`:
    tool-use prompt tokens and reasoning tokens are counted in the totals but
    carry no modality of their own.
    """
    remainder = total
    for modality in _MODALITY_MAP.values():
        count = usage.get(f"gen_ai.usage.{modality}.{suffix}")
        if count is not None and count > 0:
            counter.add(count, {**metric_attributes, "gen_ai.token.modality": modality})
            remainder -= count
    if remainder > 0:
        counter.add(remainder, {**metric_attributes, "gen_ai.token.modality": "unknown"})


def _record_inference_usage(usage, metric_attributes):
    """Record the usage instruments from the same `gen_ai.usage.*` values the span carries."""
    input_tokens = usage.get("gen_ai.usage.input_tokens")
    if input_tokens is not None:
        _operation_input_tokens.record(input_tokens, metric_attributes)
        _add_by_modality(_input_tokens, input_tokens, "input_tokens", usage, metric_attributes)
    output_tokens = usage.get("gen_ai.usage.output_tokens")
    if output_tokens is not None:
        _operation_output_tokens.record(output_tokens, metric_attributes)
        _add_by_modality(_output_tokens, output_tokens, "output_tokens", usage, metric_attributes)
    cache_read_tokens = usage.get("gen_ai.usage.cache_read.input_tokens")
    if cache_read_tokens is not None and cache_read_tokens > 0:
        _add_by_modality(
            _cache_read_input_tokens, cache_read_tokens, "cache_read.input_tokens", usage, metric_attributes
        )
    reasoning_tokens = usage.get("gen_ai.usage.reasoning.output_tokens")
    if reasoning_tokens is not None and reasoning_tokens > 0:
        _reasoning_output_tokens.add(reasoning_tokens, metric_attributes)


def _serialize_part(part):
    """Convert a Google GenAI Part (or string) to an OTel GenAI message part dict."""
    if isinstance(part, str):
        return {"type": "text", "content": part}
    function_call = getattr(part, "function_call", None)
    if function_call is not None:
        item = {
            "type": "tool_call",
            "name": function_call.name,
            "arguments": dict(function_call.args or {}),
        }
        if getattr(function_call, "id", None):
            item["id"] = function_call.id
        return item
    function_response = getattr(part, "function_response", None)
    if function_response is not None:
        item = {
            "type": "tool_call_response",
            "response": function_response.response,
        }
        if getattr(function_response, "id", None):
            item["id"] = function_response.id
        return item
    text = getattr(part, "text", None)
    if text is not None:
        if getattr(part, "thought", False):
            return {"type": "reasoning", "content": text}
        return {"type": "text", "content": text}
    return None


def _serialize_contents(contents):
    """Convert Google GenAI request contents into OTel `gen_ai.input.messages`."""
    if contents is None:
        return []
    if isinstance(contents, str):
        return [{"role": "user", "parts": [{"type": "text", "content": contents}]}]
    items = contents if isinstance(contents, (list, tuple)) else [contents]
    messages = []
    for item in items:
        if isinstance(item, str):
            messages.append({"role": "user", "parts": [{"type": "text", "content": item}]})
        elif hasattr(item, "parts"):
            parts = [serialized for raw in (item.parts or []) if (serialized := _serialize_part(raw)) is not None]
            messages.append({"role": getattr(item, "role", None) or "user", "parts": parts})
        elif isinstance(item, dict):
            raw_parts = item.get("parts") or []
            parts = [serialized for raw in raw_parts if (serialized := _serialize_part(raw)) is not None]
            messages.append({"role": item.get("role") or "user", "parts": parts})
    return messages


def _serialize_output_messages(response):
    """Convert Google GenAI response candidates into OTel `gen_ai.output.messages`."""
    candidate = response.candidates[0] if getattr(response, "candidates", None) else None
    content = getattr(candidate, "content", None) if candidate is not None else None
    if content is not None:
        parts = [serialized for raw in (content.parts or []) if (serialized := _serialize_part(raw)) is not None]
        if not parts and getattr(response, "text", None):
            parts = [{"type": "text", "content": response.text}]
        return [{"role": getattr(content, "role", None) or "model", "parts": parts}]
    if getattr(response, "text", None):
        return [{"role": "model", "parts": [{"type": "text", "content": response.text}]}]
    return []


def _emit_inference_event(request_model, input_messages, output_messages, response, usage):
    """Emit an inference-details event carrying the same usage attributes as the span."""
    event_attrs = {
        "gen_ai.operation.name": "generate_content",
        "gen_ai.provider.name": "gcp.gemini",
        "gen_ai.request.model": request_model,
        "gen_ai.input.messages": input_messages,
        "gen_ai.output.messages": output_messages,
    }
    if response.model_version:
        event_attrs["gen_ai.response.model"] = response.model_version
    if response.candidates and response.candidates[0].finish_reason:
        event_attrs["gen_ai.response.finish_reasons"] = [str(response.candidates[0].finish_reason)]
    event_attrs.update(usage)
    reference_event_logger().emit(
        event_name="gen_ai.client.inference.operation.details",
        body="Inference operation details",
        attributes=event_attrs,
    )


def run_chat():
    """Scenario: basic chat completion with reference implementation."""
    from google import genai
    from google.genai import types

    print("  [chat] basic chat completion via Google GenAI (reference implementation)")
    client = genai.Client(
        api_key="mock-key",
        http_options=types.HttpOptions(
            base_url=MOCK_BASE_URL,
            api_version="v1beta",
        ),
    )
    request_model = "gemini-2.0-flash"
    span_attributes = {
        "gen_ai.operation.name": "generate_content",
        "gen_ai.provider.name": "gcp.gemini",
        "gen_ai.request.model": request_model,
        "server.address": _SERVER_ADDRESS,
    }
    with _reference_tracer.start_as_current_span(
        "generate_content gemini-2.0-flash", kind=SpanKind.CLIENT, attributes=span_attributes
    ) as span:
        prompt_text = "Say hello."
        response = client.models.generate_content(
            model=request_model,
            contents=prompt_text,
        )
        if response.response_id:
            span.set_attribute("gen_ai.response.id", response.response_id)
        if response.model_version:
            span.set_attribute("gen_ai.response.model", response.model_version)
        if response.candidates and response.candidates[0].finish_reason:
            span.set_attribute("gen_ai.response.finish_reasons", [str(response.candidates[0].finish_reason)])
        usage = {}
        if hasattr(response, "usage_metadata") and response.usage_metadata:
            usage = _usage_attributes(response.usage_metadata)
            for attr, value in usage.items():
                span.set_attribute(attr, value)
            _record_inference_usage(usage, _usage_metric_attributes(request_model, response))

        input_messages = [{"role": "user", "parts": [{"type": "text", "content": prompt_text}]}]
        output_messages = [
            {
                "role": response.candidates[0].content.role,
                "parts": [{"type": "text", "content": response.text}],
            }
        ]
        _emit_inference_event(request_model, input_messages, output_messages, response, usage)

        print(f"    -> {response.text[:60]}")


def run_chat_system_instruction_parts():
    """Scenario: chat with a system instruction that has a part semantic conventions don't document.

    The Gemini API accepts only text system instructions, but the SDK type takes any
    `Content`. Non-text parts are recorded as `_OTHER` with their wire field name as
    `type_original`. An empty part, which is also what the SDK returns for part types
    it doesn't know, has no wire field, so its fully qualified type name is recorded.
    """
    from google import genai
    from google.genai import types

    print("  [chat_system_instruction_parts] system instruction with an undocumented part")
    client = genai.Client(
        api_key="mock-key",
        http_options=types.HttpOptions(
            base_url=MOCK_BASE_URL,
            api_version="v1beta",
        ),
    )
    request_model = "gemini-2.0-flash"
    system_instruction = types.Content(
        parts=[
            types.Part(text="You are a helpful bot."),
            types.Part(executable_code=types.ExecutableCode(language="PYTHON", code="print('hello')")),
            types.Part(),
        ]
    )
    span_attributes = {
        "gen_ai.operation.name": "generate_content",
        "gen_ai.provider.name": "gcp.gemini",
        "gen_ai.request.model": request_model,
        "server.address": _SERVER_ADDRESS,
    }
    with _reference_tracer.start_as_current_span(
        "generate_content gemini-2.0-flash", kind=SpanKind.CLIENT, attributes=span_attributes
    ) as span:
        system_instructions = []
        for part in system_instruction.parts:
            if part.text is not None:
                system_instructions.append({"type": "text", "content": part.text})
            else:
                fields = part.model_dump(exclude_none=True, by_alias=True)
                type_original = next(iter(fields), None) or f"{type(part).__module__}.{type(part).__qualname__}"
                system_instructions.append({"type": "_OTHER", "type_original": type_original})
        span.set_attribute("gen_ai.system_instructions", system_instructions)

        response = client.models.generate_content(
            model=request_model,
            contents="Say hello.",
            config=types.GenerateContentConfig(system_instruction=system_instruction),
        )
        if response.response_id:
            span.set_attribute("gen_ai.response.id", response.response_id)
        if response.model_version:
            span.set_attribute("gen_ai.response.model", response.model_version)
        if response.candidates and response.candidates[0].finish_reason:
            span.set_attribute("gen_ai.response.finish_reasons", [str(response.candidates[0].finish_reason)])
        if response.usage_metadata:
            usage = _usage_attributes(response.usage_metadata)
            for attr, value in usage.items():
                span.set_attribute(attr, value)
            _record_inference_usage(usage, _usage_metric_attributes(request_model, response))

        print(f"    -> {response.text[:60]}")


def run_interactions_continuation():
    """Scenario: Google GenAI Interactions API continuation."""
    from google import genai
    from google.genai import types

    print("  [interactions_continuation] interactions continuation via Google GenAI (reference implementation)")
    client = genai.Client(
        api_key="mock-key",
        http_options=types.HttpOptions(
            base_url=MOCK_BASE_URL,
            api_version="v1beta",
        ),
    )
    request_model = "gemini-2.0-flash"
    initial_interaction = client.interactions.create(
        model=request_model,
        input="Initial prompt.",
    )
    previous_interaction_id = initial_interaction.id

    prompt_text = "Follow up prompt."
    span_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "gcp.gemini",
        "gen_ai.request.model": request_model,
        "gen_ai.request.previous_response.id": previous_interaction_id,
        "server.address": _SERVER_ADDRESS,
        "server.port": _SERVER_PORT,
    }
    with _reference_tracer.start_as_current_span(
        f"chat {request_model}", kind=SpanKind.CLIENT, attributes=span_attributes, record_exception=False
    ) as span:
        try:
            interaction = client.interactions.create(
                model=request_model,
                previous_interaction_id=previous_interaction_id,
                input=prompt_text,
            )
        except Exception as e:
            span.set_status(StatusCode.ERROR, str(e))
            span.set_attribute("error.type", type(e).__qualname__)
            raise
        if interaction.id:
            span.set_attribute("gen_ai.response.id", interaction.id)
        metric_attributes = {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "gcp.gemini",
            "gen_ai.request.model": request_model,
        }
        if interaction.model:
            span.set_attribute("gen_ai.response.model", str(interaction.model))
            metric_attributes["gen_ai.response.model"] = str(interaction.model)
        usage = {}
        if interaction.usage:
            if interaction.usage.total_input_tokens:
                usage["gen_ai.usage.input_tokens"] = interaction.usage.total_input_tokens
            if interaction.usage.total_output_tokens:
                usage["gen_ai.usage.output_tokens"] = interaction.usage.total_output_tokens
        for attr, value in usage.items():
            span.set_attribute(attr, value)
        _record_inference_usage(usage, metric_attributes)

        event_attrs = {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "gcp.gemini",
            "gen_ai.request.model": request_model,
            "gen_ai.request.previous_response.id": previous_interaction_id,
            "gen_ai.input.messages": [{"role": "user", "parts": [{"type": "text", "content": prompt_text}]}],
        }
        if interaction.output_text is not None:
            event_attrs["gen_ai.output.messages"] = [
                {
                    "parts": [{"type": "text", "content": interaction.output_text}],
                }
            ]
        if interaction.id:
            event_attrs["gen_ai.response.id"] = interaction.id
        if interaction.model:
            event_attrs["gen_ai.response.model"] = str(interaction.model)
        event_attrs.update(usage)
        reference_event_logger().emit(
            event_name="gen_ai.client.inference.operation.details",
            body="Inference operation details",
            attributes=event_attrs,
        )
        print(f"    -> previous_response_id: {previous_interaction_id}")


def run_agent_interaction(stream=False):
    """Scenario: invoke a Gemini managed agent through the Interactions API (`agent=` flavor).

    The agent runs server-side, so only the client invoke_agent operation is instrumentable here.
    """
    from google import genai
    from google.genai import types
    from google.genai.interactions import Interaction

    print(f"  [agent_interaction] Google GenAI: invoke agent via Interactions API (stream={stream})")
    client = genai.Client(
        api_key="mock-key",
        http_options=types.HttpOptions(
            base_url=MOCK_BASE_URL,
            api_version="v1beta",
        ),
    )
    agent = "deep-research-pro-preview-12-2025"
    span_attributes = {
        "gen_ai.operation.name": "invoke_agent",
        "gen_ai.provider.name": "gcp.gemini",
        "gen_ai.agent.name": agent,
        "server.address": _SERVER_ADDRESS,
        "server.port": _SERVER_PORT,
    }
    metric_attributes = dict(span_attributes)
    if stream:
        span_attributes["gen_ai.request.stream"] = True
    start_time = time.perf_counter()
    with _reference_tracer.start_as_current_span(
        f"invoke_agent {agent}", kind=SpanKind.CLIENT, attributes=span_attributes, record_exception=False
    ) as span:
        try:
            if stream:
                interaction_stream = client.interactions.create(
                    agent=agent,
                    input="Research the history of the transistor.",
                    background=True,
                    stream=True,
                )
                # The mock server answers streaming requests with a plain Interaction.
                if isinstance(interaction_stream, Interaction):
                    interaction = interaction_stream
                else:
                    interaction = None
                    for event in interaction_stream:
                        if event.event_type == "interaction.completed":
                            interaction = event.interaction
            else:
                interaction = client.interactions.create(
                    agent=agent,
                    input="Research the history of the transistor.",
                )
            if interaction is not None:
                if stream and interaction.id:
                    span.set_attribute("gen_ai.response.id", interaction.id)
                if interaction.usage:
                    if interaction.usage.total_input_tokens:
                        span.set_attribute("gen_ai.usage.input_tokens", interaction.usage.total_input_tokens)
                    if interaction.usage.total_output_tokens:
                        span.set_attribute("gen_ai.usage.output_tokens", interaction.usage.total_output_tokens)
                print(f"    -> {interaction.id} ({interaction.status})")
        except Exception as e:
            span.set_status(StatusCode.ERROR, str(e))
            span.set_attribute("error.type", f"{type(e).__module__}.{type(e).__qualname__}")
            metric_attributes["error.type"] = f"{type(e).__module__}.{type(e).__qualname__}"
            reference_event_logger().emit(
                event_name="gen_ai.client.invoke_agent.exception",
                severity_number=SeverityNumber.WARN,
                exception=e,
            )
            raise
        finally:
            _invoke_agent_duration.record(time.perf_counter() - start_time, metric_attributes)


def run_chat_tool_call(fail=False):
    """Scenario: chat with tool calling with reference implementation.

    With `fail=True` the tool raises; automatic function calling catches the
    exception and returns it as `{"error": ...}` in the function response.
    """
    from google import genai
    from google.genai import types

    print(f"  [chat_tool_call] chat with tool calling via Google GenAI (fail={fail}) (reference implementation)")
    client = genai.Client(
        api_key="mock-key",
        http_options=types.HttpOptions(
            base_url=MOCK_BASE_URL,
            api_version="v1beta",
        ),
    )
    request_model = "gemini-2.0-flash"

    def get_weather(location: str) -> str:
        """Get the current weather.

        Args:
            location: City name
        """
        return f"Sunny in {location}"

    def get_forecast(location: str) -> str:
        """Get the weather forecast.

        Args:
            location: City name
        """
        raise ValueError(f"Forecast is not available for {location}")

    tool = get_forecast if fail else get_weather
    tools = [tool]
    tool_definitions = [
        {
            "type": "function",
            "name": tool.__name__,
            "description": tool.__doc__.strip().splitlines()[0].rstrip("."),
            "parameters": {
                "type": "object",
                "properties": {"location": {"type": "string", "description": "City name"}},
                "required": ["location"],
            },
        }
    ]

    def _emit_generation_event(model, contents, resp, usage):
        input_messages = _serialize_contents(contents)
        output_messages = _serialize_output_messages(resp)
        _emit_inference_event(model, input_messages, output_messages, resp, usage)

    observed_tool_calls = []
    with (
        _reference_tracer.start_as_current_span("google_genai generate_content"),
        _patch_automatic_function_calling(
            tool_definitions=tool_definitions,
            emit_event=_emit_generation_event,
            observed_tool_calls=observed_tool_calls,
        ),
    ):
        response = client.models.generate_content(
            model=request_model,
            contents="What's the weather in Seattle?",
            config=types.GenerateContentConfig(tools=tools),
        )

    tool_call = None
    if response.candidates and response.candidates[0].content.parts:
        part = response.candidates[0].content.parts[0]
        if hasattr(part, "function_call") and part.function_call:
            tool_call = part.function_call
    print(f"    -> tool_call: {tool_call.name}" if tool_call else f"    -> {response.text[:60]}")
    return observed_tool_calls


def run_chat_multimodal():
    """Scenario: multimodal (text + image + audio) input, per-modality usage."""
    from google import genai
    from google.genai import types

    print("  [chat_multimodal] multimodal input chat via Google GenAI (reference implementation)")
    client = genai.Client(
        api_key="mock-key",
        http_options=types.HttpOptions(base_url=MOCK_BASE_URL, api_version="v1beta"),
    )
    request_model = "gemini-2.0-flash"
    # Payload bytes are ignored by the mock, which only inspects the MIME type.
    blob = b"\x00" * 16
    span_attributes = {
        "gen_ai.operation.name": "generate_content",
        "gen_ai.provider.name": "gcp.gemini",
        "gen_ai.request.model": request_model,
        "server.address": _SERVER_ADDRESS,
    }
    with _reference_tracer.start_as_current_span(
        "generate_content gemini-2.0-flash", kind=SpanKind.CLIENT, attributes=span_attributes
    ) as span:
        response = client.models.generate_content(
            model=request_model,
            contents=[
                "Summarize the attached media.",
                types.Part.from_bytes(data=blob, mime_type="image/png"),
                types.Part.from_bytes(data=blob, mime_type="audio/wav"),
            ],
        )
        if response.response_id:
            span.set_attribute("gen_ai.response.id", response.response_id)
        if response.model_version:
            span.set_attribute("gen_ai.response.model", response.model_version)
        if response.candidates and response.candidates[0].finish_reason:
            span.set_attribute("gen_ai.response.finish_reasons", [str(response.candidates[0].finish_reason)])
        usage = {}
        if hasattr(response, "usage_metadata") and response.usage_metadata:
            usage = _usage_attributes(response.usage_metadata)
            for attr, value in usage.items():
                span.set_attribute(attr, value)
            _record_inference_usage(usage, _usage_metric_attributes(request_model, response))

        input_messages = [
            {
                "role": "user",
                "parts": [
                    {"type": "text", "content": "Summarize the attached media."},
                    {"type": "blob", "mime_type": "image/png", "modality": "image", "content": blob},
                    {"type": "blob", "mime_type": "audio/wav", "modality": "audio", "content": blob},
                ],
            }
        ]
        output_messages = [
            {
                "role": response.candidates[0].content.role,
                "parts": [{"type": "text", "content": response.text}],
            }
        ]
        _emit_inference_event(request_model, input_messages, output_messages, response, usage)
        print("    -> multimodal usage captured")


def run_generate_media():
    """Scenario: image + audio output generation, emitting per-modality output usage."""
    from google import genai
    from google.genai import types

    print("  [generate_media] media generation via Google GenAI (reference implementation)")
    client = genai.Client(
        api_key="mock-key",
        http_options=types.HttpOptions(base_url=MOCK_BASE_URL, api_version="v1beta"),
    )
    request_model = "gemini-2.0-flash"
    # (label, requested output modalities) -> exercises image and audio output token counts.
    for label, modalities in (("image", ["TEXT", "IMAGE"]), ("audio", ["AUDIO"])):
        span_attributes = {
            "gen_ai.operation.name": "generate_content",
            "gen_ai.provider.name": "gcp.gemini",
            "gen_ai.request.model": request_model,
            "server.address": _SERVER_ADDRESS,
        }
        with _reference_tracer.start_as_current_span(
            "generate_content gemini-2.0-flash", kind=SpanKind.CLIENT, attributes=span_attributes
        ) as span:
            response = client.models.generate_content(
                model=request_model,
                contents=f"Generate {label} output.",
                config=types.GenerateContentConfig(response_modalities=modalities),
            )
            if response.response_id:
                span.set_attribute("gen_ai.response.id", response.response_id)
            if response.model_version:
                span.set_attribute("gen_ai.response.model", response.model_version)
            if response.candidates and response.candidates[0].finish_reason:
                span.set_attribute("gen_ai.response.finish_reasons", [str(response.candidates[0].finish_reason)])
            usage = {}
            if hasattr(response, "usage_metadata") and response.usage_metadata:
                usage = _usage_attributes(response.usage_metadata)
                for attr, value in usage.items():
                    span.set_attribute(attr, value)
                _record_inference_usage(usage, _usage_metric_attributes(request_model, response))

            input_messages = [{"role": "user", "parts": [{"type": "text", "content": f"Generate {label} output."}]}]
            output_parts = []
            for part in (response.candidates[0].content.parts if response.candidates else []) or []:
                if getattr(part, "text", None):
                    output_parts.append({"type": "text", "content": part.text})
                elif getattr(part, "inline_data", None):
                    mime_type = part.inline_data.mime_type
                    output_parts.append(
                        {
                            "type": "blob",
                            "mime_type": mime_type,
                            # e.g. "image/png" -> "image", "audio/wav" -> "audio"
                            "modality": mime_type.split("/", 1)[0],
                            "content": part.inline_data.data,
                        }
                    )
            output_messages = [
                {
                    "role": response.candidates[0].content.role,
                    "parts": output_parts,
                }
            ]
            _emit_inference_event(request_model, input_messages, output_messages, response, usage)
            print(f"    -> {label} output usage captured")


def run_chat_streaming():
    """Scenario: streaming chat completion with reference implementation."""
    from google import genai
    from google.genai import types

    print("  [chat_streaming] streaming chat via Google GenAI (reference implementation)")
    client = genai.Client(
        api_key="mock-key",
        http_options=types.HttpOptions(
            base_url=MOCK_BASE_URL,
            api_version="v1beta",
        ),
    )
    request_model = "gemini-2.0-flash"
    span_attributes_3 = {
        "gen_ai.operation.name": "generate_content",
        "gen_ai.provider.name": "gcp.gemini",
        "gen_ai.request.model": request_model,
        "server.address": _SERVER_ADDRESS,
    }
    with _reference_tracer.start_as_current_span(
        "generate_content gemini-2.0-flash", kind=SpanKind.CLIENT, attributes=span_attributes_3
    ) as span:
        text = ""
        model_version = None
        response_id = None
        last_chunk = None
        for chunk in client.models.generate_content_stream(
            model=request_model,
            contents="Tell me a joke.",
        ):
            if chunk.text:
                text += chunk.text
            if chunk.model_version:
                model_version = chunk.model_version
            response_id = response_id or chunk.response_id
            last_chunk = chunk
        if response_id:
            span.set_attribute("gen_ai.response.id", response_id)
        if model_version:
            span.set_attribute("gen_ai.response.model", model_version)
        if last_chunk and last_chunk.candidates and last_chunk.candidates[0].finish_reason:
            span.set_attribute("gen_ai.response.finish_reasons", [str(last_chunk.candidates[0].finish_reason)])
        if last_chunk and hasattr(last_chunk, "usage_metadata") and last_chunk.usage_metadata:
            span.set_attributes(_usage_attributes(last_chunk.usage_metadata))
        print(f"    -> {text[:60]}")


def run_embeddings():
    """Scenario: embedding generation with reference implementation."""
    from google import genai
    from google.genai import types

    print("  [embeddings] embedding generation via Google GenAI (reference implementation)")
    client = genai.Client(
        api_key="mock-key",
        http_options=types.HttpOptions(
            base_url=MOCK_BASE_URL,
            api_version="v1beta",
        ),
    )
    request_model = "text-embedding-004"
    span_attributes_4 = {
        "gen_ai.operation.name": "embeddings",
        "gen_ai.provider.name": "gcp.gemini",
        "gen_ai.request.model": request_model,
        "server.address": _SERVER_ADDRESS,
    }
    start_time = time.perf_counter()
    metric_attributes = dict(span_attributes_4)
    with _reference_tracer.start_as_current_span(
        "embeddings text-embedding-004",
        kind=SpanKind.CLIENT,
        attributes=span_attributes_4,
        record_exception=False,
    ) as span:
        try:
            # The SDK exposes no input-token usage for this response.
            response = client.models.embed_content(
                model=request_model,
                contents="Hello, world!",
            )
            if response.embeddings and response.embeddings[0].values is not None:
                span.set_attribute("gen_ai.embeddings.dimension.count", len(response.embeddings[0].values))
            print(f"    -> embedding dim: {len(response.embeddings[0].values)}")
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


def run_create_agent():
    """Scenario: create a remote agent via Google GenAI (`client.agents.create`).

    The agent runs server-side, so only the client operation is instrumentable here.
    """
    from google import genai
    from google.genai import types
    from google.genai.agents import AgentConfig

    print("  [create_agent] Google GenAI: create agent")
    agent_name = "reference-agent"
    agent_description = "Reference managed agent."
    agent_system = "You are a helpful assistant."
    agent_config = AgentConfig(model="gemini-4-carbon")

    client = genai.Client(
        api_key="mock-key",
        http_options=types.HttpOptions(
            base_url=MOCK_BASE_URL,
            api_version="v1beta",
        ),
    )

    span_attributes = {
        "gen_ai.operation.name": "create_agent",
        "gen_ai.provider.name": "gcp.gemini",
        "gen_ai.request.model": agent_config.model,
        "gen_ai.agent.name": agent_name,
        "server.address": _SERVER_ADDRESS,
    }
    with _reference_tracer.start_as_current_span(
        f"create_agent {agent_name}", kind=SpanKind.CLIENT, attributes=span_attributes
    ) as span:
        span.set_attribute("gen_ai.agent.description", agent_description)
        span.set_attribute("gen_ai.system_instructions", [{"type": "text", "content": agent_system}])
        try:
            agent = client.agents.create(
                id=agent_name,
                base_agent="antigravity-preview-09-2026",
                agent_config=agent_config,
                description=agent_description,
                system_instruction=agent_system,
            )
            if agent.name:
                span.set_attribute("gen_ai.agent.id", agent.name.split("/")[-1])
            print(f"    -> {agent.name}")
        except Exception as e:
            span.set_status(StatusCode.ERROR, str(e))
            raise


def main():
    print("=== Reference Implementation: Google GenAI ===")

    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    tp, lp, mp = setup_otel()
    span_exporter = InMemorySpanExporter()
    tp.add_span_processor(SimpleSpanProcessor(span_exporter))
    # NO instrument() call - reference implementation only

    run_chat()
    run_chat_system_instruction_parts()
    run_interactions_continuation()
    run_agent_interaction(stream=True)
    first_span = len(span_exporter.get_finished_spans())
    observed_tool_calls = run_chat_tool_call()
    _assert_real_tool_call_attribution(span_exporter, first_span, "get_weather", observed_tool_calls)
    first_span = len(span_exporter.get_finished_spans())
    observed_tool_calls = run_chat_tool_call(fail=True)
    _assert_real_tool_call_attribution(span_exporter, first_span, "get_forecast", observed_tool_calls)
    _check_tool_call_attribution()
    run_chat_multimodal()
    run_generate_media()
    run_chat_streaming()
    run_embeddings()
    run_create_agent()
    run_agent_interaction()

    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()
