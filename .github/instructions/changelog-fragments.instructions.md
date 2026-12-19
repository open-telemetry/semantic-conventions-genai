---
applyTo: "changelog.d/*.*.md"
---

# Changelog fragments

- Use the filenames and fragment types in the
  [changelog guide](../../changelog.d/README.md).
- Write each fragment entry on one logical line. Towncrier wraps the text when
  it generates release notes.
- Cover every signal affected by the change described in the fragment, including
  signals that inherit a changed rule through a shared attribute group. Name
  related signals together (for example, "inference spans and metrics").
- Describe what actually changes, preserving the convention's requirement
  strength. For example, don't summarize a `SHOULD` as "always".
