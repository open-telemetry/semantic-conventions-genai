# Retrieval Span

> **[Semantic Convention](../../docs/gen-ai/registry/spans/gen_ai.retrieval.md)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [haystack], [langchain], [llamaindex] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.retrieval.top_k | [haystack], [langchain], [llamaindex] |

## Opt-In

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.retrieval.documents | [haystack], [langchain], [llamaindex] |
| gen_ai.retrieval.documents_ref | [langchain] |
| gen_ai.retrieval.query.text | [haystack], [langchain], [llamaindex] |
| gen_ai.retrieval.query.text_ref | [langchain] |

[haystack]: ../scenarios/haystack/scenario.py
[langchain]: ../scenarios/langchain/scenario.py
[llamaindex]: ../scenarios/llamaindex/scenario.py
