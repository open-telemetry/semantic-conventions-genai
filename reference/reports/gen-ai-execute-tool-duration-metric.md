# Execute Tool Duration Metric

> **[Semantic Convention](../../docs/gen-ai/registry/metrics/gen_ai.execute_tool.duration.md)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.tool.name | [google-adk], [langchain], [openai-agents], [pydantic-ai] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.agent.name | [google-adk], [langchain], [openai-agents], [pydantic-ai] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.tool.type | [google-adk], [langchain], [openai-agents], [pydantic-ai] |

[google-adk]: ../scenarios/google-adk/scenario.py
[langchain]: ../scenarios/langchain/scenario.py
[openai-agents]: ../scenarios/openai-agents/scenario.py
[pydantic-ai]: ../scenarios/pydantic-ai/scenario.py
