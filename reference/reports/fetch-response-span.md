# Fetch Response Span

> **[Semantic Convention](../../docs/gen-ai/registry/spans/gen_ai.fetch_response.client.md)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [openai] |
| gen_ai.provider.name | [openai] |
| gen_ai.response.id | [openai] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.request.stream | [openai] |
| gen_ai.request.stream_cursor | [openai] |
| gen_ai.response.status_code | [openai] |
| server.port | [openai] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.response.model | [openai] |
| gen_ai.response.status_reason | [openai] |
| gen_ai.usage.cache_read.input_tokens | [openai] |
| gen_ai.usage.cache_write.input_tokens | [openai] |
| gen_ai.usage.input_tokens | [openai] |
| gen_ai.usage.output_tokens | [openai] |
| gen_ai.usage.reasoning.output_tokens | [openai] |
| server.address | [openai] |

## Opt-In

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.output.messages | [openai] |
| gen_ai.output.messages_ref | [openai] |
| gen_ai.system_instructions | [openai] |
| gen_ai.system_instructions_ref | [openai] |
| gen_ai.tool.definitions | [openai] |
| gen_ai.tool.definitions_ref | [openai] |

[openai]: ../scenarios/openai/scenario.py
