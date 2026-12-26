# Client Realtime Inference Reasoning Output Tokens Metric

> **[Semantic Convention](../../docs/gen-ai/registry/metrics/gen_ai.client.realtime_inference.usage.reasoning.output_tokens.md)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [google-genai][google-genai@gemini-live] |
| gen_ai.provider.name | [google-genai][google-genai@gemini-live] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.request.model | [google-genai][google-genai@gemini-live] |
| server.port | [google-genai][google-genai@gemini-live] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.response.model | (none) |
| server.address | [google-genai][google-genai@gemini-live] |

[google-genai@gemini-live]: ../scenarios/gemini-live/scenario.py
