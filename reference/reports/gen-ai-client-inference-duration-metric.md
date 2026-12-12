# Client Inference Duration Metric

> **[Semantic Convention](../../docs/gen-ai/client-inference.md#metric-gen_aiclientinferenceduration)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [anthropic], [groq], [openai-agents] |
| gen_ai.provider.name | [anthropic], [groq], [openai-agents] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.agent.name | [openai-agents] |
| gen_ai.request.model | [anthropic], [groq], [openai-agents] |
| gen_ai.response.status_code | [anthropic], [groq], [openai-agents] |
| server.port | [anthropic], [groq], [openai-agents] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.response.model | [anthropic], [groq], [openai-agents] |
| gen_ai.response.service_tier | [groq], [openai-agents] |
| gen_ai.response.status_reason | [anthropic], [groq], [openai-agents] |
| server.address | [anthropic], [groq], [openai-agents] |

[anthropic]: ../scenarios/anthropic/scenario.py
[groq]: ../scenarios/groq/scenario.py
[openai-agents]: ../scenarios/openai-agents/scenario.py
