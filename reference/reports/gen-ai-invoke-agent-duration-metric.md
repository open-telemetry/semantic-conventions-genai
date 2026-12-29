# Invoke Agent Duration Metric

> **[Semantic Convention](../../docs/gen-ai/registry/metrics/gen_ai.invoke_agent.duration.md)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [adk_a2a], [google-adk], [haystack] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.agent.invocation.root | [adk_a2a], [google-adk], [haystack] |
| gen_ai.agent.name | [adk_a2a], [google-adk] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.request.model | [adk_a2a], [google-adk] |

[adk_a2a]: ../scenarios/adk_a2a/scenario.py
[google-adk]: ../scenarios/google-adk/scenario.py
[haystack]: ../scenarios/haystack/scenario.py
