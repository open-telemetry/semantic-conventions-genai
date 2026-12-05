<!--- Hugo front matter used to generate the website version of this page:
linkTitle: Generative AI
--->

# Semantic conventions for generative AI systems

**Status**: [Development][DocumentStatus]

Semantic conventions for Generative AI operations are defined for the following signals:

* [Client Inference](client-inference.md): Semantic Conventions for Generative AI inference operations - *spans, events, and metrics*.
* [Server Inference](/docs/gen-ai/server-inference.md): Semantic Conventions for Generative AI model server inference operations - *metrics*.
* [Client Embeddings](client-embeddings.md): Semantic Conventions for Generative AI embeddings operations - *spans, events, and metrics*.
* [Execute Tool](execute-tool.md): Semantic Conventions for Generative AI tool execution - *spans, events, and metrics*.
* [Retrieval](retrieval.md): Semantic Conventions for Generative AI retrieval operations - *spans and metrics*.
* [Client Agent Invocations](client-invoke-agent.md): Semantic Conventions for Generative AI remote agent invocations - *spans and metrics*.
* [Evaluation](/docs/gen-ai/evaluation.md): Semantic Conventions for Generative AI evaluation results - *events*.
* [Inference Token Metrics](gen-ai-token-metrics.md): Semantic Conventions for Generative AI inference token metrics - *metrics*.
* [Client Fetch Response](/docs/gen-ai/client-fetch-response.md): Semantic Conventions for fetching Generative AI model responses - *spans and events*.
* [Client Memory](/docs/gen-ai/client-memory.md): Semantic Conventions for Generative AI memory operations - *spans*.
* [Capturing instructions, inputs, and outputs](/docs/gen-ai/gen-ai-spans.md#capturing-instructions-inputs-and-outputs): content capture guidance for Generative AI signals.
* [Client Realtime Inference](/docs/gen-ai/client-realtime-inference.md): Semantic Conventions for Generative AI realtime, bidirectional streaming operations - *spans and events*.
* [Client Create Agent](/docs/gen-ai/client-create-agent.md): Semantic Conventions for Generative AI remote agent creation - *spans*.
* [Invoke Agent](/docs/gen-ai/invoke-agent.md): Semantic Conventions for Generative AI in-process agent invocations - *spans, events, and metrics*.
* [Plan](/docs/gen-ai/plan.md): Semantic Conventions for Generative AI agent planning - *spans*.

Technology specific semantic conventions are defined for the following GenAI system:

* [Anthropic](/docs/anthropic/README.md): Semantic Conventions for Anthropic.
* [Azure AI Inference](/docs/azure/README.md): Semantic Conventions for Azure AI Inference.
* [AWS Bedrock](/docs/aws/README.md): Semantic Conventions for AWS Bedrock.
* [OpenAI](/docs/openai/README.md): Semantic Conventions for OpenAI.

See also:

* [Agent2Agent Protocol](/docs/a2a/README.md): Semantic Conventions for [A2A](https://a2a-protocol.org)
* [Model Context Protocol](/docs/mcp/README.md): Semantic Conventions for [MCP](https://modelcontextprotocol.io)

## Attributes shared across operations

Instrumentations MAY propagate context containing attributes listed below to nested
instrumentations within the same process. This allows queries to select related
spans without traversing the hierarchy.

When an attribute is available both from the instrumented library and from outer
context, instrumentation SHOULD prefer the library's value.

Instrumentations SHOULD NOT propagate attributes not listed here.
Instrumentations SHOULD NOT use these attributes on signals that don't reference them
explicitly.

* [`gen_ai.conversation.id`](/docs/gen-ai/registry/README.md#gen-ai-conversation-id)

[DocumentStatus]: https://opentelemetry.io/docs/specs/otel/document-status
