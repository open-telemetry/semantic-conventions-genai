"""Reference implementation for AWS Bedrock."""

import os
import time
from contextlib import contextmanager

from opentelemetry._logs import SeverityNumber
from opentelemetry.context import get_current
from opentelemetry.trace import SpanKind, StatusCode, use_span
from reference_shared import (
    flush_and_shutdown,
    mock_server_host_port,
    reference_event_logger,
    reference_meter,
    reference_tracer,
    setup_otel,
)

MOCK_BASE_URL = os.environ["MOCK_LLM_URL"]

_reference_tracer = reference_tracer()
_reference_meter = reference_meter()

_inference_duration = _reference_meter.create_histogram(
    "gen_ai.client.inference.duration",
    unit="s",
    description="GenAI client inference operation duration.",
    explicit_bucket_boundaries_advisory=[0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60],
)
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


def create_bedrock_client():
    """Create a boto3 Bedrock Runtime client pointing at the mock server."""
    import boto3

    return boto3.client(
        "bedrock-runtime",
        endpoint_url=MOCK_BASE_URL,
        region_name="us-east-1",
        aws_access_key_id="mock",
        aws_secret_access_key="mock",
    )


@contextmanager
def _inference_span(name, attributes, metric_attributes=None):
    if metric_attributes is None:
        metric_attributes = dict(attributes)
    # Anchor the span to Unix time, but measure both signals with the same monotonic clock.
    start_time = time.time_ns()
    start_tick = time.perf_counter_ns()
    span = _reference_tracer.start_span(name, kind=SpanKind.CLIENT, attributes=attributes, start_time=start_time)
    try:
        with use_span(span, set_status_on_exception=False):
            span_context = get_current()
            yield span
    except Exception as exc:
        error_type = f"{type(exc).__module__}.{type(exc).__qualname__}"
        span.set_status(StatusCode.ERROR, str(exc))
        span.set_attribute("error.type", error_type)
        metric_attributes["error.type"] = error_type
        raise
    finally:
        elapsed_ns = time.perf_counter_ns() - start_tick
        span.end(end_time=start_time + elapsed_ns)
        _inference_duration.record(elapsed_ns / 1_000_000_000, metric_attributes, context=span_context)


def run_converse_reference(client, guardrail_config=None):
    """Scenario: Bedrock Converse API with reference implementation.

    The `cachePoint` system block has no semantic conventions type, so it is
    recorded as `_OTHER` with its block key as `type_original`.
    """
    print("  [converse] Bedrock Converse API (reference implementation)")
    request_model = "anthropic.claude-3-haiku-20240307-v1:0"
    system = [{"text": "You are a helpful bot."}, {"cachePoint": {"type": "default"}}]
    messages = [
        {
            "role": "user",
            "content": [{"text": "Say hello."}],
        }
    ]
    system_instructions = [
        {"type": "text", "content": block["text"]}
        if "text" in block
        else {"type": "_OTHER", "type_original": next(iter(block))}
        for block in system
    ]
    host, port = mock_server_host_port(MOCK_BASE_URL)
    request_options = {}
    if guardrail_config is not None:
        request_options["guardrailConfig"] = guardrail_config
    span_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "aws.bedrock",
        "gen_ai.request.model": request_model,
    }
    if host:
        span_attributes["server.address"] = host
    if port is not None:
        span_attributes["server.port"] = port
    with _inference_span(f"chat {request_model}", span_attributes) as span:
        if guardrail_config is not None:
            span.set_attribute("aws.bedrock.guardrail.id", guardrail_config["guardrailIdentifier"])
        span.set_attribute("gen_ai.system_instructions", system_instructions)
        span.set_attribute(
            "gen_ai.input.messages",
            [{"role": m["role"], "parts": [{"type": "text", "content": m["content"][0]["text"]}]} for m in messages],
        )
        response = client.converse(
            modelId=request_model,
            system=system,
            messages=messages,
            **request_options,
        )
        stop_reason = response.get("stopReason")
        if stop_reason:
            span.set_attribute("gen_ai.response.finish_reasons", [stop_reason])
        usage = response.get("usage", {})
        if usage.get("inputTokens") is not None:
            span.set_attribute("gen_ai.usage.input_tokens", usage["inputTokens"])
        if usage.get("outputTokens") is not None:
            span.set_attribute("gen_ai.usage.output_tokens", usage["outputTokens"])
        text = response["output"]["message"]["content"][0]["text"]
        span.set_attribute(
            "gen_ai.output.messages",
            [
                {
                    "role": "assistant",
                    "parts": [{"type": "text", "content": text}],
                }
            ],
        )

        # Emit inference operation details event
        event_attrs = {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "aws.bedrock",
            "gen_ai.request.model": request_model,
            "gen_ai.system_instructions": system_instructions,
            "gen_ai.input.messages": [
                {"role": m["role"], "parts": [{"type": "text", "content": m["content"][0]["text"]}]} for m in messages
            ],
            "gen_ai.output.messages": [
                {
                    "role": "assistant",
                    "parts": [{"type": "text", "content": text}],
                }
            ],
        }
        if stop_reason:
            event_attrs["gen_ai.response.finish_reasons"] = [stop_reason]
        if usage.get("inputTokens") is not None:
            event_attrs["gen_ai.usage.input_tokens"] = usage["inputTokens"]
        if usage.get("outputTokens") is not None:
            event_attrs["gen_ai.usage.output_tokens"] = usage["outputTokens"]
        reference_event_logger().emit(
            event_name="gen_ai.client.inference.operation.details",
            body="Inference operation details",
            attributes=event_attrs,
        )

        print(f"    -> {text[:60]}")


def run_converse_tool_call_reference(client):
    """Scenario: Bedrock Converse API with tool calling reference implementation."""
    print("  [chat_tool_call] Bedrock Converse API with tool calling (reference implementation)")
    request_model = "anthropic.claude-3-haiku-20240307-v1:0"
    tool_spec = {
        "toolSpec": {
            "name": "get_weather",
            "description": "Get the current weather",
            "inputSchema": {
                "json": {
                    "type": "object",
                    "properties": {
                        "location": {"type": "string", "description": "City name"},
                    },
                    "required": ["location"],
                }
            },
        }
    }
    tool_config = {"tools": [tool_spec]}
    host, port = mock_server_host_port(MOCK_BASE_URL)
    span_attributes_2 = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "aws.bedrock",
        "gen_ai.request.model": request_model,
    }
    if host:
        span_attributes_2["server.address"] = host
    if port is not None:
        span_attributes_2["server.port"] = port
    with _inference_span(f"chat {request_model}", span_attributes_2) as span:
        span.set_attribute(
            "gen_ai.tool.definitions",
            [
                {
                    "type": "function",
                    "name": t["toolSpec"]["name"],
                    "description": t["toolSpec"]["description"],
                    "parameters": t["toolSpec"]["inputSchema"]["json"],
                }
                for t in tool_config["tools"]
            ],
        )
        messages = [
            {
                "role": "user",
                "content": [{"text": "What's the weather in Seattle?"}],
            }
        ]
        response = client.converse(
            modelId=request_model,
            messages=messages,
            toolConfig=tool_config,
        )
        stop_reason = response.get("stopReason")
        if stop_reason:
            span.set_attribute("gen_ai.response.finish_reasons", [stop_reason])
        usage = response.get("usage", {})
        if usage.get("inputTokens") is not None:
            span.set_attribute("gen_ai.usage.input_tokens", usage["inputTokens"])
        if usage.get("outputTokens") is not None:
            span.set_attribute("gen_ai.usage.output_tokens", usage["outputTokens"])
        content = response["output"]["message"]["content"]
        if content and "toolUse" in content[0]:
            # Converse returns the tool-use request; running it is app code Bedrock
            # never sees, so there is no execute_tool span to emit here.
            print(f"    -> tool_call: {content[0]['toolUse']['name']}")
        else:
            print(f"    -> {content[0]['text'][:60]}")


def run_converse_with_document_input_reference(client):
    """Scenario: Bedrock Converse API with a DocumentBlock (document modality).

    The Converse API exposes a first-class DocumentBlock that carries the
    payload format, name, and raw bytes directly on the SDK call boundary
    -- so every emitted BlobPart field on `gen_ai.input.messages` traces
    back to the SDK arg without any out-of-band lookup:

      {"document": {"format": "pdf", "name": "...",
                    "source": {"bytes": <raw bytes>}}}
    """
    print("  [converse_document] Bedrock Converse with PDF document block (reference implementation)")
    request_model = "anthropic.claude-3-haiku-20240307-v1:0"
    instruction = "Summarize the attached document in one sentence."
    pdf_bytes = b"%PDF-1.4\n%mock pdf for reference scenario\n%%EOF\n"
    pdf_format = "pdf"
    document_name = "sample-kyc"

    # SDK boundary: native Bedrock Converse DocumentBlock.
    messages = [
        {
            "role": "user",
            "content": [
                {"text": instruction},
                {
                    "document": {
                        "format": pdf_format,
                        "name": document_name,
                        "source": {"bytes": pdf_bytes},
                    }
                },
            ],
        }
    ]

    # Canonical OTel parts: TextPart + BlobPart(modality="document"). Each
    # BlobPart field is derivable from the DocumentBlock above:
    #   - mime_type: classification of `format` "pdf" -> "application/pdf"
    #   - content:   raw `source.bytes`
    #   - modality:  classification of mime "application/pdf" -> "document"
    mime_type = "application/pdf"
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
        "gen_ai.provider.name": "aws.bedrock",
        "gen_ai.request.model": request_model,
    }
    if host:
        span_attributes_doc["server.address"] = host
    if port is not None:
        span_attributes_doc["server.port"] = port
    with _inference_span(f"chat {request_model}", span_attributes_doc) as span:
        span.set_attribute("gen_ai.input.messages", input_messages)
        response = client.converse(
            modelId=request_model,
            messages=messages,
        )
        stop_reason = response.get("stopReason")
        if stop_reason:
            span.set_attribute("gen_ai.response.finish_reasons", [stop_reason])
        usage = response.get("usage", {})
        if usage.get("inputTokens") is not None:
            span.set_attribute("gen_ai.usage.input_tokens", usage["inputTokens"])
        if usage.get("outputTokens") is not None:
            span.set_attribute("gen_ai.usage.output_tokens", usage["outputTokens"])
        text = response["output"]["message"]["content"][0]["text"]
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


def run_converse_with_prompt_template_reference(client):
    """Scenario: Bedrock Converse API using a managed prompt template with version and variables.

    Bedrock Prompt Management prompts are invoked by passing the prompt version ARN
    as `modelId` and variable values in `promptVariables`. Instrumentation extracts
    gen_ai.prompt.name, gen_ai.prompt.version, and gen_ai.prompt.variables from
    the request. This scenario does not record gen_ai.input.messages because the
    Converse request carries no messages.
    """
    print("  [converse_prompt_template] Bedrock Converse with managed prompt template (reference implementation)")
    prompt_name = "order-inquiry"
    prompt_version = "2.0.1"
    prompt_arn = f"arn:aws:bedrock:us-east-1:123456789012:prompt/{prompt_name}:{prompt_version}"
    bedrock_prompt_variables = {
        "customer_id": {"text": "C-12345"},
        "order_id": {"text": "ORD-67890"},
    }

    host, port = mock_server_host_port(MOCK_BASE_URL)
    span_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "aws.bedrock",
    }
    if host:
        span_attributes["server.address"] = host
    if port is not None:
        span_attributes["server.port"] = port
    metric_attributes = dict(span_attributes)
    span_attributes["gen_ai.prompt.name"] = prompt_name
    span_attributes["gen_ai.prompt.version"] = prompt_version
    with _inference_span("chat", span_attributes, metric_attributes) as span:
        span.set_attribute(
            "gen_ai.prompt.variables",
            {name: value["text"] for name, value in bedrock_prompt_variables.items()},
        )
        response = client.converse(
            modelId=prompt_arn,
            promptVariables=bedrock_prompt_variables,
        )
        stop_reason = response.get("stopReason")
        if stop_reason:
            span.set_attribute("gen_ai.response.finish_reasons", [stop_reason])
        usage = response.get("usage", {})
        if usage.get("inputTokens") is not None:
            span.set_attribute("gen_ai.usage.input_tokens", usage["inputTokens"])
        if usage.get("outputTokens") is not None:
            span.set_attribute("gen_ai.usage.output_tokens", usage["outputTokens"])
        text = response["output"]["message"]["content"][0]["text"]
        span.set_attribute(
            "gen_ai.output.messages",
            [
                {
                    "role": "assistant",
                    "parts": [{"type": "text", "content": text}],
                }
            ],
        )

        event_attrs = {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "aws.bedrock",
            "gen_ai.prompt.name": prompt_name,
            "gen_ai.prompt.version": prompt_version,
            "gen_ai.prompt.variables": {name: value["text"] for name, value in bedrock_prompt_variables.items()},
            "gen_ai.output.messages": [
                {
                    "role": "assistant",
                    "parts": [{"type": "text", "content": text}],
                }
            ],
        }
        if stop_reason:
            event_attrs["gen_ai.response.finish_reasons"] = [stop_reason]
        if usage.get("inputTokens") is not None:
            event_attrs["gen_ai.usage.input_tokens"] = usage["inputTokens"]
        if usage.get("outputTokens") is not None:
            event_attrs["gen_ai.usage.output_tokens"] = usage["outputTokens"]
        reference_event_logger().emit(
            event_name="gen_ai.client.inference.operation.details",
            body="Inference operation details",
            attributes=event_attrs,
        )

        print(f"    -> {text[:60]}")


def run_embeddings_reference(client):
    """Scenario: Bedrock Titan Embeddings with reference implementation."""
    import json as _json

    print("  [embeddings] Bedrock Titan Embeddings (reference implementation)")
    request_model = "amazon.titan-embed-text-v2:0"
    encoding_formats = ["float"]
    host, port = mock_server_host_port(MOCK_BASE_URL)
    span_attributes_3 = {
        "gen_ai.operation.name": "embeddings",
        "gen_ai.provider.name": "aws.bedrock",
        "gen_ai.request.model": request_model,
    }
    if host:
        span_attributes_3["server.address"] = host
    if port is not None:
        span_attributes_3["server.port"] = port
    start_time = time.perf_counter()
    metric_attributes = dict(span_attributes_3)
    input_token_count = 0
    with _reference_tracer.start_as_current_span(
        "embeddings amazon.titan-embed-text-v2:0",
        kind=SpanKind.CLIENT,
        attributes=span_attributes_3,
        record_exception=False,
    ) as span:
        try:
            span.set_attribute("gen_ai.request.encoding_formats", encoding_formats)
            response = client.invoke_model(
                modelId=request_model,
                contentType="application/json",
                accept="application/json",
                body=_json.dumps({"inputText": "Hello, world!", "embeddingTypes": encoding_formats}),
            )
            result = _json.loads(response["body"].read())
            if result.get("inputTextTokenCount") is not None:
                span.set_attribute("gen_ai.usage.input_tokens", result["inputTextTokenCount"])
                input_token_count = result["inputTextTokenCount"]
            if result.get("embedding"):
                span.set_attribute("gen_ai.embeddings.dimension.count", len(result["embedding"]))
            print(f"    -> embedding dim: {len(result['embedding'])}")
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


def _check_inference_duration():
    """Exercise timing and failure paths without exporting synthetic telemetry."""
    from io import BytesIO
    from math import isclose
    from unittest.mock import Mock, patch

    from opentelemetry.sdk.metrics import Histogram, MeterProvider, TraceBasedExemplarFilter
    from opentelemetry.sdk.metrics.export import AggregationTemporality, InMemoryMetricReader
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    from opentelemetry.sdk.trace.sampling import ALWAYS_ON

    reader = InMemoryMetricReader(preferred_temporality={Histogram: AggregationTemporality.DELTA})
    meters = MeterProvider(metric_readers=[reader], exemplar_filter=TraceBasedExemplarFilter())
    duration = meters.get_meter(__name__).create_histogram("gen_ai.client.inference.duration", unit="s")
    exporter = InMemorySpanExporter()
    provider = TracerProvider(sampler=ALWAYS_ON)
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    client = Mock()
    with (
        patch(f"{__name__}._reference_tracer", provider.get_tracer(__name__)),
        patch(f"{__name__}.reference_event_logger"),
        patch(f"{__name__}.print", create=True),
        patch(f"{__name__}.time") as clock,
        patch(f"{__name__}._inference_duration", duration),
        patch(f"{__name__}._embeddings_duration") as embeddings,
        patch(f"{__name__}._embeddings_input_tokens") as tokens,
    ):

        def converse(**request):
            clock.time_ns.return_value = 1_000_000_000  # Wall clock rolls back during the request.
            if error:
                raise error
            block = {"toolUse": {"name": "get_weather"}} if "toolConfig" in request else {"text": "ok"}
            return {"output": {"message": {"content": [block]}}}

        client.converse.side_effect = converse
        for operation, error in (
            (run_converse_reference, None),
            (lambda c: run_converse_reference(c, {"guardrailIdentifier": "test", "guardrailVersion": "1"}), None),
            (run_converse_tool_call_reference, None),
            (run_converse_with_document_input_reference, None),
            (run_converse_with_prompt_template_reference, None),
            (run_converse_reference, TimeoutError("Converse timed out")),
        ):
            exporter.clear()
            clock.time_ns.return_value = 2_000_000_000
            clock.perf_counter_ns.side_effect = [100, 123_456_889]
            try:
                operation(client)
            except TimeoutError as exc:
                assert exc is error
            else:
                assert error is None
            assert clock.time_ns.return_value == 1_000_000_000
            (span,) = exporter.get_finished_spans()
            assert span.parent is None and span.context.trace_flags.sampled
            (resource,) = reader.get_metrics_data().resource_metrics
            (scope,) = resource.scope_metrics
            (metric,) = scope.metrics
            (point,) = metric.data.data_points
            assert point.count == 1
            (exemplar,) = point.exemplars
            assert exemplar.trace_id == span.context.trace_id
            assert exemplar.span_id == span.context.span_id
            seconds, attributes = point.sum, point.attributes
            assert span.start_time == 2_000_000_000
            assert span.end_time - span.start_time == 123_456_789
            assert seconds >= 0 and isclose(seconds, (span.end_time - span.start_time) / 1e9)
            if error:
                assert span.status.status_code == StatusCode.ERROR
                assert span.attributes["error.type"] == attributes["error.type"] == "builtins.TimeoutError"
            else:
                assert span.status.status_code == StatusCode.UNSET
                assert "error.type" not in span.attributes and "error.type" not in attributes

        embeddings.record.assert_not_called()
        tokens.record.assert_not_called()
        exporter.clear()
        clock.perf_counter.side_effect = [1.0, 1.25]
        client.invoke_model.return_value = {"body": BytesIO(b'{"embedding":[0.5],"inputTextTokenCount":3}')}
        run_embeddings_reference(client)
        assert reader.get_metrics_data() is None
        (span,) = exporter.get_finished_spans()
        assert span.attributes["gen_ai.operation.name"] == "embeddings"
        assert span.attributes["gen_ai.usage.input_tokens"] == 3
        embeddings.record.assert_called_once()
        seconds, attributes = embeddings.record.call_args.args
        assert seconds == 0.25 and attributes["gen_ai.operation.name"] == "embeddings"
        tokens.record.assert_called_once_with(3, attributes)
    meters.shutdown()
    provider.shutdown()


def main(*, guardrail=False):
    print("=== Reference Implementation: AWS Bedrock ===")

    tp, lp, mp = setup_otel()

    client = create_bedrock_client()

    if guardrail:
        run_converse_reference(client, {"guardrailIdentifier": "sgi5gkybzqak", "guardrailVersion": "1"})
    else:
        run_converse_reference(client)
        run_converse_tool_call_reference(client)
        run_converse_with_document_input_reference(client)
        run_converse_with_prompt_template_reference(client)
        run_embeddings_reference(client)
        _check_inference_duration()

    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()
