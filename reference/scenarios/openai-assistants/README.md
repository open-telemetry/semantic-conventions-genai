# openai-assistants

The OpenAI Assistants API creates and runs assistants server-side. The client
owns the create-agent and invoke-agent client operations. Application code
executes function-tool calls locally and submits the outputs through the SDK.
The model call runs server-side inside the assistant run; the `file_search`
tool also runs server-side.

The non-streaming invocation span wraps `runs.create_and_poll`, including the
SDK's wait for a response, which may request tool outputs. Application tool
execution, resumption of the same run, and message retrieval happen outside
that span. The streaming span records output messages from the SDK stream.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| create_agent | Yes — creates the assistant | ✅ Implemented |
| invoke_agent (client) | Yes — runs the assistant (threads / runs) | ✅ Implemented, including streaming and a [duration histogram](../../../docs/gen-ai/registry/metrics/gen_ai.client.invoke_agent.duration.md) |
| execute_tool | No — application code runs function tools | ✅ Correctly not emitted |
| inference (`chat`) | No — runs server-side inside the assistant run | ✅ Correctly not emitted |
| retrieval | No — `file_search` runs server-side | ✅ Correctly not emitted |

The client agent invocation error handler records a correlated
`gen_ai.client.invoke_agent.exception` WARN log. This scenario does not exercise that path.

Endpoint coverage routes OpenAI SDK calls through a local gateway at `localhost`
to the mock backend at `127.0.0.1`. It verifies the configured gateway host and
port on the `create_agent` and `invoke_agent` CLIENT spans and the
`gen_ai.client.invoke_agent.duration` measurements.
