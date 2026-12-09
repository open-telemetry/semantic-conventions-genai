# google-genai

The `google-genai` client is a **model-call boundary**: it calls the Gemini API
directly, so it owns inference and embeddings. It also supports **automatic
function calling** — when tools are Python callables, the SDK executes them — so
tool execution is instrumentable here.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| inference (`generate_content`; `chat` for the Interactions API) | Yes — calls the model directly | ✅ Implemented |
| embeddings | Yes — calls the model directly | ✅ Implemented |
| execute_tool | Yes — automatic function calling executes the tool | ✅ Implemented |
| create_agent | Yes — `google.genai.Client.agents` supports remote agent creation | ✅ Implemented |
| invoke_agent (client) | Yes - `client.interactions.create(agent=...)` invokes a managed agent | ✅ Implemented, including streaming and a [duration histogram](../../../docs/gen-ai/client-invoke-agent.md#metric-gen_aiclientinvoke_agentduration) |

The `create_agent` span leaves `gen_ai.request.model` unset because the
`client.agents.create` call supplies no model and the scenario reads none from
the response.

The embeddings error handler records a correlated
`gen_ai.client.embeddings.exception` WARN log. This scenario does not exercise that path.

The client agent invocation error handler records a correlated
`gen_ai.client.invoke_agent.exception` WARN log. This scenario does not exercise that path.

The tool execution error handler records a correlated
`gen_ai.execute_tool.exception` WARN log. This scenario does not exercise that path.
