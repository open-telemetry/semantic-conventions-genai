# mcp

The `mcp` Python SDK implements the **Model Context Protocol** client and
server over JSON-RPC. It owns the `mcp.client` and `mcp.server` spans and
the `mcp.client.operation.duration` and `mcp.server.operation.duration`
metrics at the protocol request/response boundary, including tool discovery
(`tools/list`), tool calls (`tools/call`), prompt retrieval (`prompts/get`),
and resource reads (`resources/read`).

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| `mcp.client` (`mcp.client.operation.duration`) | Yes — MCP client per-request boundary (`ClientSession.send_request`) | ✅ Implemented |
| `mcp.server` (`mcp.server.operation.duration`) | Yes — MCP server request boundary (`ServerMiddleware`) | ✅ Implemented |
| `mcp.server` client identity, legacy session | Yes — `mcp.client.name` and `mcp.client.version` from the `initialize` `clientInfo`, on every server span after `initialize` | ✅ Implemented |
| `mcp.server` client identity, 2026-07-28 `tools/list` | Yes — set from the request's `io.modelcontextprotocol/clientInfo` metadata, and absent when the request omits it | ✅ Implemented |
| `mcp.client.session.duration` | Yes — SDK client startup, initialization, and termination | ✅ Implemented |
| `mcp.server.session.duration` | Yes — SDK connection loop for the stateful Streamable HTTP session | ✅ Implemented |

The session histograms record one measurement per initialized session, with the negotiated MCP protocol version. They don't record the session ID.
