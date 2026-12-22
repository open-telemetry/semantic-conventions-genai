# aws-bedrock

The Bedrock Runtime client (`Converse` / `InvokeModel`) is a **model-call
boundary**: it calls the model directly, so it owns inference and embeddings.
Converse tool use is supported, with the tool itself running in application
code. (Knowledge Bases / Agents live in separate Bedrock services and scenarios.)

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| inference (`chat`) | Yes — `Converse` / `InvokeModel`, calls the model directly | ✅ Implemented |
| embeddings | Yes — Titan / Cohere embedding models via `InvokeModel` | ✅ Implemented |
| execute_tool | No — Converse returns tool-use requests but doesn't execute them; the tool runs in app code | ➖ Not instrumentable |

The embeddings error handler records a correlated
`gen_ai.client.embeddings.exception` WARN log. This scenario does not exercise that path.

The `reference` case omits `aws.bedrock.guardrail.id` on Converse requests without
a guardrail. The `guardrail` case records it from the `guardrailIdentifier` in
the request's `guardrailConfig`, passed to `client.converse()`.
