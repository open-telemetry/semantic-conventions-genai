"""Reference implementation for Pydantic Evals online evaluation."""

import asyncio
import random
from contextvars import ContextVar

from opentelemetry.sdk._logs.export import InMemoryLogRecordExporter, SimpleLogRecordProcessor
from opentelemetry.trace import SpanKind
from pydantic_evals import _online, online
from pydantic_evals.evaluators import EvaluationReason, Evaluator, EvaluatorContext
from pydantic_evals.online import OnlineEvalConfig, OnlineEvaluator, wait_for_evaluations
from reference_shared import flush_and_shutdown, reference_event_logger, reference_tracer, setup_otel

CALLS = 40

_reference_tracer = reference_tracer()
# The registration whose sample rate the library is resolving.
_registration: ContextVar[OnlineEvaluator] = ContextVar("registration")
# Sample rates the library resolved for the current call, keyed by registration identity.
# One evaluator can be registered more than once, each time with its own rate.
_resolved_rates: ContextVar[dict[int, float | bool]] = ContextVar("resolved_rates")


def _open_reference_span(msg_template, span_name, recorded_inputs):
    """Replace the library's native span around the evaluated call."""
    del msg_template, span_name, recorded_inputs
    return _reference_tracer.start_as_current_span("reference.evaluated_call", kind=SpanKind.INTERNAL)


def _discard(results, failures, context):
    del results, failures, context


def instrument_online_evaluation():
    """Record an event for each result of an evaluator selected by the library."""
    online._open_call_span = _open_reference_span

    sample_evaluators = _online.sample_evaluators
    resolve_sample_rate_field = _online._resolve_sample_rate_field
    resolve_sample_rate = _online._resolve_sample_rate
    run_and_collect = _online._run_and_collect

    def sample_evaluators_wrapper(*args, **kwargs):
        # The library runs the selected evaluators in tasks that copy this context.
        _resolved_rates.set({})
        return sample_evaluators(*args, **kwargs)

    def resolve_sample_rate_field_wrapper(online_eval, config):
        # The library calls this for each registration, just before it resolves the rate.
        _registration.set(online_eval)
        return resolve_sample_rate_field(online_eval, config)

    def resolve_sample_rate_wrapper(rate, sampling_context):
        resolved = resolve_sample_rate(rate, sampling_context)
        _resolved_rates.get()[id(_registration.get())] = resolved
        return resolved

    async def run_and_collect_wrapper(online_eval, context, span_reference, target, config, group, *args, **kwargs):
        await run_and_collect(online_eval, context, span_reference, target, config, group, *args, **kwargs)

        sample_rate = _resolved_rates.get()[id(online_eval)]
        for evaluator, results, _failures in group.outcomes:
            if evaluator is not online_eval:
                continue
            for result in results:
                attributes = {
                    "gen_ai.evaluation.name": result.name,
                    "gen_ai.evaluation.score.value": float(result.value),
                }
                if result.reason is not None:
                    attributes["gen_ai.evaluation.explanation"] = result.reason
                # A callable can return a yes or no decision, which hides the probability.
                if not isinstance(sample_rate, bool):
                    attributes["gen_ai.evaluation.sampling.probability"] = min(float(sample_rate), 1.0)

                reference_event_logger("gen_ai.evaluation.reference").emit(
                    event_name="gen_ai.evaluation.result",
                    body="Evaluation result",
                    attributes=attributes,
                    context=_online.build_parent_context(span_reference),
                )

    _online.sample_evaluators = sample_evaluators_wrapper
    _online._resolve_sample_rate_field = resolve_sample_rate_field_wrapper
    _online._resolve_sample_rate = resolve_sample_rate_wrapper
    _online._run_and_collect = run_and_collect_wrapper


class NotEmpty(Evaluator):
    def evaluate(self, ctx: EvaluatorContext) -> float:
        return float(bool(ctx.output))


class WithinRefundLimit(Evaluator):
    def evaluate(self, ctx: EvaluatorContext) -> EvaluationReason:
        amount = ctx.inputs["amount"]
        return EvaluationReason(value=float(amount <= 200), reason=f"Refund amount is {amount}")


class HasOrderNumber(Evaluator):
    def evaluate(self, ctx: EvaluatorContext) -> float:
        return float("order" in ctx.output)


async def run_online_evaluation():
    """Scenario: evaluators run on all calls, a risk-based share, and chosen calls."""
    print("  [evaluate] Pydantic Evals online evaluation events")

    # The library skips evaluators whose results have no destination. Its native
    # events are off, so give it a sink.
    config = OnlineEvalConfig(default_sample_rate=1.0, emit_otel_events=False, default_sink=_discard)

    not_empty = NotEmpty()

    @config.evaluate(
        not_empty,
        # The same evaluator, registered again with a different rate.
        OnlineEvaluator(evaluator=not_empty, sample_rate=0.0),
        OnlineEvaluator(
            evaluator=WithinRefundLimit(),
            sample_rate=lambda ctx: 1.0 if ctx.inputs["amount"] > 200 else 0.25,
        ),
        OnlineEvaluator(evaluator=HasOrderNumber(), sample_rate=lambda ctx: ctx.inputs["amount"] > 200),
    )
    async def refund(amount: int) -> str:
        return f"Refunded {amount} for order 1."

    random.seed(0)
    for call in range(CALLS):
        await refund(500 if call % 10 == 0 else 50)
        await wait_for_evaluations()


def emitted_results(log_exporter, name):
    """Return the score and sampling probability of each emitted result of an evaluator."""
    events = [
        record.log_record.attributes
        for record in log_exporter.get_finished_logs()
        if record.log_record.event_name == "gen_ai.evaluation.result"
    ]
    return [
        (event["gen_ai.evaluation.score.value"], event.get("gen_ai.evaluation.sampling.probability"))
        for event in events
        if event["gen_ai.evaluation.name"] == name
    ]


def check_emitted_events(log_exporter):
    """Check the emitted events, and estimate a failure rate from them as a consumer would."""
    results = emitted_results(log_exporter, "WithinRefundLimit")
    # All 4 refunds over the limit are selected, and 7 of the other 36.
    assert sorted(results) == [(0.0, 1.0)] * 4 + [(1.0, 0.25)] * 7
    # A registration that runs on every call records 1.0, not the rate of the other one.
    assert emitted_results(log_exporter, "NotEmpty") == [(1.0, 1.0)] * CALLS
    # The probability behind a yes or no decision is unknown, so the attribute is absent.
    assert emitted_results(log_exporter, "HasOrderNumber") == [(1.0, None)] * 4

    failed = [probability for score, probability in results if score == 0]
    print(f"    -> {len(results)} of {CALLS} calls evaluated, {len(failed)} over the limit")
    print(f"    -> unweighted failure rate: {len(failed) / len(results):.2f}")
    print(f"    -> weighted failure rate: {sum(1 / p for p in failed) / sum(1 / p for _, p in results):.2f}")


def main():
    print("=== Reference Implementation: Pydantic Evals Reference Implementation ===")

    tp, lp, mp = setup_otel()
    log_exporter = InMemoryLogRecordExporter()
    lp.add_log_record_processor(SimpleLogRecordProcessor(log_exporter))
    instrument_online_evaluation()

    try:
        asyncio.run(run_online_evaluation())
        check_emitted_events(log_exporter)
    finally:
        flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()
