# haystack

Haystack runs pipelines of components. It calls models through generator
components, so it **delegates inference** to the underlying LLM library. It owns
the retrieval and pipeline (workflow) operations it runs directly.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| inference (`chat`) | No — delegates to the model provider (e.g. `openai`) | ✅ Correctly not emitted |
| retrieval | Yes — retriever component | ✅ Implemented with a [duration histogram](../../../docs/gen-ai/registry/metrics/gen_ai.retrieval.duration.md) |
| invoke_workflow | Yes — graph execution via `Pipeline.run()` | ✅ Implemented with a retrieval-to-prompt pipeline and an invocation duration histogram |
