# Client Realtime Inference Usage Output Tokens Metric

> **[Semantic Convention](../../docs/gen-ai/registry/metrics/gen_ai.client.realtime_inference.usage.output_tokens.md)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [google-genai][google-genai@gemini-live], [openai][openai@openai-realtime] |
| gen_ai.provider.name | [google-genai][google-genai@gemini-live], [openai][openai@openai-realtime] |
| gen_ai.token.modality | [google-genai][google-genai@gemini-live], [openai][openai@openai-realtime] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.request.model | [google-genai][google-genai@gemini-live], [openai][openai@openai-realtime] |
| server.port | [google-genai][google-genai@gemini-live], [openai][openai@openai-realtime] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.response.model | [openai][openai@openai-realtime] |
| server.address | [google-genai][google-genai@gemini-live], [openai][openai@openai-realtime] |

[google-genai@gemini-live]: ../scenarios/gemini-live/scenario.py
[openai@openai-realtime]: ../scenarios/openai-realtime/scenario.py
