# google-adk

The Google Agent Development Kit (ADK) is an agent framework. It calls models
through its model layer (e.g. `google-genai`), so it **delegates inference**. It
owns the agent, workflow, and tool operations it runs directly.

The scenario excludes ADK's native spans, metrics, and logs from the reference capture.
The agent span and duration use the same interval at `BaseAgent.run_async`.
Agent invocations propagate `gen_ai.agent.name` and `gen_ai.main_agent.name`
via the shared OpenTelemetry Context API (including across `AgentTool`
delegation, following standard context propagation without special-casing
`pass_control` handoffs) and record `gen_ai.main_agent.name` on
`gen_ai.invoke_agent.internal` spans as well as `gen_ai.invoke_agent.duration`,
`gen_ai.invoke_agent.inference_calls`, and `gen_ai.invoke_agent.tool_calls`.
Runner spans and durations cover `Runner.run_async` separately. Each tool duration
matches its `execute_tool` span, including when a skill tool reports a failure in its result.
Each agent invocation counts the tool executions and `Gemini.generate_content_async`
calls it makes. The tool count is recorded only if ADK made a client-side tool
available to the agent, including built-in transfer tools. Nested agents have
their own counts, and HTTP retries inside one model call do not add to the count.

The agent-as-tool scenario records the caller's session ID on the tool span.
The specialist span wraps ADK's actual agent execution, after tool argument
validation. Both agents record finish reasons and accumulated token usage from
their own ADK events, filtered by `event.author`.
The scenario checks the two agents' call counts, parent spans, and matching
span and metric durations.

The native handoff scenario registers `sub_agents` and instruments
`TransferToAgentTool.run_async`. The caller comes from `ToolContext.agent_name`,
and the target comes from `ToolContext.actions.transfer_to_agent` after the
tool executes. The transfer records `pass_control`; the target's separate
`BaseAgent.run_async` span starts after the transfer tool returns.

The scenario records `process.exit.code` from the skill tool result when a script ran.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| inference (`chat`) | No — delegates to the model client (`google-genai`) | ✅ Correctly not emitted |
| invoke_agent (internal) | Yes — `BaseAgent.run_async` executes each agent | ✅ Span, duration and call counts |
| invoke_runner | Yes — `Runner.run_async` is the SDK entrypoint | ✅ Span and duration |
| execute_tool | Yes — ADK runs the tool | ✅ Span and duration |
| memory | No — ADK's in-memory memory service runs in the same process, which memory conventions don't cover yet (#782) | ✅ Correctly not emitted |
| skills | Yes — `SkillToolset` runs the skill tools | ✅ Implemented |

The tool execution error handlers record a correlated
`gen_ai.execute_tool.exception` WARN log. This scenario does not exercise those paths.

The internal agent invocation error handlers record a correlated
`gen_ai.invoke_agent.exception` WARN log. This scenario does not exercise those paths.
