`mcp.client` and `mcp.server` spans SHOULD set span status to `ERROR` when a `tools/call` response returns a `CallToolResult` with `isError` set to `true`.
