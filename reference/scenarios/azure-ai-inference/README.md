# azure-ai-inference

The `azure-ai-inference` client is a **model-call boundary**: it calls the model
directly, so it owns inference and embeddings. Tool calling is supported, but
the client returns tool calls without executing them.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| inference (`chat`) | Yes — calls the model directly | ✅ Implemented |
| embeddings | Yes — calls the model directly | ✅ Implemented |
| execute_tool | No — the client doesn't execute tools; the tool runs in app code | ➖ Not instrumentable |

Each chat call records one input and one output token count. A separate check
interrupts an SDK stream after two usage updates and verifies that both
histograms retain the latest counts and report `error.type`. This check runs
before telemetry export starts.

The embeddings error handler records a correlated
`gen_ai.client.embeddings.exception` WARN log. This scenario does not exercise that path.
