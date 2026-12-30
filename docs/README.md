<!--- Hugo front matter used to generate the website version of this page:
cascade:
  body_class: otel-docs-spec
  github_repo: &repo https://github.com/open-telemetry/semantic-conventions-genai
  github_subdir: docs
  path_base_for_github_subdir: tmp/semconv-genai/docs/
  github_project_repo: *repo
linkTitle: GenAI semantic conventions
--->

# OpenTelemetry GenAI semantic conventions

**Status**: [Development][DocumentStatus]

Semantic conventions for generative AI operations and related protocols, split out from the main
[open-telemetry/semantic-conventions](https://github.com/open-telemetry/semantic-conventions)
repository. Shared attributes and conventions not specific to GenAI live in the upstream repository;
docs generated here link to it at a pinned upstream version. Auto-generated signal and attribute
references live in per-namespace registries: [GenAI](/docs/gen-ai/registry/README.md),
[MCP](/docs/mcp/registry/README.md), [A2A](/docs/a2a/registry/README.md),
[OpenAI](/docs/openai/registry/README.md), [AWS](/docs/aws/registry/README.md).

<details>
<summary>Table of contents</summary>

- [Model](#model)
- [Agents](#agents)
- [Protocols](#protocols)
- [Evaluation](#evaluation)
- [Technology-specific conventions](#technology-specific-conventions)
- [Attributes shared across operations](#attributes-shared-across-operations)
- [Capturing instructions, inputs, and outputs](#capturing-instructions-inputs-and-outputs)
  - [Full (buffered) content](#full-buffered-content)
    - [Recording content on attributes](#recording-content-on-attributes)
    - [Uploading content to external storage](#uploading-content-to-external-storage)
- [How to aggregate token usage](#how-to-aggregate-token-usage)
- [Inference token metrics](#inference-token-metrics)

</details>

## Model

Operations:

* [Client inference](/docs/gen-ai/client-inference.md)
* [Client realtime inference](/docs/gen-ai/client-realtime-inference.md)
* [Client embeddings](/docs/gen-ai/client-embeddings.md)
* [Client fetch response](/docs/gen-ai/client-fetch-response.md)
* [Server inference](/docs/gen-ai/server-inference.md)
* [Execute tool](/docs/gen-ai/execute-tool.md)

Check out [LLM call examples](/docs/gen-ai/non-normative/examples-llm-calls.md).

## Agents

Operations:

* [Client create agent](/docs/gen-ai/client-create-agent.md)
* [Client invoke agent](/docs/gen-ai/client-invoke-agent.md)
* [Invoke agent](/docs/gen-ai/invoke-agent.md)
* [Plan](/docs/gen-ai/plan.md)
* [Execute tool](/docs/gen-ai/execute-tool.md)
* [Retrieval](/docs/gen-ai/retrieval.md)
* [Client memory](/docs/gen-ai/client-memory.md)

Check out [agent call examples](/docs/gen-ai/non-normative/examples-agent-calls.md).

## Protocols

* [Model Context Protocol (MCP)](/docs/mcp/README.md)
* [Agent2Agent Protocol (A2A)](/docs/a2a/README.md)

## Evaluation

See [Evaluation](/docs/gen-ai/evaluation.md) for Generative AI evaluation result events.

## Technology-specific conventions

* [Anthropic](/docs/anthropic/README.md)
* [Azure AI Inference](/docs/azure/README.md)
* [AWS Bedrock](/docs/aws/README.md)
* [OpenAI](/docs/openai/README.md)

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

* [`gen_ai.agent.name`](/docs/gen-ai/registry/README.md#gen-ai-agent-name)
* [`gen_ai.conversation.id`](/docs/gen-ai/registry/README.md#gen-ai-conversation-id)

## Capturing instructions, inputs, and outputs

### Full (buffered) content

Model instructions, user messages, and model outputs are considered sensitive and
are often large in size.

Recording large or sensitive content in telemetry may be problematic due to high
storage costs, regulatory requirements, or the need to enforce different access
models for operational and user data.

OpenTelemetry instrumentations SHOULD NOT capture them by default, but SHOULD
provide an option for users to opt in.

Application developers should choose an appropriate usage pattern based on
application needs and maturity:

1. [Default] Don't record instructions, inputs, or outputs.
2. Record instructions, inputs, and outputs on the GenAI spans using corresponding
   attributes (`gen_ai.system_instructions`, `gen_ai.input.messages`,
   `gen_ai.output.messages`).

   This approach is best suited for situations where telemetry volume is manageable
   and either privacy regulations do not apply or the telemetry storage complies
   with them, for example, in pre-production environments.

   See [Recording content on attributes](#recording-content-on-attributes)
   section for more details.
3. Store content externally and record references on the spans.

   This pattern is recommended in production environments where telemetry volume
   is a concern or sensitive data needs to be handled securely. Using external
   storage enables separate access controls.

   See [Uploading content to external storage](#uploading-content-to-external-storage)
   section for more details.

#### Recording content on attributes

The content captured in `gen_ai.system_instructions`, `gen_ai.input.messages`,
`gen_ai.output.messages`, `gen_ai.tool.definitions`, `gen_ai.tool.call.arguments`,
`gen_ai.tool.call.result`, `gen_ai.retrieval.documents`, `gen_ai.memory.records`,
and `gen_ai.prompt.variables` attributes is likely to be large.

It may contain media, and even in the text form, it may be larger than
observability backend limits for telemetry envelopes or attribute values.

The inputs and outputs attributes follow common structure
formally defined in [inputs JSON schema](/model/gen-ai/gen-ai-input-messages.json) and
[outputs JSON schema](/model/gen-ai/gen-ai-output-messages.json). See also their representation
in [Python code](/docs/gen-ai/non-normative/models.py).

These attributes MUST be recorded as
[AnyValue](https://opentelemetry.io/docs/specs/otel/common/#anyvalue) values
conforming to their JSON schemas. Instrumentations SHOULD populate fields when
values are available, unless the field description says otherwise.

The JSON schemas describe the structure of these attribute values in the
OpenTelemetry data model, not an export format or encoding. Instrumentations
SHOULD NOT serialize these values to JSON strings. Instrumentations SHOULD use
the JSON schemas as a reference for modeling values with language-specific
[AnyValue](https://opentelemetry.io/docs/specs/otel/common/#anyvalue) types,
which OTLP exporters translate to the
[`AnyValue` proto](https://github.com/open-telemetry/opentelemetry-proto/blob/v1.11.1/opentelemetry/proto/common/v1/common.proto#L25-L53),
and map JSON Schema types as follows:

| JSON Schema | AnyValue |
|---|---|
| `object` | map |
| `array` | array |
| `string` | string, or byte array for `"format": "binary"` |
| `integer`, `number`, `boolean` | int, double, bool |
| `null` (not recommended for known properties, see below) | empty value |

Instrumentations SHOULD omit properties that have no value instead of setting
them to `null`. Instrumentations MAY preserve `null` property values in
user-provided objects such as tool call arguments when they consider them
meaningful. Instrumentations SHOULD preserve `null` array elements.

Consumers SHOULD NOT rely on `null` and absent properties being distinguished.

Instrumentation MAY provide a configuration option allowing to truncate properties
such as individual message contents, preserving JSON structure.

##### Undocumented types

Semantic conventions for individual providers SHOULD document custom message
parts, tool definitions, and server tool calls and responses the provider
supports, with `type` prefixed by `gen_ai.provider.name` (for example
`anthropic.search_result`).

Message parts, tool definitions, and server tool calls and responses that
semantic conventions don't document SHOULD be recorded with `type` set to
`_OTHER` and `type_original` set to the value the provider uses on the wire to
discriminate the part or, when no such value is available, the fully qualified
name of the object's type. Their other fields have no stability guarantees.

##### Content capture configuration

Capturing model instructions, prompts, completions, tool definitions, retrieval queries, prompt template variables, and memory records is gated by an explicit user opt-in.
Instrumentations that support capturing content MUST provide a configuration option to control
whether content is captured and which telemetry signals receive it.

The content capture configuration governs the following attributes and their representation on spans and events:

- [`gen_ai.input.messages`](/docs/gen-ai/registry/README.md#gen-ai-input-messages)
- [`gen_ai.output.messages`](/docs/gen-ai/registry/README.md#gen-ai-output-messages)
- [`gen_ai.system_instructions`](/docs/gen-ai/registry/README.md#gen-ai-system-instructions)
- [`gen_ai.tool.definitions`](/docs/gen-ai/registry/README.md#gen-ai-tool-definitions)
- [`gen_ai.tool.call.arguments`](/docs/gen-ai/registry/README.md#gen-ai-tool-call-arguments)
- [`gen_ai.tool.call.result`](/docs/gen-ai/registry/README.md#gen-ai-tool-call-result)
- [`gen_ai.retrieval.query.text`](/docs/gen-ai/registry/README.md#gen-ai-retrieval-query-text)
- [`gen_ai.prompt.variables`](/docs/gen-ai/registry/README.md#gen-ai-prompt-variables)
- [`gen_ai.memory.query.text`](/docs/gen-ai/registry/README.md#gen-ai-memory-query-text)
- [`gen_ai.memory.records`](/docs/gen-ai/registry/README.md#gen-ai-memory-records)

A content attribute MUST NOT be reported on a signal unless that signal's conventions
reference the attribute or explicitly permit copying it from another signal.
For example, [GenAI client operation exception events](/docs/gen-ai/registry/events/gen_ai.client.operation.exception.md)
MAY include attributes captured on the corresponding span when configured to do so.
In either case, the content capture configuration MUST enable content on the destination signal.

If this configuration is provided via an environment variable, the environment variable MUST be
named `OTEL_INSTRUMENTATION_GENAI_CAPTURE_CONTENT`.

The configuration MUST support the following values:

| Value | Behavior |
| --- | --- |
| `NO_CONTENT` | Do not capture content on spans or events. (Default) |
| `SPAN_ONLY` | Capture content on spans only. |
| `EVENT_ONLY` | Capture content on events only. |
| `SPAN_AND_EVENT` | Capture content on both spans and events. |

Environment variable value SHOULD be parsed case-insensitively.

If an unrecognized or invalid value is provided, instrumentations SHOULD default to `NO_CONTENT`.

#### Uploading content to external storage

Instrumentations MAY support user-defined in-process hooks to handle content upload.
Uploading content and emitting external references SHOULD be explicitly enabled
independently of the opt-in flags that control recording unbounded content attributes
(`gen_ai.system_instructions`, `gen_ai.input.messages`, `gen_ai.output.messages`,
`gen_ai.tool.definitions`, `gen_ai.tool.call.arguments`, `gen_ai.tool.call.result`,
`gen_ai.retrieval.query.text`, `gen_ai.retrieval.documents`, `gen_ai.memory.query.text`,
`gen_ai.memory.records`, and `gen_ai.prompt.variables`) directly on telemetry signals.

If such a hook is supported and explicitly configured, instrumentations SHOULD
invoke it regardless of the span sampling decision with:

- the applicable content payloads for the operation — [instructions](/model/gen-ai/gen-ai-system-instructions.json),
  [inputs](/model/gen-ai/gen-ai-input-messages.json), [outputs](/model/gen-ai/gen-ai-output-messages.json),
  [tool definitions](/model/gen-ai/gen-ai-tool-definitions.json),
  [tool call arguments](/model/gen-ai/gen-ai-tool-call-arguments.json),
  [tool call results](/model/gen-ai/gen-ai-tool-call-result.json),
  retrieval query text (`gen_ai.retrieval.query.text`),
  [retrieved documents](/model/gen-ai/gen-ai-retrieval-documents.json),
  memory query text (`gen_ai.memory.query.text`),
  [memory records](/model/gen-ai/gen-ai-memory-records.json), and
  [prompt variables](/model/gen-ai/gen-ai-prompt-variables.json) — using the
  structures defined in this convention;
- the span instance

The hook SHOULD receive the same content payloads that the instrumentation would record in the
corresponding inline attributes.

The hook implementation SHOULD be able to enrich and modify the provided span and content
payloads.

If instrumentation is configured to also record the corresponding inline content attributes
(`gen_ai.system_instructions`, `gen_ai.input.messages`, `gen_ai.output.messages`,
`gen_ai.tool.definitions`, `gen_ai.tool.call.arguments`, `gen_ai.tool.call.result`,
`gen_ai.retrieval.query.text`, `gen_ai.retrieval.documents`, `gen_ai.memory.query.text`,
`gen_ai.memory.records`, and `gen_ai.prompt.variables`), it SHOULD do so after calling the hook
and SHOULD record values that were potentially modified within the hook implementation.

The hook API SHOULD be generic. The application or distro is responsible for the hook
implementation including

- the uploading process either in synchronous or asynchronous way,
- recording references to the uploaded content on the span,
- handling content in a different way.

When a hook handles content externally, it SHOULD use the corresponding reference attribute:
`gen_ai.system_instructions_ref`, `gen_ai.input.messages_ref`, `gen_ai.output.messages_ref`,
`gen_ai.tool.definitions_ref`, `gen_ai.tool.call.arguments_ref`, `gen_ai.tool.call.result_ref`,
`gen_ai.retrieval.query.text_ref`, `gen_ai.retrieval.documents_ref`,
`gen_ai.memory.query.text_ref`, `gen_ai.memory.records_ref`, or `gen_ai.prompt.variables_ref`.
This convention does not prescribe the URI scheme, object layout, serialization format,
retention policy, or access mechanism.

Implementations MAY use content-derived identifiers to deduplicate repeated
content, such as system instructions or tool definitions.

Application or OpenTelemetry distributions MAY also implement content uploading
in the telemetry processing pipeline (in-process or via a collector), based on the
inline content attributes (`gen_ai.system_instructions`, `gen_ai.input.messages`,
`gen_ai.output.messages`, `gen_ai.tool.definitions`, `gen_ai.tool.call.arguments`,
`gen_ai.tool.call.result`, `gen_ai.retrieval.query.text`, `gen_ai.retrieval.documents`,
`gen_ai.memory.query.text`, `gen_ai.memory.records`, and `gen_ai.prompt.variables`).
Given the potential data volume, it is RECOMMENDED to tune batching and export settings
accordingly in the OpenTelemetry SDK pipeline.

##### Content upload configuration

Instrumentations that support content uploading via completion hooks SHOULD support the following
standard configuration options:

- **Content hook**: Specifies the qualified method or component name to be called when an operation completes.
  - Environment variable: `OTEL_INSTRUMENTATION_GENAI_CONTENT_HOOK` (e.g. `upload`).
- **Upload base path**: Specifies the destination path or URI for uploaded prompt and response content.
  It MAY be a local filesystem directory (e.g. `/var/log/genai/prompts`) or a cloud storage URI
  (e.g. `s3://my-bucket/prompts`, `gs://my-bucket/prompts`, `az://my-container/prompts`).
  - Environment variable: `OTEL_INSTRUMENTATION_GENAI_UPLOAD_BASE_PATH`
- **Upload format**: Specifies the data serialization format for uploaded content. Supported values MUST include
  `json` and `jsonl`. Defaults to `json`.
  - Environment variable: `OTEL_INSTRUMENTATION_GENAI_UPLOAD_FORMAT`
- **Upload maximum queue size**: Specifies the maximum number of concurrent uploads to queue in background
  upload processing before dropping or throttling. Defaults to `20`.
  - Environment variable: `OTEL_INSTRUMENTATION_GENAI_UPLOAD_MAX_QUEUE_SIZE`
- **Upload minimum size**: Specifies the minimum payload size in bytes required to upload content,
  measured on the serialized bytes to be uploaded. Values MUST be non-negative integers. Defaults to `0`,
  meaning no minimum size threshold. If an invalid or negative value is provided, instrumentations SHOULD
  default to `0`. Instrumentations SHOULD skip uploading payloads smaller than this threshold and omit the
  corresponding `*_ref` attribute. When content capture is set to `NO_CONTENT`, skipped content is neither
  uploaded nor recorded on spans or events.
  - Environment variable: `OTEL_INSTRUMENTATION_GENAI_UPLOAD_MIN_SIZE`

## How to aggregate token usage

> [!NOTE]
> Use [inference token metrics](#inference-token-metrics) (or corresponding
> [embeddings](/docs/gen-ai/client-embeddings.md#metrics) or other metrics, depending on the
> operation) whenever possible. They aren't affected by trace sampling. Filter
> or group by `service.name` if multiple services report the same operations.

To see token usage in an individual trace, filter by `gen_ai.operation.name`
and break down by `service.name` if multiple services report the same type of
spans. For example (pseudocode):

<!-- TODO: replace the gen_ai.operation.name filter with
span.type, see
https://github.com/open-telemetry/opentelemetry-specification/pull/5378 -->

```text
sum(gen_ai.usage.input_tokens)
  where trace_id == "<trace id>"
    and gen_ai.operation.name in (chat, generate_content, text_completion, realtime_inference)
  group by service.namespace, service.name
```

> [!WARNING]
> Don't sum `gen_ai.usage.*` over all spans without filtering by operation name.
> Count the same tokens only once. Agent and inference spans can report the
> same tokens, as can inference spans at different layers of the infrastructure.
> A `fetch_response` span can report the same usage as another fetch of that
> response or as the original inference span.

For example, in a trace where a coordinator delegates to a specialist:

```text
invoke_agent coordinator      (150 input tokens, own calls only)
├── chat                      (70 input tokens)
├── invoke_agent specialist   (50 input tokens)
│   └── chat                  (50 input tokens)
└── chat                      (80 input tokens)
```

Sum `chat` spans for the trace total (200), or use `invoke_agent` spans for a
per-agent breakdown (150 and 50). Summing all spans double-counts them (400).

## Inference token metrics

The [inference token metrics](/docs/gen-ai/client-inference.md#metrics) are specific to Generative AI client
applications. This section describes how they are reported.

Individual systems may include additional system-specific attributes.
It is recommended to check system-specific documentation, if available.

Two families of token instruments are defined:

- **Usage** (`gen_ai.client.inference.usage.*` counters) are the primary instruments
  for measuring token consumption. They track how many tokens were spent over time, spending rate,
  and serve as a proxy for cost approximation. Each token category is a separate
  monotonic counter broken down by [`gen_ai.token.modality`](/docs/gen-ai/registry/README.md#gen-ai-token-modality),
  except `gen_ai.client.inference.usage.reasoning.output_tokens`.
  The `cache_read`,
  `cache_write`, and `reasoning` counters report subsets of the `input_tokens`
  and `output_tokens` counters.
- **Per-operation token distribution** (`gen_ai.client.inference.operation.input_tokens`
  and `gen_ai.client.inference.operation.output_tokens`) describe how token usage
  is distributed across individual inference operations. They should not be used
  for total usage or cost calculations. Use histograms exclusively to monitor
  usage percentiles (e.g. p95/p99) and detect outliers.

Embeddings operations only report the
[`gen_ai.client.embeddings.operation.input_tokens`](/docs/gen-ai/registry/metrics/gen_ai.client.embeddings.operation.input_tokens.md)
histogram, and total token usage can be computed from it.

> [!NOTE]
> 
> The `gen_ai.client.inference.operation.input_tokens` and
> `gen_ai.client.inference.operation.output_tokens` histograms are
> deliberately not broken down by modality: percentiles across modalities do
> not add up.
> 
> A query like this one appears valid:
> 
> ```promql
> histogram_quantile(0.95,
>   sum(rate({"gen_ai.client.inference.operation.input_tokens"}[5m]))
> )
> ```
> 
> However, if modality were added as a dimension, it would produce meaningless results: for
> 100 identical operations with 300 input tokens each (100 text and 200 image),
> it would return 200 instead of 300.
> 
> For the full reasoning behind this design, see
> [Token metrics design](/docs/gen-ai/non-normative/token-metrics-design.md).

[DocumentStatus]: https://opentelemetry.io/docs/specs/otel/document-status
