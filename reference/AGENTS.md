# Authoring reference scenarios

These rules apply to Python reference scenarios under `scenarios/`. See the
[reference skill](../.github/skills/reference/SKILL.md) for authoring examples
and regeneration commands.

## Library operations

- Verify which operations the library supports against its official API docs.
  Describe each operation by the library API that backs it.
- Follow the [operation ownership rules](CONTRIBUTING.md#which-operations-a-scenario-should-emit)
  when a library delegates calls.
- Record `chat` and `embeddings` spans and inference-operation-details events
  only when the library owns the model call. That includes calls across a
  process boundary that no other in-process instrumentable library can observe.
  Correlate them using standard context propagation.
- Record `execute_tool` only when the library invokes the tool and handles its
  result, as with automatic function calling. A model client that only
  returns a tool call cannot instrument the application's tool execution.
- Record client create or invoke agent spans only around library APIs that
  create or invoke remote AI agents.
- Record an internal invoke agent span only when the scenario uses the
  library's agent API.
- Record a workflow span around the library API that runs a workflow or graph.
  A single agent run or a plain chain of calls does not qualify.

## Scenario checks

- Follow the [scenario scope rules](CONTRIBUTING.md#scenario-scope) when deciding
  which cases to cover.
- Follow the [reference telemetry rules](CONTRIBUTING.md#reference-telemetry)
  when instrumenting library calls.
- Keep checks in the reference scenario, not a standalone test suite. Put
  cases and expected telemetry in `conformance.yaml`. If it cannot express a
  check, assert against the emitted telemetry in `scenario.py`.
