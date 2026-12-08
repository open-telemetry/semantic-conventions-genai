# Client Inference Time To First Chunk Metric

> **[Semantic Convention](../../docs/gen-ai/client-inference.md#metric-gen_aiclientinferencetime_to_first_chunk)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [anthropic], [litellm], [openai] |
| gen_ai.provider.name | [anthropic], [litellm], [openai] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.request.model | [anthropic], [litellm], [openai] |
| server.port | [anthropic], [litellm], [openai] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.response.model | [anthropic], [litellm], [openai] |
| gen_ai.response.service_tier | [openai] |
| server.address | [anthropic], [litellm], [openai] |

[anthropic]: ../scenarios/anthropic/scenario.py
[litellm]: ../scenarios/litellm/scenario.py
[openai]: ../scenarios/openai/scenario.py
