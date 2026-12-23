# Client Inference Duration Metric

> **[Semantic Convention](../../docs/gen-ai/registry/metrics/gen_ai.client.inference.duration.md)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [anthropic], [dspy], [groq], [litellm], [openai], [openai-agents] |
| gen_ai.provider.name | [anthropic], [dspy], [groq], [litellm], [openai], [openai-agents] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.agent.name | [openai-agents] |
| gen_ai.request.model | [anthropic], [dspy], [groq], [litellm], [openai], [openai-agents] |
| gen_ai.response.status_code | [anthropic], [dspy], [groq], [litellm], [openai], [openai-agents] |
| server.port | [anthropic], [dspy], [groq], [litellm], [openai], [openai-agents] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.response.cached | [dspy], [litellm] |
| gen_ai.response.model | [anthropic], [dspy], [groq], [litellm], [openai], [openai-agents] |
| gen_ai.response.service_tier | [groq], [openai], [openai-agents] |
| gen_ai.response.status_reason | [anthropic], [groq], [openai], [openai-agents] |
| server.address | [anthropic], [dspy], [groq], [litellm], [openai], [openai-agents] |

[anthropic]: ../scenarios/anthropic/scenario.py
[dspy]: ../scenarios/dspy/scenario.py
[groq]: ../scenarios/groq/scenario.py
[litellm]: ../scenarios/litellm/scenario.py
[openai]: ../scenarios/openai/scenario.py
[openai-agents]: ../scenarios/openai-agents/scenario.py
