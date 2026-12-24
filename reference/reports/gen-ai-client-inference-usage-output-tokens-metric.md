# Client Inference Usage Output Tokens Metric

> **[Semantic Convention](../../docs/gen-ai/registry/metrics/gen_ai.client.inference.usage.output_tokens.md)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [anthropic], [dspy], [google-genai], [groq], [litellm], [ollama], [openai], [openai-agents] |
| gen_ai.provider.name | [anthropic], [dspy], [google-genai], [groq], [litellm], [ollama], [openai], [openai-agents] |
| gen_ai.token.modality | [anthropic], [dspy], [google-genai], [groq], [litellm], [ollama], [openai], [openai-agents] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.agent.name | [openai-agents] |
| gen_ai.request.model | [anthropic], [dspy], [google-genai], [groq], [litellm], [ollama], [openai], [openai-agents] |
| server.port | [anthropic], [dspy], [groq], [litellm], [ollama], [openai], [openai-agents] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.response.model | [anthropic], [dspy], [google-genai], [groq], [litellm], [ollama], [openai], [openai-agents] |
| gen_ai.response.service_tier | [groq], [openai], [openai-agents] |
| server.address | [anthropic], [dspy], [groq], [litellm], [ollama], [openai], [openai-agents] |

[anthropic]: ../scenarios/anthropic/scenario.py
[dspy]: ../scenarios/dspy/scenario.py
[google-genai]: ../scenarios/google-genai/scenario.py
[groq]: ../scenarios/groq/scenario.py
[litellm]: ../scenarios/litellm/scenario.py
[ollama]: ../scenarios/ollama/scenario.py
[openai]: ../scenarios/openai/scenario.py
[openai-agents]: ../scenarios/openai-agents/scenario.py
