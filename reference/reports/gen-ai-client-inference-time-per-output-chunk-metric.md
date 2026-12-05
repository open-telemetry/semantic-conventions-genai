# Client Inference Time Per Output Chunk Metric

> **[Semantic Convention](../../docs/gen-ai/registry/metrics/gen_ai.client.inference.time_per_output_chunk.md)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [openai] |
| gen_ai.provider.name | [openai] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.request.model | [openai] |
| server.port | [openai] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.response.model | [openai] |
| gen_ai.response.service_tier | [openai] |
| server.address | [openai] |

[openai]: ../scenarios/openai/scenario.py
