# Ollama Client Model Load Duration Metric

> **[Semantic Convention](../../docs/ollama/registry/metrics/ollama.client.model.load.duration.md)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [ollama] |
| gen_ai.provider.name | [ollama] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.request.model | [ollama] |
| server.port | [ollama] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.response.model | [ollama] |
| server.address | [ollama] |

[ollama]: ../scenarios/ollama/scenario.py
