---
applyTo: "reference/scenarios/**"
---

# Reference instrumentation and conformance

- Reference telemetry derives library values from inputs the library interprets, return values or streamed events, exceptions, or library state. Fixtures may supply values through those APIs, but reading fixture-only state or retyping a request value does not demonstrate that instrumentation can capture it.

- A reference span follows the boundary of the concrete library operation it represents, not an arbitrary group of API calls assembled by the scenario.

- Reference scenario cases and telemetry expectations run through `conformance.yaml`. When it cannot express a check, assert against the emitted telemetry in `scenario.py` so the check still runs under conformance rather than in a standalone suite.

- Reference scenarios disable or suppress the library under test's native instrumentation, even when its telemetry follows the conventions. Reference instrumentation may use OpenTelemetry helpers such as `opentelemetry-util-genai`. When a convention adds attributes to an existing span, the scenario may configure separate instrumentation to create that span.
