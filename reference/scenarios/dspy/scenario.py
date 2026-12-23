"""Reference implementation for DSPy.

Exercises: evaluation result events and cached `dspy.LM` inference calls
against a mock OpenAI server, with manual OTel spans.
"""

import argparse
import os
import time
from urllib.parse import urlparse

import dspy
from dspy.clients import execution as dspy_execution
from opentelemetry._logs import SeverityNumber
from opentelemetry.sdk._logs.export import InMemoryLogRecordExporter, SimpleLogRecordProcessor
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.trace import SpanKind, StatusCode
from reference_shared import flush_and_shutdown, reference_event_logger, reference_meter, reference_tracer, setup_otel

MOCK_BASE_URL = os.environ["MOCK_LLM_URL"] + "/v1"
_SERVER_ADDRESS = urlparse(os.environ["MOCK_LLM_URL"]).hostname
_SERVER_PORT = urlparse(os.environ["MOCK_LLM_URL"]).port
MODEL_KEY = "openai/gpt-4o-mini"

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


class EchoProgram(dspy.Module):
    def forward(self, question):
        result = dspy.settings.lm(question)
        text = result[0] if isinstance(result, list) else str(result)
        return dspy.Prediction(answer=text)


def contains_mock_response(_example, prediction, trace=None):
    del trace
    return float("mock response" in getattr(prediction, "answer", "").lower())


def run_evaluation():
    """Scenario: evaluation result event with reference implementation."""
    print("  [evaluate] DSPy evaluation result event")

    lm = dspy.LM(
        model=MODEL_KEY,
        api_base=MOCK_BASE_URL,
        api_key="mock-key",
        cache=False,
    )
    dspy.configure(lm=lm, track_usage=True)

    devset = [
        dspy.Example(
            question="Say hello.",
            answer="This is a mock response from the mock server.",
        ).with_inputs("question"),
    ]

    evaluate = dspy.Evaluate(
        devset=devset,
        metric=contains_mock_response,
        display_progress=False,
        display_table=False,
    )

    with _reference_tracer.start_as_current_span("reference.evaluation", kind=SpanKind.INTERNAL) as span:
        try:
            result = evaluate(EchoProgram())
            score = float(result.score)
            score_label = "pass" if score > 0 else "fail"

            attributes = {
                "gen_ai.evaluation.name": contains_mock_response.__name__,
                "gen_ai.evaluation.score.label": score_label,
                "gen_ai.evaluation.score.value": score,
            }
            reference_event_logger("gen_ai.evaluation.reference").emit(
                event_name="gen_ai.evaluation.result",
                body="Evaluation result",
                attributes=attributes,
            )

            print(f"    -> score: {result.score}")
            print(f"    -> results: {len(result.results)}")
        except Exception as e:
            span.set_status(StatusCode.ERROR, str(e))
            span.set_attribute("error.type", type(e).__qualname__)
            raise


def run_chat_cached():
    """Scenario: DSPy LM cache miss followed by a client-side response cache hit."""
    print("  [chat_cached] DSPy LM chat with default response cache")

    provider_name, _, request_model = MODEL_KEY.partition("/")
    prompt_text = "Say hello from DSPy cache."

    prev_disk_cache = dspy.cache.enable_disk_cache
    dspy.cache.enable_disk_cache = False
    dspy.cache.reset_memory_cache()

    lm = dspy.LM(
        model=MODEL_KEY,
        api_base=MOCK_BASE_URL,
        api_key="mock-key",
        cache=True,
    )

    miss_usage = None
    last_call_result = None
    original_finalize = dspy_execution.finalize

    def capture_finalize(lm_instance, call, call_result):
        nonlocal last_call_result
        last_call_result = call_result
        return original_finalize(lm_instance, call, call_result)

    dspy_execution.finalize = capture_finalize
    try:
        for attempt in range(2):
            last_call_result = None
            span_attributes = {
                "gen_ai.operation.name": "chat",
                "gen_ai.provider.name": provider_name,
                "gen_ai.request.model": request_model,
                "server.address": _SERVER_ADDRESS,
                "server.port": _SERVER_PORT,
            }
            start_time = time.perf_counter()
            metric_attributes = dict(span_attributes)
            span_attributes["openai.api.type"] = "chat_completions"
            with _reference_tracer.start_as_current_span(
                f"chat {request_model}", kind=SpanKind.CLIENT, attributes=span_attributes
            ) as span:
                input_messages = [{"role": "user", "parts": [{"type": "text", "content": prompt_text}]}]
                span.set_attribute("gen_ai.input.messages", input_messages)

                outputs = lm(prompt_text)

                assert last_call_result is not None
                is_cached = last_call_result.cache_hit is True
                assert is_cached is (attempt == 1), f"expected cache_hit={attempt == 1}, got {is_cached}"

                response = last_call_result.responses[0]
                if response.id:
                    span.set_attribute("gen_ai.response.id", response.id)
                if response.model:
                    span.set_attribute("gen_ai.response.model", response.model)
                    metric_attributes["gen_ai.response.model"] = response.model
                raw_reasons = [r.finish_reason for r in last_call_result.responses if r.finish_reason]
                status_codes = [_FINISH_REASON_TO_STATUS_CODE.get(r, "_OTHER") for r in raw_reasons]
                status_code = next((code for code in _STATUS_CODE_PRECEDENCE if code in status_codes), None)
                status_reason = ",".join(raw_reasons) if len(set(raw_reasons)) > 1 else next(iter(raw_reasons), None)
                if status_code:
                    span.set_attribute("gen_ai.response.status_code", status_code)
                if status_reason:
                    span.set_attribute("gen_ai.response.status_reason", status_reason)
                error_type = None
                if status_code in ("failed", "refusal"):
                    error_type = status_reason or status_code
                    span.set_status(StatusCode.ERROR, error_type)
                    span.set_attribute("error.type", error_type)
                    metric_attributes["error.type"] = error_type
                output_messages = [
                    {"role": "assistant", "parts": [{"type": "text", "content": str(text)}]}
                    for text in outputs
                    if text is not None
                ]
                if output_messages:
                    span.set_attribute("gen_ai.output.messages", output_messages)

                event_attrs = {
                    "gen_ai.operation.name": "chat",
                    "gen_ai.provider.name": provider_name,
                    "gen_ai.request.model": request_model,
                    "gen_ai.input.messages": input_messages,
                }
                if response.id:
                    event_attrs["gen_ai.response.id"] = response.id
                if response.model:
                    event_attrs["gen_ai.response.model"] = response.model
                if status_code:
                    event_attrs["gen_ai.response.status_code"] = status_code
                if status_reason:
                    event_attrs["gen_ai.response.status_reason"] = status_reason
                if error_type:
                    event_attrs["error.type"] = error_type
                if output_messages:
                    event_attrs["gen_ai.output.messages"] = output_messages

                duration_attributes = {**metric_attributes}
                if status_code:
                    duration_attributes["gen_ai.response.status_code"] = status_code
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
                    usage = last_call_result.usage
                    input_tokens = usage.get("prompt_tokens")
                    output_tokens = usage.get("completion_tokens")
                    assert input_tokens is not None and input_tokens > 0
                    assert output_tokens is not None and output_tokens > 0
                    miss_usage = (input_tokens, output_tokens)
                    modality_attrs = {**metric_attributes, "gen_ai.token.modality": "unknown"}
                    span.set_attribute("gen_ai.usage.input_tokens", input_tokens)
                    event_attrs["gen_ai.usage.input_tokens"] = input_tokens
                    _inference_operation_input_tokens.record(input_tokens, metric_attributes)
                    _inference_input_tokens.add(input_tokens, modality_attrs)
                    span.set_attribute("gen_ai.usage.output_tokens", output_tokens)
                    event_attrs["gen_ai.usage.output_tokens"] = output_tokens
                    _inference_operation_output_tokens.record(output_tokens, metric_attributes)
                    _inference_output_tokens.add(output_tokens, modality_attrs)

                reference_event_logger().emit(
                    event_name="gen_ai.client.inference.operation.details",
                    severity_number=SeverityNumber.DEBUG,
                    body="Inference operation details",
                    attributes=event_attrs,
                )
                print(f"    -> attempt {attempt + 1} cached={is_cached}: {str(outputs[0])[:60]}")
    finally:
        dspy_execution.finalize = original_finalize
        dspy.cache.enable_disk_cache = prev_disk_cache

    assert miss_usage is not None
    return miss_usage


def _assert_cached_telemetry(
    metric_reader: InMemoryMetricReader,
    log_exporter: InMemoryLogRecordExporter,
    input_tokens: int,
    output_tokens: int,
) -> None:
    """Assert cached histogram observations, counter suppression, and event usage omission."""
    metrics_data = metric_reader.get_metrics_data()
    assert metrics_data is not None, "Expected metrics to be recorded"
    points_by_metric = {
        metric.name: list(metric.data.data_points)
        for resource in metrics_data.resource_metrics
        for scope in resource.scope_metrics
        for metric in scope.metrics
    }

    expected_histograms = {
        "gen_ai.client.inference.duration": None,
        "gen_ai.client.inference.operation.input_tokens": input_tokens,
        "gen_ai.client.inference.operation.output_tokens": output_tokens,
    }
    for name, expected_miss_sum in expected_histograms.items():
        points = points_by_metric.get(name, [])
        miss_points = [p for p in points if "gen_ai.response.cached" not in (p.attributes or {})]
        hit_points = [p for p in points if (p.attributes or {}).get("gen_ai.response.cached") is True]
        assert len(points) == 2 and len(miss_points) == 1 and len(hit_points) == 1, (
            f"{name}: expected 1 miss point and 1 cached point, got {len(points)} total"
        )
        assert miss_points[0].count == 1, f"{name}: expected 1 miss observation, got {miss_points[0].count}"
        assert hit_points[0].count == 1, f"{name}: expected 1 cached observation, got {hit_points[0].count}"
        if expected_miss_sum is not None:
            assert miss_points[0].sum == expected_miss_sum, (
                f"{name}: expected miss sum {expected_miss_sum}, got {miss_points[0].sum}"
            )
            assert hit_points[0].sum == 0, f"{name}: expected cached sum 0, got {hit_points[0].sum}"

    expected_counters = {
        "gen_ai.client.inference.usage.input_tokens": input_tokens,
        "gen_ai.client.inference.usage.output_tokens": output_tokens,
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
    assert miss_events[0].attributes["gen_ai.usage.input_tokens"] == input_tokens
    assert miss_events[0].attributes["gen_ai.usage.output_tokens"] == output_tokens
    assert "gen_ai.usage.input_tokens" not in hit_events[0].attributes
    assert "gen_ai.usage.output_tokens" not in hit_events[0].attributes


def main(*, cached: bool = False):
    print("=== Reference Implementation: DSPy ===")

    metric_reader = InMemoryMetricReader() if cached else None
    tp, lp, mp = setup_otel(metric_readers=(metric_reader,) if metric_reader else ())
    try:
        if cached:
            log_exporter = InMemoryLogRecordExporter()
            lp.add_log_record_processor(SimpleLogRecordProcessor(log_exporter))
            input_tokens, output_tokens = run_chat_cached()
            assert metric_reader is not None
            _assert_cached_telemetry(metric_reader, log_exporter, input_tokens, output_tokens)
            return

        run_evaluation()
    finally:
        flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cached", action="store_true")
    main(cached=parser.parse_args().cached)
