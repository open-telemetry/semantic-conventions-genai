# Client Inference Usage Output Tokens Metric

> **[Semantic Convention](../../docs/gen-ai/gen-ai-token-metrics.md#metric-gen_aiclientinferenceusageoutput_tokens)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [anthropic], [google-genai], [groq], [ollama], [openai] |
| gen_ai.provider.name | [anthropic], [google-genai], [groq], [ollama], [openai] |
| gen_ai.token.modality | [anthropic], [google-genai], [groq], [ollama], [openai] |
| gen_ai.operation.name | [anthropic], [google-genai], [groq], [openai], [openai-agents] |
| gen_ai.provider.name | [anthropic], [google-genai], [groq], [openai], [openai-agents] |
| gen_ai.token.modality | [anthropic], [google-genai], [groq], [openai], [openai-agents] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.request.model | [anthropic], [google-genai], [groq], [ollama], [openai] |
| server.port | [anthropic], [groq], [ollama], [openai] |
| gen_ai.agent.name | [openai-agents] |
| gen_ai.request.model | [anthropic], [google-genai], [groq], [openai], [openai-agents] |
| server.port | [anthropic], [groq], [openai], [openai-agents] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.response.model | [anthropic], [google-genai], [groq], [ollama], [openai] |
| gen_ai.response.service_tier | [groq], [openai] |
| server.address | [anthropic], [groq], [ollama], [openai] |
| gen_ai.response.model | [anthropic], [google-genai], [groq], [openai], [openai-agents] |
| gen_ai.response.service_tier | [groq], [openai], [openai-agents] |
| server.address | [anthropic], [groq], [openai], [openai-agents] |

[anthropic]: ../scenarios/anthropic/scenario.py
[google-genai]: ../scenarios/google-genai/scenario.py
[groq]: ../scenarios/groq/scenario.py
[ollama]: ../scenarios/ollama/scenario.py
[openai]: ../scenarios/openai/scenario.py
[openai-agents]: ../scenarios/openai-agents/scenario.py
