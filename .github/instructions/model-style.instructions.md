---
applyTo: "model/**/*.yaml"
---

# Model YAML

- Start inline condition notes on `conditionally_required:` and `recommended:`
  with a capital letter and end them with a period. Prefer a short condition
  phrase (for example, "When available.") to restating the requirement level,
  but keep any explicit fallback level in the same note.
- Use "if and only if" or an explicit "only" or omission note when the
  convention calls for leaving an attribute unset outside a stated condition.
- Keep shared attribute wording and requirement levels true for signals that
  inherit them unchanged. Check each signal's resolved attributes, allowing
  intentional overrides, and put signal-specific guidance on the signal's own
  `ref`.
