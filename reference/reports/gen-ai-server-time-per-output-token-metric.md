# Server Time Per Output Token Metric

> **[Semantic Convention](../../docs/gen-ai/registry/metrics/gen_ai.server.time_per_output_token.md)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [transformers] |
| gen_ai.provider.name | [transformers] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.request.model | [transformers] |
| server.port | [transformers] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.response.model | [transformers] |
| server.address | [transformers] |

[transformers]: ../scenarios/transformers/scenario.py
