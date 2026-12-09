# Repository code rules

- Each consumer-visible convention change has one Towncrier fragment under `changelog.d/` of type `breaking`, `deprecation`, `component`, `enhancement`, `bugfix`, or `clarification`. Editorial changes, including typo fixes and pure rewording, and repository tooling changes are exempt. The fragment uses `breaking` when a structured-attribute schema in `model/gen-ai/*.json` rejects a previously valid payload, as when the same payload's snapshot changes from `errors: []` to a non-empty error list.
