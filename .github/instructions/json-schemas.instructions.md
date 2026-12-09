---
applyTo: "docs/gen-ai/non-normative/**,model/gen-ai/*.json"
---

# JSON schemas and their snapshot tests

- Structured GenAI payload schemas may require only structural union `type` discriminators, and an existing type must not gain a required field. Declare other fields as `Optional[...] = Field(default=None, ...)`; express stronger producer obligations in specification prose for attributes or model descriptions for types and fields, not in JSON Schema `required`.

- The `GenericPart` fallback is for unrecognized message-part types; it must not let a part with a known `type` pass validation after failing that type's schema.
