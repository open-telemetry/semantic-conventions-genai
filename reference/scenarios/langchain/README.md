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
| retrieval | Yes — retriever runs the retrieval | ✅ Implemented with a [duration histogram](../../../docs/gen-ai/retrieval.md#metric-gen_airetrievalduration) |
| plan | Yes — Plan-and-Execute planning phase | ✅ Implemented |
| execute_tool | Yes — `BaseTool.invoke()` runs the tool | ✅ Implemented |
| execute_tool (command) | Yes — `ShellToolMiddleware`'s `shell` tool runs a general command | ✅ Implemented |
| agent lifecycle (`paused`, `checkpointed`, `resumed`) | Yes — `interrupt()` pauses the run at a persisted checkpoint and a later call resumes from it | ✅ Implemented |

The `invoke_agent` example assumes content capture is enabled.

`gen_ai.retrieval.top_k` is read from `VectorStoreRetriever.search_kwargs["k"]`.
Other retrievers have no common limit setting, and LangChain tracing metadata
doesn't include it, so callback-based instrumentation can't capture it.

The tool execution error handlers record a correlated
`gen_ai.execute_tool.exception` WARN log. This scenario does not exercise those paths.

The internal agent invocation error handler records a correlated
`gen_ai.invoke_agent.exception` WARN log. This scenario does not exercise that path.

The lifecycle events come from LangGraph's `GraphCallbackHandler.on_interrupt` and
`on_resume` callbacks. The resuming call gets a new `run_id`, so
`gen_ai.agent.execution.id` is the id of the run's `input` checkpoint, which the
checkpoints of both the paused and the resumed call descend from.
`gen_ai.agent.pause.id` is the LangGraph `Interrupt.id`, and
`gen_ai.agent.checkpoint.id` and `gen_ai.agent.resumed_from.id` are the checkpoint
the run paused at and resumed from. `gen_ai.agent.pause.reason` is not set: the
`interrupt()` payload is application-defined, so LangGraph cannot tell why the run
paused.

The execution id needs the `input` checkpoint to be persisted, which LangGraph does
not do with `durability="exit"`. The resumed checkpoint is the one the run paused at
only when nothing is written to the thread in between; after `update_state`, LangGraph
resumes from the update's checkpoint instead. Static breakpoints
(`interrupt_before`/`interrupt_after`) fire `on_interrupt` with no `Interrupt`, so
there is no pause id to report. Only the pause checkpoint is reported as
`gen_ai.agent.checkpointed`, although LangGraph saves one at every step, because it
is the checkpoint the run resumes from.
