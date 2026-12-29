# mcp

The `mcp` Python SDK implements the **Model Context Protocol** client and
server over JSON-RPC. It owns the `mcp.client` and `mcp.server` spans and
the MCP client and server operation and active-request metrics
(`mcp.client.operation.duration`, `mcp.client.request.active`,
`mcp.server.operation.duration`, and `mcp.server.request.active`) at the
protocol request/response boundary, including tool discovery (`tools/list`),
tool calls (`tools/call`), prompt retrieval (`prompts/get`), and resource
reads (`resources/read`).

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| `mcp.client` (`mcp.client.operation.duration`, `mcp.client.request.active`) | Yes — MCP client per-request boundary (`ClientSession.send_request`) | ✅ Implemented |
| `mcp.server` (`mcp.server.operation.duration`, `mcp.server.request.active`) | Yes — MCP server request boundary (`ServerMiddleware`) | ✅ Implemented |
| `mcp.client.session.duration` | Yes — SDK client startup, initialization, and termination | ✅ Implemented |
| `mcp.server.session.duration` | Yes — SDK connection loop for the stateful Streamable HTTP session | ✅ Implemented |

The session histograms record one measurement per initialized session, with the negotiated MCP protocol version. They don't record the session ID.

The `tools/call` spans cover these tool results:

| Tool | `CallToolResult` | Recorded in `gen_ai.tool.call.result` |
| --- | --- | --- |
| `get_weather` | `structuredContent` and a text block that repeats it | `value` and `parts` (text) |
| `get_weather_map` | `structuredContent`, a text block that repeats it, and an image block | `value` and `parts` (text, image) |
| `get_weather_summary` | One text block | `parts` (text) |
| `get_weather_report` | A text block and an embedded `resource` block | `parts` (text, `_OTHER`); semantic conventions don't document a `resource` part, so the block keeps its original fields |
| `missing_tool` (not on the server) | `isError` and a text block | `parts` (text); `error.type` = `_OTHER` |
| `get_weather_alerts` | JSON-RPC error | Nothing; `error.type` and `rpc.status_code` |
