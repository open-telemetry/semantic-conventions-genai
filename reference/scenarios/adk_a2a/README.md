# adk_a2a

Google ADK serves an agent over A2A and delegates model calls to its Gemini client. The scenario invokes the served agent with a real A2A client.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| `invoke_agent` (internal) | Yes, the served agent and coordinator run through ADK's `Agent.run_async` | Implemented |
| `invoke_agent` (client) | Yes, `RemoteA2aAgent.run_async` invokes a remote A2A agent | Implemented |
| `chat` | No, model calls belong to the Gemini client | Not emitted |

The scenario suppresses SDK telemetry and wraps `Agent.run_async` in a
reference span. It reads the configured model from the agent and gets token
counts and the finish reason from ADK events before they become A2A responses.

The span and duration metric record `gen_ai.main_agent.name` propagated through
the shared Context API, and the duration metric records the same duration and
model as the span. The scenario uses ADK's `before_model_callback` to count
model calls. The agent has no tools configured, so the scenario does not record
a tool-call count.

The span's `gen_ai.main_agent` resource gets its name and description from the
served AgentCard. The ID comes from `GEN_AI_MAIN_AGENT_ID` when set, or from
the AgentCard URL otherwise.

The `remote_delegation` scenario also runs a local ADK coordinator agent
(`travel_coordinator`) that delegates to the served `travel_assistant` via
`RemoteA2aAgent`, counting the coordinator's model calls and tool executions
(excluding the remote assistant's work) and exercising `gen_ai.main_agent.name`
propagation onto the `gen_ai.client.invoke_agent` span and
`gen_ai.client.invoke_agent.duration` metric (parsing `server.address` and
`server.port` from `RemoteA2aAgent`'s `AgentCard` URL).
