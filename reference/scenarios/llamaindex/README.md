# llamaindex

LlamaIndex is a data framework for RAG and agents. It calls models through LLM
integrations, so it **delegates inference**. It owns the retrieval, tool, and
workflow operations it runs directly.

Tool spans wrap `call_tool_with_selection`, capturing selection metadata and
the returned `ToolOutput` rather than instrumenting the application callback.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| inference (`chat`) | No — delegates to the model provider (e.g. `openai`) | ✅ Correctly not emitted |
| retrieval | Yes — retriever / query engine | ✅ Implemented with a [duration histogram](../../../docs/gen-ai/registry/metrics/gen_ai.retrieval.duration.md) |
| execute_tool | Yes — LlamaIndex runs the tool | ✅ Implemented with a [duration histogram](../../../docs/gen-ai/registry/metrics/gen_ai.execute_tool.duration.md) |
| invoke_workflow | Yes — `Workflow` / query pipeline execution | ❌ Not implemented |

The scenario records one duration per tool execution, including when LlamaIndex
returns an exception in `ToolOutput`. A failed tool lookup records no execution.
