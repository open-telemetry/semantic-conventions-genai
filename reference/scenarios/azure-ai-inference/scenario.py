"""Reference implementation for Azure AI Inference."""

import os
import time
from contextlib import contextmanager

from opentelemetry.logs import SeverityNumber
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

_AZURE_NAMESPACE = "Microsoft.CognitiveServices"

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
_TOKEN_BUCKET_BOUNDARIES = (1, 4, 16, 64, 256, 1024, 4096, 16384, 65536, 262144, 1048576, 4194304, 16777216, 67108864)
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


@contextmanager
def _inference_token_metrics(span, span_attributes):
    """Record the inference token histograms when the operation ends, including on failure."""
    metric = {"attributes": dict(span_attributes), "usage": None}
    try:
        yield metric
    except Exception as exc:
        error_type = f"{type(exc).__module__}.{type(exc).__qualname__}"
        span.set_attribute("error.type", error_type)
        metric["attributes"]["error.type"] = error_type
        reference_event_logger().emit(
            event_name="gen_ai.client.inference.exception",
            severity_number=SeverityNumber.WARN,
            exception=exc,
        )
        raise
    finally:
        usage = metric["usage"]
        _operation_input_tokens.record(usage.prompt_tokens if usage else 0, metric["attributes"])
        _operation_output_tokens.record(usage.completion_tokens if usage else 0, metric["attributes"])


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


def _set_response_status(span, metric, status_code, status_reason, *, has_error=False):
    """Set the response status on the span and the error.type it implies on the span and token metrics."""
    if status_code is not None:
        span.set_attribute("gen_ai.response.status_code", status_code)
    if status_reason is not None:
        span.set_attribute("gen_ai.response.status_reason", status_reason)
    if has_error or status_code not in ("failed", "refusal"):
        return None
    error_type = status_reason or status_code
    span.set_status(StatusCode.ERROR, error_type)
    span.set_attribute("error.type", error_type)
    metric["attributes"]["error.type"] = error_type
    return error_type


def chat_response_status(reasons):
    """Map raw finish reasons (in choice order) to (status_code, status_reason)."""
    raw = [getattr(r, "value", r) for r in reasons if r is not None]
    if not raw:
        return None, None
    status_codes = [_CHAT_FINISH_REASON_MAP.get(r, "_OTHER") for r in raw]
    status_code = next((code for code in _STATUS_CODE_PRECEDENCE if code in status_codes), None)
    status_reason = raw[0] if len(set(raw)) == 1 else ",".join(raw)
    return status_code, status_reason


def run_chat_reference(client):
    """Scenario: basic chat completion with reference implementation."""
    from azure.ai.inference.models import UserMessage

    print("  [chat] basic chat completion (reference implementation)")
    request_model = "gpt-4o-mini"
    host, port = mock_server_host_port(MOCK_BASE_URL)
    span_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "azure.ai.inference",
        "gen_ai.request.model": request_model,
    }
    if host:
        span_attributes["server.address"] = host
    if port is not None:
        span_attributes["server.port"] = port
    with (
        _reference_tracer.start_as_current_span(
            "chat gpt-4o-mini",
            kind=SpanKind.CLIENT,
            attributes={**span_attributes, "azure.resource_provider.namespace": _AZURE_NAMESPACE},
            record_exception=False,
        ) as span,
        _inference_token_metrics(span, span_attributes) as metric,
    ):
        user_content = "Say hello."
        resp = client.complete(
            model=request_model,
            messages=[UserMessage(content=user_content)],
        )
        metric["usage"] = resp.usage
        metric["attributes"]["gen_ai.response.model"] = resp.model
        span.set_attribute("gen_ai.response.model", resp.model)
        span.set_attribute("gen_ai.response.id", resp.id)
        status_code, status_reason = chat_response_status(
            [c.finish_reason for c in sorted(resp.choices, key=lambda c: c.index)]
        )
        error_type = _set_response_status(span, metric, status_code, status_reason)
        if resp.usage:
            span.set_attribute("gen_ai.usage.input_tokens", resp.usage.prompt_tokens)
            span.set_attribute("gen_ai.usage.output_tokens", resp.usage.completion_tokens)

        # Emit inference operation details event
        event_attrs = {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "azure.ai.inference",
            "gen_ai.request.model": request_model,
            "gen_ai.response.id": resp.id,
            "gen_ai.response.model": resp.model,
            "gen_ai.input.messages": [{"role": "user", "parts": [{"type": "text", "content": user_content}]}],
            "gen_ai.output.messages": [
                {
                    "role": "assistant",
                    "parts": [{"type": "text", "content": c.message.content}],
                }
                for c in resp.choices
            ],
        }
        if status_code is not None:
            event_attrs["gen_ai.response.status_code"] = status_code
        if status_reason is not None:
            event_attrs["gen_ai.response.status_reason"] = status_reason
        if error_type is not None:
            event_attrs["error.type"] = error_type
        if resp.usage:
            event_attrs["gen_ai.usage.input_tokens"] = resp.usage.prompt_tokens
            event_attrs["gen_ai.usage.output_tokens"] = resp.usage.completion_tokens
        if host:
            event_attrs["server.address"] = host
        if port is not None:
            event_attrs["server.port"] = port
        reference_event_logger().emit(
            event_name="gen_ai.client.inference.operation.details",
            body="Inference operation details",
            attributes=event_attrs,
        )

        print(f"    -> {resp.choices[0].message.content[:60]}")


def run_chat_tool_call_reference(client):
    """Scenario: chat with tool calling with reference implementation."""
    from azure.ai.inference.models import (
        ChatCompletionsToolDefinition,
        FunctionDefinition,
        UserMessage,
    )

    print("  [chat_tool_call] chat with tool calling (reference implementation)")
    request_model = "gpt-4o-mini"
    tool = ChatCompletionsToolDefinition(
        function=FunctionDefinition(
            name="get_weather",
            description="Get the current weather",
            parameters={
                "type": "object",
                "properties": {
                    "location": {"type": "string", "description": "City name"},
                },
                "required": ["location"],
            },
        )
    )
    tools = [tool]
    host, port = mock_server_host_port(MOCK_BASE_URL)
    span_attributes_2 = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "azure.ai.inference",
        "gen_ai.request.model": request_model,
    }
    if host:
        span_attributes_2["server.address"] = host
    if port is not None:
        span_attributes_2["server.port"] = port
    with (
        _reference_tracer.start_as_current_span(
            "chat gpt-4o-mini",
            kind=SpanKind.CLIENT,
            attributes={**span_attributes_2, "azure.resource_provider.namespace": _AZURE_NAMESPACE},
            record_exception=False,
        ) as span,
        _inference_token_metrics(span, span_attributes_2) as metric,
    ):
        span.set_attribute(
            "gen_ai.tool.definitions",
            [
                {
                    "type": "function",
                    "name": tool.function.name,
                    "description": tool.function.description,
                    "parameters": tool.function.parameters,
                }
            ],
        )
        resp = client.complete(
            model=request_model,
            messages=[UserMessage(content="What's the weather in Seattle?")],
            tools=tools,
        )
        metric["usage"] = resp.usage
        metric["attributes"]["gen_ai.response.model"] = resp.model
        span.set_attribute("gen_ai.response.model", resp.model)
        span.set_attribute("gen_ai.response.id", resp.id)
        status_code, status_reason = chat_response_status(
            [c.finish_reason for c in sorted(resp.choices, key=lambda c: c.index)]
        )
        _set_response_status(span, metric, status_code, status_reason)
        if resp.usage:
            span.set_attribute("gen_ai.usage.input_tokens", resp.usage.prompt_tokens)
            span.set_attribute("gen_ai.usage.output_tokens", resp.usage.completion_tokens)
        choice = resp.choices[0]
        if choice.message.tool_calls:
            print(f"    -> tool_call: {choice.message.tool_calls[0].function.name}")
        else:
            print(f"    -> {choice.message.content[:60]}")


def run_chat_streaming_reference(client):
    """Scenario: streaming chat completion with reference implementation."""
    from azure.ai.inference.models import UserMessage

    print("  [chat_streaming] streaming chat completion (reference implementation)")
    request_model = "gpt-4o-mini"
    host, port = mock_server_host_port(MOCK_BASE_URL)
    span_attributes_3 = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "azure.ai.inference",
        "gen_ai.request.model": request_model,
    }
    if host:
        span_attributes_3["server.address"] = host
    if port is not None:
        span_attributes_3["server.port"] = port
    with (
        _reference_tracer.start_as_current_span(
            "chat gpt-4o-mini",
            kind=SpanKind.CLIENT,
            attributes={
                **span_attributes_3,
                "gen_ai.request.stream": True,
                "azure.resource_provider.namespace": _AZURE_NAMESPACE,
            },
            record_exception=False,
        ) as span,
        _inference_token_metrics(span, span_attributes_3) as metric,
        client.complete(
            model=request_model,
            messages=[UserMessage(content="Tell me a joke.")],
            stream=True,
            model_extras={"stream_options": {"include_usage": True}},
        ) as stream,
    ):
        text = ""
        model = None
        response_id = None
        finish_reasons_by_index = {}
        seen_choice_indexes = set()
        has_error = False
        try:
            for chunk in stream:
                model = model or chunk.model
                response_id = response_id or chunk.id
                if chunk.usage is not None:
                    metric["usage"] = chunk.usage
                for choice in chunk.choices:
                    seen_choice_indexes.add(choice.index)
                    if choice.index == 0 and choice.delta and choice.delta.content:
                        text += choice.delta.content
                    if choice.finish_reason is not None:
                        finish_reasons_by_index[choice.index] = getattr(
                            choice.finish_reason, "value", choice.finish_reason
                        )
        except Exception:
            has_error = True
            raise
        finally:
            if model:
                span.set_attribute("gen_ai.response.model", model)
                metric["attributes"]["gen_ai.response.model"] = model
            if response_id:
                span.set_attribute("gen_ai.response.id", response_id)
            usage = metric["usage"]
            if usage is not None:
                span.set_attribute("gen_ai.usage.input_tokens", usage.prompt_tokens)
                span.set_attribute("gen_ai.usage.output_tokens", usage.completion_tokens)
            if seen_choice_indexes:
                reasons = [finish_reasons_by_index.get(index, "") for index in sorted(seen_choice_indexes)]
                status_code, status_reason = chat_response_status([r for r in reasons if r])
                if not all(reasons):
                    status_code = "failed" if has_error else (status_code or "completed")
                    if any(reasons):
                        status_reason = ",".join(reasons)
                _set_response_status(span, metric, status_code, status_reason, has_error=has_error)
        print(f"    -> {text[:60]}")


def check_streaming_usage_on_error():
    """Keep the last usage update if the next SSE read fails before [DONE]."""
    import json
    from unittest.mock import MagicMock, patch

    from azure.ai.inference import ChatCompletionsClient
    from azure.core.credentials import AzureKeyCredential
    from azure.core.exceptions import ServiceResponseError
    from opentelemetry.sdk.logs import LoggerProvider
    from opentelemetry.sdk.logs.export import InMemoryLogRecordExporter, SimpleLogRecordProcessor
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    def interrupted_stream():
        for output_tokens in (2, 9):
            chunk = {
                "id": "chat-stream",
                "created": 0,
                "model": "gpt-4o-mini-2024-07-18",
                "choices": [],
                "usage": {"prompt_tokens": 17, "completion_tokens": output_tokens, "total_tokens": 17 + output_tokens},
            }
            yield f"data: {json.dumps(chunk)}\n\n".encode()
        raise ServiceResponseError("Stream interrupted before [DONE]")

    transport = MagicMock()
    response = transport.send.return_value
    response.status_code = 200
    response.headers = {"content-type": "text/event-stream"}
    response.iter_bytes.return_value = interrupted_stream()
    span_exporter = InMemorySpanExporter()
    tracer_provider = TracerProvider()
    tracer_provider.add_span_processor(SimpleSpanProcessor(span_exporter))
    log_exporter = InMemoryLogRecordExporter()
    logger_provider = LoggerProvider()
    logger_provider.add_log_record_processor(SimpleLogRecordProcessor(log_exporter))
    with (
        ChatCompletionsClient(
            endpoint=MOCK_BASE_URL, credential=AzureKeyCredential("mock-key"), transport=transport
        ) as client,
        patch(f"{__name__}._reference_tracer", tracer_provider.get_tracer("gen_ai.reference")),
        patch(f"{__name__}.reference_event_logger", return_value=logger_provider.get_logger("gen_ai.reference")),
        patch.object(_operation_input_tokens, "record") as record_input,
        patch.object(_operation_output_tokens, "record") as record_output,
    ):
        try:
            run_chat_streaming_reference(client)
        except ServiceResponseError:
            pass
        else:
            raise AssertionError("Expected the SDK to propagate the stream error")

    response.close.assert_called_once()
    error_type = "azure.core.exceptions.ServiceResponseError"
    (span,) = span_exporter.get_finished_spans()
    assert span.status.status_code == StatusCode.ERROR
    assert span.attributes["error.type"] == error_type
    assert not any(event.name == "exception" for event in span.events)
    (recorded_log,) = log_exporter.get_finished_logs()
    log = recorded_log.log_record
    assert log.event_name == "gen_ai.client.inference.exception"
    assert log.severity_number == SeverityNumber.WARN
    assert log.trace_id == span.context.trace_id
    assert log.span_id == span.context.span_id
    assert log.attributes["exception.type"] == error_type
    for record, expected in ((record_input, 17), (record_output, 9)):
        record.assert_called_once()
        count, attributes = record.call_args.args
        assert count == expected, (count, expected)
        assert attributes["error.type"] == error_type
        assert attributes["gen_ai.response.model"] == "gpt-4o-mini-2024-07-18"


def run_embeddings_reference(client):
    """Scenario: embedding generation with reference implementation."""
    print("  [embeddings] embedding generation (reference implementation)")
    request_model = "text-embedding-3-small"
    host, port = mock_server_host_port(MOCK_BASE_URL)
    encoding_format = "float"
    span_attributes_4 = {
        "gen_ai.operation.name": "embeddings",
        "gen_ai.provider.name": "azure.ai.inference",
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
            span.set_attribute("gen_ai.request.encoding_formats", [encoding_format])
            resp = client.embed(
                model=request_model,
                input=["Hello, world!"],
                encoding_format=encoding_format,
            )
            if resp.model:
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


def main():
    print("=== Reference Implementation: Azure AI Inference ===")

    # Keep the interrupted stream separate from the OTLP-exported calls.
    check_streaming_usage_on_error()
    tp, lp, mp = setup_otel()

    import os as _os

    _os.environ.setdefault("AZURE_TRACING_GEN_AI_CONTENT_RECORDING_ENABLED", "true")

    from azure.ai.inference import ChatCompletionsClient, EmbeddingsClient
    from azure.core.credentials import AzureKeyCredential

    chat_client = ChatCompletionsClient(
        endpoint=MOCK_BASE_URL,
        credential=AzureKeyCredential("mock-key"),
    )
    embed_client = EmbeddingsClient(
        endpoint=MOCK_BASE_URL,
        credential=AzureKeyCredential("mock-key"),
    )

    run_chat_reference(chat_client)
    run_chat_tool_call_reference(chat_client)
    run_chat_streaming_reference(chat_client)
    run_embeddings_reference(embed_client)

    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()
