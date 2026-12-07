"""Reference implementation for LiteLLM.

Exercises: chat, chat_cached, chat_streaming, chat_tool_call, embeddings, embeddings_cached
against a mock OpenAI server, with manual OTel spans.
"""

import argparse
import os
import time
from urllib.parse import urlparse

from opentelemetry._logs import SeverityNumber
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
    """Scenario: chat completion cache miss followed by a client-side cache hit."""
    import litellm
    from litellm.caching.caching import Cache

    print("  [chat_cached] cached chat completion via LiteLLM (reference implementation)")
    request_model = "gpt-4o-mini"
    litellm_model = f"openai/{request_model}"
    provider_name = _provider_name(litellm_model)
    request_messages = [{"role": "user", "content": "Summarize response caching."}]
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
                is_cached = getattr(resp, "_hidden_params", {}).get("cache_hit") is True
                assert is_cached is (attempt == 1), f"expected cache_hit={attempt == 1}, got {is_cached}"

                span.set_attribute("gen_ai.response.model", resp.model)
                span.set_attribute("gen_ai.response.id", resp.id)
                span.set_attribute("gen_ai.response.finish_reasons", [c.finish_reason for c in resp.choices])
                output_messages = [
                    {
                        "role": "assistant",
                        "parts": [{"type": "text", "content": choice.message.content}],
                    }
                    for choice in resp.choices
                    if choice.message.content
                ]
                span.set_attribute("gen_ai.output.messages", output_messages)

                event_attrs = {
                    "gen_ai.operation.name": "chat",
                    "gen_ai.provider.name": provider_name,
                    "gen_ai.request.model": request_model,
                    "gen_ai.response.id": resp.id,
                    "gen_ai.response.model": resp.model,
                    "gen_ai.response.finish_reasons": [c.finish_reason for c in resp.choices],
                    "gen_ai.input.messages": [
                        {"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]}
                        for m in request_messages
                    ],
                    "gen_ai.output.messages": output_messages,
                }
                if is_cached:
                    span.set_attribute("gen_ai.response.cached", True)
                    event_attrs["gen_ai.response.cached"] = True
                else:
                    if resp.model:
                        metric_attributes["gen_ai.response.model"] = resp.model
                    _inference_duration.record(time.perf_counter() - start_time, metric_attributes)
                    if resp.usage:
                        span.set_attribute("gen_ai.usage.input_tokens", resp.usage.prompt_tokens)
                        span.set_attribute("gen_ai.usage.output_tokens", resp.usage.completion_tokens)
                        event_attrs["gen_ai.usage.input_tokens"] = resp.usage.prompt_tokens
                        event_attrs["gen_ai.usage.output_tokens"] = resp.usage.completion_tokens
                        modality_attrs = {**metric_attributes, "gen_ai.token.modality": "unknown"}
                        _inference_operation_input_tokens.record(resp.usage.prompt_tokens, metric_attributes)
                        _inference_operation_output_tokens.record(resp.usage.completion_tokens, metric_attributes)
                        if resp.usage.prompt_tokens > 0:
                            _inference_input_tokens.add(resp.usage.prompt_tokens, modality_attrs)
                        if resp.usage.completion_tokens > 0:
                            _inference_output_tokens.add(resp.usage.completion_tokens, modality_attrs)

                reference_event_logger().emit(
                    event_name="gen_ai.client.inference.operation.details",
                    body="Inference operation details",
                    attributes=event_attrs,
                )
                print(f"    -> attempt {attempt + 1} cached={is_cached}: {resp.choices[0].message.content[:60]}")
    finally:
        litellm.cache = previous_cache


def run_embeddings_cached():
    """Scenario: embeddings cache miss followed by a client-side cache hit."""
    import litellm
    from litellm.caching.caching import Cache

    print("  [embeddings_cached] cached embeddings via LiteLLM (reference implementation)")
    request_model = "text-embedding-3-small"
    litellm_model = f"openai/{request_model}"
    provider_name = _provider_name(litellm_model)
    encoding_format = "float"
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
                else:
                    input_token_count = 0
                    if resp.usage:
                        span.set_attribute("gen_ai.usage.input_tokens", resp.usage.prompt_tokens)
                        input_token_count = resp.usage.prompt_tokens
                    _embeddings_duration.record(time.perf_counter() - start_time, metric_attributes)
                    _embeddings_input_tokens.record(input_token_count, metric_attributes)
                print(f"    -> attempt {attempt + 1} cached={is_cached}: dim={len(resp.data[0]['embedding'])}")
    finally:
        litellm.cache = previous_cache


def main(*, cached: bool = False):
    print("=== Reference Implementation: LiteLLM ===")

    tp, lp, mp = setup_otel()
    # NO instrument() call - reference implementation only
    try:
        if cached:
            run_chat_cached()
            run_embeddings_cached()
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
