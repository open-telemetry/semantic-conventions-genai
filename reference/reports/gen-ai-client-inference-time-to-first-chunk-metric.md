# Client Inference Time To First Chunk Metric

> **[Semantic Convention](../../docs/gen-ai/client-inference.md#metric-gen_aiclientinferencetime_to_first_chunk)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [anthropic], [ollama], [openai] |
| gen_ai.provider.name | [anthropic], [ollama], [openai] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.request.model | [anthropic], [ollama], [openai] |
| server.port | [anthropic], [ollama], [openai] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.response.model | [anthropic], [ollama], [openai] |
| gen_ai.response.service_tier | [openai] |
| server.address | [anthropic], [ollama], [openai] |

[anthropic]: ../scenarios/anthropic/scenario.py
[ollama]: ../scenarios/ollama/scenario.py
[openai]: ../scenarios/openai/scenario.py
