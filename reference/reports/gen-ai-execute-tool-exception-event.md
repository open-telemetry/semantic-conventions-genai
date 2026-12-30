# Execute Tool Exception Event

> **[Semantic Convention](../../docs/gen-ai/registry/events/gen_ai.execute_tool.exception.md)**

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| exception.message | [langchain], [openai-agents], [pydantic-ai] |
| exception.type | [langchain], [openai-agents], [pydantic-ai] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| exception.stacktrace | [langchain], [openai-agents], [pydantic-ai] |

[langchain]: ../scenarios/langchain/scenario.py
[openai-agents]: ../scenarios/openai-agents/scenario.py
[pydantic-ai]: ../scenarios/pydantic-ai/scenario.py
