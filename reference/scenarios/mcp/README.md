# mcp

The `mcp` Python SDK implements the **Model Context Protocol** client and
server over JSON-RPC. It owns the MCP client and server operations at the
protocol request/response boundary.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| `mcp.client` (`mcp.client.operation.duration`) | Yes — MCP client per-request boundary (`ClientSession.send_request`) | ✅ Implemented |
| `mcp.server` (`mcp.server.operation.duration`) | Yes — MCP server request boundary (`ServerMiddleware`) | ✅ Implemented |
| `mcp.client.session.duration` | Yes — SDK client startup, initialization, and termination | ✅ Implemented |
| `mcp.server.session.duration` | Yes — SDK connection loop for the stateful Streamable HTTP session | ✅ Implemented |
