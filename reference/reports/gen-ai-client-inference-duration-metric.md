# Client Inference Duration Metric

> **[Semantic Convention](../../docs/gen-ai/client-inference.md#metric-gen_aiclientinferenceduration)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [agent-framework], [anthropic], [dspy], [groq], [litellm] |
| gen_ai.provider.name | [agent-framework], [anthropic], [dspy], [groq], [litellm] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.request.model | [agent-framework], [anthropic], [dspy], [groq], [litellm] |
| server.port | [anthropic], [dspy], [groq], [litellm] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.response.model | [agent-framework], [anthropic], [dspy], [groq], [litellm] |
| gen_ai.response.service_tier | [groq] |
| server.address | [agent-framework], [anthropic], [dspy], [groq], [litellm] |

[agent-framework]: ../scenarios/agent-framework/scenario.py
[anthropic]: ../scenarios/anthropic/scenario.py
[dspy]: ../scenarios/dspy/scenario.py
[groq]: ../scenarios/groq/scenario.py
[litellm]: ../scenarios/litellm/scenario.py
