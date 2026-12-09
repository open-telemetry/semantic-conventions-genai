---
applyTo: "model/**,docs/gen-ai/**,reference/scenarios/**"
---

# Reference evaluation

These rules apply when reviewing convention changes and their reference
scenarios. See the [reference skill](../skills/reference/SKILL.md) for authoring
examples.

## Convention coverage

- Each new field or signal needs at least one reference scenario that
  demonstrates it. Read the scenarios that should emit it, even if the PR
  leaves them untouched. If coverage is missing, name a library that can
  demonstrate it. If none can, recommend dropping the change.
- Each new or changed value must be observable by generic instrumentation.
  Name the argument the library interprets, the return value, response field,
  streamed event, exception, or library state that supplies it. An attribute
  name in `data.json` or a value that only the scenario can see does not count.
  Ask to remove an emission that you cannot trace.
- Each affected scenario should record a signal or attribute when its library
  exposes the operation or value.

## Scenario changes

- A scenario must demonstrate a specific library, not application code.
- Span boundaries must match the library API for the operation, not an
  arbitrary group of methods.
- Apply the [reference telemetry rules](../../reference/CONTRIBUTING.md#reference-telemetry)
  when checking where telemetry comes from.
- Apply the [scenario scope rules](../../reference/CONTRIBUTING.md#scenario-scope)
  when deciding which cases need coverage.
- Apply the [reference authoring instructions](../../reference/AGENTS.md#scenario-checks)
  when checking where scenario assertions live.
