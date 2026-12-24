# google-adk

The Google Agent Development Kit (ADK) is an agent framework. It calls models
through its model layer (e.g. `google-genai`), so it **delegates inference**. It
owns the agent, workflow, and tool operations it runs directly.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| inference (`chat`) | No — delegates to the model client (`google-genai`) | ✅ Correctly not emitted |
| invoke_agent (internal) | Yes — `BaseAgent.run_async` executes each agent | ✅ Implemented |
| invoke_runner | Yes — `Runner.run_async` is the SDK entrypoint | ✅ Implemented |
| execute_tool | Yes — ADK runs the tool | ✅ Implemented |
| memory | No — ADK's in-memory memory service runs in the same process, which memory conventions don't cover yet (#782) | ✅ Correctly not emitted |
| skills | Yes — `SkillToolset` runs the skill tools | ✅ Implemented |
