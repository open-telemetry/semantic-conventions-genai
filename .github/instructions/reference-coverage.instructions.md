---
applyTo: "model/**,docs/**,reference/scenarios/**"
---

# Reference coverage

## Evidence for convention changes

- Every added field or signal, and every change to when or how one is
  recorded, needs a runnable scenario that demonstrates it on the affected
  signal and under the recording condition the convention defines. Emitting
  the attribute on a different signal or under an old condition does not
  count. Check relevant scenarios, including those outside the diff. If
  coverage is missing, name a library that can demonstrate the change. Drop
  the change if no library can demonstrate it.
- Every value must be observable or derivable by generic instrumentation at
  the library operation boundary. Trace each added or changed value to the
  operation itself, an input the library interprets, an output, an exception,
  or library state. For example, observing `planner.plan()` is enough to
  record `gen_ai.operation.name=plan`. A scenario-defined wrapper can carry
  library data, but data known only to the scenario does not count. An
  attribute name in `data.json` does not show where its value came from, so
  read the scenario code. If no source is available, omit the value from that
  scenario.

## Scenario requirements

- Emit applicable fields and signals that the library can supply for the
  behavior the scenario demonstrates.
- Do not request hardening or coverage of SDK failure modes outside the
  behavior the scenario demonstrates. See
  [scenario scope](../../reference/CONTRIBUTING.md#scenario-scope).
- Demonstrate a specific library's
  [own operations](../../reference/CONTRIBUTING.md#which-operations-a-scenario-should-emit).
- Match [span boundaries](../skills/reference/SKILL.md#3-span-boundaries) to a
  specific operation in the library API.
- Suppress [native telemetry](../../reference/CONTRIBUTING.md#reference-telemetry)
  from the library under test.
- Put [scenario checks](../../reference/AGENTS.md) in the conformance run
  instead of a standalone suite.
- Target conformance checks at the call that demonstrates the change. Assert
  the span kind, values, counts, or omissions that prove it, not incidental
  fixture values.
- Follow the [reference skill](../skills/reference/SKILL.md) for scenario code
  and READMEs.
- Scenario READMEs describe the instrumented library, which operations apply
  to it, and whether the scenario implements them, not how the scenario
  instruments them.
