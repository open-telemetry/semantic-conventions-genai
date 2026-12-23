"""Reference implementation for OpenAI."""

import itertools
import json
import os
import time
from pathlib import Path
from tempfile import mkdtemp
from time import perf_counter

from opentelemetry._logs import SeverityNumber
from opentelemetry.trace import SpanKind, StatusCode
from reference_shared import (
    ObservedStream,
    flush_and_shutdown,
    mock_server_host_port,
    reference_event_logger,
    reference_meter,
    reference_tracer,
    setup_otel,
)

MOCK_BASE_URL = os.environ["MOCK_LLM_URL"] + "/v1"
_UPLOAD_DIR = Path(mkdtemp())
_upload_counter = itertools.count(1)


def _upload_json(name: str, payload: object) -> str:
    path = _UPLOAD_DIR / f"{next(_upload_counter):03d}_{name}"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path.as_uri()


_reference_tracer = reference_tracer()
_reference_meter = reference_meter()

_CLIENT_DURATION_BUCKETS = [0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60]

_inference_duration = _reference_meter.create_histogram(
    "gen_ai.client.inference.duration",
    unit="s",
    description="GenAI client inference operation duration.",
    explicit_bucket_boundaries_advisory=_CLIENT_DURATION_BUCKETS,
)

_fetch_response_duration = _reference_meter.create_histogram(
    "gen_ai.client.operation.duration",
    unit="s",
    description="GenAI operation duration.",
    explicit_bucket_boundaries_advisory=_CLIENT_DURATION_BUCKETS,
)

_time_to_first_chunk = _reference_meter.create_histogram(
    "gen_ai.client.inference.time_to_first_chunk",
    unit="s",
    description="Time to receive the first output chunk of a streaming inference operation.",
    explicit_bucket_boundaries_advisory=_CLIENT_DURATION_BUCKETS,
)
_time_per_output_chunk = _reference_meter.create_histogram(
    "gen_ai.client.inference.time_per_output_chunk",
    unit="s",
    description="Time between successive output chunks of a streaming inference operation.",
    explicit_bucket_boundaries_advisory=_CLIENT_DURATION_BUCKETS,
)

_embeddings_duration = _reference_meter.create_histogram(
    "gen_ai.client.embeddings.duration",
    unit="s",
    description="GenAI client embeddings operation duration.",
    explicit_bucket_boundaries_advisory=_CLIENT_DURATION_BUCKETS,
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


def usage_metric_attributes(request_model, response_model, host, port):
    """Build the attributes shared by every inference usage instrument."""
    attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "openai",
        "gen_ai.request.model": request_model,
    }
    if response_model:
        attributes["gen_ai.response.model"] = response_model
    if host:
        attributes["server.address"] = host
    if port is not None:
        attributes["server.port"] = port
    return attributes


def _add_by_modality(counter, total, audio_tokens, metric_attributes):
    """Split `total` into its audio and unknown parts and add each to `counter`."""
    if audio_tokens is not None and audio_tokens > 0:
        counter.add(audio_tokens, {**metric_attributes, "gen_ai.token.modality": "audio"})
    remainder = total - (audio_tokens or 0)
    if remainder > 0:
        counter.add(remainder, {**metric_attributes, "gen_ai.token.modality": "unknown"})


def record_inference_usage(usage, metric_attributes, *, record_missing=False, error_type=None):
    """Record reported usage and optionally record zero in histograms for missing counts.

    OpenAI only breaks usage down by audio tokens, so the rest of the input and output
    goes to the `unknown` modality: the API gives no evidence that it is text. Cached
    and cache-written tokens carry no modality breakdown.
    """
    if error_type is not None:
        metric_attributes = {**metric_attributes, "error.type": error_type}
    input_tokens = usage.get("gen_ai.usage.input_tokens")
    if input_tokens is not None or record_missing:
        _operation_input_tokens.record(input_tokens or 0, metric_attributes)
    if input_tokens is not None:
        _add_by_modality(_input_tokens, input_tokens, usage.get("gen_ai.usage.audio.input_tokens"), metric_attributes)
    output_tokens = usage.get("gen_ai.usage.output_tokens")
    if output_tokens is not None or record_missing:
        _operation_output_tokens.record(output_tokens or 0, metric_attributes)
    if output_tokens is not None:
        _add_by_modality(
            _output_tokens, output_tokens, usage.get("gen_ai.usage.audio.output_tokens"), metric_attributes
        )
    for attribute, counter in (
        ("gen_ai.usage.cache_read.input_tokens", _cache_read_input_tokens),
        ("gen_ai.usage.cache_write.input_tokens", _cache_write_input_tokens),
    ):
        value = usage.get(attribute)
        if value is not None and value > 0:
            counter.add(value, {**metric_attributes, "gen_ai.token.modality": "unknown"})
    reasoning_tokens = usage.get("gen_ai.usage.reasoning.output_tokens")
    if reasoning_tokens is not None and reasoning_tokens > 0:
        _reasoning_output_tokens.add(reasoning_tokens, metric_attributes)


_STATUS_CODE_PRECEDENCE = (
    "failed",
    "cancelled",
    "refusal",
    "limit_reached",
    "in_progress",
    "tool_call",
    "_OTHER",
    "completed",
)

_CHAT_FINISH_REASON_MAP = {
    "stop": "completed",
    "tool_calls": "tool_call",
    "function_call": "tool_call",
    "length": "limit_reached",
    "content_filter": "refusal",
}


def chat_response_status(choices):
    """Map Chat Completions choices to (status_code, status_reason)."""
    ordered = sorted(choices, key=lambda c: c.index)
    status_codes = []
    reasons = []
    for choice in ordered:
        reason = choice.finish_reason
        if reason is not None:
            reasons.append(reason)
        if getattr(choice.message, "refusal", None):
            status_codes.append("refusal")
        elif reason is not None:
            status_codes.append(_CHAT_FINISH_REASON_MAP.get(reason, "_OTHER"))
    status_code = next((code for code in _STATUS_CODE_PRECEDENCE if code in status_codes), None)
    status_reason = (reasons[0] if len(set(reasons)) == 1 else ",".join(reasons)) if reasons else None
    return status_code, status_reason


def stream_chat_response_status(
    finish_reasons_by_index,
    refusal_indexes,
    observed_indexes=(),
    *,
    closed_early=False,
    has_error=False,
):
    """Map streamed Chat Completions choice outcomes to (status_code, status_reason)."""
    indexes = sorted(set(finish_reasons_by_index) | set(refusal_indexes) | set(observed_indexes))
    status_codes = []
    reasons = []
    for index in indexes:
        reason = finish_reasons_by_index.get(index)
        reasons.append(reason if reason is not None else "")
        if reason is not None:
            if index in refusal_indexes and reason == "stop":
                status_codes.append("refusal")
            else:
                status_codes.append(_CHAT_FINISH_REASON_MAP.get(reason, "_OTHER"))
        elif has_error:
            status_codes.append("failed")
        elif closed_early:
            status_codes.append("cancelled")
        elif index in refusal_indexes:
            status_codes.append("refusal")
        else:
            status_codes.append("completed")
    status_code = next((code for code in _STATUS_CODE_PRECEDENCE if code in status_codes), None)
    if not any(reasons):
        status_reason = None
    elif len(set(reasons)) == 1:
        status_reason = reasons[0]
    else:
        status_reason = ",".join(reasons)
    return status_code, status_reason


def set_response_status(span, status_code, status_reason):
    """Set the response status on the span and return the error.type it implies."""
    if status_code is not None:
        span.set_attribute("gen_ai.response.status_code", status_code)
    if status_reason is not None:
        span.set_attribute("gen_ai.response.status_reason", status_reason)
    if status_code not in ("failed", "cancelled", "refusal"):
        return None
    error_type = status_reason or status_code
    span.set_status(StatusCode.ERROR, error_type)
    span.set_attribute("error.type", error_type)
    return error_type


def responses_response_status(response):
    """Map an OpenAI Responses API response to (status_code, status_reason)."""
    status = getattr(response, "status", None)
    if status is None:
        return None, None
    if status in ("queued", "in_progress"):
        return "in_progress", status
    if status == "completed":
        has_refusal = False
        has_function_call = False
        for item in getattr(response, "output", []) or []:
            item_type = item.get("type") if isinstance(item, dict) else getattr(item, "type", None)
            if item_type == "function_call":
                has_function_call = True
            elif item_type == "message":
                content = item.get("content", []) if isinstance(item, dict) else getattr(item, "content", [])
                for block in content or []:
                    block_type = block.get("type") if isinstance(block, dict) else getattr(block, "type", None)
                    if block_type == "refusal":
                        has_refusal = True
        if has_refusal:
            return "refusal", "completed"
        if has_function_call:
            return "tool_call", "completed"
        return "completed", "completed"
    if status == "incomplete":
        details = getattr(response, "incomplete_details", None)
        reason = getattr(details, "reason", None) if details else None
        if reason == "content_filter":
            return "refusal", reason
        if reason == "max_output_tokens":
            return "limit_reached", reason
        return "_OTHER", reason or "incomplete"
    if status == "failed":
        error_obj = getattr(response, "error", None)
        error_code = getattr(error_obj, "code", None) if error_obj else None
        return "failed", error_code or "failed"
    if status == "cancelled":
        return "cancelled", "cancelled"
    return "_OTHER", status


def responses_usage_attributes(response):
    """Map `usage` on a Responses API object to `gen_ai.usage.*` attributes.

    Input and output counts are always set when `usage` is present; cache and
    reasoning counts only when non-zero. Returns an empty dict without `usage`.
    """
    usage = getattr(response, "usage", None)
    if not usage:
        return {}
    attributes = {
        "gen_ai.usage.input_tokens": usage.input_tokens,
        "gen_ai.usage.output_tokens": usage.output_tokens,
    }
    itd = getattr(usage, "input_tokens_details", None)
    otd = getattr(usage, "output_tokens_details", None)
    cached_tokens = getattr(itd, "cached_tokens", None)
    cache_write_tokens = getattr(itd, "cache_write_tokens", None)
    reasoning_tokens = getattr(otd, "reasoning_tokens", None)
    if cached_tokens:
        attributes["gen_ai.usage.cache_read.input_tokens"] = cached_tokens
    if cache_write_tokens:
        attributes["gen_ai.usage.cache_write.input_tokens"] = cache_write_tokens
    if reasoning_tokens:
        attributes["gen_ai.usage.reasoning.output_tokens"] = reasoning_tokens
    return attributes


def response_has_compaction_item(response):
    """Return whether the Responses API output includes a ResponseCompactionItem."""
    for item in getattr(response, "output", []) or []:
        item_type = item.get("type") if isinstance(item, dict) else getattr(item, "type", None)
        if item_type == "compaction":
            return True
    return False


def responses_output_messages(response):
    """Convert Responses API output items into OTel output messages.

    Responses returns one generation as a list of items, so all items go into
    one output message. Role-less items such as `compaction` become parts of it.
    """
    role = None
    parts = []
    for item in getattr(response, "output", []) or []:
        item_type = item.get("type") if isinstance(item, dict) else getattr(item, "type", None)
        if item_type == "compaction":
            compaction_part = {"type": "compaction"}
            compaction_id = item.get("id") if isinstance(item, dict) else getattr(item, "id", None)
            if compaction_id:
                compaction_part["id"] = compaction_id
            parts.append(compaction_part)
            continue
        if item_type != "message":
            continue
        role = role or (item.get("role") if isinstance(item, dict) else getattr(item, "role", None))
        content = item.get("content", []) if isinstance(item, dict) else getattr(item, "content", [])
        for block in content or []:
            block_type = block.get("type") if isinstance(block, dict) else getattr(block, "type", None)
            if block_type != "output_text":
                continue
            text = block.get("text") if isinstance(block, dict) else getattr(block, "text", None)
            if text:
                parts.append({"type": "text", "content": text})
    if not parts:
        return []
    message = {"parts": parts}
    if role:
        message["role"] = role
    return [message]


def run_chat_reference(client):
    """Scenario: basic chat completion with reference implementation."""
    print("  [chat] basic chat completion (reference implementation)")
    request_model = "gpt-4o-mini"
    request_choice_count = 2
    request_max_tokens = 32
    request_temperature = 0.2
    request_seed = 7
    request_stop_sequences = ["###", "<END>"]
    request_frequency_penalty = 0.1
    request_presence_penalty = 0.2
    request_top_p = 0.9
    request_reasoning_level = "medium"
    request_service_tier = "auto"
    messages = [
        {"role": "system", "content": "You are a helpful assistant."},
        {"role": "user", "content": "Say hello."},
    ]
    host, port = mock_server_host_port(MOCK_BASE_URL)
    input_messages = [{"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in messages]
    span_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "openai",
        "gen_ai.request.model": request_model,
        "openai.api.type": "chat_completions",
    }
    if host:
        span_attributes["server.address"] = host
    if port is not None:
        span_attributes["server.port"] = port
    with _reference_tracer.start_as_current_span(
        "chat gpt-4o-mini",
        kind=SpanKind.CLIENT,
        attributes=span_attributes,
        record_exception=False,
    ) as span:
        try:
            span.set_attribute("gen_ai.request.choice.count", request_choice_count)
            span.set_attribute("gen_ai.request.max_tokens", request_max_tokens)
            span.set_attribute("gen_ai.request.temperature", request_temperature)
            span.set_attribute("gen_ai.request.seed", request_seed)
            span.set_attribute("gen_ai.request.stop_sequences", request_stop_sequences)
            span.set_attribute("gen_ai.request.frequency_penalty", request_frequency_penalty)
            span.set_attribute("gen_ai.request.presence_penalty", request_presence_penalty)
            span.set_attribute("gen_ai.request.top_p", request_top_p)
            span.set_attribute("gen_ai.request.reasoning.level", request_reasoning_level)
            span.set_attribute("gen_ai.request.service_tier", request_service_tier)
            span.set_attribute("gen_ai.input.messages", input_messages)
            resp = client.chat.completions.create(
                model=request_model,
                messages=messages,
                n=request_choice_count,
                max_tokens=request_max_tokens,
                temperature=request_temperature,
                seed=request_seed,
                stop=request_stop_sequences,
                frequency_penalty=request_frequency_penalty,
                presence_penalty=request_presence_penalty,
                top_p=request_top_p,
                reasoning_effort=request_reasoning_level,
                service_tier=request_service_tier,
            )
            span.set_attribute("gen_ai.response.model", resp.model)
            span.set_attribute("gen_ai.response.id", resp.id)
            status_code, status_reason = chat_response_status(resp.choices)
            if status_code is not None:
                span.set_attribute("gen_ai.response.status_code", status_code)
            if status_reason is not None:
                span.set_attribute("gen_ai.response.status_reason", status_reason)
            error_type = None
            if status_code in ("failed", "cancelled", "refusal"):
                error_type = status_reason or status_code
                span.set_status(StatusCode.ERROR, error_type)
                span.set_attribute("error.type", error_type)
            output_messages = [
                {
                    "role": c.message.role,
                    "parts": [{"type": "text", "content": c.message.content}] if c.message.content is not None else [],
                }
                for c in resp.choices
            ]
            span.set_attribute("gen_ai.output.messages", output_messages)
            # Build usage attributes once so the span, the event, and the metrics stay identical.
            usage = {}
            if resp.usage:
                usage["gen_ai.usage.input_tokens"] = resp.usage.prompt_tokens
                usage["gen_ai.usage.output_tokens"] = resp.usage.completion_tokens
                cached_tokens = getattr(
                    getattr(resp.usage, "prompt_tokens_details", None),
                    "cached_tokens",
                    None,
                )
                if cached_tokens:
                    usage["gen_ai.usage.cache_read.input_tokens"] = cached_tokens
            for attr, value in usage.items():
                span.set_attribute(attr, value)
            metric_attributes = usage_metric_attributes(request_model, resp.model, host, port)
            if resp.service_tier is not None:
                span.set_attribute("gen_ai.response.service_tier", resp.service_tier)
                metric_attributes["gen_ai.response.service_tier"] = resp.service_tier
            record_inference_usage(usage, metric_attributes, error_type=error_type)

            # Emit inference operation details event
            event_attrs = {
                "gen_ai.operation.name": "chat",
                "gen_ai.provider.name": "openai",
                "gen_ai.request.model": request_model,
                "gen_ai.request.service_tier": request_service_tier,
                "gen_ai.response.id": resp.id,
                "gen_ai.response.model": resp.model,
                "gen_ai.input.messages": input_messages,
                "gen_ai.output.messages": output_messages,
            }
            if status_code is not None:
                event_attrs["gen_ai.response.status_code"] = status_code
            if status_reason is not None:
                event_attrs["gen_ai.response.status_reason"] = status_reason
            if error_type is not None:
                event_attrs["error.type"] = error_type
            if resp.service_tier is not None:
                event_attrs["gen_ai.response.service_tier"] = resp.service_tier
            event_attrs.update(usage)
            if host:
                event_attrs["server.address"] = host
            if port is not None:
                event_attrs["server.port"] = port
            reference_event_logger().emit(
                event_name="gen_ai.client.inference.operation.details",
                body="Inference operation details",
                attributes=event_attrs,
            )

            print(f"    -> {(resp.choices[0].message.content or '')[:60]}")
        except Exception as e:
            error_type = f"{type(e).__module__}.{type(e).__qualname__}"
            span.set_status(StatusCode.ERROR, str(e))
            span.set_attribute("error.type", error_type)
            metric_attributes = usage_metric_attributes(request_model, None, host, port)
            metric_attributes["error.type"] = error_type
            _operation_input_tokens.record(0, metric_attributes)
            _operation_output_tokens.record(0, metric_attributes)
            reference_event_logger().emit(
                event_name="gen_ai.client.inference.exception",
                severity_number=SeverityNumber.WARN,
                exception=e,
            )
            raise


def run_chat_error_reference():
    """Exercise an inference exception raised by the SDK for a rate-limit response."""
    import httpx2
    import openai

    transport = httpx2.MockTransport(
        lambda request: httpx2.Response(
            429,
            json={
                "error": {"message": "Rate limit exceeded", "type": "rate_limit_error", "code": "rate_limit_exceeded"}
            },
        )
    )
    with openai.OpenAI(
        base_url=MOCK_BASE_URL,
        api_key="mock-key",
        max_retries=0,
        http_client=httpx2.Client(transport=transport),
    ) as client:
        try:
            run_chat_reference(client)
        except openai.RateLimitError:
            pass
        else:
            raise AssertionError("Expected the SDK to reject the inference request")


def run_chat_parse_error_reference():
    """Exercise a non-streaming parsing error whose SDK exception retains usage."""
    import httpx2
    import openai
    from pydantic import BaseModel

    class Answer(BaseModel):
        answer: str

    request_model = "gpt-5.6-sol"
    request_max_tokens = 32
    messages = [
        {
            "role": "user",
            "content": "Summarize these notes as JSON:\n" + "Reference note. " * 1024,
        }
    ]
    transport = httpx2.MockTransport(
        lambda request: httpx2.Response(
            200,
            json={
                "id": "chatcmpl-parse-error",
                "object": "chat.completion",
                "created": 1730000000,
                "model": request_model,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": '{"answer":"The summary is'},
                        "finish_reason": "length",
                    }
                ],
                "usage": {
                    "prompt_tokens": 4096,
                    "completion_tokens": 32,
                    "total_tokens": 4128,
                    "prompt_tokens_details": {"cached_tokens": 2048, "cache_write_tokens": 1024},
                    "completion_tokens_details": {"reasoning_tokens": 16},
                },
            },
        )
    )
    host, port = mock_server_host_port(MOCK_BASE_URL)
    span_attributes = {
        **usage_metric_attributes(request_model, None, host, port),
        "openai.api.type": "chat_completions",
    }
    with (
        openai.OpenAI(
            base_url=MOCK_BASE_URL,
            api_key="mock-key",
            max_retries=0,
            http_client=httpx2.Client(transport=transport),
        ) as client,
        _reference_tracer.start_as_current_span(
            f"chat {request_model}", kind=SpanKind.CLIENT, attributes=span_attributes, record_exception=False
        ) as span,
    ):
        span.set_attribute("gen_ai.request.max_tokens", request_max_tokens)
        span.set_attribute("gen_ai.output.type", "json")
        span.set_attribute(
            "gen_ai.input.messages",
            [
                {"role": message["role"], "parts": [{"type": "text", "content": message["content"]}]}
                for message in messages
            ],
        )
        try:
            client.chat.completions.parse(
                model=request_model,
                messages=messages,
                max_completion_tokens=request_max_tokens,
                response_format=Answer,
            )
        except openai.LengthFinishReasonError as error:
            completion = error.completion
            error_type = f"{type(error).__module__}.{type(error).__qualname__}"
            span.set_status(StatusCode.ERROR, str(error))
            span.set_attribute("error.type", error_type)
            span.set_attribute("gen_ai.response.id", completion.id)
            span.set_attribute("gen_ai.response.model", completion.model)
            status_code, status_reason = chat_response_status(completion.choices)
            if status_code is not None:
                span.set_attribute("gen_ai.response.status_code", status_code)
            if status_reason is not None:
                span.set_attribute("gen_ai.response.status_reason", status_reason)
            usage = {}
            if completion.usage is not None:
                usage["gen_ai.usage.input_tokens"] = completion.usage.prompt_tokens
                usage["gen_ai.usage.output_tokens"] = completion.usage.completion_tokens
                prompt_details = completion.usage.prompt_tokens_details
                if prompt_details is not None:
                    if prompt_details.cached_tokens is not None:
                        usage["gen_ai.usage.cache_read.input_tokens"] = prompt_details.cached_tokens
                    if prompt_details.cache_write_tokens is not None:
                        usage["gen_ai.usage.cache_write.input_tokens"] = prompt_details.cache_write_tokens
                completion_details = completion.usage.completion_tokens_details
                if completion_details is not None and completion_details.reasoning_tokens is not None:
                    usage["gen_ai.usage.reasoning.output_tokens"] = completion_details.reasoning_tokens
            span.set_attributes(usage)
            metric_attributes = usage_metric_attributes(request_model, completion.model, host, port)
            record_inference_usage(usage, metric_attributes, error_type=error_type)
            reference_event_logger().emit(
                event_name="gen_ai.client.inference.exception",
                severity_number=SeverityNumber.WARN,
                exception=error,
            )
        else:
            raise AssertionError("Expected the SDK to reject the truncated structured output")


def run_responses_compaction_reference(client):
    """Scenario: Responses API server-side compaction signal from output items."""
    print("  [responses_compaction] responses with server-side compaction (reference implementation)")
    request_model = "gpt-4o-mini"
    conversation = [
        {
            "type": "message",
            "role": "user",
            "content": "Let's continue a long implementation task.",
        }
    ]
    host, port = mock_server_host_port(MOCK_BASE_URL)
    span_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "openai",
        "gen_ai.request.model": request_model,
        "openai.api.type": "responses",
    }
    if host:
        span_attributes["server.address"] = host
    if port is not None:
        span_attributes["server.port"] = port

    with _reference_tracer.start_as_current_span(
        "chat gpt-4o-mini", kind=SpanKind.CLIENT, attributes=span_attributes
    ) as span:
        span.set_attribute(
            "gen_ai.input.messages",
            [{"role": "user", "parts": [{"type": "text", "content": conversation[0]["content"]}]}],
        )
        response = client.responses.create(
            model=request_model,
            input=conversation,
            store=False,
            context_management=[{"type": "compaction", "compact_threshold": 200000}],
        )

        # Provider-side instrumentation derives this from the live SDK
        # response: a ResponseCompactionItem (`type: "compaction"`) in
        # response.output. The request option alone is not enough.
        conversation_compacted = response_has_compaction_item(response)
        span.set_attribute("gen_ai.conversation.compacted", conversation_compacted)
        span.set_attribute("gen_ai.response.model", response.model)
        span.set_attribute("gen_ai.response.id", response.id)
        status_code, status_reason = responses_response_status(response)
        error_type = set_response_status(span, status_code, status_reason)
        output_messages = responses_output_messages(response)
        if output_messages:
            span.set_attribute("gen_ai.output.messages", output_messages)
        # Build usage attributes once so the span and the event stay identical.
        usage = responses_usage_attributes(response)
        for attr, value in usage.items():
            span.set_attribute(attr, value)
        metric_attributes = usage_metric_attributes(request_model, response.model, host, port)
        if response.service_tier is not None:
            span.set_attribute("gen_ai.response.service_tier", response.service_tier)
            metric_attributes["gen_ai.response.service_tier"] = response.service_tier
        record_inference_usage(usage, metric_attributes, error_type=error_type)

        event_attrs = {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "openai",
            "gen_ai.conversation.compacted": conversation_compacted,
            "gen_ai.request.model": request_model,
            "gen_ai.response.id": response.id,
            "gen_ai.response.model": response.model,
            "gen_ai.input.messages": [
                {"role": "user", "parts": [{"type": "text", "content": conversation[0]["content"]}]}
            ],
        }
        if status_code is not None:
            event_attrs["gen_ai.response.status_code"] = status_code
        if status_reason is not None:
            event_attrs["gen_ai.response.status_reason"] = status_reason
        if error_type is not None:
            event_attrs["error.type"] = error_type
        if output_messages:
            event_attrs["gen_ai.output.messages"] = output_messages
        if response.service_tier is not None:
            event_attrs["gen_ai.response.service_tier"] = response.service_tier
        event_attrs.update(usage)
        if host:
            event_attrs["server.address"] = host
        if port is not None:
            event_attrs["server.port"] = port
        reference_event_logger().emit(
            event_name="gen_ai.client.inference.operation.details",
            body="Inference operation details",
            attributes=event_attrs,
        )
        print(f"    -> compacted: {conversation_compacted}")


def run_responses_continuation_reference(client):
    """Scenario: Responses API continuation with previous_response_id."""
    print("  [responses_continuation] responses with previous_response_id (reference implementation)")
    request_model = "gpt-4o-mini"
    initial_conversation = [
        {
            "type": "message",
            "role": "user",
            "content": "Initial prompt.",
        }
    ]
    initial_response = client.responses.create(
        model=request_model,
        input=initial_conversation,
    )
    previous_response_id = initial_response.id

    continuation_conversation = [
        {
            "type": "message",
            "role": "user",
            "content": "Follow up on previous response.",
        }
    ]
    host, port = mock_server_host_port(MOCK_BASE_URL)
    span_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "openai",
        "gen_ai.request.model": request_model,
        "gen_ai.request.previous_response.id": previous_response_id,
        "openai.api.type": "responses",
    }
    if host:
        span_attributes["server.address"] = host
    if port is not None:
        span_attributes["server.port"] = port

    with _reference_tracer.start_as_current_span(
        "chat gpt-4o-mini", kind=SpanKind.CLIENT, attributes=span_attributes
    ) as span:
        span.set_attribute(
            "gen_ai.input.messages",
            [{"role": "user", "parts": [{"type": "text", "content": continuation_conversation[0]["content"]}]}],
        )
        response = client.responses.create(
            model=request_model,
            previous_response_id=previous_response_id,
            input=continuation_conversation,
        )

        span.set_attribute("gen_ai.response.model", response.model)
        span.set_attribute("gen_ai.response.id", response.id)
        status_code, status_reason = responses_response_status(response)
        error_type = set_response_status(span, status_code, status_reason)
        output_messages = responses_output_messages(response)
        if output_messages:
            span.set_attribute("gen_ai.output.messages", output_messages)
        usage = {}
        if response.usage:
            usage["gen_ai.usage.input_tokens"] = response.usage.input_tokens
            usage["gen_ai.usage.output_tokens"] = response.usage.output_tokens
        for attr, value in usage.items():
            span.set_attribute(attr, value)
        metric_attributes = usage_metric_attributes(request_model, response.model, host, port)
        if response.service_tier is not None:
            span.set_attribute("gen_ai.response.service_tier", response.service_tier)
            metric_attributes["gen_ai.response.service_tier"] = response.service_tier
        record_inference_usage(usage, metric_attributes, error_type=error_type)

        event_attrs = {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "openai",
            "gen_ai.request.model": request_model,
            "gen_ai.request.previous_response.id": previous_response_id,
            "gen_ai.response.id": response.id,
            "gen_ai.response.model": response.model,
            "gen_ai.input.messages": [
                {"role": "user", "parts": [{"type": "text", "content": continuation_conversation[0]["content"]}]}
            ],
        }
        if status_code is not None:
            event_attrs["gen_ai.response.status_code"] = status_code
        if status_reason is not None:
            event_attrs["gen_ai.response.status_reason"] = status_reason
        if error_type is not None:
            event_attrs["error.type"] = error_type
        if output_messages:
            event_attrs["gen_ai.output.messages"] = output_messages
        if response.service_tier is not None:
            event_attrs["gen_ai.response.service_tier"] = response.service_tier
        event_attrs.update(usage)
        if host:
            event_attrs["server.address"] = host
        if port is not None:
            event_attrs["server.port"] = port
        reference_event_logger().emit(
            event_name="gen_ai.client.inference.operation.details",
            body="Inference operation details",
            attributes=event_attrs,
        )
        print(f"    -> previous_response_id: {previous_response_id}")


def run_responses_roleless_tool_items_reference(client):
    """Scenario: Responses API function_call and function_call_output input items have no role."""
    print("  [responses_roleless_tool_items] responses with role-less tool items (reference implementation)")
    request_model = "gpt-4o-mini"
    conversation = [
        {"type": "message", "role": "user", "content": "What's the weather in Seattle?"},
        {
            "type": "function_call",
            "call_id": "call_weather_1",
            "name": "get_weather",
            "arguments": json.dumps({"location": "Seattle"}),
        },
        {"type": "function_call_output", "call_id": "call_weather_1", "output": "Rainy, 14 C"},
    ]
    input_messages = []
    for item in conversation:
        if item["type"] == "message":
            input_messages.append({"role": item["role"], "parts": [{"type": "text", "content": item["content"]}]})
        elif item["type"] == "function_call":
            input_messages.append(
                {
                    "parts": [
                        {
                            "type": "tool_call",
                            "id": item["call_id"],
                            "name": item["name"],
                            "arguments": json.loads(item["arguments"]),
                        }
                    ]
                }
            )
        elif item["type"] == "function_call_output":
            input_messages.append(
                {"parts": [{"type": "tool_call_response", "id": item["call_id"], "response": item["output"]}]}
            )

    host, port = mock_server_host_port(MOCK_BASE_URL)
    span_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "openai",
        "gen_ai.request.model": request_model,
        "openai.api.type": "responses",
    }
    if host:
        span_attributes["server.address"] = host
    if port is not None:
        span_attributes["server.port"] = port

    with _reference_tracer.start_as_current_span(
        "chat gpt-4o-mini", kind=SpanKind.CLIENT, attributes=span_attributes
    ) as span:
        span.set_attribute("gen_ai.input.messages", input_messages)
        response = client.responses.create(model=request_model, input=conversation)

        span.set_attribute("gen_ai.response.model", response.model)
        span.set_attribute("gen_ai.response.id", response.id)
        status_code, status_reason = responses_response_status(response)
        error_type = set_response_status(span, status_code, status_reason)
        output_messages = responses_output_messages(response)
        if output_messages:
            span.set_attribute("gen_ai.output.messages", output_messages)
        usage = {}
        if response.usage:
            usage["gen_ai.usage.input_tokens"] = response.usage.input_tokens
            usage["gen_ai.usage.output_tokens"] = response.usage.output_tokens
        for attr, value in usage.items():
            span.set_attribute(attr, value)
        metric_attributes = usage_metric_attributes(request_model, response.model, host, port)
        if response.service_tier is not None:
            span.set_attribute("gen_ai.response.service_tier", response.service_tier)
            metric_attributes["gen_ai.response.service_tier"] = response.service_tier
        record_inference_usage(usage, metric_attributes, error_type=error_type)
        print(f"    -> {response.output_text[:60]}")


def run_chat_streaming_reference(client, *, close_early=False):
    """Scenario: streaming chat completion with reference implementation."""
    print("  [chat_streaming] streaming chat completion (reference implementation)")
    request_model = "gpt-4o-mini"
    request_messages = [{"role": "user", "content": "Tell me a joke."}]
    host, port = mock_server_host_port(MOCK_BASE_URL)
    span_attributes_2 = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "openai",
        "gen_ai.request.model": request_model,
        "openai.api.type": "chat_completions",
        "gen_ai.request.stream": True,
    }
    if host:
        span_attributes_2["server.address"] = host
    if port is not None:
        span_attributes_2["server.port"] = port
    with _reference_tracer.start_as_current_span(
        "chat gpt-4o-mini", kind=SpanKind.CLIENT, attributes=span_attributes_2
    ) as span:
        request_started_at = perf_counter()
        span.set_attribute(
            "gen_ai.input.messages",
            [{"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in request_messages],
        )
        stream = ObservedStream(
            client.chat.completions.create(
                model=request_model,
                messages=request_messages,
                stream=True,
                stream_options={"include_usage": True},
            )
        )
        text = ""
        model = None
        response_id = None
        finish_reasons_by_index = {}
        refusal_indexes = set()
        observed_indexes = set()
        input_tokens = None
        output_tokens = None
        service_tier = None
        chunk_attributes = None
        previous_output_received_at = None
        try:
            with stream:
                for chunk in stream:
                    received_at = perf_counter()
                    model = model or getattr(chunk, "model", None)
                    response_id = response_id or getattr(chunk, "id", None)
                    service_tier = service_tier or chunk.service_tier
                    has_output = any(
                        choice.delta.content
                        or choice.delta.refusal
                        or (choice.delta.audio and (choice.delta.audio.data or choice.delta.audio.transcript))
                        or (
                            choice.delta.function_call
                            and (choice.delta.function_call.name or choice.delta.function_call.arguments)
                        )
                        or any(
                            call.function and (call.function.name or call.function.arguments)
                            for call in choice.delta.tool_calls or []
                        )
                        for choice in chunk.choices
                    )
                    if has_output:
                        if chunk_attributes is None:
                            chunk_attributes = usage_metric_attributes(request_model, model, host, port)
                            if service_tier is not None:
                                chunk_attributes["gen_ai.response.service_tier"] = service_tier
                            ttfc = received_at - request_started_at
                            span.set_attribute("gen_ai.response.time_to_first_chunk", ttfc)
                            _time_to_first_chunk.record(ttfc, chunk_attributes)
                        else:
                            _time_per_output_chunk.record(received_at - previous_output_received_at, chunk_attributes)
                        previous_output_received_at = received_at
                    for choice in chunk.choices:
                        observed_indexes.add(choice.index)
                        if choice.index == 0 and choice.delta.content:
                            text += choice.delta.content
                        if choice.delta.refusal:
                            refusal_indexes.add(choice.index)
                        if choice.finish_reason is not None:
                            finish_reasons_by_index[choice.index] = choice.finish_reason
                    if chunk.usage:
                        input_tokens = chunk.usage.prompt_tokens
                        output_tokens = chunk.usage.completion_tokens
                    if close_early and has_output:
                        break
        finally:
            if model:
                span.set_attribute("gen_ai.response.model", model)
            if response_id:
                span.set_attribute("gen_ai.response.id", response_id)
            status_code, status_reason = stream_chat_response_status(
                finish_reasons_by_index,
                refusal_indexes,
                observed_indexes,
                closed_early=stream.closed_early and stream.error is None,
                has_error=stream.error is not None,
            )
            caller_cancelled = False
            if stream.closed_early and stream.error is None and status_code in (None, "cancelled"):
                status_code = "cancelled"
                caller_cancelled = True
            if status_code is not None:
                span.set_attribute("gen_ai.response.status_code", status_code)
            if status_reason is not None:
                span.set_attribute("gen_ai.response.status_reason", status_reason)
            if text:
                output_message = {
                    "role": "assistant",
                    "parts": [{"type": "text", "content": text}],
                }
                span.set_attribute("gen_ai.output.messages", [output_message])
            usage = {}
            if input_tokens is not None:
                usage["gen_ai.usage.input_tokens"] = input_tokens
            if output_tokens is not None:
                usage["gen_ai.usage.output_tokens"] = output_tokens
            for attr, value in usage.items():
                span.set_attribute(attr, value)
            error_type = None
            if stream.error is not None:
                error = stream.error
                error_type = f"{type(error).__module__}.{type(error).__qualname__}"
                span.set_attribute("error.type", error_type)
                reference_event_logger().emit(
                    event_name="gen_ai.client.inference.exception",
                    severity_number=SeverityNumber.WARN,
                    exception=error,
                )
            elif (
                status_code == "failed"
                or (status_code == "cancelled" and not caller_cancelled)
                or status_code == "refusal"
            ):
                error_type = status_reason or status_code
                span.set_status(StatusCode.ERROR, error_type)
                span.set_attribute("error.type", error_type)
            metric_attributes = usage_metric_attributes(request_model, model, host, port)
            if service_tier is not None:
                span.set_attribute("gen_ai.response.service_tier", service_tier)
                metric_attributes["gen_ai.response.service_tier"] = service_tier
            record_inference_usage(
                usage,
                metric_attributes,
                record_missing=True,
                error_type=error_type,
            )
            print(f"    -> {text[:60]}")


def run_chat_streaming_timing_checks():
    """Check streaming boundaries through the SDK with a controlled clock."""
    from math import isclose
    from unittest.mock import patch

    import httpx2
    import openai
    from opentelemetry.sdk._logs import LoggerProvider
    from opentelemetry.sdk._logs.export import InMemoryLogRecordExporter, SimpleLogRecordProcessor
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import InMemoryMetricReader
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    def chunk(delta=None, finish_reason=None, service_tier=None):
        event = {
            "id": "chatcmpl-ttfc",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": "gpt-4o-mini",
            "choices": [] if delta is None else [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 0, "total_tokens": 1} if delta is None else None,
        }
        if service_tier is not None:
            event["service_tier"] = service_tier
        return event

    def check_stream(
        stream_deltas,
        expected_ttfc,
        expected_intervals=(),
        *,
        retry=False,
        service_tier_at=None,
        close_early=False,
        finish_reason=None,
        end_reason="stop",
        initial_output_tokens=0,
        include_initial_usage=True,
        stream_error=False,
    ):
        now = 0.0
        attempts = 0
        responses = []
        observed = []
        stream_type = ObservedStream

        def observe(manager):
            stream = stream_type(manager)
            observed.append(stream)
            return stream

        def advance(seconds):
            nonlocal now
            now += seconds

        def authenticate():
            advance(0.1)
            return "mock-key"

        def events():
            # None produces a usage-only event; the other deltas contain only metadata.
            for index, delta in enumerate(
                (
                    {"role": "assistant", "content": ""},
                    {"tool_calls": [{"index": 0, "id": "call-1", "type": "function"}]},
                    {"audio": {"id": "audio-1"}},
                    {"audio": {"expires_at": 1}},
                    None,
                )
            ):
                if delta is None and not include_initial_usage:
                    continue
                advance(0.01)
                tier = "priority" if service_tier_at == "start" and index == 0 else None
                event = chunk(delta, service_tier=tier)
                if delta is None:
                    event["usage"]["completion_tokens"] = initial_output_tokens
                    event["usage"]["total_tokens"] = 1 + initial_output_tokens
                yield f"data: {json.dumps(event)}\n\n".encode()
            for index, delta in enumerate(stream_deltas):
                advance(0.3)
                tier = (
                    "priority"
                    if (service_tier_at == "first_chunk" and index == 0) or (service_tier_at == "late" and index == 1)
                    else None
                )
                event = chunk(delta, finish_reason, service_tier=tier)
                yield f"data: {json.dumps(event)}\n\n".encode()
                advance(0.1)
                yield f"data: {json.dumps(chunk({}))}\n\n".encode()
            if stream_error:
                yield b'data: {"error": {"message": "stream failed", "type": "server_error"}}\n\n'
                return
            advance(0.4)
            yield f"data: {json.dumps(chunk({}, end_reason))}\n\n".encode()
            final_usage = chunk()
            final_usage["usage"] = {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3}
            yield f"data: {json.dumps(final_usage)}\n\ndata: [DONE]\n\n".encode()

        def respond(request):
            nonlocal attempts
            attempts += 1
            assert request.url.path == "/v1/chat/completions"
            assert json.loads(request.content)["stream"]
            advance(0.05)
            if retry and attempts == 1:
                return httpx2.Response(500, headers={"retry-after-ms": "200"}, json={"error": "retry"})
            response = httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=events())
            responses.append(response)
            return response

        exporter = InMemorySpanExporter()
        tracer_provider = TracerProvider()
        tracer_provider.add_span_processor(SimpleSpanProcessor(exporter))
        log_exporter = InMemoryLogRecordExporter()
        logger_provider = LoggerProvider()
        logger_provider.add_log_record_processor(SimpleLogRecordProcessor(log_exporter))
        reader = InMemoryMetricReader()
        meter_provider = MeterProvider(metric_readers=[reader])
        meter = meter_provider.get_meter("gen_ai.reference")
        first_chunk_metric = "gen_ai.client.inference.time_to_first_chunk"
        chunk_interval_metric = "gen_ai.client.inference.time_per_output_chunk"
        try:
            with (
                patch(f"{__name__}._reference_tracer", tracer_provider.get_tracer("gen_ai.reference")),
                patch(
                    f"{__name__}.reference_event_logger", return_value=logger_provider.get_logger("gen_ai.reference")
                ),
                patch(f"{__name__}.ObservedStream", side_effect=observe),
                patch(f"{__name__}._time_to_first_chunk", meter.create_histogram(first_chunk_metric, unit="s")),
                patch(f"{__name__}._time_per_output_chunk", meter.create_histogram(chunk_interval_metric, unit="s")),
                patch(f"{__name__}._operation_input_tokens") as input_histogram,
                patch(f"{__name__}._operation_output_tokens") as output_histogram,
                patch(f"{__name__}._input_tokens") as input_counter,
                patch(f"{__name__}._output_tokens") as output_counter,
                patch(f"{__name__}.record_inference_usage", wraps=record_inference_usage) as record_usage,
                patch(f"{__name__}.perf_counter", side_effect=lambda: now),
                patch("openai._base_client.time.sleep", side_effect=advance) as sleep,
                openai.OpenAI(
                    base_url="http://localhost/v1",
                    api_key=authenticate,
                    max_retries=1,
                    http_client=httpx2.Client(transport=httpx2.MockTransport(respond)),
                ) as client,
            ):
                if stream_error:
                    try:
                        run_chat_streaming_reference(client)
                    except openai.APIError:
                        pass
                    else:
                        raise AssertionError("Expected a stream error")
                else:
                    run_chat_streaming_reference(client, close_early=close_early)
                if close_early:
                    assert responses[-1].is_closed
            (observed_stream,) = observed
            assert observed_stream.closed_early == (close_early or stream_error)
            assert observed_stream.exhausted == (not (close_early or stream_error))
            assert responses[-1].is_closed
            assert attempts == (2 if retry else 1)
            if retry:
                sleep.assert_called_once_with(0.2)
            else:
                sleep.assert_not_called()
            spans = exporter.get_finished_spans()
            assert len(spans) == 1
            record_usage.assert_called_once()
            expected_usage = {}
            if include_initial_usage or not (close_early or stream_error):
                expected_usage = {
                    "gen_ai.usage.input_tokens": 1,
                    "gen_ai.usage.output_tokens": initial_output_tokens if close_early or stream_error else 2,
                }
            assert record_usage.call_args.args[0] == expected_usage
            for key, value in expected_usage.items():
                assert spans[0].attributes[key] == value
            logs = log_exporter.get_finished_logs()
            assert len(logs) == (1 if stream_error else 0)
            if stream_error:
                expected_code = _CHAT_FINISH_REASON_MAP.get(finish_reason, "_OTHER") if finish_reason else "failed"
                assert spans[0].attributes.get("gen_ai.response.status_code") == expected_code
                assert spans[0].attributes.get("gen_ai.response.status_reason") == finish_reason
                assert spans[0].attributes["error.type"] == "openai.APIError"
                assert spans[0].status.status_code == StatusCode.ERROR
                log = logs[0].log_record
                assert log.event_name == "gen_ai.client.inference.exception"
                assert log.severity_number == SeverityNumber.WARN
                assert log.trace_id == spans[0].context.trace_id
                assert log.span_id == spans[0].context.span_id
            elif close_early:
                expected_code = _CHAT_FINISH_REASON_MAP.get(finish_reason, "_OTHER") if finish_reason else "cancelled"
                assert spans[0].attributes.get("gen_ai.response.status_code") == expected_code
                assert spans[0].attributes.get("gen_ai.response.status_reason") == finish_reason
                assert "error.type" not in spans[0].attributes
                assert spans[0].status.status_code.name == "UNSET"
            elif stream_deltas:
                has_refusal_delta = any(isinstance(delta, dict) and delta.get("refusal") for delta in stream_deltas)
                if has_refusal_delta:
                    expected_code = "refusal"
                elif end_reason:
                    expected_code = _CHAT_FINISH_REASON_MAP.get(end_reason, "_OTHER")
                else:
                    expected_code = "completed"
                assert spans[0].attributes.get("gen_ai.response.status_code") == expected_code
                assert spans[0].attributes.get("gen_ai.response.status_reason") == end_reason
            metric_attributes = dict(record_usage.call_args.args[1])
            assert "error.type" not in metric_attributes
            if stream_error or spans[0].attributes.get("gen_ai.response.status_code") == "refusal":
                metric_attributes["error.type"] = spans[0].attributes["error.type"]
            counter_attributes = {**metric_attributes, "gen_ai.token.modality": "unknown"}
            for attribute, instrument, counter in (
                ("gen_ai.usage.input_tokens", input_histogram, input_counter),
                ("gen_ai.usage.output_tokens", output_histogram, output_counter),
            ):
                tokens = expected_usage.get(attribute, 0)
                instrument.record.assert_called_once_with(tokens, metric_attributes)
                if tokens:
                    counter.add.assert_called_once_with(tokens, counter_attributes)
                else:
                    counter.add.assert_not_called()
                if attribute not in expected_usage:
                    assert attribute not in spans[0].attributes
            data = reader.get_metrics_data()
            points = (
                {}
                if data is None
                else {
                    metric.name: list(metric.data.data_points)
                    for resource in data.resource_metrics
                    for scope in resource.scope_metrics
                    for metric in scope.metrics
                }
            )
            if expected_ttfc is None:
                assert "gen_ai.response.time_to_first_chunk" not in spans[0].attributes
                assert points == {}
            else:
                ttfc = spans[0].attributes["gen_ai.response.time_to_first_chunk"]
                assert isclose(ttfc, expected_ttfc, abs_tol=1e-9), (ttfc, expected_ttfc, stream_deltas)
                ttfc_points = points.pop(first_chunk_metric)
                assert len(ttfc_points) == 1
                assert ttfc_points[0].count == 1
                assert ttfc_points[0].sum == ttfc
                assert ttfc_points[0].attributes["gen_ai.response.model"] == "gpt-4o-mini"
                expected_tier = "priority" if service_tier_at in ("start", "first_chunk") else None
                assert ttfc_points[0].attributes.get("gen_ai.response.service_tier") == expected_tier
                if service_tier_at is not None:
                    assert spans[0].attributes["gen_ai.response.service_tier"] == "priority"
            output_chunk_points = points.pop(chunk_interval_metric, [])
            if expected_intervals:
                assert len(output_chunk_points) == 1
                point = output_chunk_points[0]
                assert point.count == len(expected_intervals)
                assert isclose(point.sum, sum(expected_intervals), abs_tol=1e-9)
                assert isclose(point.min, min(expected_intervals), abs_tol=1e-9)
                assert isclose(point.max, max(expected_intervals), abs_tol=1e-9)
                assert point.attributes == ttfc_points[0].attributes
                assert point.attributes.get("gen_ai.response.service_tier") == expected_tier
            else:
                assert output_chunk_points == []
            assert points == {}
        finally:
            tracer_provider.shutdown()
            logger_provider.shutdown()
            meter_provider.shutdown()

    check_stream([{"content": "Hello"}, {"content": " world"}], 0.5, [0.4])
    check_stream(
        [
            {"content": "Hello"},
            {"role": "assistant", "content": ""},
            None,
            {"tool_calls": [{"index": 0, "function": {"name": "lookup", "arguments": "{}"}}]},
            {},
            {"refusal": "I cannot help with that."},
            {"audio": {"data": "YQ=="}},
        ],
        0.5,
        [1.2, 0.8, 0.4],
    )
    for delta in (
        {"refusal": "I cannot help with that."},
        {"audio": {"data": "YQ=="}},
        {"audio": {"transcript": "Hello"}},
        {"tool_calls": [{"index": 0, "function": {"name": "lookup"}}]},
        {"tool_calls": [{"index": 0, "function": {"arguments": "{}"}}]},
        {"function_call": {"name": "lookup"}},
    ):
        check_stream([delta], 0.5)
    # Failed attempt: 0.1 s auth + 0.05 s request + 0.2 s SDK backoff.
    check_stream([{"content": "Hello"}, {"content": " world"}], 0.85, [0.4], retry=True)
    check_stream([], None)
    # A tier known by the first chunk labels every sample; one reported later labels none.
    three_chunks = [{"content": "Hello"}, {"content": " big"}, {"content": " world"}]
    check_stream(three_chunks, 0.5, [0.4, 0.4], service_tier_at="start")
    check_stream(three_chunks, 0.5, [0.4, 0.4], service_tier_at="first_chunk")
    check_stream(three_chunks, 0.5, [0.4, 0.4], service_tier_at="late")
    check_stream([{"content": "Hello"}, {"content": " world"}], 0.5, close_early=True)
    check_stream([{"content": "Hello"}], 0.5, close_early=True, finish_reason="stop")
    check_stream([{"refusal": "I cannot help with that."}], 0.5, close_early=True)
    check_stream([{"refusal": "I cannot help with that."}], 0.5, stream_error=True)
    check_stream([{"content": "Hello"}], 0.5, end_reason=None)
    check_stream([{"content": "Hello"}], 0.5, close_early=True, initial_output_tokens=1)
    check_stream([{"content": "Hello"}], 0.5, stream_error=True, initial_output_tokens=1)
    check_stream([{"content": "Hello"}], 0.5, stream_error=True, finish_reason="stop")
    check_stream([{"content": "Hello"}], 0.49, close_early=True, include_initial_usage=False)
    check_stream([{"content": "Hello"}], 0.49, stream_error=True, include_initial_usage=False)
    print("    -> Streaming timing boundary checks passed")


def run_chat_tool_call_reference(client):
    """Scenario: chat with tool calling with reference implementation."""
    print("  [chat_tool_call] chat with tool calling (reference implementation)")
    request_model = "gpt-4o-mini"

    def get_weather(location: str) -> str:
        return f"Sunny in {location}"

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
    span_attributes_3 = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "openai",
        "gen_ai.request.model": request_model,
        "openai.api.type": "chat_completions",
    }
    if host:
        span_attributes_3["server.address"] = host
    if port is not None:
        span_attributes_3["server.port"] = port
    with _reference_tracer.start_as_current_span(
        "chat gpt-4o-mini", kind=SpanKind.CLIENT, attributes=span_attributes_3
    ) as span:
        span.set_attribute("gen_ai.tool.definitions", [{"type": t["type"], **t["function"]} for t in tools])
        resp = client.chat.completions.create(
            model=request_model,
            messages=[{"role": "user", "content": "What's the weather in Seattle?"}],
            tools=tools,
        )
        span.set_attribute("gen_ai.response.model", resp.model)
        span.set_attribute("gen_ai.response.id", resp.id)
        status_code, status_reason = chat_response_status(resp.choices)
        error_type = set_response_status(span, status_code, status_reason)
        usage = {}
        if resp.usage:
            usage["gen_ai.usage.input_tokens"] = resp.usage.prompt_tokens
            usage["gen_ai.usage.output_tokens"] = resp.usage.completion_tokens
        for attr, value in usage.items():
            span.set_attribute(attr, value)
        metric_attributes = usage_metric_attributes(request_model, resp.model, host, port)
        if resp.service_tier is not None:
            span.set_attribute("gen_ai.response.service_tier", resp.service_tier)
            metric_attributes["gen_ai.response.service_tier"] = resp.service_tier
        record_inference_usage(usage, metric_attributes, error_type=error_type)
        choice = resp.choices[0]
        if choice.message.tool_calls:
            # The base client returns the tool call; running it is app code the
            # client never sees, so there is no execute_tool span to emit here.
            print(f"    -> tool_call: {choice.message.tool_calls[0].function.name}")
        else:
            print(f"    -> {choice.message.content[:60]}")


def run_chat_with_document_input_reference(client):
    """Scenario: chat with an inline PDF document attachment (document modality).

    Exercises the `document` value of the `Modality` enum on a `BlobPart`
    in `gen_ai.input.messages`. Every emitted field on the BlobPart is
    derivable directly from the OpenAI SDK call boundary:

    - The SDK call passes a `{"type": "file", "file": {"file_data": "data:application/pdf;base64,..."}}`
      content block. The `file_data` value is a data-URI a native
      instrumentation can parse without a separate Files-API roundtrip.
    - `mime_type` comes from the data-URI prefix (`application/pdf`).
    - `content` is the data-URI's base64 payload, decoded to bytes.
    - `modality: "document"` is the classification of `application/pdf`
      under the new enum value -- the whole point of this PR.
    """
    import base64

    print("  [chat_document] chat with inline PDF document input (reference implementation)")
    request_model = "gpt-4o-mini"
    instruction = "Summarize the attached document in one sentence."
    # Minimal valid-looking PDF bytes; the mock LLM does not parse this.
    pdf_bytes = b"%PDF-1.4\n%mock pdf for reference scenario\n%%EOF\n"
    pdf_b64 = base64.b64encode(pdf_bytes).decode("ascii")
    mime_type = "application/pdf"
    data_uri = f"data:{mime_type};base64,{pdf_b64}"
    filename = "sample-kyc.pdf"

    # SDK boundary: documented `file` content block with inline `file_data`.
    user_content = [
        {"type": "text", "text": instruction},
        {"type": "file", "file": {"file_data": data_uri, "filename": filename}},
    ]
    messages = [{"role": "user", "content": user_content}]

    # Canonical OTel parts: TextPart + BlobPart(modality="document"). Each
    # field on the BlobPart traces back to the SDK arg above:
    #   - mime_type: parsed from the data-URI prefix
    #   - content:   the base64 portion of the data-URI, decoded to bytes
    #   - modality:  derived classification of mime_type "application/pdf"
    input_parts = [
        {"type": "text", "content": instruction},
        {
            "type": "blob",
            "modality": "document",
            "mime_type": mime_type,
            "content": pdf_bytes,
        },
    ]
    input_messages = [{"role": "user", "parts": input_parts}]

    host, port = mock_server_host_port(MOCK_BASE_URL)
    span_attributes_doc = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "openai",
        "gen_ai.request.model": request_model,
        "openai.api.type": "chat_completions",
    }
    if host:
        span_attributes_doc["server.address"] = host
    if port is not None:
        span_attributes_doc["server.port"] = port
    with _reference_tracer.start_as_current_span(
        "chat gpt-4o-mini", kind=SpanKind.CLIENT, attributes=span_attributes_doc
    ) as span:
        span.set_attribute("gen_ai.input.messages", input_messages)
        resp = client.chat.completions.create(
            model=request_model,
            messages=messages,
        )
        span.set_attribute("gen_ai.response.model", resp.model)
        span.set_attribute("gen_ai.response.id", resp.id)
        status_code, status_reason = chat_response_status(resp.choices)
        error_type = set_response_status(span, status_code, status_reason)
        output_messages = [
            {
                "role": c.message.role,
                "parts": [{"type": "text", "content": c.message.content}],
            }
            for c in resp.choices
        ]
        span.set_attribute("gen_ai.output.messages", output_messages)
        usage = {}
        if resp.usage:
            usage["gen_ai.usage.input_tokens"] = resp.usage.prompt_tokens
            usage["gen_ai.usage.output_tokens"] = resp.usage.completion_tokens
        for attr, value in usage.items():
            span.set_attribute(attr, value)
        metric_attributes = usage_metric_attributes(request_model, resp.model, host, port)
        if resp.service_tier is not None:
            span.set_attribute("gen_ai.response.service_tier", resp.service_tier)
            metric_attributes["gen_ai.response.service_tier"] = resp.service_tier
        record_inference_usage(usage, metric_attributes, error_type=error_type)
        print(f"    -> {resp.choices[0].message.content[:60]}")


def run_chat_image_reference(client):
    """Scenario: chat with image input (image modality)."""
    import base64

    print("  [chat_image] chat with image input (reference implementation)")
    request_model = "gpt-4o-mini"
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
                    "type": "image_url",
                    "image_url": {"url": f"data:{mime_type};base64,{image_b64}"},
                },
            ],
        }
    ]
    input_parts = [
        {"type": "text", "content": instruction},
        {
            "type": "blob",
            "modality": "image",
            "mime_type": mime_type,
            "content": image_bytes,
        },
    ]
    input_messages = [{"role": "user", "parts": input_parts}]

    host, port = mock_server_host_port(MOCK_BASE_URL)
    span_attributes_img = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "openai",
        "gen_ai.request.model": request_model,
        "openai.api.type": "chat_completions",
    }
    if host:
        span_attributes_img["server.address"] = host
    if port is not None:
        span_attributes_img["server.port"] = port
    with _reference_tracer.start_as_current_span(
        "chat gpt-4o-mini", kind=SpanKind.CLIENT, attributes=span_attributes_img
    ) as span:
        span.set_attribute("gen_ai.input.messages", input_messages)
        resp = client.chat.completions.create(
            model=request_model,
            messages=messages,
        )
        span.set_attribute("gen_ai.response.model", resp.model)
        span.set_attribute("gen_ai.response.id", resp.id)
        status_code, status_reason = chat_response_status(resp.choices)
        error_type = set_response_status(span, status_code, status_reason)
        output_messages = [
            {
                "role": c.message.role,
                "parts": [{"type": "text", "content": c.message.content}],
            }
            for c in resp.choices
        ]
        span.set_attribute("gen_ai.output.messages", output_messages)
        usage = {}
        if resp.usage:
            usage["gen_ai.usage.input_tokens"] = resp.usage.prompt_tokens
            usage["gen_ai.usage.output_tokens"] = resp.usage.completion_tokens
        for attr, value in usage.items():
            span.set_attribute(attr, value)
        # OpenAI does not report per-modality image token counts, so the counters put
        # these tokens under the `unknown` modality even though the input is an image.
        metric_attributes = usage_metric_attributes(request_model, resp.model, host, port)
        if resp.service_tier is not None:
            span.set_attribute("gen_ai.response.service_tier", resp.service_tier)
            metric_attributes["gen_ai.response.service_tier"] = resp.service_tier
        record_inference_usage(usage, metric_attributes, error_type=error_type)
        print(f"    -> {resp.choices[0].message.content[:60]}")


def run_chat_audio_reference(client):
    """Scenario: audio input/output chat, emitting per-modality (audio) token usage.

    OpenAI reports audio tokens separately within the prompt/completion totals via
    `prompt_tokens_details.audio_tokens` and `completion_tokens_details.audio_tokens`.
    """
    import base64

    print("  [chat_audio] audio chat completion (reference implementation)")
    request_model = "gpt-4o-audio-preview"
    audio_bytes = b"\x00" * 16
    audio_b64 = base64.b64encode(audio_bytes).decode()
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "Respond to this audio clip."},
                {"type": "input_audio", "input_audio": {"data": audio_b64, "format": "wav"}},
            ],
        }
    ]
    host, port = mock_server_host_port(MOCK_BASE_URL)
    span_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "openai",
        "gen_ai.request.model": request_model,
        "openai.api.type": "chat_completions",
    }
    if host:
        span_attributes["server.address"] = host
    if port is not None:
        span_attributes["server.port"] = port
    input_messages = [
        {
            "role": "user",
            "parts": [
                {"type": "text", "content": "Respond to this audio clip."},
                {"type": "blob", "mime_type": "audio/wav", "modality": "audio", "content": audio_bytes},
            ],
        }
    ]
    with _reference_tracer.start_as_current_span(
        "chat gpt-4o-audio-preview", kind=SpanKind.CLIENT, attributes=span_attributes
    ) as span:
        resp = client.chat.completions.create(
            model=request_model,
            modalities=["text", "audio"],
            audio={"voice": "alloy", "format": "wav"},
            messages=messages,
        )
        # Build usage attributes once so the span and the event stay identical.
        usage = {}
        if resp.usage:
            usage["gen_ai.usage.input_tokens"] = resp.usage.prompt_tokens
            usage["gen_ai.usage.output_tokens"] = resp.usage.completion_tokens
            ptd = resp.usage.prompt_tokens_details
            ctd = resp.usage.completion_tokens_details
            if ptd and ptd.audio_tokens:
                usage["gen_ai.usage.audio.input_tokens"] = ptd.audio_tokens
            if ptd and ptd.cached_tokens:
                usage["gen_ai.usage.cache_read.input_tokens"] = ptd.cached_tokens
            if ctd and ctd.audio_tokens:
                usage["gen_ai.usage.audio.output_tokens"] = ctd.audio_tokens
            if ctd and ctd.reasoning_tokens:
                usage["gen_ai.usage.reasoning.output_tokens"] = ctd.reasoning_tokens
        span.set_attribute("gen_ai.response.model", resp.model)
        span.set_attribute("gen_ai.response.id", resp.id)
        status_code, status_reason = chat_response_status(resp.choices)
        error_type = set_response_status(span, status_code, status_reason)
        for attr, value in usage.items():
            span.set_attribute(attr, value)
        metric_attributes = usage_metric_attributes(request_model, resp.model, host, port)
        if resp.service_tier is not None:
            span.set_attribute("gen_ai.response.service_tier", resp.service_tier)
            metric_attributes["gen_ai.response.service_tier"] = resp.service_tier
        record_inference_usage(usage, metric_attributes, error_type=error_type)

        output_messages = [
            {
                "role": c.message.role,
                # Audio output puts the text in the transcript, not in content.
                "parts": [{"type": "text", "content": c.message.content or c.message.audio.transcript}],
            }
            for c in resp.choices
        ]
        event_attrs = {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "openai",
            "gen_ai.request.model": request_model,
            "gen_ai.response.id": resp.id,
            "gen_ai.response.model": resp.model,
            "gen_ai.input.messages": input_messages,
            "gen_ai.output.messages": output_messages,
        }
        if status_code is not None:
            event_attrs["gen_ai.response.status_code"] = status_code
        if status_reason is not None:
            event_attrs["gen_ai.response.status_reason"] = status_reason
        if error_type is not None:
            event_attrs["error.type"] = error_type
        if resp.service_tier is not None:
            event_attrs["gen_ai.response.service_tier"] = resp.service_tier
        event_attrs.update(usage)
        if host:
            event_attrs["server.address"] = host
        if port is not None:
            event_attrs["server.port"] = port
        reference_event_logger().emit(
            event_name="gen_ai.client.inference.operation.details",
            body="Inference operation details",
            attributes=event_attrs,
        )
        print("    -> audio usage captured")


def run_embeddings_reference(client):
    """Scenario: embedding generation with reference implementation."""
    print("  [embeddings] embedding generation (reference implementation)")
    request_model = "text-embedding-3-small"
    request_encoding_format = "base64"
    host, port = mock_server_host_port(MOCK_BASE_URL)
    span_attributes_4 = {
        "gen_ai.operation.name": "embeddings",
        "gen_ai.provider.name": "openai",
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
        "embeddings text-embedding-3-small",
        kind=SpanKind.CLIENT,
        attributes=span_attributes_4,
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


def run_embeddings_error_reference():
    """Exercise an embeddings error returned through the SDK's HTTP transport."""
    import httpx2
    import openai

    transport = httpx2.MockTransport(
        lambda request: httpx2.Response(
            400,
            json={"error": {"message": "Invalid input", "type": "invalid_request_error", "code": "invalid_input"}},
        )
    )
    with openai.OpenAI(
        base_url=MOCK_BASE_URL,
        api_key="mock-key",
        max_retries=0,
        http_client=httpx2.Client(transport=transport),
    ) as client:
        try:
            run_embeddings_reference(client)
        except openai.BadRequestError:
            pass
        else:
            raise AssertionError("Expected the SDK to reject the embeddings request")


def run_responses_with_prompt_template_reference(client):
    """Scenario: OpenAI Responses API with a stored prompt template.

    The Responses API accepts a `prompt` parameter that references a stored
    prompt template by id, with optional version and variables. The
    instrumentation extracts gen_ai.prompt.name, gen_ai.prompt.version,
    and gen_ai.prompt.variables from the request.
    """
    print("  [responses_prompt_template] Responses API with prompt template (reference implementation)")
    request_model = "gpt-4o-mini"
    prompt_id = "customer-support"
    prompt_version = "1.2.0"
    prompt_variables = {"user_name": "Alice", "language": "French"}
    host, port = mock_server_host_port(MOCK_BASE_URL)
    span_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "openai",
        "gen_ai.request.model": request_model,
        "gen_ai.prompt.name": prompt_id,
        "gen_ai.prompt.version": prompt_version,
        "openai.api.type": "responses",
    }
    if host:
        span_attributes["server.address"] = host
    if port is not None:
        span_attributes["server.port"] = port
    with _reference_tracer.start_as_current_span(
        "chat gpt-4o-mini", kind=SpanKind.CLIENT, attributes=span_attributes
    ) as span:
        prompt_variables_ref = _upload_json("prompt.variables.json", prompt_variables)
        span.set_attribute("gen_ai.prompt.variables", prompt_variables)
        span.set_attribute("gen_ai.prompt.variables_ref", prompt_variables_ref)
        resp = client.responses.create(
            model=request_model,
            input="Help me with my order.",
            prompt={
                "id": prompt_id,
                "version": prompt_version,
                "variables": prompt_variables,
            },
        )
        span.set_attribute("gen_ai.response.model", resp.model)
        span.set_attribute("gen_ai.response.id", resp.id)
        output_text = None
        for output in getattr(resp, "output", []) or []:
            if getattr(output, "type", None) == "message":
                for content in getattr(output, "content", []) or []:
                    if getattr(content, "type", None) == "output_text":
                        output_text = getattr(content, "text", None)
                        break
        if output_text:
            span.set_attribute(
                "gen_ai.output.messages",
                [
                    {
                        "role": "assistant",
                        "parts": [{"type": "text", "content": output_text}],
                    }
                ],
            )
        usage = {}
        if resp.usage:
            usage["gen_ai.usage.input_tokens"] = resp.usage.input_tokens
            usage["gen_ai.usage.output_tokens"] = resp.usage.output_tokens
        for attr, value in usage.items():
            span.set_attribute(attr, value)
        metric_attributes = usage_metric_attributes(request_model, resp.model, host, port)
        if resp.service_tier is not None:
            span.set_attribute("gen_ai.response.service_tier", resp.service_tier)
            metric_attributes["gen_ai.response.service_tier"] = resp.service_tier
        status_code, status_reason = responses_response_status(resp)
        error_type = set_response_status(span, status_code, status_reason)
        record_inference_usage(usage, metric_attributes, error_type=error_type)

        event_attrs = {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "openai",
            "gen_ai.request.model": request_model,
            "gen_ai.prompt.name": prompt_id,
            "gen_ai.prompt.version": prompt_version,
            "gen_ai.prompt.variables": prompt_variables,
            "gen_ai.prompt.variables_ref": prompt_variables_ref,
            "gen_ai.response.id": resp.id,
            "gen_ai.response.model": resp.model,
        }
        if status_code is not None:
            event_attrs["gen_ai.response.status_code"] = status_code
        if status_reason is not None:
            event_attrs["gen_ai.response.status_reason"] = status_reason
        if error_type is not None:
            event_attrs["error.type"] = error_type
        if output_text:
            event_attrs["gen_ai.output.messages"] = [
                {"role": "assistant", "parts": [{"type": "text", "content": output_text}]}
            ]
        if resp.service_tier is not None:
            event_attrs["gen_ai.response.service_tier"] = resp.service_tier
        event_attrs.update(usage)
        if host:
            event_attrs["server.address"] = host
        if port is not None:
            event_attrs["server.port"] = port
        reference_event_logger().emit(
            event_name="gen_ai.client.inference.operation.details",
            body="Inference operation details",
            attributes=event_attrs,
        )

        print(f"    -> {(output_text or '')[:60]}")


def _emit_fetch_response_span(client, response_id, starting_after=None, stream=False, *, close_early=False):
    """Fetch a response by id, record its span and duration, and return it.

    Owns its own span boundary, so all attributes are set inline here. Every
    value is derived from the retrieve-call boundary:

    - `gen_ai.response.id`, `gen_ai.response.model` come from the fetched object.
    - `gen_ai.response.status_code` conveys the normalized status of the fetched
      response (for example `completed`, `in_progress`, `limit_reached`, or
      `failed`), and `gen_ai.response.status_reason` records the raw provider
      status, incomplete reason, or error code. Before a terminal status, a
      caller close records `status_code="cancelled"` with `status_reason` unset.
      A failed, cancelled, or refused fetched response leaves the fetch span's
      status and `error.type` unset.
    - `gen_ai.system_instructions`, `gen_ai.output.messages`, and
      `gen_ai.tool.definitions` are the content carried by the fetched response.
      The original input messages are NOT part of the fetched response object,
      so `gen_ai.input.messages` is not recorded.
    - `gen_ai.request.stream` is recorded when the request is made in streaming mode.
    - `gen_ai.request.stream_cursor` is the resume cursor (OpenAI `starting_after`),
      a request-side parameter available at the call boundary, recorded only when
      the fetch resumes a streamed response from a prior position.
    - `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens` and the cache
      and reasoning details come from `usage` on the fetched response object when
      present, through `responses_usage_attributes`, shared with the Responses
      inference span. They describe the original generation identified by
      `gen_ai.response.id`. A fetched response without `usage`, such as one
      still `in_progress`, sets none of them. If a streamed fetch fails after a
      response arrived, the usage of the last one received is kept.
    - `openai.api.type` is `responses`; `gen_ai.response.service_tier` comes from
      the fetched object.
    """
    host, port = mock_server_host_port(str(client.base_url))
    metric_attributes = {
        "gen_ai.operation.name": "fetch_response",
        "gen_ai.provider.name": "openai",
    }
    if host:
        metric_attributes["server.address"] = host
    if port is not None:
        metric_attributes["server.port"] = port
    span_attributes = {
        **metric_attributes,
        "gen_ai.response.id": response_id,
        "openai.api.type": "responses",
    }
    if stream:
        span_attributes["gen_ai.request.stream"] = True
    if starting_after is not None:
        span_attributes["gen_ai.request.stream_cursor"] = str(starting_after)
    with _reference_tracer.start_as_current_span(
        "fetch_response", kind=SpanKind.CLIENT, attributes=span_attributes, record_exception=False
    ) as span:
        status_code = None
        status_reason = None
        duration = None
        fetched = None
        start_time = perf_counter()
        try:
            if stream:
                retrieve_kwargs = {"stream": True}
                if starting_after is not None:
                    retrieve_kwargs["starting_after"] = starting_after
                fetched_stream = ObservedStream(client.responses.retrieve(response_id, **retrieve_kwargs))
                with fetched_stream:
                    for event in fetched_stream:
                        candidate = getattr(event, "response", None)
                        if candidate is not None:
                            fetched = candidate
                            candidate_code, candidate_reason = responses_response_status(candidate)
                            if candidate_code is not None:
                                status_code = candidate_code
                            if candidate_reason is not None:
                                status_reason = candidate_reason
                        if close_early:
                            break
                duration = perf_counter() - start_time
                if fetched_stream.closed_early and fetched_stream.error is None and status_code is None:
                    status_code = "cancelled"
                    status_reason = None
                if fetched is None:
                    if status_code is not None:
                        span.set_attribute("gen_ai.response.status_code", status_code)
                    if status_reason is not None:
                        span.set_attribute("gen_ai.response.status_reason", status_reason)
                    return
            else:
                fetched = client.responses.retrieve(response_id)
                duration = perf_counter() - start_time
                status_code, status_reason = responses_response_status(fetched)
            if fetched.model:
                metric_attributes["gen_ai.response.model"] = fetched.model
            span.set_attribute("gen_ai.response.id", fetched.id)
            span.set_attribute("gen_ai.response.model", fetched.model)
            if status_code is not None:
                span.set_attribute("gen_ai.response.status_code", status_code)
            if status_reason is not None:
                span.set_attribute("gen_ai.response.status_reason", status_reason)
            service_tier = getattr(fetched, "service_tier", None)
            if service_tier is not None:
                span.set_attribute("gen_ai.response.service_tier", service_tier)
            # The fetched response does not carry the original input messages.
            instructions = getattr(fetched, "instructions", None)
            if instructions:
                system_instructions = [{"type": "text", "content": instructions}]
                span.set_attribute("gen_ai.system_instructions", system_instructions)
                span.set_attribute(
                    "gen_ai.system_instructions_ref",
                    _upload_json(f"{fetched.id}_system_instructions.json", system_instructions),
                )
            output_messages = responses_output_messages(fetched)
            if output_messages:
                span.set_attribute("gen_ai.output.messages", output_messages)
                span.set_attribute(
                    "gen_ai.output.messages_ref",
                    _upload_json(f"{fetched.id}_output.messages.json", output_messages),
                )
            tools = getattr(fetched, "tools", None)
            if tools is not None:
                tool_definitions = []
                for tool in tools:
                    if tool.type == "function":
                        tool_definitions.append(tool.model_dump(exclude_none=True))
                    else:
                        tool_definitions.append(
                            {
                                "type": "_OTHER",
                                "type_original": tool.type,
                            }
                        )
                span.set_attribute("gen_ai.tool.definitions", tool_definitions)
                if tool_definitions:
                    span.set_attribute(
                        "gen_ai.tool.definitions_ref",
                        _upload_json(f"{fetched.id}_tool.definitions.json", tool_definitions),
                    )
            span.set_attributes(responses_usage_attributes(fetched))
            print(f"    -> fetched {fetched.id} (status={getattr(fetched, 'status', None)})")
            return fetched
        except Exception as e:
            if duration is None:
                duration = perf_counter() - start_time
            error_type = f"{type(e).__module__}.{type(e).__qualname__}"
            metric_attributes["error.type"] = error_type
            fetched_model = getattr(fetched, "model", None)
            if fetched_model:
                metric_attributes["gen_ai.response.model"] = fetched_model
            if status_code is not None:
                span.set_attribute("gen_ai.response.status_code", status_code)
            if status_reason is not None:
                span.set_attribute("gen_ai.response.status_reason", status_reason)
            if stream and fetched is not None:
                # Keep the usage of the last response received before the stream failed.
                span.set_attributes(responses_usage_attributes(fetched))
            span.set_status(StatusCode.ERROR, str(e))
            span.set_attribute("error.type", error_type)
            reference_event_logger().emit(
                event_name="gen_ai.client.fetch_response.exception",
                severity_number=SeverityNumber.WARN,
                exception=e,
            )
            raise
        finally:
            if duration is not None:
                _fetch_response_duration.record(duration, metric_attributes)


def run_fetch_response_reference(client):
    """Scenario: fetch a previously generated Responses API result by its id.

    Emits the `gen_ai.fetch_response.client` span (OpenAI `openai.fetch_response.client`
    refinement) around `client.responses.retrieve(...)`. This operation performs
    no inference: a background response is first created with `store=True`, then
    fetched by id three times: while it is still running, once it has completed,
    and again later. A background streaming response is then created, consumed
    until the caller disconnects, and resumed from the last event's cursor to show
    `gen_ai.request.stream_cursor` being recorded. A final fetch retrieves a
    response whose original generation failed, to show that the fetch still
    succeeds and the failure is conveyed through `gen_ai.response.status_code`
    rather than as an error of the fetch.
    """
    print("  [fetch_response] fetch a stored Responses API result by id (reference implementation)")
    request_model = "gpt-4o-mini"

    # The SDK exposes separate create and retrieve calls. This scenario
    # instruments the reads only. The first returns no usage, and the next
    # two return the same usage for the original generation.
    created = client.responses.create(
        model=request_model,
        instructions="You are a helpful assistant.",
        input="Say hello.",
        background=True,
        store=True,
    )
    for _ in range(3):
        _emit_fetch_response_span(client, created.id)

    # Resume a streamed fetch from a real cursor. Only a background response
    # created with streaming can be resumed by id, so create one, consume it
    # until the caller "disconnects" (the stream ends before completion), and
    # capture the last event's sequence_number. Resuming with that cursor lets a
    # generic instrumentation record it as `gen_ai.request.stream_cursor`.
    background = client.responses.create(
        model=request_model,
        instructions="You are a helpful assistant.",
        input="Say hello.",
        background=True,
        stream=True,
        store=True,
    )
    background_id = None
    last_sequence_number = None
    for event in background:
        response_obj = getattr(event, "response", None)
        if response_obj is not None:
            background_id = response_obj.id
        sequence_number = getattr(event, "sequence_number", None)
        if sequence_number is not None:
            last_sequence_number = sequence_number
    _emit_fetch_response_span(client, background_id, starting_after=last_sequence_number, stream=True)

    # Fetch a response whose original generation failed. The fetch succeeds; the
    # failure surfaces only via gen_ai.response.status_code / status_reason.
    _emit_fetch_response_span(client, "resp-failed-001")


def _create_and_poll_response(client, request_model, user_input):
    """Start a background response and poll it until it finishes, as a library helper would.

    The helper sees where the inference starts and ends, so one inference span
    covers the start call and the polls. Each poll is a fetch span inside it.
    The final response supplies the response attributes and usage. If a poll
    raises, keep the last known model and service tier. Record usage only once.
    """
    host, port = mock_server_host_port(str(client.base_url))
    span_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "openai",
        "gen_ai.request.model": request_model,
        "openai.api.type": "responses",
    }
    if host:
        span_attributes["server.address"] = host
    if port is not None:
        span_attributes["server.port"] = port
    input_messages = [{"role": "user", "parts": [{"type": "text", "content": user_input}]}]

    with _reference_tracer.start_as_current_span(
        f"chat {request_model}", kind=SpanKind.CLIENT, attributes=span_attributes, record_exception=False
    ) as span:
        span.set_attribute("gen_ai.input.messages", input_messages)
        pending_attributes = {}
        start_time = perf_counter()
        try:
            response = client.responses.create(model=request_model, input=user_input, background=True, store=True)
            span.set_attribute("gen_ai.response.id", response.id)
            while response.status in ("queued", "in_progress"):
                if response.model:
                    pending_attributes["gen_ai.response.model"] = response.model
                if response.service_tier is not None:
                    pending_attributes["gen_ai.response.service_tier"] = response.service_tier
                response = _emit_fetch_response_span(client, response.id)
        except Exception as e:
            duration = perf_counter() - start_time
            error_type = f"{type(e).__module__}.{type(e).__qualname__}"
            span.set_status(StatusCode.ERROR, str(e))
            span.set_attribute("error.type", error_type)
            span.set_attributes(pending_attributes)
            metric_attributes = usage_metric_attributes(request_model, None, host, port)
            metric_attributes.update(pending_attributes)
            metric_attributes["error.type"] = error_type
            _inference_duration.record(duration, metric_attributes)
            record_inference_usage({}, metric_attributes, record_missing=True, error_type=error_type)
            reference_event_logger().emit(
                event_name="gen_ai.client.inference.exception",
                severity_number=SeverityNumber.WARN,
                exception=e,
            )
            raise

        duration = perf_counter() - start_time
        status_code, status_reason = responses_response_status(response)
        if status_code is not None:
            span.set_attribute("gen_ai.response.status_code", status_code)
        if status_reason is not None:
            span.set_attribute("gen_ai.response.status_reason", status_reason)
        error_type = None
        if status_code in ("failed", "cancelled", "refusal"):
            error_type = status_reason or status_code
            span.set_status(StatusCode.ERROR, error_type)
            span.set_attribute("error.type", error_type)
        span.set_attribute("gen_ai.response.model", response.model)
        output_messages = responses_output_messages(response)
        if output_messages:
            span.set_attribute("gen_ai.output.messages", output_messages)
        usage = responses_usage_attributes(response)
        for attr, value in usage.items():
            span.set_attribute(attr, value)
        metric_attributes = usage_metric_attributes(request_model, response.model, host, port)
        if response.service_tier is not None:
            span.set_attribute("gen_ai.response.service_tier", response.service_tier)
            metric_attributes["gen_ai.response.service_tier"] = response.service_tier
        duration_attributes = dict(metric_attributes)
        if status_code is not None:
            duration_attributes["gen_ai.response.status_code"] = status_code
        if status_reason is not None:
            duration_attributes["gen_ai.response.status_reason"] = status_reason
        if error_type is not None:
            duration_attributes["error.type"] = error_type
        _inference_duration.record(duration, duration_attributes)
        record_inference_usage(usage, metric_attributes, record_missing=True, error_type=error_type)

        event_attrs = {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "openai",
            "gen_ai.request.model": request_model,
            "gen_ai.response.id": response.id,
            "gen_ai.response.model": response.model,
            "gen_ai.input.messages": input_messages,
        }
        if error_type is not None:
            event_attrs["error.type"] = error_type
        if status_code is not None:
            event_attrs["gen_ai.response.status_code"] = status_code
        if status_reason is not None:
            event_attrs["gen_ai.response.status_reason"] = status_reason
        if output_messages:
            event_attrs["gen_ai.output.messages"] = output_messages
        if response.service_tier is not None:
            event_attrs["gen_ai.response.service_tier"] = response.service_tier
        event_attrs.update(usage)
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
    return response


def run_background_inference_reference(client):
    """Scenario: a create-and-poll helper owns a background inference.

    The helper records one `chat` span around `client.responses.create(background=True)`
    and the `client.responses.retrieve` polls. A later read after the helper returns
    is a separate fetch outside that span, and records no token metrics.
    """
    print("  [background_inference] create and poll a background response (reference implementation)")
    response = _create_and_poll_response(client, "gpt-4o-mini", "Summarize OpenTelemetry in one sentence.")
    _emit_fetch_response_span(client, response.id)


def run_fetch_response_with_tools_reference():
    """Fetch stored responses with function and built-in tools, an empty list, or no tool field."""
    import httpx2
    import openai

    stored_responses = {}

    def respond(request):
        if request.method == "POST" and request.url.path == "/v1/responses":
            body = json.loads(request.content)
            response = {
                "id": f"resp-stored-tools-{len(stored_responses) + 1:03d}",
                "object": "response",
                "created_at": 1700000000,
                "status": "completed",
                "model": body["model"],
                "output": [],
            }
            if "tools" in body:
                response["tools"] = body["tools"]
            if body["store"]:
                stored_responses[response["id"]] = response
            return httpx2.Response(200, json=response)
        if request.method == "GET" and request.url.path.startswith("/v1/responses/"):
            response_id = request.url.path.rsplit("/", 1)[1]
            return httpx2.Response(200, json=stored_responses[response_id])
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    weather_tool = {
        "type": "function",
        "name": "get_weather",
        "description": "Get the current weather for a location.",
        "parameters": {
            "type": "object",
            "properties": {"location": {"type": "string"}},
            "required": ["location"],
        },
    }
    with openai.OpenAI(
        base_url=MOCK_BASE_URL,
        api_key="mock-key",
        max_retries=0,
        http_client=httpx2.Client(transport=httpx2.MockTransport(respond)),
    ) as client:
        for tools in ([weather_tool, {"type": "web_search"}], [], None):
            tool_args = {"tools": tools} if tools is not None else {}
            created = client.responses.create(
                model="gpt-4o-mini",
                input="What is the weather in Seattle?",
                store=True,
                **tool_args,
            )
            _emit_fetch_response_span(client, created.id)


def run_fetch_response_error_reference():
    """Exercise a fetch exception raised by the SDK for a missing response."""
    import httpx2
    import openai

    transport = httpx2.MockTransport(
        lambda request: httpx2.Response(
            404,
            json={"error": {"message": "Response not found", "type": "invalid_request_error", "code": "not_found"}},
        )
    )
    with openai.OpenAI(
        base_url=MOCK_BASE_URL,
        api_key="mock-key",
        max_retries=0,
        http_client=httpx2.Client(transport=transport),
    ) as client:
        try:
            _emit_fetch_response_span(client, "resp-missing-001")
        except openai.NotFoundError:
            pass
        else:
            raise AssertionError("Expected the SDK to reject the fetch response request")


def run_fetch_response_checks():
    """Check fetched-response status and stream endings through the SDK."""
    from unittest.mock import patch

    import httpx2
    import openai
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    tracer_provider = TracerProvider()
    tracer_provider.add_span_processor(SimpleSpanProcessor(exporter))

    def check_fetch(
        status,
        expected_code,
        expected_reason,
        *,
        stream=True,
        stream_error=False,
        close_early=False,
        error=None,
        has_usage=True,
    ):
        response = {
            "id": "resp-check",
            "object": "response",
            "created_at": 0,
            "model": "gpt-4o-mini",
            "status": status,
            "output": [],
            "usage": {"input_tokens": 1, "output_tokens": 0, "total_tokens": 1},
            "incomplete_details": {"reason": "max_output_tokens"} if status == "incomplete" else None,
            "error": error,
        }
        if not has_usage:
            response["usage"] = None
        payloads = []
        if status:
            payloads.append({"type": f"response.{status}", "response": response, "sequence_number": 0})
        if close_early:
            terminal = {**response, "status": "completed"}
            payloads.append({"type": "response.completed", "response": terminal, "sequence_number": 1})
        if stream_error:
            payloads.append({"error": {"message": "stream failed", "type": "server_error"}})
        body = "".join(f"data: {json.dumps(payload)}\n\n" for payload in payloads)
        body += "data: [DONE]\n\n"
        responses = []

        def respond(request):
            assert request.url.path == "/v1/responses/resp-check"
            assert request.url.params.get("stream") == ("true" if stream else None)
            result = (
                httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=body.encode())
                if stream
                else httpx2.Response(200, json=response)
            )
            responses.append(result)
            return result

        exporter.clear()
        with (
            patch(f"{__name__}._fetch_response_duration") as duration_metric,
            patch(f"{__name__}.record_inference_usage") as record_usage,
            openai.OpenAI(
                base_url=MOCK_BASE_URL,
                api_key="mock-key",
                max_retries=0,
                http_client=httpx2.Client(transport=httpx2.MockTransport(respond)),
            ) as client,
        ):
            try:
                _emit_fetch_response_span(client, response["id"], stream=stream, close_early=close_early)
            except openai.APIError:
                if not stream_error:
                    raise
            else:
                assert not stream_error, "expected the OpenAI SDK to raise"

        (span,) = exporter.get_finished_spans()
        (http_response,) = responses
        assert http_response.is_closed
        assert span.attributes.get("gen_ai.request.stream") == (True if stream else None)
        assert span.attributes.get("gen_ai.response.status_code") == expected_code
        assert span.attributes.get("gen_ai.response.status_reason") == expected_reason
        assert span.status.status_code == (StatusCode.ERROR if stream_error else StatusCode.UNSET)
        assert ("error.type" in span.attributes) == stream_error
        # Usage mirrors the last fetched response received, even if the stream fails afterwards.
        usage = {key: value for key, value in span.attributes.items() if key.startswith("gen_ai.usage.")}
        expected_usage = {"gen_ai.usage.input_tokens": 1, "gen_ai.usage.output_tokens": 0}
        assert usage == (expected_usage if status is not None and has_usage else {})
        record_usage.assert_not_called()
        # The duration metric keeps the fetched model even when the stream fails afterwards.
        duration_metric.record.assert_called_once()
        metric_attributes = duration_metric.record.call_args.args[1]
        assert ("error.type" in metric_attributes) == stream_error
        assert metric_attributes.get("gen_ai.response.model") == (response["model"] if status else None)

    try:
        with patch(f"{__name__}._reference_tracer", tracer_provider.get_tracer("gen_ai.reference")):
            for status, expected_code, expected_reason in (
                (None, None, None),
                ("in_progress", "in_progress", "in_progress"),
                ("completed", "completed", "completed"),
                ("incomplete", "limit_reached", "max_output_tokens"),
                ("failed", "failed", "failed"),
            ):
                check_fetch(status, expected_code, expected_reason)
            check_fetch(
                "failed",
                "failed",
                "server_error",
                stream=False,
                error={"code": "server_error", "message": "internal error"},
            )
            check_fetch(None, None, None, stream_error=True)
            check_fetch("completed", "completed", "completed", stream_error=True)
            check_fetch("in_progress", "in_progress", "in_progress", close_early=True)
            check_fetch("cancelled", "cancelled", "cancelled", stream=False)
            check_fetch("in_progress", "in_progress", "in_progress", stream=False, has_usage=False)
            check_fetch("completed", "completed", "completed", stream=False)
    finally:
        tracer_provider.shutdown()
    print("    -> fetch response checks passed")


def run_chat_mixed_choice_checks():
    """Check non-streaming mixed stop + content_filter choice status and error handling."""
    from unittest.mock import patch

    import httpx2
    import openai
    from opentelemetry.sdk._logs import LoggerProvider
    from opentelemetry.sdk._logs.export import InMemoryLogRecordExporter, SimpleLogRecordProcessor
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    transport = httpx2.MockTransport(
        lambda request: httpx2.Response(
            200,
            json={
                "id": "chatcmpl-mixed-choice",
                "object": "chat.completion",
                "created": 1730000000,
                "model": "gpt-4o-mini",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "Hello!"},
                        "finish_reason": "stop",
                    },
                    {
                        "index": 1,
                        "message": {"role": "assistant", "content": None},
                        "finish_reason": "content_filter",
                    },
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            },
        )
    )
    exporter = InMemorySpanExporter()
    tracer_provider = TracerProvider()
    tracer_provider.add_span_processor(SimpleSpanProcessor(exporter))
    log_exporter = InMemoryLogRecordExporter()
    logger_provider = LoggerProvider()
    logger_provider.add_log_record_processor(SimpleLogRecordProcessor(log_exporter))
    try:
        with (
            patch(f"{__name__}._reference_tracer", tracer_provider.get_tracer("gen_ai.reference")),
            patch(f"{__name__}.reference_event_logger", return_value=logger_provider.get_logger("gen_ai.reference")),
            patch(f"{__name__}.record_inference_usage") as record_usage,
            openai.OpenAI(
                base_url=MOCK_BASE_URL,
                api_key="mock-key",
                max_retries=0,
                http_client=httpx2.Client(transport=transport),
            ) as client,
        ):
            run_chat_reference(client)
        (span,) = exporter.get_finished_spans()
        assert span.attributes["gen_ai.response.status_code"] == "refusal"
        assert span.attributes["gen_ai.response.status_reason"] == "stop,content_filter"
        assert span.attributes["error.type"] == "stop,content_filter"
        assert span.status.status_code == StatusCode.ERROR
        record_usage.assert_called_once()
        assert record_usage.call_args.kwargs["error_type"] == "stop,content_filter"
        (log,) = log_exporter.get_finished_logs()
        assert log.log_record.attributes["gen_ai.response.status_code"] == "refusal"
        assert log.log_record.attributes["gen_ai.response.status_reason"] == "stop,content_filter"
        assert log.log_record.attributes["error.type"] == "stop,content_filter"
    finally:
        tracer_provider.shutdown()
        logger_provider.shutdown()
    assert stream_chat_response_status({0: "stop"}, set(), {0, 1}) == ("completed", "stop,")
    assert stream_chat_response_status({1: "stop"}, set(), {0, 1}) == ("completed", ",stop")
    assert stream_chat_response_status({0: "stop"}, set(), {0, 1}, closed_early=True) == ("cancelled", "stop,")
    assert stream_chat_response_status({0: "stop"}, set(), {0, 1}, has_error=True) == ("failed", "stop,")
    assert stream_chat_response_status({}, {0}, {0}, closed_early=True) == ("cancelled", None)
    assert stream_chat_response_status({}, {0}, {0}, has_error=True) == ("failed", None)
    assert stream_chat_response_status({0: "stop"}, {0}, {0}) == ("refusal", "stop")
    assert stream_chat_response_status({0: "stop", 2: "length"}, set(), {0, 1, 2}) == ("limit_reached", "stop,,length")
    print("    -> mixed choice status checks passed")


def run_background_inference_checks():
    """Check that the create-and-poll helper records duration and usage once across its polls."""
    from unittest.mock import patch

    import httpx2
    import openai
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    tracer_provider = TracerProvider()
    tracer_provider.add_span_processor(SimpleSpanProcessor(exporter))

    now = 10.0

    def respond(request):
        nonlocal now
        now += 1.0 if request.method == "POST" else 0.25
        status = next(response_statuses)
        if status == 429:
            return httpx2.Response(429, json={"error": {"message": "Rate limit exceeded"}})
        usage = {"input_tokens": 25, "output_tokens": 12, "total_tokens": 37} if status == "completed" else None
        response = {
            "id": "resp-background-check",
            "object": "response",
            "created_at": 0,
            "model": "gpt-4o-mini-2024-07-18" if status == "queued" else "gpt-4o-mini",
            "service_tier": "default" if status == "queued" else None,
            "status": status,
            "error": {"code": "server_error", "message": "Generation failed"} if status == "failed" else None,
            "output": [],
            "usage": usage,
        }
        return httpx2.Response(200, json=response)

    try:
        with (
            patch(f"{__name__}._reference_tracer", tracer_provider.get_tracer("gen_ai.reference")),
            patch(f"{__name__}.record_inference_usage") as record_usage,
            patch(f"{__name__}._inference_duration") as duration_metric,
            patch(f"{__name__}.perf_counter", side_effect=lambda: now),
            openai.OpenAI(
                base_url=MOCK_BASE_URL,
                api_key="mock-key",
                max_retries=0,
                http_client=httpx2.Client(transport=httpx2.MockTransport(respond)),
            ) as client,
        ):
            rate_limit = f"{openai.RateLimitError.__module__}.{openai.RateLimitError.__qualname__}"
            for statuses, error_type, expected_model, expected_tier in (
                (("queued", "failed"), "server_error", "gpt-4o-mini", None),
                (("queued", "cancelled"), "cancelled", "gpt-4o-mini", None),
                ((429,), rate_limit, None, None),
                (("queued", 429), rate_limit, "gpt-4o-mini-2024-07-18", "default"),
                (("queued", "in_progress", 429), rate_limit, "gpt-4o-mini", "default"),
            ):
                response_statuses = iter(statuses)
                try:
                    _create_and_poll_response(client, "gpt-4o-mini", "Say hello.")
                except openai.RateLimitError:
                    assert statuses[-1] == 429
                else:
                    assert statuses[-1] != 429, "expected the SDK error to propagate"
                *polls, chat = exporter.get_finished_spans()
                assert chat.name == "chat gpt-4o-mini"
                assert chat.status.status_code == StatusCode.ERROR
                assert chat.attributes["error.type"] == error_type
                assert len(polls) == len(statuses) - 1
                for poll, status in zip(polls, statuses[1:], strict=True):
                    assert poll.parent.span_id == chat.context.span_id
                    assert chat.attributes["gen_ai.response.id"] == poll.attributes["gen_ai.response.id"]
                    # A failed generation can still be fetched successfully.
                    assert poll.status.status_code == (StatusCode.ERROR if status == 429 else StatusCode.UNSET)
                if not polls:
                    assert "gen_ai.response.id" not in chat.attributes
                record_usage.assert_called_once()
                assert record_usage.call_args.args[0] == {}
                assert record_usage.call_args.kwargs == {"record_missing": True, "error_type": error_type}
                duration_metric.record.assert_called_once()
                elapsed, duration_attrs = duration_metric.record.call_args.args
                assert elapsed == 1.0 + 0.25 * len(polls)
                assert duration_attrs["error.type"] == error_type
                assert duration_attrs.get("gen_ai.response.status_code") == chat.attributes.get(
                    "gen_ai.response.status_code"
                )
                assert duration_attrs.get("gen_ai.response.status_reason") == chat.attributes.get(
                    "gen_ai.response.status_reason"
                )
                assert "gen_ai.response.status_code" not in record_usage.call_args.args[1]
                for attrs in (chat.attributes, record_usage.call_args.args[1], duration_attrs):
                    assert attrs.get("gen_ai.response.model") == expected_model
                    assert attrs.get("gen_ai.response.service_tier") == expected_tier
                exporter.clear()
                record_usage.reset_mock()
                duration_metric.record.reset_mock()

            response_statuses = iter(("queued", "in_progress", "completed", "completed"))
            run_background_inference_reference(client)
    finally:
        tracer_provider.shutdown()

    first_poll, completed_poll, chat, later_read = exporter.get_finished_spans()
    assert chat.name == "chat gpt-4o-mini"
    assert chat.status.status_code == StatusCode.UNSET
    assert first_poll.parent.span_id == completed_poll.parent.span_id == chat.context.span_id
    assert later_read.parent is None
    fetch_statuses = [
        span.attributes["gen_ai.response.status_code"] for span in (first_poll, completed_poll, later_read)
    ]
    assert fetch_statuses == ["in_progress", "completed", "completed"]
    usages = [
        {key: value for key, value in span.attributes.items() if key.startswith("gen_ai.usage.")}
        for span in (chat, first_poll, completed_poll, later_read)
    ]
    expected_usage = {"gen_ai.usage.input_tokens": 25, "gen_ai.usage.output_tokens": 12}
    assert usages == [expected_usage, {}, expected_usage, expected_usage]
    record_usage.assert_called_once()
    assert record_usage.call_args.args[0] == expected_usage
    # One create and two polls. The later read belongs only to its own fetch.
    duration_metric.record.assert_called_once_with(
        1.5,
        {
            **record_usage.call_args.args[1],
            "gen_ai.response.status_code": "completed",
            "gen_ai.response.status_reason": "completed",
        },
    )
    assert "error.type" not in record_usage.call_args.args[1]
    print("    -> background inference checks passed")


def main(*, caller_close=False):
    print("=== Reference Implementation: OpenAI Reference Implementation ===")

    # Keep controlled-clock checks separate from the OTLP-exported reference run.
    run_chat_mixed_choice_checks()
    run_chat_streaming_timing_checks()
    run_fetch_response_checks()
    run_background_inference_checks()

    tp, lp, mp = setup_otel()

    import openai

    client = openai.OpenAI(base_url=MOCK_BASE_URL, api_key="mock-key")

    if caller_close:
        run_chat_streaming_reference(client, close_early=True)
        flush_and_shutdown(tp, lp, mp)
        return

    run_chat_reference(client)
    run_chat_error_reference()
    run_chat_parse_error_reference()
    run_responses_compaction_reference(client)
    run_responses_continuation_reference(client)
    run_responses_roleless_tool_items_reference(client)
    run_chat_streaming_reference(client)
    run_chat_tool_call_reference(client)
    run_chat_with_document_input_reference(client)
    run_chat_image_reference(client)
    run_chat_audio_reference(client)
    run_responses_with_prompt_template_reference(client)
    run_fetch_response_reference(client)
    run_background_inference_reference(client)
    run_fetch_response_with_tools_reference()
    run_fetch_response_error_reference()
    run_embeddings_reference(client)
    run_embeddings_error_reference()

    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()
