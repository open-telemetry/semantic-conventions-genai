# agent-framework

Microsoft Agent Framework runs agents, workflows, and tools in process. This
scenario disables the framework's native OpenTelemetry spans, metrics, and logs
with `disable_instrumentation()` and records spans at the framework's execution
boundaries.

The chat clients still call the mock server through the OpenAI SDK. Model-call
spans and duration belong to the [OpenAI scenario](../openai/README.md).

The weather tool returns a structured forecast that the scenario records as
`gen_ai.tool.call.result`. The skill tools return plain text, so their spans
omit this attribute, which only accepts objects.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| inference (`chat`) | No, the chat clients delegate to the OpenAI SDK | ➖ Delegated |
| invoke_agent (internal) | Yes, agent middleware observes `Agent.run` | ✅ Implemented |
| invoke_workflow | Yes, `Workflow.run` exposes the workflow name | ✅ Implemented |
| execute_tool | Yes, the tool loop calls `FunctionTool.invoke` | ✅ Implemented |
| skills | Yes, `SkillsProvider` creates the tools for loading a skill, reading a resource, and running a script | ✅ Implemented |
