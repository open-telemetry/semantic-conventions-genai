# Execute Tool Duration Metric

> **[Semantic Convention](../../docs/gen-ai/registry/metrics/gen_ai.execute_tool.duration.md)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.tool.name | [google-adk], [langchain], [llamaindex], [openai-agents] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.agent.name | [google-adk], [langchain], [openai-agents] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.tool.type | [google-adk], [langchain], [llamaindex], [openai-agents] |

[google-adk]: ../scenarios/google-adk/scenario.py
[langchain]: ../scenarios/langchain/scenario.py
[llamaindex]: ../scenarios/llamaindex/scenario.py
[openai-agents]: ../scenarios/openai-agents/scenario.py
