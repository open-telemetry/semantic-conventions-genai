# Execute Tool Exception Event

> **[Semantic Convention](../../docs/gen-ai/registry/events/gen_ai.execute_tool.exception.md)**

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| exception.message | [langchain], [llamaindex], [openai-agents] |
| exception.type | [langchain], [llamaindex], [openai-agents] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| exception.stacktrace | [langchain], [llamaindex], [openai-agents] |

[langchain]: ../scenarios/langchain/scenario.py
[llamaindex]: ../scenarios/llamaindex/scenario.py
[openai-agents]: ../scenarios/openai-agents/scenario.py
