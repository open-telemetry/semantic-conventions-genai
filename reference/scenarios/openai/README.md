# openai

The `openai` client is a **model-call boundary**: it calls the model directly,
so it owns inference and embeddings. It also owns memory (the Conversations
API and stored responses via `store` / `previous_response_id`). It has no agent, workflow, or plan concepts (the
Assistants API is covered by the `openai-assistants` scenario).

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| inference (`chat`) | Yes — calls the model directly | ✅ Implemented, including background inference duration, streaming TTFC, output-chunk intervals, service-tier timing labels, and structured-output failures |
| embeddings | Yes — calls the model directly | ✅ Implemented |
| fetch_response | Yes — Responses API `client.responses.retrieve` | ✅ Implemented, including operation duration and tool definitions |
| execute_tool | No — the base client returns tool calls but doesn't execute them; the tool runs in app code | ➖ Not instrumentable |
| retrieval | No - Vector Stores search is a search service call, not GenAI retrieval; `file_search` runs server-side | ✅ Correctly not emitted |
| memory | Yes — Conversations API / stored responses | ❌ Not implemented |

The Chat Completions scenario checks that both streaming timing measurements count text and non-text output, including audio without a transcript. It also checks that metadata-only events don't reset the interval and that streams with fewer than two output chunks record no interval.

The scenario also checks metadata filtering, authentication, retry backoff, and streams with no output using the real SDK, mock HTTP responses, and a controlled clock. Service tiers reported before or in the first output chunk label every timing measurement; tiers reported later label none but remain available on the span. These assertions run through `run-scenario openai`.

Configured endpoint coverage sends one OpenAI SDK call to a local gateway that
forwards to the mock backend and also exercises streaming inference, embeddings,
and fetching a stored response through that gateway. It asserts the gateway host
and port on the applicable CLIENT spans and metrics, and the inference
operation-details event. A separate call uses an HTTP transport proxy while the
SDK base URL remains the backend; its span, metrics, and event retain the
backend endpoint rather than the proxy.

The scenario assumes content capture is enabled. Tool definitions include
descriptions and parameter schemas from the SDK's `tools` argument.

Embeddings exercises the SDK's `BadRequestError` from
`client.embeddings.create` using a mock HTTP 400 response. The error handler
records a correlated `gen_ai.client.embeddings.exception` WARN log and re-raises
the exception. Failed requests record duration and zero input tokens with
`error.type`.

Inference exercises the SDK's `RateLimitError` from
`client.chat.completions.create` using a mock HTTP 429 response, and an `APIError`
from a streamed response. Both errors emit a correlated
`gen_ai.client.inference.exception` WARN log and propagate to the caller.
When the stream reports usage before it fails, the usage counters carry the
same `error.type` as the span.
Closing a stream without an error does not emit this log.

`gen_ai.client.operation.duration` measures `client.responses.retrieve` with
`gen_ai.operation.name=fetch_response`. It includes stream consumption for
streaming fetches, but not the original inference that created the response.

The [background inference example](/docs/gen-ai/non-normative/examples-llm-calls.md#background-inference)
shows a create-and-poll helper that owns the inference span. The background
scenario wraps the start call and its polls in one `chat` span, which carries
the final usage and records token metrics once. The helper records one
`gen_ai.client.inference.duration` measurement from the start of creation
through the final poll or until creation or polling fails. A later read falls
outside both the span and the measurement. The fetch scenario covers reads
with no owning layer. In both, the first poll returns no usage, and later reads
report the original usage without recording token metrics.

A successful poll can return a failed or cancelled generation. The inference
span records the error, while the fetch span remains successful. If the start
call or a poll raises, the helper emits an inference exception and re-raises.
Missing input and output counts contribute zero to the operation histograms.

Fetch spans record the built-in `web_search` tool with type `_OTHER` and
`type_original` `web_search`. They record `gen_ai.tool.definitions` as `[]`
when the stored response includes an empty tool list and omit the attribute
when the response doesn't provide a list.

Fetch response exercises the SDK's `NotFoundError` from
`client.responses.retrieve` using a mock HTTP 404 response. The error handler
records a correlated `gen_ai.client.fetch_response.exception` WARN log and
re-raises the exception.
