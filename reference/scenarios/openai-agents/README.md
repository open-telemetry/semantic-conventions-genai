# openai-agents

The OpenAI Agents SDK orchestrates agents. It calls the model through the
`openai` client, so it **delegates inference** spans and events. It owns the
agent run and tool execution it drives directly, including the sandbox tools it
ships.

To demonstrate in-process propagation of `gen_ai.agent.name` onto client
inference metrics, the scenario attaches the name of the agent performing the
operation to OTel context in the agent layer (including across agent-as-tool
delegation and `handoff()` control transfers) and wraps the underlying `openai`
client to record the `gen_ai.client.inference.*` metrics with that propagated
`gen_ai.agent.name`.

Agent-as-tool calls use `execute_tool {gen_ai.tool.name}` span names and record
the SDK tool's target separately in `gen_ai.transfer.target.name`. Agent spans
wrap actual SDK runner calls, so argument validation failures do not create a
specialist invocation span.

Each agent records finish reasons from its own captured model responses and
token counts from its `RunResult.raw_responses`. The SDK shares context usage
between an agent tool and its caller, so that shared total would incorrectly
include the other agent's model calls.

The workflow also exercises native `handoff()`. Instrumentation wraps the
selected handoff's `on_invoke_handoff` at the SDK's `execute_handoffs` boundary,
where the source agent and function-tool call are available. The returned agent
provides the target name. The tool records `pass_control` and ends before the
target's SDK turn begins. Each agent's turn has its own `invoke_agent` span.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| inference (`chat`) spans and events | No - delegates to the `openai` client | ✅ Correctly not emitted |
| inference metrics (client layer) | Exception - wrapped `openai` client records `gen_ai.client.inference.*` metrics to exercise in-process `gen_ai.agent.name` propagation | ✅ Implemented |
| invoke_agent (internal) | Yes — each agent that `Runner.run` executes | ✅ Implemented |
| invoke_runner | Yes — `Runner.run` is the SDK entrypoint | ✅ Implemented |
| execute_tool | Yes — the SDK runs the function tool | ✅ Implemented |
| execute_tool (command) | Yes — the `Shell` sandbox capability runs a general command through `exec_command` | ✅ Implemented |

The scenario records `gen_ai.execute_tool.duration` in seconds for function
tools, agent-as-tool delegations, sandbox commands, and handoffs. It checks
that each tool span has one matching duration measurement and that the SDK
validation error appears on both the span and the metric as `error.type`.

Tool execution also covers an SDK `ModelBehaviorError` raised by
`FunctionTool.on_invoke_tool` for invalid function-tool arguments. The error
handler records a correlated `gen_ai.execute_tool.exception` WARN log with SDK
exception details and re-raises the exception. Error-to-string recovery is disabled
for this tool so the SDK propagates the exception.

The other tool execution error paths are not exercised.

Internal agent invocation exercises the SDK's `MaxTurnsExceeded` from
`Runner.run` with `max_turns=0`. The error handler records a correlated
`gen_ai.invoke_agent.exception` WARN log and re-raises the exception.

The other internal agent invocation error paths are not exercised.
