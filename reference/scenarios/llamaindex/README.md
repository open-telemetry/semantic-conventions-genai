# llamaindex

LlamaIndex is a data framework for RAG and agents. It calls models through LLM
integrations, so it **delegates inference**. It owns the retrieval, tool, and
workflow operations it runs directly.

Retrieval records content and metadata from each returned node, its node ID,
and the relevance score when the retriever supplies one.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| inference (`chat`) | No — delegates to the model provider (e.g. `openai`) | ✅ Correctly not emitted |
| retrieval | Yes — retriever / query engine | ✅ Implemented with a [duration histogram](../../../docs/gen-ai/retrieval.md#metric-gen_airetrievalduration) |
| execute_tool | Yes — LlamaIndex runs the tool | ✅ Implemented |
| invoke_workflow | Yes — `Workflow` / query pipeline execution | ❌ Not implemented |

The tool execution error handler records a correlated
`gen_ai.execute_tool.exception` WARN log. This scenario does not exercise that path.
