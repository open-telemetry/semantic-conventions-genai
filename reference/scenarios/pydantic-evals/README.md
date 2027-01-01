# pydantic-evals

Pydantic Evals runs evaluators over GenAI inputs and outputs, so it owns the
evaluation operation. Its online evaluation runs each evaluator on a
configurable share of live calls. Evaluators that use an LLM judge **delegate
inference** to Pydantic AI.

The scenario wraps the library functions that resolve an evaluator's sample rate
and run the selected evaluators, so it records the rate in effect for each call.
A `sample_rate` callable can return a yes or no decision instead of a rate. The
instrumentation then doesn't know the selection probability, so the attribute is
left unset.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| evaluation | Yes — runs evaluators and reports results | ✅ Implemented |
| inference (`chat`) | No — LLM-judge evaluators delegate to the model client | ✅ Correctly not emitted |
