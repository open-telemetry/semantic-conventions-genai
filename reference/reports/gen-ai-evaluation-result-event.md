# Evaluation Result Event

> **[Semantic Convention](../../docs/gen-ai/registry/events/gen_ai.evaluation.result.md)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.evaluation.name | [azure-ai-evaluation], [deepeval], [dspy], [pydantic-evals] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.evaluation.sampling.probability | [pydantic-evals] |
| gen_ai.evaluation.score.label | [azure-ai-evaluation], [dspy] |
| gen_ai.evaluation.score.value | [azure-ai-evaluation], [deepeval], [dspy], [pydantic-evals] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.evaluation.explanation | [azure-ai-evaluation], [deepeval], [pydantic-evals] |
| gen_ai.response.id | (none) |

[azure-ai-evaluation]: ../scenarios/azure-ai-evaluation/scenario.py
[deepeval]: ../scenarios/deepeval/scenario.py
[dspy]: ../scenarios/dspy/scenario.py
[pydantic-evals]: ../scenarios/pydantic-evals/scenario.py
