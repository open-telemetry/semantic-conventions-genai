# Agent call examples

These examples illustrate [agent invocation spans](/docs/gen-ai/invoke-agent.md).

<!-- toc -->

- [Agent tool transfer that returns to the source](#agent-tool-transfer-that-returns-to-the-source)
- [Agent tool transfer that passes control](#agent-tool-transfer-that-passes-control)
- [Aggregating token usage for dashboards](#aggregating-token-usage-for-dashboards)

<!-- tocstop -->

## Agent tool transfer that returns to the source

In this example, `root_agent` invokes `weather_specialist` through an agent tool
and resumes after the specialist returns. Content capturing is disabled.

**Source agent span:**

| Property | Value |
| --- | --- |
| Span name | `"invoke_agent root_agent"` |
| Span kind | `INTERNAL` |
| Span status | `UNSET` |
| Trace id | `"4bf92f3577b34da6a3ce929d0e0e4736"` |
| Span id | `"00f067aa0ba902b7"` |
| `gen_ai.operation.name` | `"invoke_agent"` |
| `gen_ai.agent.name` | `"root_agent"` |
| `gen_ai.request.model` | `"gemini-2.0-flash"` |

**Agent tool span:**

| Property | Value |
| --- | --- |
| Span name | `"execute_tool weather_specialist"` |
| Span kind | `INTERNAL` |
| Span status | `UNSET` |
| Trace id | `"4bf92f3577b34da6a3ce929d0e0e4736"` |
| Span id | `"b9c7c989f97918e1"` |
| Parent span id | `"00f067aa0ba902b7"` |
| `gen_ai.operation.name` | `"execute_tool"` |
| `gen_ai.agent.name` | `"root_agent"` |
| `gen_ai.tool.name` | `"weather_specialist"` |
| `gen_ai.tool.type` | `"function"` |
| `gen_ai.tool.call.id` | `"call_weather_1"` |
| `gen_ai.transfer.mode` | `"return_to_caller"` |
| `gen_ai.transfer.target.name` | `"weather_specialist"` |

**Target agent span:**

| Property | Value |
| --- | --- |
| Span name | `"invoke_agent weather_specialist"` |
| Span kind | `INTERNAL` |
| Span status | `UNSET` |
| Trace id | `"4bf92f3577b34da6a3ce929d0e0e4736"` |
| Span id | `"7b3f9e6d4a1c2058"` |
| Parent span id | `"b9c7c989f97918e1"` |
| `gen_ai.operation.name` | `"invoke_agent"` |
| `gen_ai.agent.name` | `"weather_specialist"` |
| `gen_ai.request.model` | `"gemini-2.0-flash"` |

## Agent tool transfer that passes control

In this example, `agent-a` calls a transfer tool that passes control to `agent-b`.
The enclosing framework runner invokes the agents as separate steps, so their spans are
siblings. The transfer tool selects the next agent but does not invoke it.
Content capturing is disabled.

**Enclosing runner span:**

| Property | Value |
| --- | --- |
| Span name | `"invoke_runner"` |
| Span kind | `INTERNAL` |
| Span status | `UNSET` |
| Trace id | `"7d3a91e25c6f408ab2e019f7d4c83560"` |
| Span id | `"5d9fb1324680ace2"` |
| `gen_ai.operation.name` | `"invoke_runner"` |

**Source agent span:**

| Property | Value |
| --- | --- |
| Span name | `"invoke_agent agent-a"` |
| Span kind | `INTERNAL` |
| Span status | `UNSET` |
| Trace id | `"7d3a91e25c6f408ab2e019f7d4c83560"` |
| Span id | `"2a6c8e0f13579bdf"` |
| Parent span id | `"5d9fb1324680ace2"` |
| `gen_ai.operation.name` | `"invoke_agent"` |
| `gen_ai.agent.name` | `"agent-a"` |
| `gen_ai.request.model` | `"gpt-4o-mini"` |

**Transfer tool span:**

| Property | Value |
| --- | --- |
| Span name | `"execute_tool transfer_to_agent_b"` |
| Span kind | `INTERNAL` |
| Span status | `UNSET` |
| Trace id | `"7d3a91e25c6f408ab2e019f7d4c83560"` |
| Span id | `"3b7d9f102468ace0"` |
| Parent span id | `"2a6c8e0f13579bdf"` |
| `gen_ai.operation.name` | `"execute_tool"` |
| `gen_ai.agent.name` | `"agent-a"` |
| `gen_ai.tool.name` | `"transfer_to_agent_b"` |
| `gen_ai.tool.type` | `"function"` |
| `gen_ai.tool.call.id` | `"call_transfer_1"` |
| `gen_ai.transfer.mode` | `"pass_control"` |
| `gen_ai.transfer.target.name` | `"agent-b"` |

**Target agent span:**

| Property | Value |
| --- | --- |
| Span name | `"invoke_agent agent-b"` |
| Span kind | `INTERNAL` |
| Span status | `UNSET` |
| Trace id | `"7d3a91e25c6f408ab2e019f7d4c83560"` |
| Span id | `"4c8ea0213579bdf1"` |
| Parent span id | `"5d9fb1324680ace2"` |
| `gen_ai.operation.name` | `"invoke_agent"` |
| `gen_ai.agent.name` | `"agent-b"` |
| `gen_ai.request.model` | `"gpt-4o-mini"` |

## Aggregating token usage for dashboards

For aggregate usage across requests, prefer
[inference token metrics](/docs/README.md#inference-token-metrics) because
trace sampling does not affect them. This example applies
[How to aggregate token usage](/docs/README.md#how-to-aggregate-token-usage)
to an individual trace.

In this synthetic trace, `root_agent` makes two inference calls and invokes
`weather_specialist`, which makes one. Each call produces a client inference
span named `"chat gpt-4"`, as in the [LLM call examples](examples-llm-calls.md).

On a [`gen_ai.invoke_agent.internal`](/docs/gen-ai/registry/spans/gen_ai.invoke_agent.internal.md)
span, `gen_ai.usage.input_tokens` and `gen_ai.usage.output_tokens` sum only
the inference calls that invocation issued, excluding calls by sub-agents.

| Span name | Input tokens | Output tokens |
| --- | ---: | ---: |
| `"chat gpt-4"` (root agent, first call) | 70 | 15 |
| `"chat gpt-4"` (weather specialist) | 50 | 15 |
| `"chat gpt-4"` (root agent, second call) | 80 | 20 |
| `"invoke_agent root_agent"` | 150 | 35 |
| `"invoke_agent weather_specialist"` | 50 | 15 |

For the trace total, count all three distinct inference calls once each,
even though they share the same `gen_ai.operation.name` (`chat`).
They yield 70 + 50 + 80 = **200 input tokens** and
15 + 15 + 20 = **50 output tokens**.

If multiple services report inference spans, group by `service.name` and,
when available, `service.namespace`. If multiple instrumentation layers
report the same call, select one layer for that call.

For a per-agent breakdown, use the two internal agent spans separately.
Their calls are disjoint and cover the entire trace, so their totals also
sum to 150 + 50 = 200 input tokens and 35 + 15 = 50 output tokens.
Adding both views together would count every call twice, reporting
400 input tokens and 100 output tokens.

If inference spans or usage attributes are missing, label the available
counts as observed usage. Do not add agent rollups to a partial inference
total. For example, if the second root call is missing, adding the root
agent's rollup would count its first call twice.
