# Client Inference Time To First Chunk Metric

> **[Semantic Convention](../../docs/gen-ai/registry/metrics/gen_ai.client.inference.time_to_first_chunk.md)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [anthropic], [litellm], [openai], [openai-agents] |
| gen_ai.provider.name | [anthropic], [litellm], [openai], [openai-agents] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.agent.name | [openai-agents] |
| gen_ai.request.model | [anthropic], [litellm], [openai], [openai-agents] |
| server.port | [anthropic], [litellm], [openai], [openai-agents] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.request.service_tier | [openai] |
| gen_ai.response.model | [anthropic], [litellm], [openai], [openai-agents] |
| gen_ai.response.service_tier | [openai], [openai-agents] |
| server.address | [anthropic], [litellm], [openai], [openai-agents] |

[anthropic]: ../scenarios/anthropic/scenario.py
[litellm]: ../scenarios/litellm/scenario.py
[openai]: ../scenarios/openai/scenario.py
[openai-agents]: ../scenarios/openai-agents/scenario.py
