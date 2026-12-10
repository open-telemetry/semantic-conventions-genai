# dspy

DSPy programs run and evaluate LLM modules. It owns the evaluation operation
(`dspy.Evaluate`) and, with its native `lm15` HTTP engine, calls the provider
API directly for `dspy.LM` inference with response caching enabled by default
(`dspy.cache`).

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| evaluation | Yes — runs the metric over program predictions | ✅ Implemented |
| inference (`chat`) | Yes — calls the provider directly via `lm15` | ✅ Implemented (includes client-side `dspy.cache` hit) |
