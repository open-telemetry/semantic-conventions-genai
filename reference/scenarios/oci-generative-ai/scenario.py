"""Reference implementation for OCI Generative AI (OpenAI-compatible endpoint)."""

import os
import time

import httpx2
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

# OCI Generative AI serves the OpenAI API at
# https://inference.generativeai.<region>.oci.oraclecloud.com/openai/v1.
# The client is configured with that real base_url; a transport hands the
# requests to the mock server, so the client's own state stays representative.
OCI_BASE_URL = "https://inference.generativeai.us-chicago-1.oci.oraclecloud.com/openai/v1"
OCI_HOST_SUFFIX = ".oci.oraclecloud.com"
OCI_PROVIDER_NAME = "oracle_cloud.generative_ai"

_reference_tracer = reference_tracer()
_reference_meter = reference_meter()

# Bucket boundaries advised for each metric by docs/gen-ai/gen-ai-metrics.md.
_TOKEN_BUCKET_BOUNDARIES = (1, 4, 16, 64, 256, 1024, 4096, 16384, 65536, 262144, 1048576, 4194304, 16777216, 67108864)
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
_input_token_usage = _reference_meter.create_counter(
    "gen_ai.client.inference.usage.input_tokens",
    unit="{token}",
    description="The number of input (prompt) tokens used, including cached tokens.",
)
_output_token_usage = _reference_meter.create_counter(
    "gen_ai.client.inference.usage.output_tokens",
    unit="{token}",
    description="The number of output (completion) tokens used, including reasoning tokens.",
)
_inference_duration = _reference_meter.create_histogram(
    "gen_ai.client.inference.duration",
    unit="s",
    description="GenAI client inference operation duration.",
    explicit_bucket_boundaries_advisory=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60),
)


class _MockServerTransport(httpx2.BaseTransport):
    """Sends each request to the mock server, keeping its path and query."""

    def __init__(self, mock_base_url):
        self._mock = httpx2.URL(mock_base_url)
        self._inner = httpx2.HTTPTransport()

    def handle_request(self, request):
        request.url = request.url.copy_with(scheme=self._mock.scheme, host=self._mock.host, port=self._mock.port)
        request.headers["host"] = self._mock.netloc.decode("ascii")
        return self._inner.handle_request(request)

    def close(self):
        self._inner.close()


def run_chat_reference(client):
    """Scenario: basic chat completion with reference implementation."""
    print("  [chat] basic chat completion (reference implementation)")
    request_model = "meta.llama-3.3-70b-instruct"
    messages = [{"role": "user", "content": "Say hello."}]
    input_messages = [{"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in messages]
    # The provider and server attributes come from the client's configured base_url.
    base_url = client.base_url
    span_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.request.model": request_model,
        "server.address": base_url.host,
        "server.port": base_url.port or (443 if base_url.scheme == "https" else 80),
    }
    if base_url.host.endswith(OCI_HOST_SUFFIX):
        span_attributes["gen_ai.provider.name"] = OCI_PROVIDER_NAME
    metric_attributes = dict(span_attributes)
    input_tokens = output_tokens = 0
    with _reference_tracer.start_as_current_span(
        f"chat {request_model}",
        kind=SpanKind.CLIENT,
        attributes=span_attributes,
        record_exception=False,
    ) as span:
        span.set_attribute("gen_ai.input.messages", input_messages)
        start_time = time.perf_counter()
        try:
            resp = client.chat.completions.create(
                model=request_model,
                messages=messages,
            )
            finish_reasons = [c.finish_reason for c in resp.choices]
            output_messages = [
                {"role": c.message.role, "parts": [{"type": "text", "content": c.message.content}]}
                for c in resp.choices
            ]
            span.set_attribute("gen_ai.response.model", resp.model)
            metric_attributes["gen_ai.response.model"] = resp.model
            span.set_attribute("gen_ai.response.id", resp.id)
            span.set_attribute("gen_ai.response.finish_reasons", finish_reasons)
            span.set_attribute("gen_ai.output.messages", output_messages)
            usage = {}
            if resp.usage:
                usage["gen_ai.usage.input_tokens"] = resp.usage.prompt_tokens
                usage["gen_ai.usage.output_tokens"] = resp.usage.completion_tokens
                input_tokens = resp.usage.prompt_tokens or 0
                output_tokens = resp.usage.completion_tokens or 0
            for attribute, value in usage.items():
                span.set_attribute(attribute, value)

            # Emit inference operation details event
            reference_event_logger().emit(
                event_name="gen_ai.client.inference.operation.details",
                body="Inference operation details",
                severity_number=SeverityNumber.DEBUG,
                attributes={
                    **span_attributes,
                    "gen_ai.response.id": resp.id,
                    "gen_ai.response.model": resp.model,
                    "gen_ai.response.finish_reasons": finish_reasons,
                    "gen_ai.input.messages": input_messages,
                    "gen_ai.output.messages": output_messages,
                    **usage,
                },
            )
            print(f"    -> {resp.choices[0].message.content[:60]}")
        except Exception as e:
            error_type = f"{type(e).__module__}.{type(e).__qualname__}"
            span.set_status(StatusCode.ERROR, str(e))
            span.set_attribute("error.type", error_type)
            metric_attributes["error.type"] = error_type
            reference_event_logger().emit(
                event_name="gen_ai.client.inference.exception",
                severity_number=SeverityNumber.WARN,
                exception=e,
            )
            raise
        finally:
            _inference_duration.record(time.perf_counter() - start_time, metric_attributes)
            _operation_input_tokens.record(input_tokens, metric_attributes)
            _operation_output_tokens.record(output_tokens, metric_attributes)
            # The API reports no modality breakdown, so the tokens are not known to be text.
            modality_attributes = {**metric_attributes, "gen_ai.token.modality": "unknown"}
            if input_tokens > 0:
                _input_token_usage.add(input_tokens, modality_attributes)
            if output_tokens > 0:
                _output_token_usage.add(output_tokens, modality_attributes)


def run_chat_error_reference():
    """Exercise an inference exception raised by the SDK for a rate-limit response."""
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
        base_url=OCI_BASE_URL,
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


def main():
    print("=== Reference Implementation: OCI Generative AI (OpenAI-compatible) ===")

    tp, lp, mp = setup_otel()

    import openai

    client = openai.OpenAI(
        base_url=OCI_BASE_URL,
        api_key="mock-key",
        http_client=httpx2.Client(transport=_MockServerTransport(MOCK_BASE_URL)),
    )

    run_chat_reference(client)
    run_chat_error_reference()

    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()
