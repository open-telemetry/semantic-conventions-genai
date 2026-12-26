# Client Inference Time Per Output Chunk Metric

> **[Semantic Convention](../../docs/gen-ai/registry/metrics/gen_ai.client.inference.time_per_output_chunk.md)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [litellm], [openai], [openai-agents] |
| gen_ai.provider.name | [litellm], [openai], [openai-agents] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.agent.name | [openai-agents] |
| gen_ai.request.model | [litellm], [openai], [openai-agents] |
| server.port | [litellm], [openai], [openai-agents] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.request.service_tier | [openai] |
| gen_ai.response.model | [litellm], [openai], [openai-agents] |
| gen_ai.response.service_tier | [openai], [openai-agents] |
| server.address | [litellm], [openai], [openai-agents] |

[litellm]: ../scenarios/litellm/scenario.py
[openai]: ../scenarios/openai/scenario.py
[openai-agents]: ../scenarios/openai-agents/scenario.py
