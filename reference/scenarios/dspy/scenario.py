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
from opentelemetry.trace import SpanKind, StatusCode
from reference_shared import flush_and_shutdown, reference_event_logger, reference_meter, reference_tracer, setup_otel

MOCK_BASE_URL = os.environ["MOCK_LLM_URL"] + "/v1"
_SERVER_ADDRESS = urlparse(os.environ["MOCK_LLM_URL"]).hostname
_SERVER_PORT = urlparse(os.environ["MOCK_LLM_URL"]).port
MODEL_KEY = "openai/gpt-4o-mini"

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
                finish_reasons = [r.finish_reason for r in last_call_result.responses if r.finish_reason]
                if finish_reasons:
                    span.set_attribute("gen_ai.response.finish_reasons", finish_reasons)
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
                if finish_reasons:
                    event_attrs["gen_ai.response.finish_reasons"] = finish_reasons
                if output_messages:
                    event_attrs["gen_ai.output.messages"] = output_messages

                if is_cached:
                    span.set_attribute("gen_ai.response.cached", True)
                    event_attrs["gen_ai.response.cached"] = True
                else:
                    _inference_duration.record(time.perf_counter() - start_time, metric_attributes)
                    usage = last_call_result.usage
                    input_tokens = usage.get("prompt_tokens")
                    output_tokens = usage.get("completion_tokens")
                    modality_attrs = {**metric_attributes, "gen_ai.token.modality": "unknown"}
                    if input_tokens is not None:
                        span.set_attribute("gen_ai.usage.input_tokens", input_tokens)
                        event_attrs["gen_ai.usage.input_tokens"] = input_tokens
                        _inference_operation_input_tokens.record(input_tokens, metric_attributes)
                        if input_tokens > 0:
                            _inference_input_tokens.add(input_tokens, modality_attrs)
                    if output_tokens is not None:
                        span.set_attribute("gen_ai.usage.output_tokens", output_tokens)
                        event_attrs["gen_ai.usage.output_tokens"] = output_tokens
                        _inference_operation_output_tokens.record(output_tokens, metric_attributes)
                        if output_tokens > 0:
                            _inference_output_tokens.add(output_tokens, modality_attrs)

                reference_event_logger().emit(
                    event_name="gen_ai.client.inference.operation.details",
                    body="Inference operation details",
                    attributes=event_attrs,
                )
                print(f"    -> attempt {attempt + 1} cached={is_cached}: {str(outputs[0])[:60]}")
    finally:
        dspy_execution.finalize = original_finalize
        dspy.cache.enable_disk_cache = prev_disk_cache


def main(*, cached: bool = False):
    print("=== Reference Implementation: DSPy ===")

    tp, lp, mp = setup_otel()
    try:
        if cached:
            run_chat_cached()
            return

        run_evaluation()
    finally:
        flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cached", action="store_true")
    main(cached=parser.parse_args().cached)
