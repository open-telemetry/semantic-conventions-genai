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
        span.set_attribute("gen_ai.response.finish_reasons", [c.finish_reason for c in resp.choices])
        span.set_attribute(
            "gen_ai.output.messages",
            [
                {
                    "role": "assistant",
                    "parts": [{"type": "text", "content": choice.message.content}],
                }
                for choice in resp.choices
                if choice.message.content
            ],
        )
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
            "gen_ai.response.finish_reasons": [c.finish_reason for c in resp.choices],
            "gen_ai.input.messages": [
                {"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in request_messages
            ],
            "gen_ai.output.messages": [
                {
                    "role": "assistant",
                    "parts": [{"type": "text", "content": c.message.content}],
                }
                for c in resp.choices
                if c.message.content
            ],
        }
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
                if choice.finish_reason is not None:
                    finish_reasons_by_index[choice.index] = choice.finish_reason
        if seen_choice_indexes:
            span.set_attribute(
                "gen_ai.response.finish_reasons",
                [finish_reasons_by_index.get(index, "error") for index in range(max(seen_choice_indexes) + 1)],
            )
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
        span.set_attribute("gen_ai.response.finish_reasons", [c.finish_reason for c in resp.choices])
        if resp.usage:
            span.set_attribute("gen_ai.usage.input_tokens", resp.usage.prompt_tokens)
            span.set_attribute("gen_ai.usage.output_tokens", resp.usage.completion_tokens)
        tool_calls = getattr(resp.choices[0].message, "tool_calls", None)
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

                finish_reasons = ["stop"] if resp.status == "completed" else [resp.status]
                span.set_attribute("gen_ai.response.model", resp.model)
                span.set_attribute("gen_ai.response.id", resp.id)
                span.set_attribute("gen_ai.response.finish_reasons", finish_reasons)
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
                    "gen_ai.response.finish_reasons": finish_reasons,
                    "gen_ai.input.messages": input_messages,
                    "gen_ai.output.messages": output_messages,
                }
                if resp.model:
                    metric_attributes["gen_ai.response.model"] = resp.model
                if is_cached:
                    span.set_attribute("gen_ai.response.cached", True)
                    event_attrs["gen_ai.response.cached"] = True
                    metric_attributes["gen_ai.response.cached"] = True
                    _inference_duration.record(time.perf_counter() - start_time, metric_attributes)
                    _inference_operation_input_tokens.record(0, metric_attributes)
                    _inference_operation_output_tokens.record(0, metric_attributes)
                else:
                    _inference_duration.record(time.perf_counter() - start_time, metric_attributes)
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

                if seen_choice_indexes:
                    span.set_attribute(
                        "gen_ai.response.finish_reasons",
                        [finish_reasons_by_index.get(index, "error") for index in range(max(seen_choice_indexes) + 1)],
                    )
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
                if is_cached:
                    hit_output_chunks = output_chunks
                    span.set_attribute("gen_ai.response.cached", True)
                    metric_attributes["gen_ai.response.cached"] = True
                    _inference_duration.record(time.perf_counter() - start_time, metric_attributes)
                    _inference_operation_input_tokens.record(0, metric_attributes)
                    _inference_operation_output_tokens.record(0, metric_attributes)
                else:
                    miss_output_chunks = output_chunks
                    _inference_duration.record(time.perf_counter() - start_time, metric_attributes)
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


_SHARED_CHAT_MODELS = ("gpt-4o-mini", "gpt-4o")
_SHARED_EMBEDDING_MODELS = ("text-embedding-3-small", "text-embedding-3-large")


def _shared_cache_router(models):
    """A litellm.Router whose model groups share one response cache via ``caching_groups``."""
    from litellm import Router

    return Router(
        model_list=[
            {
                "model_name": model,
                "litellm_params": {"model": f"openai/{model}", "api_base": MOCK_BASE_URL, "api_key": "mock-key"},
            }
            for model in models
        ],
        caching_groups=[models],
    )


def run_chat_cached_across_models():
    """Scenario: a chat cache hit served from another model's cache entry.

    A ``litellm.Router`` with ``caching_groups`` shares response cache entries
    between the ``gpt-4o-mini`` and ``gpt-4o`` model groups. The ``gpt-4o``
    request is answered from the entry ``gpt-4o-mini`` generated, and the
    cached response returns that model, which is recorded as
    ``gen_ai.response.model`` on the span, metrics, and event instead of the
    requested model.
    """
    import litellm
    from litellm.caching.caching import Cache

    print("  [chat_cached_across_models] chat cache shared across model groups via litellm.Router")
    producer_model, requested_on_hit = _SHARED_CHAT_MODELS
    prompt_text = "Summarize response caching."
    request_messages = [{"role": "user", "content": prompt_text}]
    input_messages = [
        {"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in request_messages
    ]
    miss_usage = None
    previous_cache = litellm.cache
    litellm.cache = Cache(type="local")
    try:
        router = _shared_cache_router(_SHARED_CHAT_MODELS)
        for request_model, expect_cached in ((producer_model, False), (requested_on_hit, True)):
            provider_name = _provider_name(f"openai/{request_model}")
            span_attributes = {
                "gen_ai.operation.name": "chat",
                "gen_ai.provider.name": provider_name,
                "gen_ai.request.model": request_model,
                "server.address": _SERVER_ADDRESS,
                "server.port": _SERVER_PORT,
            }
            metric_attributes = dict(span_attributes)
            span_attributes["openai.api.type"] = "chat_completions"
            start_time = time.perf_counter()
            with _reference_tracer.start_as_current_span(
                f"chat {request_model}", kind=SpanKind.CLIENT, attributes=span_attributes
            ) as span:
                span.set_attribute("gen_ai.input.messages", input_messages)
                resp = router.completion(model=request_model, messages=request_messages, caching=True)
                is_cached = getattr(resp, "_hidden_params", {}).get("cache_hit") is True
                assert is_cached is expect_cached, f"expected cache_hit={expect_cached}, got {is_cached}"
                # Both responses carry the model that generated them: the miss came from
                # gpt-4o-mini, and the hit is gpt-4o-mini's cached response.
                assert resp.model == producer_model, f"expected {producer_model}, got {resp.model}"

                finish_reasons = [c.finish_reason for c in resp.choices]
                output_messages = [
                    {"role": "assistant", "parts": [{"type": "text", "content": c.message.content}]}
                    for c in resp.choices
                    if c.message.content
                ]
                span.set_attribute("gen_ai.response.model", resp.model)
                span.set_attribute("gen_ai.response.id", resp.id)
                span.set_attribute("gen_ai.response.finish_reasons", finish_reasons)
                span.set_attribute("gen_ai.output.messages", output_messages)
                metric_attributes["gen_ai.response.model"] = resp.model

                event_attrs = {
                    "gen_ai.operation.name": "chat",
                    "gen_ai.provider.name": provider_name,
                    "gen_ai.request.model": request_model,
                    "gen_ai.response.id": resp.id,
                    "gen_ai.response.model": resp.model,
                    "gen_ai.response.finish_reasons": finish_reasons,
                    "gen_ai.input.messages": input_messages,
                    "gen_ai.output.messages": output_messages,
                }
                if is_cached:
                    span.set_attribute("gen_ai.response.cached", True)
                    event_attrs["gen_ai.response.cached"] = True
                    metric_attributes["gen_ai.response.cached"] = True
                    _inference_duration.record(time.perf_counter() - start_time, metric_attributes)
                    _inference_operation_input_tokens.record(0, metric_attributes)
                    _inference_operation_output_tokens.record(0, metric_attributes)
                else:
                    assert resp.usage is not None
                    input_tokens = resp.usage.prompt_tokens
                    output_tokens = resp.usage.completion_tokens
                    assert input_tokens > 0 and output_tokens > 0
                    miss_usage = (input_tokens, output_tokens)
                    span.set_attribute("gen_ai.usage.input_tokens", input_tokens)
                    span.set_attribute("gen_ai.usage.output_tokens", output_tokens)
                    event_attrs["gen_ai.usage.input_tokens"] = input_tokens
                    event_attrs["gen_ai.usage.output_tokens"] = output_tokens
                    modality_attrs = {**metric_attributes, "gen_ai.token.modality": "unknown"}
                    _inference_duration.record(time.perf_counter() - start_time, metric_attributes)
                    _inference_operation_input_tokens.record(input_tokens, metric_attributes)
                    _inference_operation_output_tokens.record(output_tokens, metric_attributes)
                    _inference_input_tokens.add(input_tokens, modality_attrs)
                    _inference_output_tokens.add(output_tokens, modality_attrs)

                reference_event_logger().emit(
                    event_name="gen_ai.client.inference.operation.details",
                    severity_number=SeverityNumber.DEBUG,
                    body="Inference operation details",
                    attributes=event_attrs,
                )
                print(f"    -> {request_model} cached={is_cached} response.model={resp.model}")
    finally:
        litellm.cache = previous_cache

    assert miss_usage is not None
    return miss_usage


def run_embeddings_cached_across_models():
    """Scenario: an embeddings cache hit served from another model's cache entry.

    The same ``caching_groups`` sharing for embeddings: the
    ``text-embedding-3-large`` request is answered from the entry
    ``text-embedding-3-small`` generated, and the cached response returns that
    model.
    """
    import litellm
    from litellm.caching.caching import Cache

    print("  [embeddings_cached_across_models] embeddings cache shared across model groups via litellm.Router")
    producer_model, requested_on_hit = _SHARED_EMBEDDING_MODELS
    encoding_format = "float"
    miss_input_tokens = None
    previous_cache = litellm.cache
    litellm.cache = Cache(type="local")
    try:
        router = _shared_cache_router(_SHARED_EMBEDDING_MODELS)
        for request_model, expect_cached in ((producer_model, False), (requested_on_hit, True)):
            span_attributes = {
                "gen_ai.operation.name": "embeddings",
                "gen_ai.provider.name": _provider_name(f"openai/{request_model}"),
                "gen_ai.request.model": request_model,
                "server.address": _SERVER_ADDRESS,
                "server.port": _SERVER_PORT,
            }
            metric_attributes = dict(span_attributes)
            start_time = time.perf_counter()
            with _reference_tracer.start_as_current_span(
                f"embeddings {request_model}",
                kind=SpanKind.CLIENT,
                attributes=span_attributes,
                record_exception=False,
            ) as span:
                span.set_attribute("gen_ai.request.encoding_formats", [encoding_format])
                resp = router.embedding(
                    model=request_model,
                    input=["Cache this embedding."],
                    encoding_format=encoding_format,
                    caching=True,
                )
                is_cached = getattr(resp, "_hidden_params", {}).get("cache_hit") is True
                assert is_cached is expect_cached, f"expected cache_hit={expect_cached}, got {is_cached}"
                assert resp.model == producer_model, f"expected {producer_model}, got {resp.model}"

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
                    assert resp.usage is not None and resp.usage.prompt_tokens > 0
                    miss_input_tokens = resp.usage.prompt_tokens
                    span.set_attribute("gen_ai.usage.input_tokens", miss_input_tokens)
                    _embeddings_duration.record(time.perf_counter() - start_time, metric_attributes)
                    _embeddings_input_tokens.record(miss_input_tokens, metric_attributes)
                print(f"    -> {request_model} cached={is_cached} response.model={resp.model}")
    finally:
        litellm.cache = previous_cache

    assert miss_input_tokens is not None
    return miss_input_tokens


def _assert_cached_across_models_telemetry(
    metric_reader: InMemoryMetricReader,
    log_exporter: InMemoryLogRecordExporter,
    chat_input_tokens: int,
    chat_output_tokens: int,
    embed_input_tokens: int,
) -> None:
    """Assert every metric point and event records the producing model, not the requested one, on a hit."""
    metrics_data = metric_reader.get_metrics_data()
    assert metrics_data is not None, "Expected metrics to be recorded"
    points_by_metric = {
        metric.name: list(metric.data.data_points)
        for resource in metrics_data.resource_metrics
        for scope in resource.scope_metrics
        for metric in scope.metrics
    }

    def _models(attributes):
        attributes = attributes or {}
        return (
            attributes.get("gen_ai.request.model"),
            attributes.get("gen_ai.response.model"),
            attributes.get("gen_ai.response.cached"),
        )

    chat_producer, chat_requested_on_hit = _SHARED_CHAT_MODELS
    embed_producer, embed_requested_on_hit = _SHARED_EMBEDDING_MODELS
    expected_histograms = {
        "gen_ai.client.inference.duration": (chat_producer, chat_requested_on_hit, None),
        "gen_ai.client.inference.operation.input_tokens": (chat_producer, chat_requested_on_hit, chat_input_tokens),
        "gen_ai.client.inference.operation.output_tokens": (chat_producer, chat_requested_on_hit, chat_output_tokens),
        "gen_ai.client.embeddings.duration": (embed_producer, embed_requested_on_hit, None),
        "gen_ai.client.embeddings.operation.input_tokens": (embed_producer, embed_requested_on_hit, embed_input_tokens),
    }
    for name, (producer, requested_on_hit, miss_sum) in expected_histograms.items():
        points = {_models(p.attributes): p for p in points_by_metric.get(name, [])}
        miss_key = (producer, producer, None)
        hit_key = (requested_on_hit, producer, True)
        assert set(points) == {miss_key, hit_key}, (
            f"{name}: expected a miss point {miss_key} and a cached point {hit_key}, got {sorted(map(str, points))}"
        )
        assert points[miss_key].count == 1 and points[hit_key].count == 1, f"{name}: expected one observation each"
        if miss_sum is not None:
            assert points[miss_key].sum == miss_sum, f"{name}: expected miss sum {miss_sum}, got {points[miss_key].sum}"
            assert points[hit_key].sum == 0, f"{name}: expected cached sum 0, got {points[hit_key].sum}"

    expected_counters = {
        "gen_ai.client.inference.usage.input_tokens": chat_input_tokens,
        "gen_ai.client.inference.usage.output_tokens": chat_output_tokens,
    }
    for name, expected_total in expected_counters.items():
        points = points_by_metric.get(name, [])
        assert len(points) == 1, f"{name}: expected 1 data point (miss only), got {len(points)}"
        assert _models(points[0].attributes) == (chat_producer, chat_producer, None), (
            f"{name}: expected miss-only attribution, got {dict(points[0].attributes or {})}"
        )
        assert points[0].value == expected_total, f"{name}: expected total {expected_total}, got {points[0].value}"

    detail_events = [
        record.log_record
        for record in log_exporter.get_finished_logs()
        if record.log_record.event_name == "gen_ai.client.inference.operation.details"
    ]
    events = {_models(e.attributes): e for e in detail_events}
    miss_key = (chat_producer, chat_producer, None)
    hit_key = (chat_requested_on_hit, chat_producer, True)
    assert len(detail_events) == 2 and set(events) == {miss_key, hit_key}, (
        f"Expected a miss event {miss_key} and a cached event {hit_key}, got {sorted(map(str, events))}"
    )
    assert events[miss_key].attributes["gen_ai.usage.input_tokens"] == chat_input_tokens
    assert events[miss_key].attributes["gen_ai.usage.output_tokens"] == chat_output_tokens
    assert "gen_ai.usage.input_tokens" not in events[hit_key].attributes
    assert "gen_ai.usage.output_tokens" not in events[hit_key].attributes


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


def main(*, cached: bool = False, cached_across_models: bool = False):
    print("=== Reference Implementation: LiteLLM ===")

    metric_reader = InMemoryMetricReader() if cached or cached_across_models else None
    tp, lp, mp = setup_otel(metric_readers=(metric_reader,) if metric_reader else ())
    # NO instrument() call - reference implementation only
    try:
        if cached_across_models:
            log_exporter = InMemoryLogRecordExporter()
            lp.add_log_record_processor(SimpleLogRecordProcessor(log_exporter))
            chat_input_tokens, chat_output_tokens = run_chat_cached_across_models()
            embed_input_tokens = run_embeddings_cached_across_models()
            assert metric_reader is not None
            _assert_cached_across_models_telemetry(
                metric_reader, log_exporter, chat_input_tokens, chat_output_tokens, embed_input_tokens
            )
            return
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
    parser.add_argument("--cached-across-models", action="store_true")
    args = parser.parse_args()
    main(cached=args.cached, cached_across_models=args.cached_across_models)
