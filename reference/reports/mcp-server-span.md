# MCP Server Span

> **[Semantic Convention](../../docs/mcp/registry/spans/mcp.server.md)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| mcp.method.name | [mcp] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.prompt.name | [mcp] |
| gen_ai.tool.name | [mcp] |
| jsonrpc.request.id | [mcp] |
| mcp.resource.uri | [mcp] |
| rpc.status_code | [mcp] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| client.address | [mcp] |
| client.port | [mcp] |
| gen_ai.operation.name | [mcp] |
| jsonrpc.protocol.version | (none) |
| mcp.client.name | [mcp] |
| mcp.client.version | [mcp] |
| mcp.protocol.version | [mcp] |
| mcp.session.id | [mcp] |
| network.protocol.name | [mcp] |
| network.protocol.version | [mcp] |
| network.transport | [mcp] |

## Opt-In

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.prompt.variables | [mcp] |
| gen_ai.prompt.variables_ref | [mcp] |
| gen_ai.tool.call.arguments | [mcp] |
| gen_ai.tool.call.arguments_ref | [mcp] |
| gen_ai.tool.call.result | [mcp] |
| gen_ai.tool.call.result_ref | [mcp] |

[mcp]: ../scenarios/mcp/scenario.py
