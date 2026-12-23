---
applyTo: "docs/gen-ai/non-normative/**,model/gen-ai/*.json"
---

# JSON schemas and their snapshot tests

These rules cover the Pydantic models for structured GenAI attributes, the
JSON schemas they generate, and the
[sample documents and snapshots](../../docs/gen-ai/non-normative/tests/README.md).

## Schema compatibility

- Only structural union `type` discriminators and `type_original` on `_OTHER`
  types may be required in `models.py` or the generated JSON schemas.
- In `models.py`, all fields except union `type` discriminators and
  `type_original` on `_OTHER` types must accept `None` and use
  `Field(default=None, ...)` so producers can redact values or omit fields they
  no longer use.
- Put attribute-level producer rules in the spec docs.
- Put field- or type-specific producer rules in `models.py` descriptions, not
  in JSON Schema `required`.
- Never add a required field to an existing type:
  - **Backward compatibility.** Newer consumers reading older data will reject
    telemetry from older producers if a later version adds a `required` field to
    an existing type.
  - **Forward compatibility.** Older consumers reading newer data will reject
    payloads that omit a deprecated, replaced, or offloaded field if the earlier
    schema marked it `required`.
  - **Redaction.** Requiring payload fields like `content` forces
    instrumentations to emit dummy `""` values when redacting sensitive content.

## Reviewing a schema change

- Review the `models.py` change that generated the schema rather than the
  generated JSON.
- Verify that each changed `errors:` block shows the intended effect of the
  model change. Review the behavior, not the wording of generated errors.
- A case that goes from `errors: []` to a non-empty list needs a `breaking`
  changelog fragment and a reason in the PR description. The schema no longer
  accepts a previously valid document.
- A case going from non-empty to `[]` loosens the schema. Check that this is
  deliberate and not a union branch such as `GenericPart` silently
  accepting malformed documents.
- Cover new schema behavior with a valid case that uses the new field or
  part type. Add an invalid case when the change introduces a restriction.
- When replacing a union fixture, retain coverage of any still-supported
  branch or valid omission that the old fixture uniquely exercised.
- Regenerate `errors:` blocks with `uv run pytest --update-snapshots` in
  `docs/gen-ai/non-normative/` rather than editing them by hand.
