# Client Inference Cache Read Input Tokens Metric

> **[Semantic Convention](../../docs/gen-ai/gen-ai-token-metrics.md#metric-gen_aiclientinferenceusagecache_readinput_tokens)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [anthropic], [google-adk], [google-genai], [groq], [openai] |
| gen_ai.provider.name | [anthropic], [google-adk], [google-genai], [groq], [openai] |
| gen_ai.token.modality | [anthropic], [google-adk], [google-genai], [groq], [openai] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.agent.name | [google-adk] |
| gen_ai.request.model | [anthropic], [google-adk], [google-genai], [groq], [openai] |
| server.port | [anthropic], [google-adk], [groq], [openai] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.response.model | [anthropic], [google-adk], [google-genai], [groq], [openai] |
| gen_ai.response.service_tier | [openai] |
| server.address | [anthropic], [google-adk], [groq], [openai] |

[anthropic]: ../scenarios/anthropic/scenario.py
[google-adk]: ../scenarios/google-adk/scenario.py
[google-genai]: ../scenarios/google-genai/scenario.py
[groq]: ../scenarios/groq/scenario.py
[openai]: ../scenarios/openai/scenario.py
