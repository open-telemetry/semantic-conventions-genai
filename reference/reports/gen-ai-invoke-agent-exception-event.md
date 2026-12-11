# Invoke Agent Exception Event

> **[Semantic Convention](../../docs/gen-ai/gen-ai-agent-spans.md#event-gen_aiinvoke_agentexception)**

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| exception.message | [google-adk], [openai-agents] |
| exception.type | [google-adk], [openai-agents] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| exception.stacktrace | [google-adk], [openai-agents] |

[google-adk]: ../scenarios/google-adk/scenario.py
[openai-agents]: ../scenarios/openai-agents/scenario.py
