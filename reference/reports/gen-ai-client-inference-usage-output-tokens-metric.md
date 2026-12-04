# Client Inference Usage Output Tokens Metric

> **[Semantic Convention](../../docs/gen-ai/gen-ai-token-metrics.md#metric-gen_aiclientinferenceusageoutput_tokens)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [anthropic], [dspy], [google-genai], [groq], [litellm], [openai] |
| gen_ai.provider.name | [anthropic], [dspy], [google-genai], [groq], [litellm], [openai] |
| gen_ai.token.modality | [anthropic], [dspy], [google-genai], [groq], [litellm], [openai] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.request.model | [anthropic], [dspy], [google-genai], [groq], [litellm], [openai] |
| server.port | [anthropic], [dspy], [groq], [litellm], [openai] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.response.model | [anthropic], [dspy], [google-genai], [groq], [litellm], [openai] |
| gen_ai.response.service_tier | [groq], [openai] |
| server.address | [anthropic], [dspy], [groq], [litellm], [openai] |

[anthropic]: ../scenarios/anthropic/scenario.py
[dspy]: ../scenarios/dspy/scenario.py
[google-genai]: ../scenarios/google-genai/scenario.py
[groq]: ../scenarios/groq/scenario.py
[litellm]: ../scenarios/litellm/scenario.py
[openai]: ../scenarios/openai/scenario.py
