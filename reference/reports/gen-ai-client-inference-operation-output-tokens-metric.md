# Client Inference Operation Output Tokens Metric

> **[Semantic Convention](../../docs/gen-ai/gen-ai-token-metrics.md#metric-gen_aiclientinferenceoperationoutput_tokens)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [anthropic], [azure-openai], [dspy], [google-genai], [groq], [litellm], [openai] |
| gen_ai.provider.name | [anthropic], [azure-openai], [dspy], [google-genai], [groq], [litellm], [openai] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.request.model | [anthropic], [azure-openai], [dspy], [google-genai], [groq], [litellm], [openai] |
| server.port | [anthropic], [azure-openai], [dspy], [groq], [litellm], [openai] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.response.model | [anthropic], [azure-openai], [dspy], [google-genai], [groq], [litellm], [openai] |
| gen_ai.response.service_tier | [azure-openai], [groq], [openai] |
| server.address | [anthropic], [azure-openai], [dspy], [groq], [litellm], [openai] |

[anthropic]: ../scenarios/anthropic/scenario.py
[azure-openai]: ../scenarios/azure-openai/scenario.py
[dspy]: ../scenarios/dspy/scenario.py
[google-genai]: ../scenarios/google-genai/scenario.py
[groq]: ../scenarios/groq/scenario.py
[litellm]: ../scenarios/litellm/scenario.py
[openai]: ../scenarios/openai/scenario.py
