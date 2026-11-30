# Client Inference Usage Rollup Output Tokens Metric

> **[Semantic Convention](../../docs/gen-ai/gen-ai-token-metrics.md#metric-gen_aiclientinferenceusagerollupoutput_tokens)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.agent.name | [google-adk], [openai-agents] |
| gen_ai.operation.name | [google-adk], [openai-agents] |
| gen_ai.provider.name | [google-adk], [openai-agents] |
| gen_ai.token.modality | [google-adk], [openai-agents] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.request.model | [google-adk], [openai-agents] |
| server.port | [google-adk], [openai-agents] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.response.model | [google-adk], [openai-agents] |
| gen_ai.response.service_tier | (none) |
| server.address | [google-adk], [openai-agents] |

[google-adk]: ../scenarios/google-adk/scenario.py
[openai-agents]: ../scenarios/openai-agents/scenario.py
