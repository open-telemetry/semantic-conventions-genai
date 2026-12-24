# mistralai

The `mistralai` client is a **model-call boundary**: it calls the model
directly, so it owns inference and embeddings. Tools run in application code.
The same client drives Mistral's hosted **Agents** and **Workflows** services,
so it owns the create-agent and invoke-agent client operations.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| inference (`chat`) | Yes — calls the model directly | ✅ Implemented |
| embeddings | Yes — calls the model directly | ✅ Implemented |
| execute_tool | No — the client returns tool calls but doesn't execute them; the tool runs in app code | ➖ Not instrumentable |
| create_agent | Yes — hosted Agents API `beta.agents.create` | ✅ Implemented |
| invoke_agent (client) | Yes — `beta.conversations.start` runs the remote agent | ❌ Not implemented |
| invoke_workflow | Yes — hosted Workflows API | ❌ Not implemented |
