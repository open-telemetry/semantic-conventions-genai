# anthropic

The `anthropic` client is a **model-call boundary**: it calls the Messages API
directly, so it owns inference. Its tool runner executes tools. The same client
drives the **Managed Agents** service, where agents run server-side, so it owns
the create-agent and invoke-agent client operations.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| inference (`chat`) | Yes — Messages API, calls the model directly | ✅ Implemented |
| execute_tool | Yes — the SDK tool runner (`beta.messages.tool_runner`) executes tools | ✅ Implemented |
| create_agent | Yes — Managed Agents `beta.agents.create` | ✅ Implemented |
| invoke_agent (client) | Yes — a Managed Agents session runs the remote agent | ❌ Not implemented |
| memory | Yes — Managed Agents memory stores | ❌ Not implemented |
