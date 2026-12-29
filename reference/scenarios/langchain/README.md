# langchain

LangChain is an **orchestration framework**. It delegates the actual model call
to the underlying LLM client (e.g. `openai`), so it does **not** own inference —
that belongs to the LLM library and is captured as a child span. LangChain owns
the framework operations it performs directly: retrieval, planning, and tool
execution.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| inference (`chat`) | No — delegates to the LLM client (`openai`) | ✅ Correctly not emitted |
| invoke_workflow | Yes — chain/graph execution | ✅ Implemented |
| invoke_agent (internal) | Yes — `create_agent` agent run | ✅ Implemented |
| retrieval | Yes — retriever runs the retrieval | ✅ Implemented with a [duration histogram](../../../docs/gen-ai/registry/metrics/gen_ai.retrieval.duration.md) |
| plan | Yes — Plan-and-Execute planning phase | ✅ Implemented |
| execute_tool | Yes — `BaseTool.invoke()` runs the tool | ✅ Implemented with a [duration histogram](../../../docs/gen-ai/registry/metrics/gen_ai.execute_tool.duration.md) |
| execute_tool (command) | Yes — `ShellToolMiddleware`'s `shell` tool runs a general command | ✅ Implemented with the same duration histogram |
| agent lifecycle (`paused`, `checkpointed`, `resumed`) | Yes — `interrupt()` pauses the run at a persisted checkpoint and a later call resumes from it | ✅ Implemented |

The `invoke_agent` example assumes content capture is enabled.

`gen_ai.retrieval.top_k` is read from `VectorStoreRetriever.search_kwargs["k"]`.
Other retrievers have no common limit setting, and LangChain tracing metadata
doesn't include it, so callback-based instrumentation can't capture it.

Each tool call records `gen_ai.execute_tool.duration` in seconds using the
same elapsed time as its span. The shell tool also records the agent name
from LangChain's `lc_agent_name` metadata.

The scenario runs `get_forecast` twice. With `handle_tool_error=True`,
LangChain returns a `ToolMessage` with `status="error"` and no error code,
so the span and metric use `error.type="_OTHER"`. With error handling
disabled, both use the fully qualified `ToolException` type. Only the
raised exception produces a correlated `gen_ai.execute_tool.exception` WARN log.

The internal agent invocation error handler records a correlated
`gen_ai.invoke_agent.exception` WARN log. This scenario does not exercise that path.

The lifecycle events come from LangGraph's `GraphCallbackHandler.on_interrupt` and
`on_resume` callbacks and from wrapping the checkpointer passed to `compile()`.
`gen_ai.agent.pause.id` is the LangGraph `Interrupt.id`. `gen_ai.agent.checkpoint.id`
on `gen_ai.agent.paused` and `gen_ai.agent.resumed_from.id` are the checkpoint the run
paused at and resumed from, so the two calls are joined through that checkpoint. They
match only when nothing is written to the thread in between: after `update_state`,
LangGraph resumes from the update's checkpoint instead.
`gen_ai.agent.checkpointed` is recorded for every checkpoint LangGraph persists, which
is one per step. `gen_ai.agent.checkpoint.parent_id` is the checkpoint `put` was given
to extend, so a replay or a second resume from the same checkpoint shows as a branch.
A static breakpoint (`interrupt_before`/`interrupt_after`) fires `on_interrupt` with no
`Interrupt`, so its `gen_ai.agent.paused` carries only the checkpoint id, and the resume
is joined to it through that checkpoint.
A node that calls `interrupt()` twice pauses twice on the same checkpoint, because the
second interrupt is raised before a new checkpoint is written. The two
`gen_ai.agent.paused` events have different pause ids and the same checkpoint id, and
both resumes name that checkpoint, so the checkpoint alone does not tell the two
pauses apart.

Not captured:

- `gen_ai.agent.execution.id`: LangGraph has no id that spans the interrupted call and
  the call that resumes it. `thread_id` is reused across runs and the callback
  `run_id` changes on resume.
- `gen_ai.agent.pause.reason`: the `interrupt()` payload is application-defined.
- `gen_ai.agent.pause.id` on `gen_ai.agent.checkpointed` and `gen_ai.agent.resumed`:
  the checkpointer and the resume callback do not carry the interrupt.
- `gen_ai.agent.pause.id` on a static breakpoint: LangGraph does not identify that
  pause.
