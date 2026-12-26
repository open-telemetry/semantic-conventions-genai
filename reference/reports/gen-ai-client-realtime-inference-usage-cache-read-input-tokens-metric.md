# Client Realtime Inference Cache Read Input Tokens Metric

> **[Semantic Convention](../../docs/gen-ai/registry/metrics/gen_ai.client.realtime_inference.usage.cache_read.input_tokens.md)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [openai][openai@openai-realtime] |
| gen_ai.provider.name | [openai][openai@openai-realtime] |
| gen_ai.token.modality | [openai][openai@openai-realtime] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.request.model | [openai][openai@openai-realtime] |
| server.port | [openai][openai@openai-realtime] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.response.model | [openai][openai@openai-realtime] |
| server.address | [openai][openai@openai-realtime] |

[openai@openai-realtime]: ../scenarios/openai-realtime/scenario.py
