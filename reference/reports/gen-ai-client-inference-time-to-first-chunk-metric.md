# Client Inference Time To First Chunk Metric

> **[Semantic Convention](../../docs/gen-ai/registry/metrics/gen_ai.client.inference.time_to_first_chunk.md)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [anthropic], [litellm], [ollama], [openai], [openai-agents] |
| gen_ai.provider.name | [anthropic], [litellm], [ollama], [openai], [openai-agents] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.agent.name | [openai-agents] |
| gen_ai.request.model | [anthropic], [litellm], [ollama], [openai], [openai-agents] |
| server.port | [anthropic], [litellm], [ollama], [openai], [openai-agents] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.response.model | [anthropic], [litellm], [ollama], [openai], [openai-agents] |
| gen_ai.response.service_tier | [openai], [openai-agents] |
| server.address | [anthropic], [litellm], [ollama], [openai], [openai-agents] |

[anthropic]: ../scenarios/anthropic/scenario.py
[litellm]: ../scenarios/litellm/scenario.py
[ollama]: ../scenarios/ollama/scenario.py
[openai]: ../scenarios/openai/scenario.py
[openai-agents]: ../scenarios/openai-agents/scenario.py
