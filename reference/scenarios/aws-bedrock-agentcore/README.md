# aws-bedrock-agentcore

AWS Bedrock AgentCore is a suite of services (Memory, Runtime, Gateway,
built-in tools). The boto3 clients own the client operations they make against
these services.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| memory | Yes — AgentCore Memory store / record create, update, search, delete | ✅ Implemented |
| invoke_agent (client) | Yes — `InvokeAgentRuntime` invokes the remote agent | ❌ Not implemented |
| create_agent | No — `CreateAgentRuntime` deploys a container, not an agent configuration | ➖ Out of scope |
| execute_tool | Yes — `InvokeCodeInterpreter` / `InvokeBrowser` built-in tools | ❌ Not implemented |
| inference (`chat`) | No — runs remotely inside the agent runtime | ✅ Correctly not emitted |
