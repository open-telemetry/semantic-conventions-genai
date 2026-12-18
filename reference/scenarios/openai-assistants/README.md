# openai-assistants

The OpenAI Assistants API creates and runs assistants server-side. The client
owns the create-agent and invoke-agent client operations. Application code
executes function-tool calls locally and submits the outputs through the SDK.
The model call runs server-side inside the assistant run; the `file_search`
tool also runs server-side.

Non-streaming invocation spans wrap `runs.create_and_poll` and
`runs.submit_tool_outputs_and_poll` separately, excluding application tool
execution and message retrieval. Only streaming invocation records output
messages, since those messages arrive within the SDK operation.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| create_agent | Yes — creates the assistant | ✅ Implemented |
| invoke_agent (client) | Yes — runs the assistant (threads / runs) | ✅ Implemented, including streaming and a [duration histogram](../../../docs/gen-ai/registry/metrics/gen_ai.client.invoke_agent.duration.md) |
| execute_tool | No — application code runs function tools | ✅ Correctly not emitted |
| inference (`chat`) | No — runs server-side inside the assistant run | ✅ Correctly not emitted |
| retrieval | No — `file_search` runs server-side | ✅ Correctly not emitted |

The client agent invocation error handler records a correlated
`gen_ai.client.invoke_agent.exception` WARN log. This scenario does not exercise that path.
