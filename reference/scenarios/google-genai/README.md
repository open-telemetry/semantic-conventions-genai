# google-genai

The `google-genai` client is a **model-call boundary**: it calls the Gemini API
directly, so it owns inference and embeddings. It also supports **automatic
function calling** — when tools are Python callables, the SDK executes them — so
tool execution is instrumentable here.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| inference (`generate_content`; `chat` for the Interactions API) | Yes — calls the model directly | ✅ Implemented |
| embeddings | Yes — calls the model directly | ✅ Implemented for Gemini and Vertex AI through `google-genai` |
| execute_tool | Yes — automatic function calling executes the tool | ✅ Implemented |
| create_agent | Yes — `google.genai.Client.agents` supports remote agent creation | ✅ Implemented |
| invoke_agent (client) | Yes - `client.interactions.create(agent=...)` invokes a managed agent | ✅ Implemented, including streaming and a [duration histogram](../../../docs/gen-ai/registry/metrics/gen_ai.client.invoke_agent.duration.md) |

The embeddings error handler records a correlated
`gen_ai.client.embeddings.exception` WARN log. This scenario does not exercise that path.

The client agent invocation error handler records a correlated
`gen_ai.client.invoke_agent.exception` WARN log. This scenario does not exercise that path.

The tool execution error handler records a correlated
`gen_ai.execute_tool.exception` WARN log. This scenario does not exercise that path.

## Embeddings provider refinements

The `reference` case uses the Gemini Developer API; `vertex_embeddings` uses
`Client(vertexai=True)` with a mock-only token and project. Both call
`client.models.embed_content` against the shared mock server. The provider is
selected from the SDK client's `vertexai` property.

The conformance checks require one client embeddings span per provider, retaining
the request model and returned vector dimensions while omitting
`gen_ai.request.encoding_formats` and `gen_ai.response.model`: neither is supplied
by these APIs. The generic embeddings recommendations remain unchanged.

Input-token accounting is separate: the existing Gemini reference does not record
it, and the mock Vertex AI `predict` response reports billable characters rather
than tokens. Those known violations remain explicit; neither refinement removes
the input-token recommendation.
