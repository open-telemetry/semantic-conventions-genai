---
applyTo: "model/**/*.yaml"
---

# GenAI registry key reuse

- A signal reuses the existing `gen_ai.*` registry key when it already describes the value, rather than defining a provider- or protocol-specific alias for the same value.
