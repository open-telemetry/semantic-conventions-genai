# openai-agents

The OpenAI Agents SDK orchestrates agents. It calls the model through the
`openai` client, so it **delegates inference**. It owns the agent run and tool
execution it drives directly, including the sandbox tools it ships.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| inference (`chat`) spans and events | No - delegates to the `openai` client | ✅ Correctly not emitted |
| inference metrics (client layer) | Exception - wrapped `openai` client records `gen_ai.client.inference.*` metrics to exercise in-process `gen_ai.agent.name` propagation | ✅ Implemented |
| invoke_agent (internal) | Yes — each agent that `Runner.run` executes | ✅ Implemented |
| invoke_runner | Yes — `Runner.run` is the SDK entrypoint | ✅ Implemented |
| execute_tool | Yes — the SDK runs the function tool | ✅ Implemented |
| execute_tool (command) | Yes — the `Shell` sandbox capability runs a general command through `exec_command` | ✅ Implemented |
