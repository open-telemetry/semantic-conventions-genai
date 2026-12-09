---
applyTo: "model/gen-ai/*.json"
---

# JSON schema generation

- Committed structured-attribute JSON schemas are generated from `docs/gen-ai/non-normative/models.py` with `make generate-json-schemas`. Make validation changes in the Pydantic source, not in the generated JSON.
