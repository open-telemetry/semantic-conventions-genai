<!--- Hugo front matter used to generate the website version of this page:
linkTitle: Generative AI
--->

# Semantic conventions for generative AI systems

**Status**: [Development][DocumentStatus]

Semantic conventions for Generative AI operations are defined for the following signals:

* [Client Inference](client-inference.md): Semantic Conventions for Generative AI inference operations - *spans, events, and metrics*.
* [Client Embeddings](client-embeddings.md): Semantic Conventions for Generative AI embeddings operations - *spans, events, and metrics*.
* [Execute Tool](execute-tool.md): Semantic Conventions for Generative AI tool execution - *spans, events, and metrics*.
* [Retrieval](retrieval.md): Semantic Conventions for Generative AI retrieval operations - *spans and metrics*.
* [Client Agent Invocations](client-invoke-agent.md): Semantic Conventions for Generative AI remote agent invocations - *spans and metrics*.
* [Events](gen-ai-events.md): Semantic Conventions for Generative AI inputs and outputs - *events*.
* [Exceptions](gen-ai-exceptions.md): Semantic Conventions for Generative AI *exceptions*.
* [Metrics](gen-ai-metrics.md): Semantic Conventions for Generative AI operations - *metrics*.
* [Inference Token Metrics](gen-ai-token-metrics.md): Semantic Conventions for Generative AI inference token metrics - *metrics*.
* [Model spans](gen-ai-spans.md): Semantic Conventions for Generative AI model operations - *spans and events*.
* [Realtime content generation](gen-ai-realtime.md): Semantic Conventions for Generative AI realtime, bidirectional streaming operations.
* [Agent spans](gen-ai-agent-spans.md): Semantic Conventions for Generative AI agent operations - *spans and events*.

Technology specific semantic conventions are defined for the following GenAI system:

* [Anthropic](./anthropic.md): Semantic Conventions for Anthropic.
* [Azure AI Inference](./azure-ai-inference.md): Semantic Conventions for Azure AI Inference.
* [AWS Bedrock](./aws-bedrock.md): Semantic Conventions for AWS Bedrock.
* [Gemini](./gemini.md): Semantic Conventions for the Gemini Developer API.
* [OpenAI](./openai.md): Semantic Conventions for OpenAI.
* [Vertex AI](./vertex-ai.md): Semantic Conventions for Vertex AI.

See also:

* [Agent2Agent Protocol](./a2a.md): Semantic Conventions for [A2A](https://a2a-protocol.org)
* [Model Context Protocol](./mcp.md): Semantic Conventions for [MCP](https://modelcontextprotocol.io)

## Attributes shared across operations

Instrumentations MAY propagate context containing attributes listed below to nested
instrumentations within the same process. This allows queries to select related
telemetry without traversing the hierarchy.

When an attribute is available both from the instrumented library and from outer
context, instrumentation SHOULD prefer the library's value.

On operations where `gen_ai.agent.name` identifies the target (`invoke_agent`,
`create_agent`, or A2A client spans), instrumentations MUST NOT populate it from
outer context.

Each language ecosystem SHOULD provide a shared API with two operations on
OpenTelemetry Context:

- Given a Context, return the current agent name, if any.
- Given a Context and an optional agent name, return a Context with that name
  set or cleared, preserving all other values.

Agent instrumentations SHOULD use this API to set `gen_ai.agent.name` to the
agent's name, or clear it when the agent has no name, for operations performed
by that agent.

Instrumentations SHOULD NOT propagate attributes not listed here.
Instrumentations SHOULD NOT use these attributes on signals that don't reference them
explicitly.

* [`gen_ai.agent.name`](/docs/registry/attributes/gen-ai.md#gen-ai-agent-name)
* [`gen_ai.conversation.id`](/docs/registry/attributes/gen-ai.md#gen-ai-conversation-id)

[DocumentStatus]: https://opentelemetry.io/docs/specs/otel/document-status
