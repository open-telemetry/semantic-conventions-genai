# agent-framework

Microsoft Agent Framework runs agents, workflows, and tools in process. It calls
models through the OpenAI SDK, so it **delegates inference**.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| inference (`chat`) | No, the chat clients delegate to the OpenAI SDK | ✅ Correctly not emitted |
| invoke_agent (internal) | Yes, agent middleware observes `Agent.run` | ✅ Implemented |
| invoke_workflow | Yes, `Workflow.run` exposes the workflow name | ✅ Implemented |
| execute_tool | Yes, the tool loop calls `FunctionTool.invoke` | ✅ Implemented |
| skills | Yes, `SkillsProvider` creates the tools for loading a skill, reading a resource, and running a script | ✅ Implemented |
