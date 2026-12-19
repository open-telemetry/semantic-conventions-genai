# Memory Span

> **[Semantic Convention](../../docs/gen-ai/registry/spans/gen_ai.memory.client.md)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [aws-bedrock-agentcore] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.memory.record.id | [aws-bedrock-agentcore] |
| gen_ai.memory.store.id | [aws-bedrock-agentcore] |
| gen_ai.provider.name | [aws-bedrock-agentcore] |
| server.port | [aws-bedrock-agentcore] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.memory.record.count | [aws-bedrock-agentcore] |
| server.address | [aws-bedrock-agentcore] |

## Opt-In

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.memory.query.text | [aws-bedrock-agentcore] |
| gen_ai.memory.query.text_ref | [aws-bedrock-agentcore] |
| gen_ai.memory.records | [aws-bedrock-agentcore] |
| gen_ai.memory.records_ref | [aws-bedrock-agentcore] |

[aws-bedrock-agentcore]: ../scenarios/aws-bedrock-agentcore/scenario.py
