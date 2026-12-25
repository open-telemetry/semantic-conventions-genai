# Invoke Agent Duration Metric

> **[Semantic Convention](../../docs/gen-ai/registry/metrics/gen_ai.invoke_agent.duration.md)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [adk_a2a], [google-adk], [langchain] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.agent.invocation.root | [adk_a2a], [google-adk], [langchain] |
| gen_ai.agent.name | [adk_a2a], [google-adk], [langchain] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.request.model | [adk_a2a], [google-adk], [langchain] |

[adk_a2a]: ../scenarios/adk_a2a/scenario.py
[google-adk]: ../scenarios/google-adk/scenario.py
[langchain]: ../scenarios/langchain/scenario.py
