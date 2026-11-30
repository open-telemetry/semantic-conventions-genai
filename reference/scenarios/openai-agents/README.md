# openai-agents

The OpenAI Agents SDK orchestrates agents. It calls the model through the
`openai` client, so it **delegates inference**. It owns the agent run and tool
execution it drives directly, including the sandbox tools it ships.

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

Both delegation scenarios (`Agent.as_tool` and `handoff()`) propagate the
active agent name and delegation lineage through OpenTelemetry Context, and
the underlying `openai` client call boundary reads that context to record
`gen_ai.client.inference.usage.{input,output}_tokens` (with `gen_ai.agent.name`)
and `gen_ai.client.inference.usage.rollup.{input,output}_tokens`. Assertions
in `scenario.py` check own-spend and roll-up totals across both `return_to_caller`
and `pass_control` delegation.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| inference (`chat` span) | No — delegates to the `openai` client | ✅ Correctly not emitted |
| inference usage & roll-up metrics | No — owned by `openai`; recorded at the `openai` call boundary here to demonstrate reading delegation lineage from OTel Context | ✅ Demonstrated (via `openai` hook) |
| invoke_agent (internal) | Yes — each agent that `Runner.run` executes | ✅ Implemented |
| invoke_runner | Yes — `Runner.run` is the SDK entrypoint | ✅ Implemented |
| execute_tool | Yes — the SDK runs the function tool | ✅ Implemented |
| execute_tool (command) | Yes — the `Shell` sandbox capability runs a general command through `exec_command` | ✅ Implemented |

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
