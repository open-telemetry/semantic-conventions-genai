# adk_a2a

Google ADK serves an agent over A2A and delegates model calls to its Gemini
client. It owns the served agent's invocation.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| `invoke_agent` (internal) | Yes, the served agent runs through ADK's `Agent.run_async` | ✅ Implemented |
| `chat` | No, model calls belong to the Gemini client | ✅ Correctly not emitted |
