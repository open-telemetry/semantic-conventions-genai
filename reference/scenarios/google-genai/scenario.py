"""Reference implementation for Google GenAI.

Exercises: chat, chat_streaming, embeddings, create_agent, invoke_agent
against a mock Google GenAI server, with manual OTel spans.
"""

import os
import time
from contextlib import contextmanager
from urllib.parse import urlparse

from opentelemetry._logs import SeverityNumber
from opentelemetry.trace import Link, NonRecordingSpan, SpanKind, StatusCode, set_span_in_context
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
def _capture_generation_and_tool_spans(
    observed_tool_calls=None, observed_generations=None, observed_generation_inputs=None, tool_definitions=None
):
    """Capture each SDK generation and link its dispatched tools to that exact response."""
    from google.genai import _extra_utils, models

    original_generate = models.Models._generate_content_with_continuation
    original_dispatch = _extra_utils.get_function_response_parts
    contexts_by_response = {}

    def generate_with_span(self, *, model, contents, config=None):
        attributes = {
            "gen_ai.operation.name": "generate_content",
            "gen_ai.provider.name": "gcp.gemini",
            "gen_ai.request.model": model,
            "server.address": _SERVER_ADDRESS,
        }
        if observed_generation_inputs is not None:
            observed_generation_inputs.append(contents)
        with _reference_tracer.start_as_current_span(
            f"generate_content {model}", kind=SpanKind.CLIENT, attributes=attributes
        ) as generation_span:
            if tool_definitions:
                generation_span.set_attribute("gen_ai.tool.definitions", tool_definitions)
            response = original_generate(self, model=model, contents=contents, config=config)
            if response is None:
                return response

            if response.response_id:
                generation_span.set_attribute("gen_ai.response.id", response.response_id)
            if response.model_version:
                generation_span.set_attribute("gen_ai.response.model", response.model_version)
            if response.candidates and response.candidates[0].finish_reason:
                generation_span.set_attribute(
                    "gen_ai.response.finish_reasons", [str(response.candidates[0].finish_reason)]
                )
            usage = _usage_attributes(response.usage_metadata) if response.usage_metadata else {}
            for key, value in usage.items():
                generation_span.set_attribute(key, value)
            if usage:
                _record_inference_usage(usage, _usage_metric_attributes(model, response))

            context = generation_span.get_span_context()
            generation_index = None
            if observed_generations is not None:
                generation_index = len(observed_generations)
                observed_generations.append(context)
            candidate = response.candidates[0] if response.candidates else None
            parts = (candidate.content.parts if candidate and candidate.content else None) or []
            calls = []
            for part in parts:
                call = getattr(part, "function_call", None)
                if call is not None and getattr(call, "name", None):
                    calls.append(call)
            if calls:
                contexts_by_response[id(response)] = (response, context)
                if observed_tool_calls is not None:
                    for call in calls:
                        observed_tool_calls.append((getattr(call, "id", None), generation_index))
            return response

    def dispatch_tools(response, function_map):
        results = []
        stored = contexts_by_response.pop(id(response), None)
        generation_context = stored[1] if stored is not None and stored[0] is response else None
        candidate = response.candidates[0] if response.candidates else None
        parts = (candidate.content.parts if candidate and candidate.content else None) or []

        for part in parts:
            call = getattr(part, "function_call", None)
            if call is None or not getattr(call, "name", None):
                continue
            function = function_map.get(call.name)
            if function is None:
                continue

            attributes = {
                "gen_ai.operation.name": "execute_tool",
                "gen_ai.tool.name": call.name,
                "gen_ai.tool.type": "function",
            }
            if getattr(call, "id", None):
                attributes["gen_ai.tool.call.id"] = call.id
            description = (getattr(function, "__doc__", "") or "").strip().splitlines()
            if description:
                attributes["gen_ai.tool.description"] = description[0]
            links = (
                [
                    Link(
                        generation_context,
                        attributes={"gen_ai.attribution.link_type": "CAUSED_BY_GENERATION"},
                    )
                ]
                if generation_context is not None and generation_context.is_valid
                else []
            )

            with _reference_tracer.start_as_current_span(
                f"execute_tool {call.name}",
                attributes=attributes,
                links=links,
                record_exception=False,
            ) as tool_span:
                try:
                    tool_span.set_attribute("gen_ai.tool.call.arguments", dict(call.args or {}))
                    isolated_response = response.model_copy(deep=True)
                    isolated_response.candidates[0].content.parts = [part]
                    tool_results = original_dispatch(isolated_response, function_map)
                    for tool_result in tool_results:
                        result = tool_result.function_response.response
                        if "result" in result:
                            tool_span.set_attribute("gen_ai.tool.call.result", {"value": result["result"]})
                        else:
                            tool_span.set_attribute("gen_ai.tool.call.result", {"value": result})
                            tool_span.set_attribute("error.type", "_OTHER")
                            tool_span.set_status(StatusCode.ERROR)
                    results.extend(tool_results)
                except Exception as exc:
                    tool_span.set_status(StatusCode.ERROR, str(exc))
                    tool_span.set_attribute("error.type", f"{type(exc).__module__}.{type(exc).__qualname__}")
                    reference_event_logger().emit(
                        event_name="gen_ai.execute_tool.exception",
                        severity_number=SeverityNumber.WARN,
                        exception=exc,
                    )
                    raise
        return results

    models.Models._generate_content_with_continuation = generate_with_span
    _extra_utils.get_function_response_parts = dispatch_tools
    try:
        yield
    finally:
        models.Models._generate_content_with_continuation = original_generate
        _extra_utils.get_function_response_parts = original_dispatch
        contexts_by_response.clear()


def _assert_real_tool_call_attribution(
    span_exporter, first_span, observed_tool_calls, expected_call_generation_indices, observed_generations=None
):
    """Compare SDK-observed calls with fixture generation ordinals and exported links."""
    spans = span_exporter.get_finished_spans()[first_span:]
    parents = [span for span in spans if span.name == "google_genai generate_content"]
    generations = [span for span in spans if span.attributes.get("gen_ai.operation.name") == "generate_content"]
    tools = [span for span in spans if span.attributes.get("gen_ai.operation.name") == "execute_tool"]

    if observed_generations is not None:
        assert len(observed_generations) == len(generations), (
            f"Captured {len(observed_generations)} generations but exported {len(generations)}"
        )
        for index, (observed_context, generation_span) in enumerate(
            zip(observed_generations, generations, strict=True)
        ):
            assert observed_context.trace_id == generation_span.context.trace_id, (
                f"Generation {index} trace ID differs from the exported span"
            )
            assert observed_context.span_id == generation_span.context.span_id, (
                f"Generation {index} span ID differs from the exported span"
            )

    expected = dict(expected_call_generation_indices)
    observed = dict(observed_tool_calls)
    actual = {span.attributes.get("gen_ai.tool.call.id"): span for span in tools}
    assert len(parents) == 1
    assert expected and None not in expected
    assert len(expected) == len(expected_call_generation_indices)
    assert len(observed) == len(observed_tool_calls)
    assert observed == expected, f"SDK call/generation pairs {observed} differ from fixture {expected}"
    assert None not in actual and len(actual) == len(tools)
    assert set(actual) == set(expected)
    for call_id, tool_span in actual.items():
        generation_index = expected[call_id]
        assert 0 <= generation_index < len(generations), (
            f"No exported generation span at fixture index {generation_index}"
        )
        expected_context = generations[generation_index].context
        assert expected_context.is_valid
        assert len(tool_span.links) == 1
        link = tool_span.links[0]
        assert link.attributes.get("gen_ai.attribution.link_type") == "CAUSED_BY_GENERATION"
        assert link.context.trace_id == expected_context.trace_id
        assert link.context.span_id == expected_context.span_id
        assert tool_span.parent.trace_id == parents[0].context.trace_id
        assert tool_span.parent.span_id == parents[0].context.span_id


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


def _emit_inference_event(request_model, input_messages, output_messages, response, usage, span_context=None):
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
    event_context = set_span_in_context(NonRecordingSpan(span_context)) if span_context is not None else None
    reference_event_logger().emit(
        event_name="gen_ai.client.inference.operation.details",
        body="Inference operation details",
        attributes=event_attrs,
        context=event_context,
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


def _google_contents_to_input_messages(contents):
    """Convert the SDK request history into GenAI input-message event attributes."""
    if isinstance(contents, str) or not isinstance(contents, (list, tuple)):
        contents = [contents]

    messages = []
    for content in contents:
        if isinstance(content, str):
            messages.append({"role": "user", "parts": [{"type": "text", "content": content}]})
            continue
        role = getattr(content, "role", None) or "user"
        message_parts = []
        for part in getattr(content, "parts", None) or []:
            text = getattr(part, "text", None)
            function_call = getattr(part, "function_call", None)
            function_response = getattr(part, "function_response", None)
            if text is not None:
                message_parts.append({"type": "text", "content": text})
            elif function_call is not None:
                message_parts.append(
                    {
                        "type": "tool_call",
                        "id": getattr(function_call, "id", None),
                        "name": function_call.name,
                        "arguments": dict(function_call.args or {}),
                    }
                )
            elif function_response is not None:
                message_parts.append(
                    {
                        "type": "tool_call_response",
                        "id": getattr(function_response, "id", None),
                        "name": function_response.name,
                        "response": function_response.response,
                    }
                )
        messages.append({"role": role, "parts": message_parts})
    return messages


def run_chat_tool_call(span_exporter, fail=False):
    """Exercise automatic tool dispatch and assert exact generation attribution."""
    from google import genai
    from google.genai import types

    print(f"  [chat_tool_call] chat with tool calling via Google GenAI (fail={fail})")
    client = genai.Client(
        api_key="mock-key",
        http_options=types.HttpOptions(base_url=MOCK_BASE_URL, api_version="v1beta"),
    )
    request_model = "gemini-2.0-flash"

    def get_weather(location: str) -> str:
        """Get the current weather.\n\n        Args:\n            location: City name.\n"""
        return f"Sunny in {location}"

    def get_forecast(location: str) -> str:
        """Get the weather forecast.\n\n        Args:\n            location: City name.\n"""
        raise ValueError(f"Forecast is not available for {location}")

    tool = get_forecast if fail else get_weather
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
    observed_tool_calls = []
    observed_generations = []
    observed_generation_inputs = []
    first_span = len(span_exporter.get_finished_spans())
    with (
        _reference_tracer.start_as_current_span("google_genai generate_content"),
        _capture_generation_and_tool_spans(
            observed_tool_calls=observed_tool_calls,
            observed_generations=observed_generations,
            observed_generation_inputs=observed_generation_inputs,
            tool_definitions=tool_definitions,
        ),
    ):
        response = client.models.generate_content(
            model=request_model,
            contents="What's the weather in Seattle?",
            config=types.GenerateContentConfig(tools=[tool]),
        )

    assert len(observed_tool_calls) == 1, (
        f"Expected one automatic tool call in the shared mock scenario, observed {len(observed_tool_calls)}"
    )
    # The shared mock's first response contains the tool call; the follow-up
    # response is a separate generation, even when both reuse the same response ID.
    expected_call_generation_indices = {observed_tool_calls[0][0]: 0}
    _assert_real_tool_call_attribution(
        span_exporter, first_span, observed_tool_calls, expected_call_generation_indices, observed_generations
    )
    usage = _usage_attributes(response.usage_metadata) if response.usage_metadata else {}
    # The event describes the final generation, so its input must include the
    # complete request history (including prior function calls and results).
    input_messages = _google_contents_to_input_messages(observed_generation_inputs[-1])
    tool_call = None
    if response.candidates and response.candidates[0].content.parts:
        part = response.candidates[0].content.parts[0]
        tool_call = getattr(part, "function_call", None)
    output_messages = [
        {
            "role": response.candidates[0].content.role,
            "parts": (
                [{"type": "tool_call", "name": tool_call.name, "arguments": dict(tool_call.args or {})}]
                if tool_call
                else [{"type": "text", "content": response.text}]
            ),
        }
    ]
    generation_context = observed_generations[-1] if observed_generations else None
    _emit_inference_event(request_model, input_messages, output_messages, response, usage, generation_context)
    print(f"    -> tool_call: {tool_call.name}" if tool_call else f"    -> {response.text[:60]}")
    return observed_tool_calls


def _scripted_function_call_response(calls, response_id):
    """Build a deterministic Gemini HTTP response containing the supplied function calls."""
    return {
        "candidates": [
            {
                "content": {
                    "role": "model",
                    "parts": [
                        {
                            "functionCall": {
                                "id": call_id,
                                "name": function_name,
                                "args": {"location": "Seattle"},
                            }
                        }
                        for call_id, function_name in calls
                    ],
                },
                "finishReason": "STOP",
                "index": 0,
            }
        ],
        "modelVersion": "gemini-2.0-flash",
        "responseId": response_id,
        "usageMetadata": {
            "promptTokenCount": 10,
            "candidatesTokenCount": 5,
            "totalTokenCount": 15,
        },
    }


def _scripted_text_response(response_id):
    """Build the final text response after the SDK has submitted tool results."""
    return {
        "candidates": [
            {
                "content": {"role": "model", "parts": [{"text": "The requested tools completed."}]},
                "finishReason": "STOP",
                "index": 0,
            }
        ],
        "modelVersion": "gemini-2.0-flash",
        "responseId": response_id,
        "usageMetadata": {
            "promptTokenCount": 10,
            "candidatesTokenCount": 5,
            "totalTokenCount": 15,
        },
    }


def _function_response_count(request_body):
    """Count function responses the SDK sends back in a subsequent generation request."""
    return sum(
        1
        for content in request_body.get("contents", [])
        for part in content.get("parts", [])
        if "functionResponse" in part or "function_response" in part
    )


def _run_scripted_tool_attribution_case(
    span_exporter,
    case_name,
    scripted_responses,
    tools,
    expected_request_count,
    expected_function_response_counts,
):
    """Exercise real Google GenAI automatic function calling over a scripted HTTP transport.

    The SDK performs the requests, retry handling, tool dispatch, and follow-up
    generations. Only the HTTP responses are scripted, making multi-call,
    multi-generation, and transient-retry behavior deterministic and offline.
    """
    import json

    import httpx
    from google import genai
    from google.genai import types

    responses = list(scripted_responses)
    expected_call_generation_indices = {}
    generation_index = 0
    for status_code, payload in scripted_responses:
        if status_code != 200:
            continue
        response_generation_index = generation_index
        generation_index += 1
        for candidate in payload.get("candidates", []):
            for part in candidate.get("content", {}).get("parts", []):
                function_call = part.get("functionCall") or part.get("function_call")
                if function_call and function_call.get("id"):
                    expected_call_generation_indices[function_call["id"]] = response_generation_index
    request_bodies = []

    def handle_request(request):
        request_bodies.append(json.loads(request.content))
        if not responses:
            raise AssertionError(f"{case_name}: SDK made more HTTP requests than the fixture provides")
        status_code, payload = responses.pop(0)
        return httpx.Response(status_code, json=payload, request=request)

    http_client = httpx.Client(transport=httpx.MockTransport(handle_request))
    client = genai.Client(
        api_key="mock-key",
        http_options=types.HttpOptions(
            api_version="v1beta",
            base_url=MOCK_BASE_URL,
            httpx_client=http_client,
            retry_options=types.HttpRetryOptions(
                attempts=2,
                initial_delay=0,
                max_delay=0,
                exp_base=1,
                jitter=0,
                http_status_codes=[503],
            ),
        ),
    )
    observed_tool_calls = []
    observed_generations = []
    first_span = len(span_exporter.get_finished_spans())
    try:
        with (
            _reference_tracer.start_as_current_span("google_genai generate_content"),
            _capture_generation_and_tool_spans(
                observed_tool_calls=observed_tool_calls,
                observed_generations=observed_generations,
            ),
        ):
            response = client.models.generate_content(
                model="gemini-2.0-flash",
                contents=f"Run the {case_name} attribution scenario.",
                config=types.GenerateContentConfig(
                    tools=tools,
                    automatic_function_calling=types.AutomaticFunctionCallingConfig(maximum_remote_calls=5),
                ),
            )
        assert response.candidates and response.text
        _assert_real_tool_call_attribution(
            span_exporter, first_span, observed_tool_calls, expected_call_generation_indices, observed_generations
        )
    finally:
        http_client.close()

    actual_call_ids = [call_id for call_id, _ in observed_tool_calls]
    expected_call_ids = list(expected_call_generation_indices)
    assert actual_call_ids == expected_call_ids, (
        f"{case_name}: expected tool calls {expected_call_ids}, observed {actual_call_ids}"
    )
    assert not responses, f"{case_name}: SDK did not consume every scripted HTTP response"
    assert len(request_bodies) == expected_request_count, (
        f"{case_name}: expected {expected_request_count} HTTP requests, observed {len(request_bodies)}"
    )
    actual_function_response_counts = [_function_response_count(body) for body in request_bodies[1:]]
    if case_name == "two_generations_with_503_retry":
        assert request_bodies[1] == request_bodies[2], (
            "the retried generation must replay the same request, including prior tool results"
        )
    assert actual_function_response_counts == expected_function_response_counts, (
        f"{case_name}: expected function-response history {expected_function_response_counts}, "
        f"observed {actual_function_response_counts}"
    )
    print(f"    -> {case_name}: exact tool-call attribution validated")


def run_tool_attribution_conformance_checks(span_exporter):
    """Cover shared-generation, split-generation, and retry attribution using the real SDK."""

    def get_weather(location: str) -> str:
        """Get the current weather."""
        return f"Sunny in {location}"

    tools = [get_weather]
    final_response = _scripted_text_response("resp-final")

    # Both calls are returned in one model response and must link to that same generation.
    _run_scripted_tool_attribution_case(
        span_exporter,
        "two_calls_one_generation",
        [
            (
                200,
                _scripted_function_call_response(
                    [("call-weather-001", "get_weather"), ("call-weather-001b", "get_weather")],
                    "resp-shared",
                ),
            ),
            (200, final_response),
        ],
        tools,
        2,
        [2],
    )

    # Deliberately reuse one response ID for both tool-call responses and the
    # final response. Attribution must follow response-object identity/order,
    # never a non-unique response ID.
    _run_scripted_tool_attribution_case(
        span_exporter,
        "two_calls_two_generations_reused_response_id",
        [
            (200, _scripted_function_call_response([("call-weather-002", "get_weather")], "resp-reused")),
            (200, _scripted_function_call_response([("call-weather-003", "get_weather")], "resp-reused")),
            (200, _scripted_text_response("resp-reused")),
        ],
        tools,
        3,
        [1, 2],
    )

    # The second generation is retried after a transient 503. Its request must
    # retain the first tool result, and its tool call must link to the retry's
    # successful generation rather than the preceding generation.
    _run_scripted_tool_attribution_case(
        span_exporter,
        "two_generations_with_503_retry",
        [
            (200, _scripted_function_call_response([("call-weather-003", "get_weather")], "resp-before-retry")),
            (
                503,
                {"error": {"code": 503, "message": "Transient service unavailable", "status": "UNAVAILABLE"}},
            ),
            (200, _scripted_function_call_response([("call-weather-004", "get_weather")], "resp-after-retry")),
            (200, final_response),
        ],
        tools,
        4,
        [1, 1, 2],
    )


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
    run_chat_tool_call(span_exporter)
    run_chat_tool_call(span_exporter, fail=True)
    run_tool_attribution_conformance_checks(span_exporter)
    run_chat_multimodal()
    run_generate_media()
    run_chat_streaming()
    run_embeddings()
    run_create_agent()
    run_agent_interaction()

    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()

# Keep the reference scenario entry point explicit for CI execution.
