---
applyTo: "docs/gen-ai/**,model/a2a/**,reference/scenarios/a2a-python/**"
---

# A2A span boundaries

- An A2A span describes an individual protocol request, not a `gen_ai.invoke_agent.client` operation inferred from that request. Instrumentation that observes the overall invocation can report it separately and correlate it through propagated context, without requiring a direct parent-child relationship.
