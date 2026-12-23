"""Reference implementation for Google GenAI.

Exercises: chat, chat_streaming, embeddings, create_agent, invoke_agent
against a mock Google GenAI server, with manual OTel spans.
"""

import os
import time
from contextlib import contextmanager
from urllib.parse import urlparse

from opentelemetry._logs import SeverityNumber
from opentelemetry.trace import SpanKind, StatusCode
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
def _patch_automatic_function_calling():
    """Emit execute_tool spans from the SDK's automatic-function-calling dispatch.

    `_extra_utils.get_function_response_parts` is where the SDK invokes the
    application's callable: the `FunctionCall` (id, name, args) and the callable
    itself are both in scope, so this is the hook generic instrumentation would
    patch. Wrapping the callable instead would lose the tool call id.
    """
    from google.genai import _extra_utils

    original = _extra_utils.get_function_response_parts

    def instrumented(response, function_map):
        parts = []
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
            description = (getattr(func, "__doc__", "") or "").strip().splitlines()
            if description:
                tool_span_attributes["gen_ai.tool.description"] = description[0]
            with _reference_tracer.start_as_current_span(
                f"execute_tool {call.name}", attributes=tool_span_attributes, record_exception=False
            ) as tool_span:
                try:
                    if call.id:
                        tool_span.set_attribute("gen_ai.tool.call.id", call.id)
                    tool_span.set_attribute("gen_ai.tool.call.arguments", dict(call.args or {}))
                    single = response.model_copy(deep=True)
                    single.candidates[0].content.parts = [part]
                    result_parts = original(single, function_map)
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

    _extra_utils.get_function_response_parts = instrumented
    try:
        yield
    finally:
        _extra_utils.get_function_response_parts = original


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


def _record_inference_usage(usage, metric_attributes, *, error_type=None):
    """Record the usage instruments from the same `gen_ai.usage.*` values the span carries."""
    if error_type:
        metric_attributes = {**metric_attributes, "error.type": error_type}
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


_GEMINI_REFUSAL_REASONS = frozenset(
    {
        "SAFETY",
        "RECITATION",
        "BLOCKLIST",
        "PROHIBITED_CONTENT",
        "SPII",
        "IMAGE_SAFETY",
        "IMAGE_PROHIBITED_CONTENT",
        "IMAGE_RECITATION",
        "MODEL_ARMOR",
    }
)
_GEMINI_FAILED_REASONS = frozenset(
    {
        "MALFORMED_FUNCTION_CALL",
        "UNEXPECTED_TOOL_CALL",
        "TOO_MANY_TOOL_CALLS",
        "MALFORMED_RESPONSE",
    }
)
_STATUS_CODE_PRIORITY = (
    "failed",
    "cancelled",
    "refusal",
    "limit_reached",
    "in_progress",
    "tool_call",
    "_OTHER",
    "completed",
)
_INTERACTION_STATUS_MAP = {
    "completed": "completed",
    "in_progress": "in_progress",
    "queued": "in_progress",
    "incomplete": "limit_reached",
    "requires_continuation": "limit_reached",
    "budget_exceeded": "limit_reached",
    "failed": "failed",
    "cancelled": "cancelled",
}


def _map_finish_reason(reason_value, has_function_call=False):
    if reason_value == "STOP":
        return "tool_call" if has_function_call else "completed"
    if reason_value in ("MAX_TOKENS", "CONTINUATION"):
        return "limit_reached"
    if reason_value in _GEMINI_REFUSAL_REASONS:
        return "refusal"
    if reason_value in _GEMINI_FAILED_REASONS:
        return "failed"
    return "_OTHER"


def _response_error_type(status_code, status_reason):
    """Return the error.type a failed, cancelled, or refused response implies."""
    if status_code in ("failed", "cancelled", "refusal"):
        return status_reason or status_code
    return None


def _set_response_status(span, status_code, status_reason):
    """Set the response status on the span and return the error.type it implies."""
    if status_code:
        span.set_attribute("gen_ai.response.status_code", status_code)
    if status_reason:
        span.set_attribute("gen_ai.response.status_reason", status_reason)
    error_type = _response_error_type(status_code, status_reason)
    if error_type:
        span.set_status(StatusCode.ERROR, error_type)
        span.set_attribute("error.type", error_type)
    return error_type


def _generate_content_status(response):
    """Map a Google GenAI GenerateContentResponse to (status_code, status_reason)."""
    if response is None:
        return None, None
    candidates = getattr(response, "candidates", None) or []
    if not candidates:
        prompt_feedback = getattr(response, "prompt_feedback", None)
        block_reason = getattr(prompt_feedback, "block_reason", None)
        if block_reason:
            reason_value = getattr(block_reason, "value", str(block_reason))
            if reason_value != "BLOCKED_REASON_UNSPECIFIED":
                return "refusal", reason_value
        return None, None
    reasons = []
    codes = []
    for candidate in candidates:
        fr = getattr(candidate, "finish_reason", None)
        if not fr:
            continue
        reason_value = getattr(fr, "value", str(fr))
        if reason_value == "FINISH_REASON_UNSPECIFIED":
            continue
        content = getattr(candidate, "content", None)
        parts = getattr(content, "parts", None) or []
        has_fc = any(getattr(part, "function_call", None) for part in parts)
        reasons.append(reason_value)
        codes.append(_map_finish_reason(reason_value, has_function_call=has_fc))
    if not codes:
        return None, None
    status_code = next(c for c in _STATUS_CODE_PRIORITY if c in codes)
    status_reason = reasons[0] if len(set(reasons)) == 1 else ",".join(reasons)
    return status_code, status_reason


def _observe_stream_candidates(chunk, finish_reasons_by_index, function_call_indexes, observed_indexes):
    for position, candidate in enumerate(getattr(chunk, "candidates", None) or []):
        index = candidate.index if candidate.index is not None else position
        observed_indexes.add(index)
        parts = getattr(candidate.content, "parts", None) or []
        if any(getattr(part, "function_call", None) for part in parts):
            function_call_indexes.add(index)
        fr = getattr(candidate, "finish_reason", None)
        reason_value = getattr(fr, "value", str(fr)) if fr else None
        if reason_value and reason_value != "FINISH_REASON_UNSPECIFIED":
            finish_reasons_by_index[index] = reason_value


def _stream_generate_content_status(finish_reasons_by_index, function_call_indexes, observed_indexes):
    """Map streamed candidate outcomes to (status_code, status_reason); unfinished candidates completed at EOF."""
    reasons = []
    codes = []
    for index in sorted(observed_indexes):
        reason_value = finish_reasons_by_index.get(index)
        reasons.append(reason_value or "")
        if reason_value:
            codes.append(_map_finish_reason(reason_value, has_function_call=index in function_call_indexes))
        else:
            codes.append("completed")
    status_code = next((c for c in _STATUS_CODE_PRIORITY if c in codes), None)
    if not any(reasons):
        status_reason = None
    elif len(set(reasons)) == 1:
        status_reason = reasons[0]
    else:
        status_reason = ",".join(reasons)
    return status_code, status_reason


def _interaction_status(interaction):
    """Map a Google GenAI Interaction status to (status_code, status_reason)."""
    raw_status = getattr(interaction, "status", None)
    if not raw_status:
        return None, None
    status_reason = getattr(raw_status, "value", str(raw_status))
    if status_reason == "requires_action":
        items = [*(getattr(interaction, "steps", None) or ()), *(getattr(interaction, "outputs", None) or ())]
        has_fc = any(getattr(item, "type", None) == "function_call" for item in items)
        return ("tool_call" if has_fc else "_OTHER"), status_reason
    return _INTERACTION_STATUS_MAP.get(status_reason, "_OTHER"), status_reason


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
    status_code, status_reason = _generate_content_status(response)
    if status_code:
        event_attrs["gen_ai.response.status_code"] = status_code
    if status_reason:
        event_attrs["gen_ai.response.status_reason"] = status_reason
    error_type = _response_error_type(status_code, status_reason)
    if error_type:
        event_attrs["error.type"] = error_type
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
        status_code, status_reason = _generate_content_status(response)
        error_type = _set_response_status(span, status_code, status_reason)
        usage = {}
        if hasattr(response, "usage_metadata") and response.usage_metadata:
            usage = _usage_attributes(response.usage_metadata)
            for attr, value in usage.items():
                span.set_attribute(attr, value)
            _record_inference_usage(usage, _usage_metric_attributes(request_model, response), error_type=error_type)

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
        status_code, status_reason = _generate_content_status(response)
        error_type = _set_response_status(span, status_code, status_reason)
        if response.usage_metadata:
            usage = _usage_attributes(response.usage_metadata)
            for attr, value in usage.items():
                span.set_attribute(attr, value)
            _record_inference_usage(usage, _usage_metric_attributes(request_model, response), error_type=error_type)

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
        status_code, status_reason = _interaction_status(interaction)
        error_type = _set_response_status(span, status_code, status_reason)
        usage = {}
        if interaction.usage:
            if interaction.usage.total_input_tokens:
                usage["gen_ai.usage.input_tokens"] = interaction.usage.total_input_tokens
            if interaction.usage.total_output_tokens:
                usage["gen_ai.usage.output_tokens"] = interaction.usage.total_output_tokens
        for attr, value in usage.items():
            span.set_attribute(attr, value)
        _record_inference_usage(usage, metric_attributes, error_type=error_type)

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
        if status_code:
            event_attrs["gen_ai.response.status_code"] = status_code
        if status_reason:
            event_attrs["gen_ai.response.status_reason"] = status_reason
        if error_type:
            event_attrs["error.type"] = error_type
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
    span_attributes_2 = {
        "gen_ai.operation.name": "generate_content",
        "gen_ai.provider.name": "gcp.gemini",
        "gen_ai.request.model": request_model,
        "server.address": _SERVER_ADDRESS,
    }
    with (
        _patch_automatic_function_calling(),
        _reference_tracer.start_as_current_span(
            "generate_content gemini-2.0-flash", kind=SpanKind.CLIENT, attributes=span_attributes_2
        ) as span,
    ):
        span.set_attribute(
            "gen_ai.tool.definitions",
            [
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
            ],
        )
        response = client.models.generate_content(
            model=request_model,
            contents="What's the weather in Seattle?",
            config=types.GenerateContentConfig(tools=tools),
        )
        if response.response_id:
            span.set_attribute("gen_ai.response.id", response.response_id)
        if response.model_version:
            span.set_attribute("gen_ai.response.model", response.model_version)
        status_code, status_reason = _generate_content_status(response)
        error_type = _set_response_status(span, status_code, status_reason)
        usage = {}
        if hasattr(response, "usage_metadata") and response.usage_metadata:
            usage = _usage_attributes(response.usage_metadata)
            for attr, value in usage.items():
                span.set_attribute(attr, value)
            _record_inference_usage(usage, _usage_metric_attributes(request_model, response), error_type=error_type)

        tool_call = None
        if response.candidates and response.candidates[0].content.parts:
            part = response.candidates[0].content.parts[0]
            if hasattr(part, "function_call") and part.function_call:
                tool_call = part.function_call
        input_messages = [{"role": "user", "parts": [{"type": "text", "content": "What's the weather in Seattle?"}]}]
        output_messages = [
            {
                "role": response.candidates[0].content.role,
                "parts": (
                    [{"type": "tool_call", "name": tool_call.name, "arguments": dict(tool_call.args)}]
                    if tool_call
                    else [{"type": "text", "content": response.text}]
                ),
            }
        ]
        _emit_inference_event(request_model, input_messages, output_messages, response, usage)
        print(f"    -> tool_call: {tool_call.name}" if tool_call else f"    -> {response.text[:60]}")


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
        status_code, status_reason = _generate_content_status(response)
        error_type = _set_response_status(span, status_code, status_reason)
        usage = {}
        if hasattr(response, "usage_metadata") and response.usage_metadata:
            usage = _usage_attributes(response.usage_metadata)
            for attr, value in usage.items():
                span.set_attribute(attr, value)
            _record_inference_usage(usage, _usage_metric_attributes(request_model, response), error_type=error_type)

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
            status_code, status_reason = _generate_content_status(response)
            error_type = _set_response_status(span, status_code, status_reason)
            usage = {}
            if hasattr(response, "usage_metadata") and response.usage_metadata:
                usage = _usage_attributes(response.usage_metadata)
                for attr, value in usage.items():
                    span.set_attribute(attr, value)
                _record_inference_usage(usage, _usage_metric_attributes(request_model, response), error_type=error_type)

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
        finish_reasons_by_index = {}
        function_call_indexes = set()
        observed_indexes = set()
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
            _observe_stream_candidates(chunk, finish_reasons_by_index, function_call_indexes, observed_indexes)
        if response_id:
            span.set_attribute("gen_ai.response.id", response_id)
        if model_version:
            span.set_attribute("gen_ai.response.model", model_version)
        if observed_indexes:
            status_code, status_reason = _stream_generate_content_status(
                finish_reasons_by_index, function_call_indexes, observed_indexes
            )
        else:
            status_code, status_reason = _generate_content_status(last_chunk)
        _set_response_status(span, status_code, status_reason)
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


def run_interaction_status_checks():
    """Check Interaction status mapping, including requires_action with function_call steps."""
    from google.genai._gaos.types.interactions.step import FunctionCallStep
    from google.genai.interactions import Interaction

    fc_step = FunctionCallStep(id="call-1", name="get_weather", arguments={"location": "Seattle"})
    assert _interaction_status(Interaction(status="requires_action", steps=[fc_step])) == (
        "tool_call",
        "requires_action",
    )
    assert _interaction_status(Interaction(status="requires_action", steps=[])) == ("_OTHER", "requires_action")
    print("    -> interaction status checks passed")


def main():
    print("=== Reference Implementation: Google GenAI ===")

    run_interaction_status_checks()

    tp, lp, mp = setup_otel()
    # NO instrument() call - reference implementation only

    run_chat()
    run_chat_system_instruction_parts()
    run_interactions_continuation()
    run_agent_interaction(stream=True)
    run_chat_tool_call()
    run_chat_tool_call(fail=True)
    run_chat_multimodal()
    run_generate_media()
    run_chat_streaming()
    run_embeddings()
    run_create_agent()
    run_agent_interaction()

    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()
