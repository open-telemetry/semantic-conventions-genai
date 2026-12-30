# pydantic-ai

Pydantic AI is an agent framework. It calls the model through a model provider,
so it **delegates inference**. It owns the agent run and tool execution it
drives directly.

Tool spans wrap `FunctionToolset.call_tool`, capturing the SDK's tool definition,
run context, arguments, and result rather than instrumenting the application callback.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| inference (`chat`) | No — delegates to the model provider (e.g. `openai`) | ✅ Correctly not emitted |
| invoke_agent (internal) | Yes — `Agent.run` | ✅ Implemented |
| execute_tool | Yes — the agent runs the tool | ✅ Implemented with a duration histogram |

The tool execution error handler records a correlated
`gen_ai.execute_tool.exception` WARN log. The scenario exercises failure and cancellation.

The internal agent invocation error handler records a correlated
`gen_ai.invoke_agent.exception` WARN log. This scenario does not exercise that path.
