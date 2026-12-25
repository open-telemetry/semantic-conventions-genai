# Client Inference Operation Output Tokens Metric

> **[Semantic Convention](../../docs/gen-ai/registry/metrics/gen_ai.client.inference.operation.output_tokens.md)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [anthropic], [azure-ai-inference], [azure-openai], [dspy], [google-genai], [groq], [litellm], [mistralai], [openai], [openai-agents] |
| gen_ai.provider.name | [anthropic], [azure-ai-inference], [azure-openai], [dspy], [google-genai], [groq], [litellm], [mistralai], [openai], [openai-agents] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.agent.name | [openai-agents] |
| gen_ai.request.model | [anthropic], [azure-ai-inference], [azure-openai], [dspy], [google-genai], [groq], [litellm], [mistralai], [openai], [openai-agents] |
| server.port | [anthropic], [azure-ai-inference], [azure-openai], [dspy], [groq], [litellm], [mistralai], [openai], [openai-agents] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.response.cached | [dspy], [litellm] |
| gen_ai.response.model | [anthropic], [azure-ai-inference], [azure-openai], [dspy], [google-genai], [groq], [litellm], [mistralai], [openai], [openai-agents] |
| gen_ai.response.service_tier | [azure-openai], [groq], [openai], [openai-agents] |
| server.address | [anthropic], [azure-ai-inference], [azure-openai], [dspy], [groq], [litellm], [mistralai], [openai], [openai-agents] |

[anthropic]: ../scenarios/anthropic/scenario.py
[azure-ai-inference]: ../scenarios/azure-ai-inference/scenario.py
[azure-openai]: ../scenarios/azure-openai/scenario.py
[dspy]: ../scenarios/dspy/scenario.py
[google-genai]: ../scenarios/google-genai/scenario.py
[groq]: ../scenarios/groq/scenario.py
[litellm]: ../scenarios/litellm/scenario.py
[mistralai]: ../scenarios/mistralai/scenario.py
[openai]: ../scenarios/openai/scenario.py
[openai-agents]: ../scenarios/openai-agents/scenario.py
