# Client Inference Cache Read Input Tokens Metric

> **[Semantic Convention](../../docs/gen-ai/registry/metrics/gen_ai.client.inference.usage.cache_read.input_tokens.md)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [anthropic], [google-genai], [groq], [litellm], [ollama], [openai], [openai-agents] |
| gen_ai.provider.name | [anthropic], [google-genai], [groq], [litellm], [ollama], [openai], [openai-agents] |
| gen_ai.token.modality | [anthropic], [google-genai], [groq], [litellm], [ollama], [openai], [openai-agents] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.agent.name | [openai-agents] |
| gen_ai.request.model | [anthropic], [google-genai], [groq], [litellm], [ollama], [openai], [openai-agents] |
| server.port | [anthropic], [groq], [litellm], [ollama], [openai], [openai-agents] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.response.model | [anthropic], [google-genai], [groq], [litellm], [ollama], [openai], [openai-agents] |
| gen_ai.response.service_tier | [openai], [openai-agents] |
| server.address | [anthropic], [groq], [litellm], [ollama], [openai], [openai-agents] |

[anthropic]: ../scenarios/anthropic/scenario.py
[google-genai]: ../scenarios/google-genai/scenario.py
[groq]: ../scenarios/groq/scenario.py
[litellm]: ../scenarios/litellm/scenario.py
[ollama]: ../scenarios/ollama/scenario.py
[openai]: ../scenarios/openai/scenario.py
[openai-agents]: ../scenarios/openai-agents/scenario.py
