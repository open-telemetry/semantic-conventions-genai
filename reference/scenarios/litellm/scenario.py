"""Reference implementation for LiteLLM.

Exercises: chat, chat_streaming, chat_tool_call, embeddings
against a mock OpenAI server, with manual OTel spans.
"""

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
        if status_code == "failed" or (status_code == "refusal" and not output_messages):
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
        if status_code == "failed" or (status_code == "refusal" and not output_messages):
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
        stream_completed = False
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
        stream_completed = True
        if not stream_completed:
            status_code = "cancelled"
            status_reason = None
        else:
            ordered_indexes = sorted(seen_choice_indexes)
            raw_reasons = [
                finish_reasons_by_index[index]
                for index in ordered_indexes
                if index in finish_reasons_by_index
            ]
            choice_codes = [
                "refusal"
                if index in refusal_indexes
                else _FINISH_REASON_TO_STATUS_CODE.get(finish_reasons_by_index[index], "_OTHER")
                for index in ordered_indexes
                if index in refusal_indexes or index in finish_reasons_by_index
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
        if status_code == "failed" or (status_code == "refusal" and not text):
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
        has_output = bool(tool_calls or any(c.message.content for c in resp.choices))
        if status_code == "failed" or (status_code == "refusal" and not has_output):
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


def main():
    print("=== Reference Implementation: LiteLLM ===")

    tp, lp, mp = setup_otel()
    # NO instrument() call - reference implementation only

    run_chat()
    run_chat_streaming()
    run_chat_tool_call()
    run_embeddings()

    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()
