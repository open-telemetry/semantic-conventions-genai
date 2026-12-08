# Client Inference Time Per Output Chunk Metric

> **[Semantic Convention](../../docs/gen-ai/client-inference.md#metric-gen_aiclientinferencetime_per_output_chunk)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [litellm], [openai] |
| gen_ai.provider.name | [litellm], [openai] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.request.model | [litellm], [openai] |
| server.port | [litellm], [openai] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.response.model | [litellm], [openai] |
| gen_ai.response.service_tier | [openai] |
| server.address | [litellm], [openai] |

[litellm]: ../scenarios/litellm/scenario.py
[openai]: ../scenarios/openai/scenario.py
