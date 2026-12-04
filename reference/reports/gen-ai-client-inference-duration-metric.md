# Client Inference Duration Metric

> **[Semantic Convention](../../docs/gen-ai/client-inference.md#metric-gen_aiclientinferenceduration)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [agent-framework], [anthropic], [groq], [oci-generative-ai] |
| gen_ai.provider.name | [agent-framework], [anthropic], [groq], [oci-generative-ai] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.request.model | [agent-framework], [anthropic], [groq], [oci-generative-ai] |
| server.port | [anthropic], [groq], [oci-generative-ai] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.response.model | [agent-framework], [anthropic], [groq], [oci-generative-ai] |
| gen_ai.response.service_tier | [groq] |
| server.address | [agent-framework], [anthropic], [groq], [oci-generative-ai] |

[agent-framework]: ../scenarios/agent-framework/scenario.py
[anthropic]: ../scenarios/anthropic/scenario.py
[groq]: ../scenarios/groq/scenario.py
[oci-generative-ai]: ../scenarios/oci-generative-ai/scenario.py
