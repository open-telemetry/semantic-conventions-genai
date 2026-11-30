# Client Inference Reasoning Output Tokens Metric

> **[Semantic Convention](../../docs/gen-ai/gen-ai-token-metrics.md#metric-gen_aiclientinferenceusagereasoningoutput_tokens)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [google-adk], [google-genai], [groq], [openai] |
| gen_ai.provider.name | [google-adk], [google-genai], [groq], [openai] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.agent.name | [google-adk] |
| gen_ai.request.model | [google-adk], [google-genai], [groq], [openai] |
| server.port | [google-adk], [groq], [openai] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.response.model | [google-adk], [google-genai], [groq], [openai] |
| gen_ai.response.service_tier | [openai] |
| server.address | [google-adk], [groq], [openai] |

[google-adk]: ../scenarios/google-adk/scenario.py
[google-genai]: ../scenarios/google-genai/scenario.py
[groq]: ../scenarios/groq/scenario.py
[openai]: ../scenarios/openai/scenario.py
