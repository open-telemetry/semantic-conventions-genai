# adk_a2a

Google ADK serves an agent over A2A and delegates model calls to its Gemini client. The scenario invokes the served agent with a real A2A client.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| `invoke_agent` (internal) | Yes, the served agent runs through ADK's `Agent.run_async` | Implemented |
| `chat` | No, model calls belong to the Gemini client | Not emitted |

The scenario suppresses SDK telemetry and wraps `Agent.run_async` in a
reference span. It reads the configured model from the agent and gets token
counts and the finish reason from ADK events before they become A2A responses.

The duration metric records the same duration and model as the span. The
scenario uses ADK's callbacks to count model and tool calls for that invocation.
The mock response completes after one model call without executing a tool.

The span's `gen_ai.main_agent` resource gets its name and description from the
served AgentCard. The ID comes from `GEN_AI_MAIN_AGENT_ID` when set, or from
the AgentCard URL otherwise.
