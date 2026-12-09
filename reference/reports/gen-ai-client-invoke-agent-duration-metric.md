# Client Invoke Agent Duration Metric

> **[Semantic Convention](../../docs/gen-ai/client-invoke-agent.md#metric-gen_aiclientinvoke_agentduration)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [adk_a2a], [aws-bedrock-agent], [azure-ai-foundry], [google-genai], [openai-assistants] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.agent.name | [adk_a2a], [azure-ai-foundry], [google-genai], [openai-assistants] |
| gen_ai.main_agent.name | [adk_a2a] |
| gen_ai.provider.name | [aws-bedrock-agent], [azure-ai-foundry], [google-genai], [openai-assistants] |
| server.port | [adk_a2a], [aws-bedrock-agent], [azure-ai-foundry], [google-genai], [openai-assistants] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.request.model | [azure-ai-foundry], [openai-assistants] |
| server.address | [adk_a2a], [aws-bedrock-agent], [azure-ai-foundry], [google-genai], [openai-assistants] |

[adk_a2a]: ../scenarios/adk_a2a/scenario.py
[aws-bedrock-agent]: ../scenarios/aws-bedrock-agent/scenario.py
[azure-ai-foundry]: ../scenarios/azure-ai-foundry/scenario.py
[google-genai]: ../scenarios/google-genai/scenario.py
[openai-assistants]: ../scenarios/openai-assistants/scenario.py
