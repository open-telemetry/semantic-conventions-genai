"""Reference implementation for LiteLLM.

Exercises: chat, chat_cached, chat_streaming, chat_streaming_cached, chat_tool_call, embeddings, embeddings_cached
against a mock OpenAI server, with manual OTel spans.
"""

import argparse
import os
import time
from urllib.parse import urlparse

from opentelemetry._logs import SeverityNumber
from opentelemetry.sdk._logs.export import InMemoryLogRecordExporter, SimpleLogRecordProcessor
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.trace import SpanKind, StatusCode
from reference_shared import flush_and_shutdown, reference_event_logger, reference_meter, reference_tracer, setup_otel

MOCK_BASE_URL = os.environ["MOCK_LLM_URL"] + "/v1"
_SERVER_ADDRESS = urlparse(os.environ["MOCK_LLM_URL"]).hostname
_SERVER_PORT = urlparse(os.environ["MOCK_LLM_URL"]).port

_reference_tracer = reference_tracer()
_reference_meter = reference_meter()

_DURATION_BUCKETS = [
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
]
_TOKEN_BUCKETS = [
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
]

_inference_duration = _reference_meter.create_histogram(
    "gen_ai.client.inference.duration",
    unit="s",
    description="GenAI client inference operation duration.",
    explicit_bucket_boundaries_advisory=_DURATION_BUCKETS,
)
_inference_time_to_first_chunk = _reference_meter.create_histogram(
    "gen_ai.client.inference.time_to_first_chunk",
    unit="s",
    description="Time from the start of a logical inference operation to the first chunk in its streaming response.",
    explicit_bucket_boundaries_advisory=_DURATION_BUCKETS,
)
_inference_time_per_output_chunk = _reference_meter.create_histogram(
    "gen_ai.client.inference.time_per_output_chunk",
    unit="s",
    description=(
        "Time per output chunk, recorded for each chunk received after the first one, measured as the time "
        "elapsed from the end of the previous chunk to the end of the current chunk."
    ),
    explicit_bucket_boundaries_advisory=_DURATION_BUCKETS,
)
_inference_input_tokens = _reference_meter.create_counter(
    "gen_ai.client.inference.usage.input_tokens",
    unit="{token}",
    description="The number of input (prompt) tokens used, including cached tokens.",
)
_inference_output_tokens = _reference_meter.create_counter(
    "gen_ai.client.inference.usage.output_tokens",
    unit="{token}",
    description="The number of output (completion) tokens used, including reasoning tokens.",
)
_inference_cache_read_input_tokens = _reference_meter.create_counter(
    "gen_ai.client.inference.usage.cache_read.input_tokens",
    unit="{token}",
    description="The number of input tokens served from a provider-managed cache.",
)
_inference_cache_write_input_tokens = _reference_meter.create_counter(
    "gen_ai.client.inference.usage.cache_write.input_tokens",
    unit="{token}",
    description="The number of input tokens written to a provider-managed cache.",
)
_inference_reasoning_output_tokens = _reference_meter.create_counter(
    "gen_ai.client.inference.usage.reasoning.output_tokens",
    unit="{token}",
    description="The number of output tokens used for reasoning (e.g. chain-of-thought, extended thinking).",
)
_inference_operation_input_tokens = _reference_meter.create_histogram(
    "gen_ai.client.inference.operation.input_tokens",
    unit="{token}",
    description="The number of input (prompt) tokens used per inference operation.",
    explicit_bucket_boundaries_advisory=_TOKEN_BUCKETS,
)
_inference_operation_output_tokens = _reference_meter.create_histogram(
    "gen_ai.client.inference.operation.output_tokens",
    unit="{token}",
    description="The number of output (completion) tokens used per inference operation.",
    explicit_bucket_boundaries_advisory=_TOKEN_BUCKETS,
)

_embeddings_duration = _reference_meter.create_histogram(
    "gen_ai.client.embeddings.duration",
    unit="s",
    description="GenAI client embeddings operation duration.",
    explicit_bucket_boundaries_advisory=_DURATION_BUCKETS,
)
_embeddings_input_tokens = _reference_meter.create_histogram(
    "gen_ai.client.embeddings.operation.input_tokens",
    unit="{token}",
    description="The number of input tokens used per embeddings operation.",
    explicit_bucket_boundaries_advisory=_TOKEN_BUCKETS,
)


def _provider_name(model_name: str) -> str:
    provider, _, _ = model_name.partition("/")
    return provider or model_name


_FINISH_REASON_TO_STATUS_CODE = {
    "stop": "completed",
    "tool_calls": "tool_call",
    "function_call": "tool_call",
    "length": "limit_reached",
    "content_filter": "refusal",
}
_RESPONSES_STATUS_TO_STATUS_CODE = {
    "completed": "completed",
    "queued": "in_progress",
    "in_progress": "in_progress",
    "failed": "failed",
    "cancelled": "cancelled",
}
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


def run_chat():
    """Scenario: basic chat completion with reference implementation."""
    import litellm

    print("  [chat] basic chat completion via LiteLLM (reference implementation)")
    request_model = "gpt-4o-mini"
    litellm_model = f"openai/{request_model}"
    provider_name = _provider_name(litellm_model)
    prompt_text = "Say hello."
    request_messages = [{"role": "user", "content": prompt_text}]
    span_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": provider_name,
        "gen_ai.request.model": request_model,
        "openai.api.type": "chat_completions",
        "server.address": _SERVER_ADDRESS,
        "server.port": _SERVER_PORT,
    }
    with _reference_tracer.start_as_current_span(
        "chat gpt-4o-mini", kind=SpanKind.CLIENT, attributes=span_attributes
    ) as span:
        span.set_attribute(
            "gen_ai.input.messages",
            [
                {"role": message["role"], "parts": [{"type": "text", "content": message["content"]}]}
                for message in request_messages
            ],
        )
        resp = litellm.completion(
            model=litellm_model,
            messages=request_messages,
            api_base=MOCK_BASE_URL,
            api_key="mock-key",
        )
        span.set_attribute("gen_ai.response.model", resp.model)
        span.set_attribute("gen_ai.response.id", resp.id)
        raw_reasons = [c.finish_reason for c in resp.choices if c.finish_reason is not None]
        choice_codes = [
            "refusal"
            if getattr(c.message, "refusal", None)
            else _FINISH_REASON_TO_STATUS_CODE.get(c.finish_reason, "_OTHER")
            for c in resp.choices
            if c.finish_reason is not None or getattr(c.message, "refusal", None)
        ]
        status_code = next((code for code in _STATUS_CODE_PRECEDENCE if code in choice_codes), None)
        status_reason = (
            raw_reasons[0]
            if raw_reasons and len(set(raw_reasons)) == 1
            else ",".join(raw_reasons)
            if raw_reasons
            else None
        )
        if status_code:
            span.set_attribute("gen_ai.response.status_code", status_code)
        if status_reason:
            span.set_attribute("gen_ai.response.status_reason", status_reason)
        output_messages = [
            {
                "role": "assistant",
                "parts": [{"type": "text", "content": choice.message.content}],
            }
            for choice in resp.choices
            if choice.message.content
        ]
        span.set_attribute("gen_ai.output.messages", output_messages)
        if status_code in ("failed", "refusal"):
            error_type = status_reason or status_code
            span.set_status(StatusCode.ERROR, error_type)
            span.set_attribute("error.type", error_type)
        if resp.usage:
            span.set_attribute("gen_ai.usage.input_tokens", resp.usage.prompt_tokens)
            span.set_attribute("gen_ai.usage.output_tokens", resp.usage.completion_tokens)

        # Emit inference operation details event
        event_attrs = {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": provider_name,
            "gen_ai.request.model": request_model,
            "gen_ai.response.id": resp.id,
            "gen_ai.response.model": resp.model,
            "gen_ai.input.messages": [
                {"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in request_messages
            ],
            "gen_ai.output.messages": output_messages,
        }
        if status_code:
            event_attrs["gen_ai.response.status_code"] = status_code
        if status_reason:
            event_attrs["gen_ai.response.status_reason"] = status_reason
        if status_code in ("failed", "refusal"):
            event_attrs["error.type"] = status_reason or status_code
        if resp.usage:
            event_attrs["gen_ai.usage.input_tokens"] = resp.usage.prompt_tokens
            event_attrs["gen_ai.usage.output_tokens"] = resp.usage.completion_tokens
        reference_event_logger().emit(
            event_name="gen_ai.client.inference.operation.details",
            body="Inference operation details",
            attributes=event_attrs,
        )

        print(f"    -> {resp.choices[0].message.content[:60]}")


def run_chat_streaming():
    """Scenario: streaming chat completion with reference implementation."""
    import litellm

    print("  [chat_streaming] streaming chat via LiteLLM (reference implementation)")
    request_model = "gpt-4o-mini"
    litellm_model = f"openai/{request_model}"
    provider_name = _provider_name(litellm_model)
    prompt_text = "Tell me a joke."
    request_messages = [{"role": "user", "content": prompt_text}]
    span_attributes_2 = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": provider_name,
        "gen_ai.request.model": request_model,
        "openai.api.type": "chat_completions",
        "server.address": _SERVER_ADDRESS,
        "server.port": _SERVER_PORT,
    }
    with _reference_tracer.start_as_current_span(
        "chat gpt-4o-mini", kind=SpanKind.CLIENT, attributes=span_attributes_2
    ) as span:
        span.set_attribute(
            "gen_ai.input.messages",
            [
                {"role": message["role"], "parts": [{"type": "text", "content": message["content"]}]}
                for message in request_messages
            ],
        )
        resp = litellm.completion(
            model=litellm_model,
            messages=request_messages,
            api_base=MOCK_BASE_URL,
            api_key="mock-key",
            stream=True,
            stream_options={"include_usage": True},
        )
        text = ""
        seen_choice_indexes = set()
        finish_reasons_by_index = {}
        refusal_indexes = set()
        response_id = None
        response_model = None
        usage = None
        for chunk in resp:
            response_id = response_id or chunk.id
            response_model = response_model or chunk.model
            usage = getattr(chunk, "usage", None) or usage
            for choice in chunk.choices:
                seen_choice_indexes.add(choice.index)
                if choice.index == 0 and choice.delta.content:
                    text += choice.delta.content
                if getattr(choice.delta, "refusal", None):
                    refusal_indexes.add(choice.index)
                if choice.finish_reason is not None:
                    finish_reasons_by_index[choice.index] = choice.finish_reason
        ordered_indexes = sorted(seen_choice_indexes | refusal_indexes | set(finish_reasons_by_index))
        raw_reasons = [finish_reasons_by_index.get(index, "") for index in ordered_indexes]
        choice_codes = [
            "refusal"
            if index in refusal_indexes
            else _FINISH_REASON_TO_STATUS_CODE.get(finish_reasons_by_index[index], "_OTHER")
            if index in finish_reasons_by_index
            else "completed"
            for index in ordered_indexes
        ]
        status_code = next((code for code in _STATUS_CODE_PRECEDENCE if code in choice_codes), None)
        if not any(raw_reasons):
            status_reason = None
        elif len(set(raw_reasons)) == 1:
            status_reason = raw_reasons[0]
        else:
            status_reason = ",".join(raw_reasons)
        if status_code:
            span.set_attribute("gen_ai.response.status_code", status_code)
        if status_reason:
            span.set_attribute("gen_ai.response.status_reason", status_reason)
        if status_code in ("failed", "refusal"):
            error_type = status_reason or status_code
            span.set_status(StatusCode.ERROR, error_type)
            span.set_attribute("error.type", error_type)
        if response_id:
            span.set_attribute("gen_ai.response.id", response_id)
        if response_model:
            span.set_attribute("gen_ai.response.model", response_model)
        if usage:
            span.set_attribute("gen_ai.usage.input_tokens", usage.prompt_tokens)
            span.set_attribute("gen_ai.usage.output_tokens", usage.completion_tokens)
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


def run_chat_tool_call():
    """Scenario: chat with tool calling with reference implementation."""
    import litellm

    print("  [chat_tool_call] chat with tool calling via LiteLLM (reference implementation)")
    request_model = "gpt-4o-mini"
    litellm_model = f"openai/{request_model}"
    provider_name = _provider_name(litellm_model)
    request_messages = [{"role": "user", "content": "What's the weather in Seattle?"}]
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

    def get_weather(location: str) -> str:
        return f"Sunny in {location}"

    span_attributes_3 = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": provider_name,
        "gen_ai.request.model": request_model,
        "openai.api.type": "chat_completions",
        "server.address": _SERVER_ADDRESS,
        "server.port": _SERVER_PORT,
    }
    with _reference_tracer.start_as_current_span(
        "chat gpt-4o-mini", kind=SpanKind.CLIENT, attributes=span_attributes_3
    ) as span:
        span.set_attribute("gen_ai.tool.definitions", [{"type": t["type"], **t["function"]} for t in [request_tool]])
        span.set_attribute(
            "gen_ai.input.messages",
            [
                {"role": message["role"], "parts": [{"type": "text", "content": message["content"]}]}
                for message in request_messages
            ],
        )
        resp = litellm.completion(
            model=litellm_model,
            messages=request_messages,
            tools=[request_tool],
            api_base=MOCK_BASE_URL,
            api_key="mock-key",
        )
        span.set_attribute("gen_ai.response.model", resp.model)
        span.set_attribute("gen_ai.response.id", resp.id)
        raw_reasons = [c.finish_reason for c in resp.choices if c.finish_reason is not None]
        choice_codes = [
            "refusal"
            if getattr(c.message, "refusal", None)
            else _FINISH_REASON_TO_STATUS_CODE.get(c.finish_reason, "_OTHER")
            for c in resp.choices
            if c.finish_reason is not None or getattr(c.message, "refusal", None)
        ]
        status_code = next((code for code in _STATUS_CODE_PRECEDENCE if code in choice_codes), None)
        status_reason = (
            raw_reasons[0]
            if raw_reasons and len(set(raw_reasons)) == 1
            else ",".join(raw_reasons)
            if raw_reasons
            else None
        )
        if status_code:
            span.set_attribute("gen_ai.response.status_code", status_code)
        if status_reason:
            span.set_attribute("gen_ai.response.status_reason", status_reason)
        if resp.usage:
            span.set_attribute("gen_ai.usage.input_tokens", resp.usage.prompt_tokens)
            span.set_attribute("gen_ai.usage.output_tokens", resp.usage.completion_tokens)
        tool_calls = getattr(resp.choices[0].message, "tool_calls", None)
        if status_code in ("failed", "refusal"):
            error_type = status_reason or status_code
            span.set_status(StatusCode.ERROR, error_type)
            span.set_attribute("error.type", error_type)
        if tool_calls:
            # LiteLLM returns the tool call; running it is app code LiteLLM never
            # sees, so there is no execute_tool span to emit here.
            print(f"    -> tool_call: {tool_calls[0].function.name}")
        else:
            print(f"    -> {resp.choices[0].message.content[:60]}")


def run_embeddings():
    """Scenario: embedding generation with reference implementation."""
    import litellm

    print("  [embeddings] embedding generation via LiteLLM (reference implementation)")
    request_model = "text-embedding-3-small"
    litellm_model = f"openai/{request_model}"
    provider_name = _provider_name(litellm_model)
    encoding_format = "float"
    span_attributes_4 = {
        "gen_ai.operation.name": "embeddings",
        "gen_ai.provider.name": provider_name,
        "gen_ai.request.model": request_model,
        "server.address": _SERVER_ADDRESS,
        "server.port": _SERVER_PORT,
    }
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
            span.set_attribute("gen_ai.request.encoding_formats", [encoding_format])
            resp = litellm.embedding(
                model=litellm_model,
                input=["Hello, world!"],
                encoding_format=encoding_format,
                api_base=MOCK_BASE_URL,
                api_key="mock-key",
            )
            if resp.model:
                span.set_attribute("gen_ai.response.model", resp.model)
                metric_attributes["gen_ai.response.model"] = resp.model
            if resp.data and resp.data[0].get("embedding"):
                span.set_attribute("gen_ai.embeddings.dimension.count", len(resp.data[0]["embedding"]))
            if resp.usage:
                span.set_attribute("gen_ai.usage.input_tokens", resp.usage.prompt_tokens)
                input_token_count = resp.usage.prompt_tokens
            print(f"    -> embedding dim: {len(resp.data[0]['embedding'])}")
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


def run_chat_cached():
    """Scenario: chat inference cache miss followed by a client-side cache hit.

    Uses the Responses API so the mock server returns positive cache-read,
    cache-write, and reasoning token counts on both miss and cached replay.
    """
    import litellm
    from litellm.caching.caching import Cache

    print("  [chat_cached] cached chat inference via LiteLLM (reference implementation)")
    request_model = "gpt-4o-mini"
    litellm_model = f"openai/{request_model}"
    provider_name = _provider_name(litellm_model)
    request_prompt = "Summarize response caching."
    input_messages = [{"role": "user", "parts": [{"type": "text", "content": request_prompt}]}]
    miss_usage = None
    previous_cache = litellm.cache
    litellm.cache = Cache(type="local")
    try:
        for attempt in range(2):
            span_attributes = {
                "gen_ai.operation.name": "chat",
                "gen_ai.provider.name": provider_name,
                "gen_ai.request.model": request_model,
                "server.address": _SERVER_ADDRESS,
                "server.port": _SERVER_PORT,
            }
            start_time = time.perf_counter()
            metric_attributes = dict(span_attributes)
            span_attributes["openai.api.type"] = "responses"
            with _reference_tracer.start_as_current_span(
                "chat gpt-4o-mini", kind=SpanKind.CLIENT, attributes=span_attributes
            ) as span:
                span.set_attribute("gen_ai.input.messages", input_messages)
                resp = litellm.responses(
                    model=litellm_model,
                    input=request_prompt,
                    api_base=MOCK_BASE_URL,
                    api_key="mock-key",
                )
                is_cached = getattr(resp, "_hidden_params", {}).get("cache_hit") is True
                assert is_cached is (attempt == 1), f"expected cache_hit={attempt == 1}, got {is_cached}"

                # Verify SDK reports positive counts on both miss and cached replay.
                assert resp.usage is not None
                input_tokens = resp.usage.input_tokens
                output_tokens = resp.usage.output_tokens
                cache_read_tokens = getattr(resp.usage.input_tokens_details, "cached_tokens", None) or 0
                cache_write_tokens = getattr(resp.usage.input_tokens_details, "cache_write_tokens", None) or 0
                reasoning_tokens = getattr(resp.usage.output_tokens_details, "reasoning_tokens", None) or 0
                assert input_tokens > 0
                assert output_tokens > 0
                assert cache_read_tokens > 0
                assert cache_write_tokens > 0
                assert reasoning_tokens > 0

                status_reason = resp.status
                status_code = _RESPONSES_STATUS_TO_STATUS_CODE.get(status_reason, "_OTHER")
                span.set_attribute("gen_ai.response.model", resp.model)
                span.set_attribute("gen_ai.response.id", resp.id)
                span.set_attribute("gen_ai.response.status_code", status_code)
                span.set_attribute("gen_ai.response.status_reason", status_reason)
                if status_code in ("failed", "cancelled"):
                    span.set_status(StatusCode.ERROR, status_reason)
                    span.set_attribute("error.type", status_reason)
                    metric_attributes["error.type"] = status_reason
                output_messages = [
                    {
                        "role": item.role,
                        "parts": [
                            {"type": "text", "content": part.text}
                            for part in item.content
                            if getattr(part, "text", None)
                        ],
                    }
                    for item in resp.output
                    if getattr(item, "type", None) == "message"
                ]
                span.set_attribute("gen_ai.output.messages", output_messages)

                event_attrs = {
                    "gen_ai.operation.name": "chat",
                    "gen_ai.provider.name": provider_name,
                    "gen_ai.request.model": request_model,
                    "gen_ai.response.id": resp.id,
                    "gen_ai.response.model": resp.model,
                    "gen_ai.response.status_code": status_code,
                    "gen_ai.response.status_reason": status_reason,
                    "gen_ai.input.messages": input_messages,
                    "gen_ai.output.messages": output_messages,
                }
                if "error.type" in metric_attributes:
                    event_attrs["error.type"] = metric_attributes["error.type"]
                if resp.model:
                    metric_attributes["gen_ai.response.model"] = resp.model
                duration_attributes = {**metric_attributes, "gen_ai.response.status_code": status_code}
                if is_cached:
                    span.set_attribute("gen_ai.response.cached", True)
                    event_attrs["gen_ai.response.cached"] = True
                    metric_attributes["gen_ai.response.cached"] = True
                    duration_attributes["gen_ai.response.cached"] = True
                    _inference_duration.record(time.perf_counter() - start_time, duration_attributes)
                    _inference_operation_input_tokens.record(0, metric_attributes)
                    _inference_operation_output_tokens.record(0, metric_attributes)
                else:
                    _inference_duration.record(time.perf_counter() - start_time, duration_attributes)
                    miss_usage = (
                        input_tokens,
                        output_tokens,
                        cache_read_tokens,
                        cache_write_tokens,
                        reasoning_tokens,
                    )
                    span.set_attribute("gen_ai.usage.input_tokens", input_tokens)
                    span.set_attribute("gen_ai.usage.output_tokens", output_tokens)
                    span.set_attribute("gen_ai.usage.cache_read.input_tokens", cache_read_tokens)
                    span.set_attribute("gen_ai.usage.cache_write.input_tokens", cache_write_tokens)
                    span.set_attribute("gen_ai.usage.reasoning.output_tokens", reasoning_tokens)
                    event_attrs["gen_ai.usage.input_tokens"] = input_tokens
                    event_attrs["gen_ai.usage.output_tokens"] = output_tokens
                    event_attrs["gen_ai.usage.cache_read.input_tokens"] = cache_read_tokens
                    event_attrs["gen_ai.usage.cache_write.input_tokens"] = cache_write_tokens
                    event_attrs["gen_ai.usage.reasoning.output_tokens"] = reasoning_tokens
                    modality_attrs = {**metric_attributes, "gen_ai.token.modality": "unknown"}
                    _inference_operation_input_tokens.record(input_tokens, metric_attributes)
                    _inference_operation_output_tokens.record(output_tokens, metric_attributes)
                    _inference_input_tokens.add(input_tokens, modality_attrs)
                    _inference_output_tokens.add(output_tokens, modality_attrs)
                    _inference_cache_read_input_tokens.add(cache_read_tokens, modality_attrs)
                    _inference_cache_write_input_tokens.add(cache_write_tokens, modality_attrs)
                    _inference_reasoning_output_tokens.add(reasoning_tokens, metric_attributes)

                reference_event_logger().emit(
                    event_name="gen_ai.client.inference.operation.details",
                    severity_number=SeverityNumber.DEBUG,
                    body="Inference operation details",
                    attributes=event_attrs,
                )
                preview = output_messages[0]["parts"][0]["content"][:60] if output_messages else ""
                print(f"    -> attempt {attempt + 1} cached={is_cached}: {preview}")
    finally:
        litellm.cache = previous_cache

    assert miss_usage is not None
    return miss_usage


def run_chat_streaming_cached():
    """Scenario: streaming chat cache miss followed by a client-side cache hit."""
    import litellm
    from litellm.caching.caching import Cache

    print("  [chat_streaming_cached] cached streaming chat via LiteLLM (reference implementation)")
    request_model = "gpt-4o-mini"
    litellm_model = f"openai/{request_model}"
    provider_name = _provider_name(litellm_model)
    request_messages = [{"role": "user", "content": "Stream a summary of response caching."}]
    miss_usage = None
    miss_output_chunks = 0
    hit_output_chunks = 0
    previous_cache = litellm.cache
    litellm.cache = Cache(type="local")
    try:
        for attempt in range(2):
            metric_attributes = {
                "gen_ai.operation.name": "chat",
                "gen_ai.provider.name": provider_name,
                "gen_ai.request.model": request_model,
                "server.address": _SERVER_ADDRESS,
                "server.port": _SERVER_PORT,
            }
            span_attributes = {
                **metric_attributes,
                "gen_ai.request.stream": True,
                "openai.api.type": "chat_completions",
            }
            start_time = time.perf_counter()
            with _reference_tracer.start_as_current_span(
                "chat gpt-4o-mini", kind=SpanKind.CLIENT, attributes=span_attributes
            ) as span:
                span.set_attribute(
                    "gen_ai.input.messages",
                    [
                        {"role": message["role"], "parts": [{"type": "text", "content": message["content"]}]}
                        for message in request_messages
                    ],
                )
                resp = litellm.completion(
                    model=litellm_model,
                    messages=request_messages,
                    api_base=MOCK_BASE_URL,
                    api_key="mock-key",
                    stream=True,
                    stream_options={"include_usage": True},
                )
                is_cached = getattr(resp, "_hidden_params", {}).get("cache_hit") is True
                assert is_cached is (attempt == 1), f"expected cache_hit={attempt == 1}, got {is_cached}"

                text = ""
                seen_choice_indexes = set()
                finish_reasons_by_index = {}
                response_id = None
                response_model = None
                usage = None
                chunk_attributes = None
                previous_output_received_at = None
                output_chunks = 0
                for chunk in resp:
                    received_at = time.perf_counter()
                    response_id = response_id or chunk.id
                    response_model = response_model or chunk.model
                    usage = getattr(chunk, "usage", None) or usage
                    has_output = any(choice.delta.content for choice in chunk.choices)
                    if has_output:
                        output_chunks += 1
                        if output_chunks == 1:
                            ttfc = received_at - start_time
                            span.set_attribute("gen_ai.response.time_to_first_chunk", ttfc)
                            if not is_cached:
                                chunk_attributes = dict(metric_attributes)
                                if response_model:
                                    chunk_attributes["gen_ai.response.model"] = response_model
                                _inference_time_to_first_chunk.record(ttfc, chunk_attributes)
                                previous_output_received_at = received_at
                        elif not is_cached:
                            assert chunk_attributes is not None
                            assert previous_output_received_at is not None
                            _inference_time_per_output_chunk.record(
                                received_at - previous_output_received_at, chunk_attributes
                            )
                            previous_output_received_at = received_at
                    for choice in chunk.choices:
                        seen_choice_indexes.add(choice.index)
                        if choice.index == 0 and choice.delta.content:
                            text += choice.delta.content
                        if choice.finish_reason is not None:
                            finish_reasons_by_index[choice.index] = choice.finish_reason

                raw_reasons = [finish_reasons_by_index.get(index, "") for index in sorted(seen_choice_indexes)]
                choice_codes = [
                    _FINISH_REASON_TO_STATUS_CODE.get(r, "_OTHER") if r else "completed" for r in raw_reasons
                ]
                status_code = next((code for code in _STATUS_CODE_PRECEDENCE if code in choice_codes), None)
                status_reason = ",".join(raw_reasons) if len(set(raw_reasons)) > 1 else next(iter(raw_reasons), None)
                if status_code:
                    span.set_attribute("gen_ai.response.status_code", status_code)
                if status_reason:
                    span.set_attribute("gen_ai.response.status_reason", status_reason)
                if status_code in ("failed", "refusal"):
                    error_type = status_reason or status_code
                    span.set_status(StatusCode.ERROR, error_type)
                    span.set_attribute("error.type", error_type)
                    metric_attributes["error.type"] = error_type
                if response_id:
                    span.set_attribute("gen_ai.response.id", response_id)
                if response_model:
                    span.set_attribute("gen_ai.response.model", response_model)
                span.set_attribute(
                    "gen_ai.output.messages",
                    [{"role": "assistant", "parts": [{"type": "text", "content": text}]}],
                )

                if response_model:
                    metric_attributes["gen_ai.response.model"] = response_model
                duration_attributes = {**metric_attributes}
                if status_code:
                    duration_attributes["gen_ai.response.status_code"] = status_code
                if is_cached:
                    hit_output_chunks = output_chunks
                    span.set_attribute("gen_ai.response.cached", True)
                    metric_attributes["gen_ai.response.cached"] = True
                    duration_attributes["gen_ai.response.cached"] = True
                    _inference_duration.record(time.perf_counter() - start_time, duration_attributes)
                    _inference_operation_input_tokens.record(0, metric_attributes)
                    _inference_operation_output_tokens.record(0, metric_attributes)
                else:
                    miss_output_chunks = output_chunks
                    _inference_duration.record(time.perf_counter() - start_time, duration_attributes)
                    assert usage is not None
                    assert usage.prompt_tokens > 0
                    assert usage.completion_tokens > 0
                    miss_usage = (usage.prompt_tokens, usage.completion_tokens)
                    span.set_attribute("gen_ai.usage.input_tokens", usage.prompt_tokens)
                    span.set_attribute("gen_ai.usage.output_tokens", usage.completion_tokens)
                    modality_attrs = {**metric_attributes, "gen_ai.token.modality": "unknown"}
                    _inference_operation_input_tokens.record(usage.prompt_tokens, metric_attributes)
                    _inference_operation_output_tokens.record(usage.completion_tokens, metric_attributes)
                    _inference_input_tokens.add(usage.prompt_tokens, modality_attrs)
                    _inference_output_tokens.add(usage.completion_tokens, modality_attrs)

                print(f"    -> attempt {attempt + 1} cached={is_cached} chunks={output_chunks}: {text[:60]}")
    finally:
        litellm.cache = previous_cache

    assert miss_usage is not None
    assert miss_output_chunks >= 2, f"expected >=2 output chunks on miss, got {miss_output_chunks}"
    assert hit_output_chunks >= 2, f"expected >=2 replayed output chunks on hit, got {hit_output_chunks}"
    return miss_usage[0], miss_usage[1], miss_output_chunks


def run_embeddings_cached():
    """Scenario: embeddings cache miss followed by a client-side cache hit."""
    import litellm
    from litellm.caching.caching import Cache

    print("  [embeddings_cached] cached embeddings via LiteLLM (reference implementation)")
    request_model = "text-embedding-3-small"
    litellm_model = f"openai/{request_model}"
    provider_name = _provider_name(litellm_model)
    encoding_format = "float"
    miss_input_tokens = None
    previous_cache = litellm.cache
    litellm.cache = Cache(type="local")
    try:
        for attempt in range(2):
            span_attributes = {
                "gen_ai.operation.name": "embeddings",
                "gen_ai.provider.name": provider_name,
                "gen_ai.request.model": request_model,
                "server.address": _SERVER_ADDRESS,
                "server.port": _SERVER_PORT,
            }
            start_time = time.perf_counter()
            metric_attributes = dict(span_attributes)
            with _reference_tracer.start_as_current_span(
                "embeddings text-embedding-3-small",
                kind=SpanKind.CLIENT,
                attributes=span_attributes,
                record_exception=False,
            ) as span:
                span.set_attribute("gen_ai.request.encoding_formats", [encoding_format])
                resp = litellm.embedding(
                    model=litellm_model,
                    input=["Cache this embedding."],
                    encoding_format=encoding_format,
                    api_base=MOCK_BASE_URL,
                    api_key="mock-key",
                )
                is_cached = getattr(resp, "_hidden_params", {}).get("cache_hit") is True
                assert is_cached is (attempt == 1), f"expected cache_hit={attempt == 1}, got {is_cached}"

                if resp.model:
                    span.set_attribute("gen_ai.response.model", resp.model)
                    metric_attributes["gen_ai.response.model"] = resp.model
                if resp.data and resp.data[0].get("embedding"):
                    span.set_attribute("gen_ai.embeddings.dimension.count", len(resp.data[0]["embedding"]))
                if is_cached:
                    span.set_attribute("gen_ai.response.cached", True)
                    metric_attributes["gen_ai.response.cached"] = True
                    _embeddings_duration.record(time.perf_counter() - start_time, metric_attributes)
                    _embeddings_input_tokens.record(0, metric_attributes)
                else:
                    assert resp.usage is not None
                    assert resp.usage.prompt_tokens > 0
                    miss_input_tokens = resp.usage.prompt_tokens
                    span.set_attribute("gen_ai.usage.input_tokens", miss_input_tokens)
                    _embeddings_duration.record(time.perf_counter() - start_time, metric_attributes)
                    _embeddings_input_tokens.record(miss_input_tokens, metric_attributes)
                print(f"    -> attempt {attempt + 1} cached={is_cached}: dim={len(resp.data[0]['embedding'])}")
    finally:
        litellm.cache = previous_cache

    assert miss_input_tokens is not None
    return miss_input_tokens


def _assert_cached_telemetry(
    metric_reader: InMemoryMetricReader,
    log_exporter: InMemoryLogRecordExporter,
    chat_input_tokens: int,
    chat_output_tokens: int,
    chat_cache_read_tokens: int,
    chat_cache_write_tokens: int,
    chat_reasoning_tokens: int,
    stream_input_tokens: int,
    stream_output_tokens: int,
    stream_output_chunks: int,
    embed_input_tokens: int,
) -> None:
    """Assert cached histogram observations, counter/streaming-timing suppression, and event usage omission."""
    metrics_data = metric_reader.get_metrics_data()
    assert metrics_data is not None, "Expected metrics to be recorded"
    points_by_metric = {
        metric.name: list(metric.data.data_points)
        for resource in metrics_data.resource_metrics
        for scope in resource.scope_metrics
        for metric in scope.metrics
    }

    expected_operation_histograms = {
        "gen_ai.client.inference.duration": (2, None),
        "gen_ai.client.inference.operation.input_tokens": (2, chat_input_tokens + stream_input_tokens),
        "gen_ai.client.inference.operation.output_tokens": (2, chat_output_tokens + stream_output_tokens),
        "gen_ai.client.embeddings.duration": (1, None),
        "gen_ai.client.embeddings.operation.input_tokens": (1, embed_input_tokens),
    }
    for name, (expected_count, expected_miss_sum) in expected_operation_histograms.items():
        points = points_by_metric.get(name, [])
        miss_points = [p for p in points if "gen_ai.response.cached" not in (p.attributes or {})]
        hit_points = [p for p in points if (p.attributes or {}).get("gen_ai.response.cached") is True]
        assert len(miss_points) >= 1 and len(hit_points) >= 1 and len(miss_points) + len(hit_points) == len(points), (
            f"{name}: expected only miss and cached=True points, got "
            f"{[(dict(p.attributes or {}), p.count, p.sum) for p in points]}"
        )
        miss_count = sum(p.count for p in miss_points)
        hit_count = sum(p.count for p in hit_points)
        assert miss_count == expected_count, f"{name}: expected {expected_count} miss observation(s), got {miss_count}"
        assert hit_count == expected_count, f"{name}: expected {expected_count} cached observation(s), got {hit_count}"
        if expected_miss_sum is not None:
            miss_sum = sum(p.sum for p in miss_points)
            hit_sum = sum(p.sum for p in hit_points)
            assert miss_sum == expected_miss_sum, f"{name}: expected miss sum {expected_miss_sum}, got {miss_sum}"
            assert hit_sum == 0, f"{name}: expected cached sum 0, got {hit_sum}"

    expected_miss_only_histograms = {
        "gen_ai.client.inference.time_to_first_chunk": 1,
        "gen_ai.client.inference.time_per_output_chunk": stream_output_chunks - 1,
    }
    for name, expected_count in expected_miss_only_histograms.items():
        points = points_by_metric.get(name, [])
        assert len(points) == 1, f"{name}: expected 1 data point, got {len(points)}"
        assert "gen_ai.response.cached" not in (points[0].attributes or {}), (
            f"{name}: streaming timing metric must not record cached observations"
        )
        assert points[0].count == expected_count, (
            f"{name}: expected {expected_count} observation(s) (miss only), got {points[0].count}"
        )

    expected_counters = {
        "gen_ai.client.inference.usage.input_tokens": chat_input_tokens + stream_input_tokens,
        "gen_ai.client.inference.usage.output_tokens": chat_output_tokens + stream_output_tokens,
        "gen_ai.client.inference.usage.cache_read.input_tokens": chat_cache_read_tokens,
        "gen_ai.client.inference.usage.cache_write.input_tokens": chat_cache_write_tokens,
        "gen_ai.client.inference.usage.reasoning.output_tokens": chat_reasoning_tokens,
    }
    for name, expected_total in expected_counters.items():
        points = points_by_metric.get(name, [])
        assert len(points) == 1, f"{name}: expected 1 data point, got {len(points)}"
        assert "gen_ai.response.cached" not in (points[0].attributes or {}), (
            f"{name}: counter must not carry gen_ai.response.cached"
        )
        assert points[0].value == expected_total, f"{name}: expected total {expected_total}, got {points[0].value}"

    detail_events = [
        record.log_record
        for record in log_exporter.get_finished_logs()
        if record.log_record.event_name == "gen_ai.client.inference.operation.details"
    ]
    assert len(detail_events) == 2, f"Expected 2 operation details events, got {len(detail_events)}"
    miss_events = [e for e in detail_events if not (e.attributes or {}).get("gen_ai.response.cached")]
    hit_events = [e for e in detail_events if (e.attributes or {}).get("gen_ai.response.cached") is True]
    assert len(miss_events) == 1 and len(hit_events) == 1
    assert miss_events[0].severity_number == SeverityNumber.DEBUG
    assert hit_events[0].severity_number == SeverityNumber.DEBUG
    assert miss_events[0].attributes["gen_ai.usage.input_tokens"] == chat_input_tokens
    assert miss_events[0].attributes["gen_ai.usage.output_tokens"] == chat_output_tokens
    assert miss_events[0].attributes["gen_ai.usage.cache_read.input_tokens"] == chat_cache_read_tokens
    assert miss_events[0].attributes["gen_ai.usage.cache_write.input_tokens"] == chat_cache_write_tokens
    assert miss_events[0].attributes["gen_ai.usage.reasoning.output_tokens"] == chat_reasoning_tokens
    assert "gen_ai.usage.input_tokens" not in hit_events[0].attributes
    assert "gen_ai.usage.output_tokens" not in hit_events[0].attributes
    assert "gen_ai.usage.cache_read.input_tokens" not in hit_events[0].attributes
    assert "gen_ai.usage.cache_write.input_tokens" not in hit_events[0].attributes
    assert "gen_ai.usage.reasoning.output_tokens" not in hit_events[0].attributes


def main(*, cached: bool = False):
    print("=== Reference Implementation: LiteLLM ===")

    metric_reader = InMemoryMetricReader() if cached else None
    tp, lp, mp = setup_otel(metric_readers=(metric_reader,) if metric_reader else ())
    # NO instrument() call - reference implementation only
    try:
        if cached:
            log_exporter = InMemoryLogRecordExporter()
            lp.add_log_record_processor(SimpleLogRecordProcessor(log_exporter))
            (
                chat_input_tokens,
                chat_output_tokens,
                chat_cache_read_tokens,
                chat_cache_write_tokens,
                chat_reasoning_tokens,
            ) = run_chat_cached()
            stream_input_tokens, stream_output_tokens, stream_output_chunks = run_chat_streaming_cached()
            embed_input_tokens = run_embeddings_cached()
            assert metric_reader is not None
            _assert_cached_telemetry(
                metric_reader,
                log_exporter,
                chat_input_tokens,
                chat_output_tokens,
                chat_cache_read_tokens,
                chat_cache_write_tokens,
                chat_reasoning_tokens,
                stream_input_tokens,
                stream_output_tokens,
                stream_output_chunks,
                embed_input_tokens,
            )
            return

        run_chat()
        run_chat_streaming()
        run_chat_tool_call()
        run_embeddings()
    finally:
        flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cached", action="store_true")
    main(cached=parser.parse_args().cached)
