# crewai

CrewAI is an **agent framework**. A crew is a workflow that invokes agents,
which call tools and plan. It delegates the actual model call to the underlying
LLM client, so it does **not** own inference — that belongs to the LLM library
and is captured as a child span.

Tool spans wrap `Tool.run`, which CrewAI calls for native function calls in
both crew and standalone agent runs, rather than instrumenting application
callbacks.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| inference (`chat`) | No — delegates to the LLM client | ✅ Correctly not emitted |
| invoke_agent (internal) | Yes — `Agent.execute_task` and `Agent.kickoff` | ✅ Implemented |
| invoke_workflow | Yes — crew execution (`Crew.kickoff`) | ✅ Implemented |
| plan | Yes — `CrewPlanner` planning phase | ✅ Implemented |
| execute_tool | Yes — CrewAI runs the tool | ✅ Implemented |

The crew runs locally without A2A. Each `Agent.execute_task` invocation
records its own `Task.id` as `gen_ai.task.id` and the agent's configured
generation settings, including the requested choice count (`n=2`).
The finish reasons follow the choices actually returned by the final
completion, in order.

The travel planner receives the weather report implicitly.
Only the editor explicitly selects the research and planning tasks in
`Task.context`, so only its span records both IDs in
`gen_ai.request.reference_task_ids`. The workflow and the text-only
`Agent.kickoff` call record neither task attribute.

The tool execution error handler records a correlated
`gen_ai.execute_tool.exception` WARN log. This scenario does not exercise that path.

The internal agent invocation error handler records a correlated
`gen_ai.invoke_agent.exception` WARN log. This scenario does not exercise that path.
