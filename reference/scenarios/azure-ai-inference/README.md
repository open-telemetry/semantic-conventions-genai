# azure-ai-inference

The `azure-ai-inference` client is a **model-call boundary**: it calls the model
directly, so it owns inference and embeddings. Tool calling is supported, but
the client returns tool calls without executing them.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| inference (`chat`) | Yes — calls the model directly | ✅ Implemented |
| embeddings | Yes — calls the model directly | ✅ Implemented |
| execute_tool | No — the client doesn't execute tools; the tool runs in app code | ➖ Not instrumentable |

Each chat call records one input and one output token count. If the call fails,
the reference instrumentation emits one `gen_ai.client.inference.exception`
WARN log. The span and both histograms use the fully qualified exception class
as `error.type`.

Before telemetry export starts, a separate check interrupts an SDK stream after
two usage updates. It verifies that the histograms retain the latest counts,
the log identifies the failed span, and the span has no duplicate exception event.

The embeddings error handler records a correlated
`gen_ai.client.embeddings.exception` WARN log. This scenario does not exercise that path.
