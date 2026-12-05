<!--- Hugo front matter used to generate the website version of this page:
linkTitle: Token Metrics
--->

# Semantic conventions for generative AI inference token metrics

**Status**: [Development][DocumentStatus]

<!-- toc -->

- [Semantic conventions for generative AI inference token metrics](#semantic-conventions-for-generative-ai-inference-token-metrics)
  - [Inference token metrics](#inference-token-metrics)
    - [Metric: `gen_ai.client.inference.usage.input_tokens`](#metric-gen_aiclientinferenceusageinput_tokens)
    - [Metric: `gen_ai.client.inference.usage.output_tokens`](#metric-gen_aiclientinferenceusageoutput_tokens)
    - [Metric: `gen_ai.client.inference.usage.cache_read.input_tokens`](#metric-gen_aiclientinferenceusagecache_readinput_tokens)
    - [Metric: `gen_ai.client.inference.usage.cache_write.input_tokens`](#metric-gen_aiclientinferenceusagecache_writeinput_tokens)
    - [Metric: `gen_ai.client.inference.usage.reasoning.output_tokens`](#metric-gen_aiclientinferenceusagereasoningoutput_tokens)
    - [Metric: `gen_ai.client.inference.operation.input_tokens`](#metric-gen_aiclientinferenceoperationinput_tokens)
    - [Metric: `gen_ai.client.inference.operation.output_tokens`](#metric-gen_aiclientinferenceoperationoutput_tokens)
<!-- tocstop -->

## Inference token metrics

See [Inference token metrics](/docs/README.md#inference-token-metrics) for how usage counters and
per-operation histograms relate, and [how to aggregate token usage](/docs/README.md#how-to-aggregate-token-usage).

### Metric: `gen_ai.client.inference.usage.input_tokens`

See [`gen_ai.client.inference.usage.input_tokens`](/docs/gen-ai/registry/metrics/gen_ai.client.inference.usage.input_tokens.md) for the definition.

### Metric: `gen_ai.client.inference.usage.output_tokens`

See [`gen_ai.client.inference.usage.output_tokens`](/docs/gen-ai/registry/metrics/gen_ai.client.inference.usage.output_tokens.md) for the definition.

### Metric: `gen_ai.client.inference.usage.cache_read.input_tokens`

See [`gen_ai.client.inference.usage.cache_read.input_tokens`](/docs/gen-ai/registry/metrics/gen_ai.client.inference.usage.cache_read.input_tokens.md) for the definition.

### Metric: `gen_ai.client.inference.usage.cache_write.input_tokens`

See [`gen_ai.client.inference.usage.cache_write.input_tokens`](/docs/gen-ai/registry/metrics/gen_ai.client.inference.usage.cache_write.input_tokens.md) for the definition.

### Metric: `gen_ai.client.inference.usage.reasoning.output_tokens`

See [`gen_ai.client.inference.usage.reasoning.output_tokens`](/docs/gen-ai/registry/metrics/gen_ai.client.inference.usage.reasoning.output_tokens.md) for the definition.

### Metric: `gen_ai.client.inference.operation.input_tokens`

See [`gen_ai.client.inference.operation.input_tokens`](/docs/gen-ai/registry/metrics/gen_ai.client.inference.operation.input_tokens.md) for the definition.

### Metric: `gen_ai.client.inference.operation.output_tokens`

See [`gen_ai.client.inference.operation.output_tokens`](/docs/gen-ai/registry/metrics/gen_ai.client.inference.operation.output_tokens.md) for the definition.

[DocumentStatus]: https://opentelemetry.io/docs/specs/otel/document-status
