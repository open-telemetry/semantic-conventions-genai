# Client Inference Time To First Chunk Metric

> **[Semantic Convention](../../docs/gen-ai/client-inference.md#metric-gen_aiclientinferencetime_to_first_chunk)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [anthropic], [ollama], [openai] |
| gen_ai.provider.name | [anthropic], [ollama], [openai] |
| gen_ai.operation.name | [anthropic], [openai], [openai-agents] |
| gen_ai.provider.name | [anthropic], [openai], [openai-agents] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.request.model | [anthropic], [ollama], [openai] |
| server.port | [anthropic], [ollama], [openai] |
| gen_ai.agent.name | [openai-agents] |
| gen_ai.request.model | [anthropic], [openai], [openai-agents] |
| server.port | [anthropic], [openai], [openai-agents] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.response.model | [anthropic], [ollama], [openai] |
| gen_ai.response.service_tier | [openai] |
| server.address | [anthropic], [ollama], [openai] |
| gen_ai.response.model | [anthropic], [openai], [openai-agents] |
| gen_ai.response.service_tier | [openai], [openai-agents] |
| server.address | [anthropic], [openai], [openai-agents] |

[anthropic]: ../scenarios/anthropic/scenario.py
[ollama]: ../scenarios/ollama/scenario.py
[openai]: ../scenarios/openai/scenario.py
[openai-agents]: ../scenarios/openai-agents/scenario.py
