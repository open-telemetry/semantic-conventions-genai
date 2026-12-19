---
applyTo: "model/**/*.yaml"
---

# Model YAML

- Start inline condition notes on `conditionally_required:` and `recommended:`
  with a capital letter and end them with a period. Prefer a short condition
  phrase (for example, "When available.") to restating the requirement level,
  but keep any explicit fallback level in the same note.
- Use "if and only if" or an explicit omission note when the convention calls
  for leaving an attribute unset outside a stated condition.
- Keep shared attribute wording and requirement levels valid for the signals
  that inherit them. Put signal-specific attribute guidance on the signal's
  own `ref`, and check the resolved consumers when editing a `ref_group` or
  its definition.
