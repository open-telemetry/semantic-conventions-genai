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

A trace can contain both client inference spans and agent invocation spans
with `gen_ai.usage.input_tokens` and `gen_ai.usage.output_tokens` attributes.
Agent usage can summarize the same inference calls, so adding the two sets
of values overcounts token usage.

Consider a trace in which `root_agent` makes two inference calls and invokes
`weather_specialist`, which makes one inference call. Assume all three client
inference spans report token usage and each agent reports only its own calls.

| Span | Input tokens | Output tokens |
| --- | ---: | ---: |
| `chat` (root agent, first call) | 70 | 15 |
| `chat` (weather specialist) | 50 | 15 |
| `chat` (root agent, second call) | 80 | 20 |
| `invoke_agent root_agent` | 150 | 35 |
| `invoke_agent weather_specialist` | 50 | 15 |

For a trace-level dashboard, sum the client inference spans once per
operation: 200 input tokens and 50 output tokens. For the per-agent view,
show the agent invocation usage separately: 150/35 for `root_agent` and
50/15 for `weather_specialist`. Summing both views would incorrectly report
400 input tokens and 100 output tokens.

If inference spans or usage attributes are missing, label the trace-level
sum as observed usage rather than a complete total. Do not assume that
missing usage is zero or add agent rollups to fill the gap.
