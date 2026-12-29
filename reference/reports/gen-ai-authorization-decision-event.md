# Authorization Decision Event

> **[Semantic Convention](../../docs/gen-ai/registry/events/gen_ai.authorization.decision.md)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.authorization.decider.type | [pydantic-ai] |
| gen_ai.authorization.decision.id | [pydantic-ai] |
| gen_ai.authorization.decision.outcome | [pydantic-ai] |
| gen_ai.tool.name | [pydantic-ai] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.authorization.policy.id | (none) |
| gen_ai.authorization.policy.version | (none) |
| gen_ai.tool.call.id | [pydantic-ai] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.authorization.decision.reason | (none) |

## Opt-In

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.authorization.decider.reference | (none) |
| gen_ai.authorization.request.version | (none) |

[pydantic-ai]: ../scenarios/pydantic-ai/scenario.py
