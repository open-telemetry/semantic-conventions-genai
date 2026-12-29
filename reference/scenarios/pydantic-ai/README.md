# pydantic-ai

Pydantic AI is an agent framework. It calls the model through a model provider,
so it **delegates inference**. It owns the agent run and tool execution it
drives directly.

Tool spans wrap `FunctionToolset.call_tool` in both the base and approval
cases. Only the base case opts into recording arguments and results.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| inference (`chat`) | No — delegates to the model provider (e.g. `openai`) | ✅ Correctly not emitted |
| invoke_agent (internal) | Yes — `Agent.run` | ✅ Implemented |
| execute_tool | Yes — the agent runs the tool | ✅ Implemented |

The authorization cases exercise Pydantic AI's deferred tool approval: a
tool declared `requires_approval=True` ends the run in a
`DeferredToolRequests` output, and the caller resumes with a per-call
approval or denial. The reference instrumentation records one
`gen_ai.authorization.decision` log event per decision evaluation and
carries `gen_ai.authorization.decision.id` on the `execute_tool` span of an
approved call. Covered: approval with and without a model-supplied call id,
denial (no tool span), parallel calls to the same tool with split decisions,
retries with a new and with a reused decision id, an async decision recorded
after the agent span has ended, and an approved decision that is never
executed.

The SDK supplies the deferred call, approval result and runtime call ID.
The reference uses a per-resumption map to join each approved dispatch to
its decision. The scenario scripts the decision IDs, human decider and
call ID origins. A runtime ID alone cannot establish who supplied it.
The decision with no resumption is visible only at the approval source.

The tool execution error handler records a correlated
`gen_ai.execute_tool.exception` WARN log. This scenario does not exercise that path.

The internal agent invocation error handler records a correlated
`gen_ai.invoke_agent.exception` WARN log. This scenario does not exercise that path.
