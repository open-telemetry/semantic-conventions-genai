---
applyTo: "docs/gen-ai/non-normative/**,model/gen-ai/*.json"
---

# JSON schemas and their snapshot tests

`model/gen-ai/*.json` are generated from `docs/gen-ai/non-normative/models.py`
by `make generate-json-schemas`; never hand-edit them. Review the `models.py`
change that produced them. Sample documents under
`docs/gen-ai/non-normative/tests/cases/` are validated against the schemas by
`make test-json-schemas`, with the errors each schema reports snapshotted in the
case file's `errors:` block (see `docs/gen-ai/non-normative/tests/README.md`).

## Schema compatibility rules

Only structural union `type` discriminators (and `type_original` on `_OTHER` types) may be required in `models.py`. Mark all other fields optional with `Optional[...] = Field(default=None, ...)`. Put attribute-level producer rules in the spec docs and field- or type-specific rules in `models.py` descriptions (generated into `model/gen-ai/*.json`), never in JSON Schema `required`. Never add a required field to an existing type:

- **Backward compatibility.** Newer consumers reading older data will reject telemetry from older producers if a later version adds a `required` field to an existing type.
- **Forward compatibility.** Older consumers reading newer data will reject payloads that omit a deprecated, replaced, or offloaded field if the earlier schema marked it `required`.
- **Redaction.** Requiring payload fields like `content` forces instrumentations to emit dummy `""` values when redacting sensitive content.

## Reviewing a schema change

- Reject any change that marks a non-discriminator field `required` in `models.py` or `model/gen-ai/*.json`, except `type_original` on `_OTHER` types.
- Snapshot changes are the behaviour change. Read every modified `errors:`
  block and check it is the intended effect of the `models.py` diff.
- A case whose `errors:` goes from `[]` to non-empty means documents that
  validated before no longer do. That is a breaking change: require a
  `breaking` changelog fragment and a reason in the PR description.
- A case going from non-empty to `[]` loosens the schema. Check that this is
  deliberate and not a union branch (for example `GenericPart`) silently
  accepting malformed documents.
- New schema behaviour needs a case that exercises it: a valid document that
  uses the new field or part type, and where the change restricts something,
  an invalid document that shows the restriction.
- Don't flag the `errors:` blocks for wording or style; they are written by
  `uv run pytest --update-snapshots` and must not be hand-edited.
