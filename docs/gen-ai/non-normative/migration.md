<!--- Hugo front matter used to generate the website version of this page:
linkTitle: Migration
--->

# Generative AI semantic conventions migration guide

> [!WARNING]
> This document is a work in progress. The GenAI semantic conventions are in
> development, and breaking changes are still being made.

This guide covers changes to the GenAI semantic conventions from
[v1.41.0](https://github.com/open-telemetry/semantic-conventions/blob/v1.41.0/docs/gen-ai/README.md),
the last version published in
[open-telemetry/semantic-conventions](https://github.com/open-telemetry/semantic-conventions),
to TODO (latest).

- [Key scenarios](#key-scenarios) shows how to update common dashboard and
  alert queries.
- [Summary of changes](#summary-of-changes) lists every change.

## Key scenarios

Queries are written in PromQL; adapt them to your backend.

| Scenario | v1.41.0 | Now |
| --- | --- | --- |
| Model calls by model | `sum by ("gen_ai.request.model") (increase({"gen_ai.client.operation.duration_count", "gen_ai.operation.name"=~"chat\|generate_content\|text_completion"}[5m]))` | `sum by ("gen_ai.request.model") (increase({"gen_ai.client.inference.duration_count"}[5m]))` |
| Model call latency p95 by model | `histogram_quantile(0.95, sum by ("le", "gen_ai.request.model") (rate({"gen_ai.client.operation.duration_bucket", "gen_ai.operation.name"=~"chat\|generate_content\|text_completion"}[5m])))` | `histogram_quantile(0.95, sum by ("le", "gen_ai.request.model") (rate({"gen_ai.client.inference.duration_bucket"}[5m])))` |
| Model call error rate by model | `sum by ("gen_ai.request.model") (increase({"gen_ai.client.operation.duration_count", "gen_ai.operation.name"=~"chat\|generate_content\|text_completion", "error.type"!=""}[5m])) / sum by ("gen_ai.request.model") (increase({"gen_ai.client.operation.duration_count", "gen_ai.operation.name"=~"chat\|generate_content\|text_completion"}[5m]))` | `sum by ("gen_ai.request.model") (increase({"gen_ai.client.inference.duration_count", "error.type"!=""}[5m])) / sum by ("gen_ai.request.model") (increase({"gen_ai.client.inference.duration_count"}[5m]))` |
| Input tokens spent | `sum(increase({"gen_ai.client.token.usage_sum", "gen_ai.token.type"="input"}[5m]))` | `sum(increase({"gen_ai.client.inference.usage.input_tokens_total"}[5m]))` |
| Output tokens spent | `sum(increase({"gen_ai.client.token.usage_sum", "gen_ai.token.type"="output"}[5m]))` | `sum(increase({"gen_ai.client.inference.usage.output_tokens_total"}[5m]))` |
| Tokens spent by model | `sum by ("gen_ai.request.model") (increase({"gen_ai.client.token.usage_sum"}[5m]))` | `sum by ("gen_ai.request.model") (increase({"gen_ai.client.inference.usage.input_tokens_total"}[5m])) + sum by ("gen_ai.request.model") (increase({"gen_ai.client.inference.usage.output_tokens_total"}[5m]))` |
| Cache hit ratio (cached vs. total input tokens) | Not available as a metric. Only from `gen_ai.usage.cache_read.input_tokens` and `gen_ai.usage.input_tokens` span attributes. | `sum(increase({"gen_ai.client.inference.usage.cache_read.input_tokens_total"}[5m])) / sum(increase({"gen_ai.client.inference.usage.input_tokens_total"}[5m]))` |
| Embeddings latency p95 by model | `histogram_quantile(0.95, sum by ("le", "gen_ai.request.model") (rate({"gen_ai.client.operation.duration_bucket", "gen_ai.operation.name"="embeddings"}[5m])))` | `histogram_quantile(0.95, sum by ("le", "gen_ai.request.model") (rate({"gen_ai.client.embeddings.duration_bucket"}[5m])))` |
| Embeddings input tokens | `sum(increase({"gen_ai.client.token.usage_sum", "gen_ai.operation.name"="embeddings"}[5m]))` | `sum(increase({"gen_ai.client.embeddings.operation.input_tokens_sum"}[5m]))` |
| Remote agent invocation latency p95 by agent | `histogram_quantile(0.95, sum by ("le") (rate({"gen_ai.client.operation.duration_bucket", "gen_ai.operation.name"="invoke_agent"}[5m])))` | `histogram_quantile(0.95, sum by ("le", "gen_ai.agent.name") (rate({"gen_ai.client.invoke_agent.duration_bucket"}[5m])))` |
| Agent invocation rate and error rate by agent | From internal `invoke_agent` spans only. | `sum by ("gen_ai.agent.name") (rate({"gen_ai.invoke_agent.duration_count", "gen_ai.operation.name"="invoke_agent"}[5m]))`; filter on `"error.type"!=""` for errors. |
| Agent invocation latency p95 by agent | From internal `invoke_agent` span durations only. | `histogram_quantile(0.95, sum by ("le", "gen_ai.agent.name") (rate({"gen_ai.invoke_agent.duration_bucket", "gen_ai.operation.name"="invoke_agent"}[5m])))` |
| Workflow latency p95 by workflow | From `invoke_workflow` spans only. | `histogram_quantile(0.95, sum by ("le", "gen_ai.agent.name") (rate({"gen_ai.invoke_agent.duration_bucket", "gen_ai.operation.name"="invoke_workflow"}[5m])))` |
| Tool call rate and error rate by tool | From `execute_tool` spans only. | `sum by ("gen_ai.tool.name") (rate({"gen_ai.execute_tool.duration_count"}[5m]))`; filter on `"error.type"!=""` for errors. |
| Tool call latency p95 by tool | From `execute_tool` span durations only. | `histogram_quantile(0.95, sum by ("le", "gen_ai.tool.name") (rate({"gen_ai.execute_tool.duration_bucket"}[5m])))` |
| Retrieval latency p95 | `histogram_quantile(0.95, sum by ("le") (rate({"gen_ai.client.operation.duration_bucket", "gen_ai.operation.name"="retrieval"}[5m])))` | `histogram_quantile(0.95, sum by ("le") (rate({"gen_ai.retrieval.duration_bucket"}[5m])))` for framework retrieval. Use database or other client metrics for calls to retrieval services. |
| Model and tool calls per agent invocation | Not available. | `gen_ai.invoke_agent.inference_calls` and `gen_ai.invoke_agent.tool_calls` histograms. |
| OpenAI model call latency p95 by service tier | `histogram_quantile(0.95, sum by ("le", "openai.response.service_tier") (rate({"gen_ai.client.operation.duration_bucket", "gen_ai.provider.name"="openai"}[5m])))` | `histogram_quantile(0.95, sum by ("le", "gen_ai.response.service_tier") (rate({"gen_ai.client.inference.duration_bucket"}[5m])))`; works for any provider that reports a tier. |
| Tokens spent on failed operations | Not available as a metric. | `sum(increase({"gen_ai.client.inference.usage.input_tokens_total", "error.type"!=""}[5m]))` |

## Summary of changes

### All GenAI signals

| Change | PR | Comments |
| --- | --- | --- |
| `gen_ai.provider.name` value `mistral_ai` &rarr; `mistral` | [#506](https://github.com/open-telemetry/semantic-conventions-genai/pull/506) | |
| Structured content attributes | [#634](https://github.com/open-telemetry/semantic-conventions-genai/pull/634) | Attributes with a JSON schema (for example `gen_ai.input.messages`, `gen_ai.tool.definitions`) are now always structured. The JSON-string fallback on spans is removed. |
| Undocumented message parts, tool definitions, and server tool calls | [#769](https://github.com/open-telemetry/semantic-conventions-genai/pull/769) | `type` is `_OTHER` and the provider's type is in `type_original`. |
| Properties with no value in structured content | [#771](https://github.com/open-telemetry/semantic-conventions-genai/pull/771) | Omitted instead of set to `null`, except in arrays. |
| `gen_ai.tool.definitions` | [#722](https://github.com/open-telemetry/semantic-conventions-genai/pull/722) | Now controlled by the shared content-capture setting (`OTEL_INSTRUMENTATION_GENAI_CAPTURE_CONTENT`), off by default. |

### Inference span and event attributes

| Change | PR | Comments |
| --- | --- | --- |
| `gen_ai.usage.cache_creation.input_tokens` &rarr; `gen_ai.usage.cache_write.input_tokens` | [#440](https://github.com/open-telemetry/semantic-conventions-genai/pull/440) | |
| `gen_ai.request.top_k` | [#217](https://github.com/open-telemetry/semantic-conventions-genai/pull/217) | Type changed from `double` to `int`; decoding only. |
| `gen_ai.system_instructions` | [#257](https://github.com/open-telemetry/semantic-conventions-genai/pull/257) | Limited to text parts. |
| `gen_ai.output.messages[].finish_reason` | [#363](https://github.com/open-telemetry/semantic-conventions-genai/pull/363) | Deprecated, use `gen_ai.response.finish_reasons`. |
| `BlobPart.content` in `gen_ai.input.messages` and `gen_ai.output.messages` | [#144](https://github.com/open-telemetry/semantic-conventions-genai/pull/144) | Now optional. |
| `openai.request.service_tier` &rarr; `gen_ai.request.service_tier` | [#718](https://github.com/open-telemetry/semantic-conventions-genai/pull/718) | |
| `openai.response.service_tier` &rarr; `gen_ai.response.service_tier` | [#718](https://github.com/open-telemetry/semantic-conventions-genai/pull/718) | |
| `gen_ai.response.finish_reasons` | [#678](https://github.com/open-telemetry/semantic-conventions-genai/pull/678) | `interrupted` instead of `error` when the caller closes the stream before a finish reason arrives. |
| Span kind | [#776](https://github.com/open-telemetry/semantic-conventions-genai/pull/776) | Always `CLIENT`. `INTERNAL` is no longer allowed. |

References:

- [Model spans v1.41.0](https://github.com/open-telemetry/semantic-conventions/blob/v1.41.0/docs/gen-ai/gen-ai-spans.md)
- [Client inference (latest)](/docs/gen-ai/client-inference.md)
- [OpenAI (latest)](/docs/openai/README.md)

### Execute tool span attributes

| Change | PR | Comments |
| --- | --- | --- |
| `gen_ai.tool.call.result` | [#676](https://github.com/open-telemetry/semantic-conventions-genai/pull/676) | Now an object with `value` (the result) and `parts` (content blocks), not the result itself. |
| `error.type` | [#759](https://github.com/open-telemetry/semantic-conventions-genai/pull/759) | Also set, with `Error` span status, when the tool result reports an error. Applies to `gen_ai.execute_tool.duration` too. |

References:

- [Execute tool (latest)](/docs/gen-ai/execute-tool.md)

### Memory spans

| Change | PR | Comments |
| --- | --- | --- |
| Span kind | [#783](https://github.com/open-telemetry/semantic-conventions-genai/pull/783) | Always `CLIENT`. `INTERNAL` is no longer allowed. |

References:

- [Client memory (latest)](/docs/gen-ai/client-memory.md)

### Retrieval spans

| Change | PR | Comments |
| --- | --- | --- |
| `retrieval` client span | [#645](https://github.com/open-telemetry/semantic-conventions-genai/pull/645) | Deprecated. Use database or other client conventions for calls to retrieval services, and the new internal `retrieval` span ([#644](https://github.com/open-telemetry/semantic-conventions-genai/pull/644)) for retrieval done by GenAI frameworks and applications. |
| `gen_ai.request.top_k` &rarr; `gen_ai.retrieval.top_k` | [#217](https://github.com/open-telemetry/semantic-conventions-genai/pull/217) | Type `int`. |

References:

- [Retrieval (latest)](/docs/gen-ai/retrieval.md)

### Invoke agent internal span attributes

| Change | PR | Comments |
| --- | --- | --- |
| `gen_ai.agent.id` | [#242](https://github.com/open-telemetry/semantic-conventions-genai/pull/242) | Removed. |
| `gen_ai.agent.version` | [#322](https://github.com/open-telemetry/semantic-conventions-genai/pull/322) | Removed. |
| `gen_ai.provider.name` | [#289](https://github.com/open-telemetry/semantic-conventions-genai/pull/289) | Removed. |
| `gen_ai.usage.cache_read.input_tokens` | [#469](https://github.com/open-telemetry/semantic-conventions-genai/pull/469) | Removed. |
| `gen_ai.usage.cache_creation.input_tokens` | [#469](https://github.com/open-telemetry/semantic-conventions-genai/pull/469) | Removed. |
| `gen_ai.request.*` model parameters and `gen_ai.output.type` | [#893](https://github.com/open-telemetry/semantic-conventions-genai/pull/893) | Removed. `gen_ai.request.model` remains. |
| `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens` | [#890](https://github.com/open-telemetry/semantic-conventions-genai/pull/890) | Sum of the inference calls the invocation issued itself, excluding sub-agents. |

References:

- [Agent spans v1.41.0](https://github.com/open-telemetry/semantic-conventions/blob/v1.41.0/docs/gen-ai/gen-ai-agent-spans.md)
- [Invoke agent (latest)](/docs/gen-ai/invoke-agent.md)

### Invoke workflow span attributes

Workflows follow the internal `invoke_agent` span with `gen_ai.operation.name`
set to `invoke_workflow`
([#571](https://github.com/open-telemetry/semantic-conventions-genai/pull/571)).

| Change | PR | Comments |
| --- | --- | --- |
| `gen_ai.workflow.name` &rarr; `gen_ai.agent.name` | [#571](https://github.com/open-telemetry/semantic-conventions-genai/pull/571) | |

### Invoke agent client and create agent span attributes

| Change | PR | Comments |
| --- | --- | --- |
| `gen_ai.agent.id` | [#242](https://github.com/open-telemetry/semantic-conventions-genai/pull/242) | Now a stable hosted-agent identifier. Don't use transient instance IDs. |

References:

- [Client invoke agent (latest)](/docs/gen-ai/client-invoke-agent.md)

### Exception events

`gen_ai.client.operation.exception` is replaced by operation-specific events.
It remains for other GenAI client operations.

| Event | PR | Replaces |
| --- | --- | --- |
| `gen_ai.client.inference.exception` | [#658](https://github.com/open-telemetry/semantic-conventions-genai/pull/658) | `gen_ai.client.operation.exception` for inference |
| `gen_ai.client.embeddings.exception` | [#659](https://github.com/open-telemetry/semantic-conventions-genai/pull/659) | `gen_ai.client.operation.exception` for embeddings |
| `gen_ai.client.invoke_agent.exception` | [#667](https://github.com/open-telemetry/semantic-conventions-genai/pull/667) | `gen_ai.client.operation.exception` for client `invoke_agent` |
| `gen_ai.client.fetch_response.exception` | [#669](https://github.com/open-telemetry/semantic-conventions-genai/pull/669) | New |
| `gen_ai.execute_tool.exception` | [#668](https://github.com/open-telemetry/semantic-conventions-genai/pull/668) | New |
| `gen_ai.invoke_agent.exception` | [#670](https://github.com/open-telemetry/semantic-conventions-genai/pull/670) | New |

References:

- [Exceptions v1.41.0](https://github.com/open-telemetry/semantic-conventions/blob/v1.41.0/docs/gen-ai/gen-ai-exceptions.md)
- [GenAI registry (latest)](/docs/gen-ai/registry/README.md)

### Other events

| Change | PR | Comments |
| --- | --- | --- |
| `gen_ai.client.inference.operation.details` | [#579](https://github.com/open-telemetry/semantic-conventions-genai/pull/579) | Now recommended instead of opt-in. |

### GenAI client operation duration metric

`gen_ai.client.operation.duration` is split into per-operation metrics. It
remains only for `create_agent`, `fetch_response`, and memory operations
([#746](https://github.com/open-telemetry/semantic-conventions-genai/pull/746)).
The OpenAI refinement of this metric is removed
([#743](https://github.com/open-telemetry/semantic-conventions-genai/pull/743)).

| Operation | Metric | PR |
| --- | --- | --- |
| Inference (`chat`, `generate_content`, `text_completion`) | `gen_ai.client.inference.duration` | [#521](https://github.com/open-telemetry/semantic-conventions-genai/pull/521) |
| `embeddings` | `gen_ai.client.embeddings.duration` | [#578](https://github.com/open-telemetry/semantic-conventions-genai/pull/578) |
| Client `invoke_agent` | `gen_ai.client.invoke_agent.duration` | [#635](https://github.com/open-telemetry/semantic-conventions-genai/pull/635) |
| `execute_tool` | `gen_ai.execute_tool.duration` | [#636](https://github.com/open-telemetry/semantic-conventions-genai/pull/636) |
| `retrieval` | `gen_ai.retrieval.duration` for framework retrieval; database or other client metrics for retrieval services | [#643](https://github.com/open-telemetry/semantic-conventions-genai/pull/643), [#644](https://github.com/open-telemetry/semantic-conventions-genai/pull/644) |

Attribute changes:

- `gen_ai.client.invoke_agent.duration` adds `gen_ai.agent.name`.
- `gen_ai.client.inference.duration` adds `gen_ai.agent.name`
  ([#764](https://github.com/open-telemetry/semantic-conventions-genai/pull/764))
  and `gen_ai.response.service_tier`, which replaces
  `openai.response.service_tier`
  ([#718](https://github.com/open-telemetry/semantic-conventions-genai/pull/718)).

References:

- [Metric `gen_ai.client.operation.duration` v1.41.0](https://github.com/open-telemetry/semantic-conventions/blob/v1.41.0/docs/gen-ai/gen-ai-metrics.md#metric-gen_aiclientoperationduration)
- [Client inference (latest)](/docs/gen-ai/client-inference.md)
- [Client embeddings (latest)](/docs/gen-ai/client-embeddings.md)
- [Client invoke agent (latest)](/docs/gen-ai/client-invoke-agent.md)
- [Execute tool (latest)](/docs/gen-ai/execute-tool.md)
- [Retrieval (latest)](/docs/gen-ai/retrieval.md)

### GenAI client streaming metrics

Metric changes:

- **Name**: `gen_ai.client.operation.time_to_first_chunk` &rarr;
  `gen_ai.client.inference.time_to_first_chunk`
  ([#521](https://github.com/open-telemetry/semantic-conventions-genai/pull/521))
- **Name**: `gen_ai.client.operation.time_per_output_chunk` &rarr;
  `gen_ai.client.inference.time_per_output_chunk`
  ([#521](https://github.com/open-telemetry/semantic-conventions-genai/pull/521))
- **Attributes**: add `gen_ai.agent.name`
  ([#764](https://github.com/open-telemetry/semantic-conventions-genai/pull/764))
  and `gen_ai.response.service_tier` when known by the first chunk
  ([#718](https://github.com/open-telemetry/semantic-conventions-genai/pull/718),
  [#761](https://github.com/open-telemetry/semantic-conventions-genai/pull/761))

References:

- [Metric `gen_ai.client.operation.time_to_first_chunk` v1.41.0](https://github.com/open-telemetry/semantic-conventions/blob/v1.41.0/docs/gen-ai/gen-ai-metrics.md#metric-gen_aiclientoperationtime_to_first_chunk)
- [Client inference (latest)](/docs/gen-ai/client-inference.md)

### GenAI client token usage metric

Metric changes:

- **Name**: `gen_ai.client.token.usage` removed and replaced by the metrics
  below ([#374](https://github.com/open-telemetry/semantic-conventions-genai/pull/374),
  [#578](https://github.com/open-telemetry/semantic-conventions-genai/pull/578))
- **Attributes**: `gen_ai.token.type` removed; new `gen_ai.token.modality`
  on usage counters except reasoning tokens
  ([#374](https://github.com/open-telemetry/semantic-conventions-genai/pull/374))

| Metric | Instrument | Replaces |
| --- | --- | --- |
| `gen_ai.client.inference.usage.input_tokens` | Counter | `gen_ai.client.token.usage` `_sum` with `gen_ai.token.type="input"` |
| `gen_ai.client.inference.usage.output_tokens` | Counter | `gen_ai.client.token.usage` `_sum` with `gen_ai.token.type="output"` |
| `gen_ai.client.inference.usage.cache_read.input_tokens` | Counter | New |
| `gen_ai.client.inference.usage.cache_write.input_tokens` | Counter | New |
| `gen_ai.client.inference.usage.reasoning.output_tokens` | Counter | New |
| `gen_ai.client.inference.operation.input_tokens` | Histogram | `gen_ai.client.token.usage` with `gen_ai.token.type="input"` for inference |
| `gen_ai.client.inference.operation.output_tokens` | Histogram | `gen_ai.client.token.usage` with `gen_ai.token.type="output"` for inference |
| `gen_ai.client.embeddings.operation.input_tokens` | Histogram | `gen_ai.client.token.usage` with `gen_ai.operation.name="embeddings"` |

Histograms are recorded for every operation, including failed ones, with
`error.type` and `0` when no usage was received
([#536](https://github.com/open-telemetry/semantic-conventions-genai/pull/536)).
Counters record only known, positive values
([#602](https://github.com/open-telemetry/semantic-conventions-genai/pull/602)).
Use histogram `_count` for per-operation averages, not counters.
Counters set `error.type` when tokens come from a failed operation
([#723](https://github.com/open-telemetry/semantic-conventions-genai/pull/723)).
Inference token metrics also add `gen_ai.agent.name`
([#764](https://github.com/open-telemetry/semantic-conventions-genai/pull/764))
and `gen_ai.response.service_tier`
([#718](https://github.com/open-telemetry/semantic-conventions-genai/pull/718)).

References:

- [Metric `gen_ai.client.token.usage` v1.41.0](https://github.com/open-telemetry/semantic-conventions/blob/v1.41.0/docs/gen-ai/gen-ai-metrics.md#metric-gen_aiclienttokenusage)
- [Inference token metrics (latest)](/docs/README.md#inference-token-metrics)
- [Client embeddings (latest)](/docs/gen-ai/client-embeddings.md)

### MCP spans and metrics

| Change | PR | Comments |
| --- | --- | --- |
| `rpc.response.status_code` &rarr; `rpc.status_code` | [#732](https://github.com/open-telemetry/semantic-conventions-genai/pull/732) | JSON-RPC error code on spans and metrics. |
| Server error reporting | [#389](https://github.com/open-telemetry/semantic-conventions-genai/pull/389) | Server telemetry no longer treats caller errors (`-32700`, `-32600`, `-32601`, `-32602`, `-32002`) as errors. Client telemetry treats all JSON-RPC error codes as errors. |
| `mcp.client.session.duration`, `mcp.server.session.duration` | [#453](https://github.com/open-telemetry/semantic-conventions-genai/pull/453) | `network.transport` and `network.protocol.version` removed. |
| `error.type` value `tool_error` &rarr; `_OTHER` | [#759](https://github.com/open-telemetry/semantic-conventions-genai/pull/759) | When `CallToolResult.isError` is `true`. |

References:

- [MCP v1.41.0](https://github.com/open-telemetry/semantic-conventions/blob/v1.41.0/docs/gen-ai/mcp.md)
- [MCP (latest)](/docs/mcp/README.md)

### Duration histogram buckets

Recommended bucket boundaries changed
([#655](https://github.com/open-telemetry/semantic-conventions-genai/pull/655),
[#745](https://github.com/open-telemetry/semantic-conventions-genai/pull/745),
[#779](https://github.com/open-telemetry/semantic-conventions-genai/pull/779)).
Update queries and alerts that select specific `le` values.

| Metrics | v1.41.0 | Now |
| --- | --- | --- |
| GenAI client operation, inference, embeddings, execute tool, retrieval, and server request durations; inference chunk timings | `0.01, 0.02, 0.04, ..., 81.92` (doubling) | `0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60` |
| `gen_ai.invoke_agent.duration`, `gen_ai.client.invoke_agent.duration` | New | `0.1` to `86400`, with a 6-hour (`21600`) boundary |
| MCP operation and session durations | See v1.41.0 | Same decimal sequence; see [MCP (latest)](/docs/mcp/README.md) |

### New agent and tool metrics

| Metric | PR | Comments |
| --- | --- | --- |
| New: `gen_ai.invoke_agent.duration` | [#201](https://github.com/open-telemetry/semantic-conventions-genai/pull/201), [#322](https://github.com/open-telemetry/semantic-conventions-genai/pull/322), [#571](https://github.com/open-telemetry/semantic-conventions-genai/pull/571) | Covers agents and workflows; filter on `gen_ai.operation.name`. |
| New: `gen_ai.execute_tool.duration` | [#201](https://github.com/open-telemetry/semantic-conventions-genai/pull/201), [#322](https://github.com/open-telemetry/semantic-conventions-genai/pull/322) | |
| New: `gen_ai.invoke_agent.inference_calls` | [#336](https://github.com/open-telemetry/semantic-conventions-genai/pull/336) | |
| New: `gen_ai.invoke_agent.tool_calls` | [#336](https://github.com/open-telemetry/semantic-conventions-genai/pull/336) | |

References:

- [Invoke agent (latest)](/docs/gen-ai/invoke-agent.md)
- [Execute tool (latest)](/docs/gen-ai/execute-tool.md)

### New conventions

Additions with no v1.41.0 equivalent. No migration needed.

| Convention | PR |
| --- | --- |
| `fetch_response` client span | [#353](https://github.com/open-telemetry/semantic-conventions-genai/pull/353) |
| Memory client spans | [#140](https://github.com/open-telemetry/semantic-conventions-genai/pull/140) |
| `plan` internal span | [#97](https://github.com/open-telemetry/semantic-conventions-genai/pull/97) |
| `retrieval` internal span | [#644](https://github.com/open-telemetry/semantic-conventions-genai/pull/644) |
| Skill and command `execute_tool` spans with `gen_ai.skill.*` and `process.*` attributes | [#498](https://github.com/open-telemetry/semantic-conventions-genai/pull/498) |
| Agent transfer `execute_tool` span with `gen_ai.transfer.*` attributes | [#447](https://github.com/open-telemetry/semantic-conventions-genai/pull/447) |
| `invoke_runner` and `invoke_{framework_entrypoint}` operation names on internal `invoke_agent` spans | [#571](https://github.com/open-telemetry/semantic-conventions-genai/pull/571) |
| Realtime sessions: `realtime_inference` client and `user_speech` internal spans, `gen_ai.client.realtime_session.started` and `gen_ai.client.realtime_session.ended` events | [#394](https://github.com/open-telemetry/semantic-conventions-genai/pull/394) |
| External content references: `gen_ai.system_instructions_ref`, `gen_ai.input.messages_ref`, `gen_ai.output.messages_ref`, `gen_ai.tool.definitions_ref` | [#490](https://github.com/open-telemetry/semantic-conventions-genai/pull/490) |
| A2A protocol client and server spans | [#195](https://github.com/open-telemetry/semantic-conventions-genai/pull/195) |
| Prompt template attributes: `gen_ai.prompt.version`, `gen_ai.prompt.variables` | [#179](https://github.com/open-telemetry/semantic-conventions-genai/pull/179), [#696](https://github.com/open-telemetry/semantic-conventions-genai/pull/696) |
| `gen_ai.request.reasoning.level` | [#258](https://github.com/open-telemetry/semantic-conventions-genai/pull/258) |
| Per-modality token usage attributes: `gen_ai.usage.{text,image,audio}.*` | [#440](https://github.com/open-telemetry/semantic-conventions-genai/pull/440) |
| `gen_ai.main_agent` entity and resource attributes | [#270](https://github.com/open-telemetry/semantic-conventions-genai/pull/270) |
| `gen_ai.request.service_tier` and `gen_ai.response.service_tier` for all providers | [#718](https://github.com/open-telemetry/semantic-conventions-genai/pull/718) |
| `gen_ai.agent.invocation.root` on the internal `invoke_agent` span and `gen_ai.invoke_agent.duration` | [#689](https://github.com/open-telemetry/semantic-conventions-genai/pull/689) |
| Token usage attributes on the `fetch_response` span | [#516](https://github.com/open-telemetry/semantic-conventions-genai/pull/516) |
| More external content references: `gen_ai.tool.call.arguments_ref`, `gen_ai.tool.call.result_ref`, `gen_ai.retrieval.query.text_ref`, `gen_ai.retrieval.documents_ref`, `gen_ai.memory.query.text_ref`, `gen_ai.memory.records_ref`, `gen_ai.prompt.variables_ref` | [#704](https://github.com/open-telemetry/semantic-conventions-genai/pull/704) |
| Model generation request attributes (`gen_ai.request.temperature`, `gen_ai.request.top_p`, and others) on the `realtime_inference` span | [#790](https://github.com/open-telemetry/semantic-conventions-genai/pull/790) |
| `gen_ai.response.cached` for full-response cache hits on inference and embeddings spans, events, and metrics | [#789](https://github.com/open-telemetry/semantic-conventions-genai/pull/789) |

References:

- [Execute tool (latest)](/docs/gen-ai/execute-tool.md)
- [Realtime (latest)](/docs/gen-ai/client-realtime-inference.md)
- [A2A (latest)](/docs/a2a/README.md)
