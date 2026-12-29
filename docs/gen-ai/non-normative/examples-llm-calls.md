# LLM call examples

<!-- toc -->

- [Simple chat completion](#simple-chat-completion)
  - [GenAI client span when content capturing is disabled](#genai-client-span-when-content-capturing-is-disabled)
  - [GenAI client span when content capturing is enabled on span attributes](#genai-client-span-when-content-capturing-is-enabled-on-span-attributes)
  - [GenAI telemetry when content capturing is enabled on event attributes](#genai-telemetry-when-content-capturing-is-enabled-on-event-attributes)
- [Background inference](#background-inference)
- [Multimodal chat completion](#multimodal-chat-completion)
  - [Multimodal inputs example](#multimodal-inputs-example)
  - [Multimodal output example](#multimodal-output-example)
- [Tool calls (functions)](#tool-calls-functions)
  - [GenAI client spans when content capturing is disabled](#genai-client-spans-when-content-capturing-is-disabled)
    - [Application-specific custom attributes](#application-specific-custom-attributes)
  - [GenAI client spans when content capturing is enabled on span attributes](#genai-client-spans-when-content-capturing-is-enabled-on-span-attributes)
- [Tool call results](#tool-call-results)
  - [Object](#object)
  - [Serialized JSON](#serialized-json)
  - [Content blocks](#content-blocks)
  - [Structured content and content blocks](#structured-content-and-content-blocks)
  - [Unrecognized content blocks](#unrecognized-content-blocks)
- [System instructions along with chat history (content enabled)](#system-instructions-along-with-chat-history-content-enabled)
- [Chat completion with reasoning (content enabled)](#chat-completion-with-reasoning-content-enabled)
- [Tool calls (built-in)](#tool-calls-built-in)
- [Content without a matching part type](#content-without-a-matching-part-type)
  - [Undocumented part](#undocumented-part)
  - [Part documented by provider conventions](#part-documented-by-provider-conventions)
- [Chat completion with multiple choices](#chat-completion-with-multiple-choices)
  - [GenAI client span when content capturing is enabled on span attributes](#genai-client-span-when-content-capturing-is-enabled-on-span-attributes-1)
- [Realtime inference without tool calls](#realtime-inference-without-tool-calls)
  - [Realtime inference span when content capturing is disabled](#realtime-inference-span-when-content-capturing-is-disabled)
  - [Realtime inference span when content capturing is enabled on span attributes](#realtime-inference-span-when-content-capturing-is-enabled-on-span-attributes)
- [Realtime inference with tool calls](#realtime-inference-with-tool-calls)
  - [Tool execution across two generations](#tool-execution-across-two-generations)

<!-- tocstop -->

## Simple chat completion

This is an example of telemetry generated for a chat completion call with
system and user messages.

```mermaid
%%{init:
{
  "sequence": { "messageAlign": "left", "htmlLabels":true },
  "themeVariables": { "noteBkgColor" : "green", "noteTextColor": "black", "activationBkgColor": "green", "htmlLabels":true }
}
}%%
sequenceDiagram
    participant A as Application
    participant I as Instrumented Client
    participant M as Model
    A->>+I: #U+200D
    I->>M: input = [system: You are a helpful bot, user: Tell me a joke about OpenTelemetry]
    Note left of I: GenAI Client span
    I-->M: assistant: Why did the developer bring OpenTelemetry to the party? Because it always knows how to trace the fun!
    I-->>-A: #U+200D
```

### GenAI client span when content capturing is disabled

| Property                                      | Value                                      |
| --------------------------------------------- | ------------------------------------------ |
| Span name                                     | `"chat gpt-4"`                             |
| Trace id                                      | `"4bf92f3577b34da6a3ce929d0e0e4736"`       |
| Span id                                       | `"00f067aa0ba902b7"`                       |
| `gen_ai.provider.name`                        | `"openai"`                                 |
| `gen_ai.operation.name`                       | `"chat"`                                   |
| `gen_ai.request.model`                        | `"gpt-4"`                                  |
| `gen_ai.request.max_tokens`                   | `200`                                      |
| `gen_ai.request.top_p`                        | `1.0`                                      |
| `gen_ai.response.id`                          | `"chatcmpl-9J3uIL87gldCFtiIbyaOvTeYBRA3l"` |
| `gen_ai.response.model`                       | `"gpt-4-0613"`                             |
| `gen_ai.usage.input_tokens`                   | `52`                                       |
| `gen_ai.usage.output_tokens`                  | `47`                                       |
| `gen_ai.usage.cache_read.input_tokens`        | `20`                                       |
| `gen_ai.response.finish_reasons`              | `["stop"]`                                 |

### GenAI client span when content capturing is enabled on span attributes

| Property                                      | Value                                                      |
| --------------------------------------------- | ---------------------------------------------------------- |
| Span name                                     | `"chat gpt-4"`                                             |
| Trace id                                      | `"4bf92f3577b34da6a3ce929d0e0e4736"`                       |
| Span id                                       | `"00f067aa0ba902b7"`                                       |
| `gen_ai.provider.name`                        | `"openai"`                                                 |
| `gen_ai.operation.name`                       | `"chat"`                                                   |
| `gen_ai.request.model`                        | `"gpt-4"`                                                  |
| `gen_ai.request.max_tokens`                   | `200`                                                      |
| `gen_ai.request.top_p`                        | `1.0`                                                      |
| `gen_ai.response.id`                          | `"chatcmpl-9J3uIL87gldCFtiIbyaOvTeYBRA3l"`                 |
| `gen_ai.response.model`                       | `"gpt-4-0613"`                                             |
| `gen_ai.usage.input_tokens`                   | `52`                                                       |
| `gen_ai.usage.output_tokens`                  | `47`                                                       |
| `gen_ai.usage.cache_read.input_tokens`        | `20`                                                       |
| `gen_ai.response.finish_reasons`              | `["stop"]`                                                 |
| `gen_ai.input.messages`                       | [`gen_ai.input.messages`](#gen-ai-input-messages-simple)   |
| `gen_ai.output.messages`                      | [`gen_ai.output.messages`](#gen-ai-output-messages-simple) |

<span id="gen-ai-input-messages-simple">`gen_ai.input.messages` value</span>

```json
[
  {
    "role": "system",
    "parts": [
      {
        "type": "text",
        "content": "You are a helpful bot"
      }
    ]
  },
  {
    "role": "user",
    "parts": [
      {
        "type": "text",
        "content": "Tell me a joke about OpenTelemetry"
      }
    ]
  }
]
```

<span id="gen-ai-output-messages-simple">`gen_ai.output.messages` value</span>

```json
[
  {
    "role": "assistant",
    "parts": [
      {
        "type": "text",
        "content": " Why did the developer bring OpenTelemetry to the party? Because it always knows how to trace the fun!"
      }
    ]
  }
]
```

### GenAI telemetry when content capturing is enabled on event attributes

Span:

| Property                                      | Value                                      |
| --------------------------------------------- | ------------------------------------------ |
| Span name                                     | `"chat gpt-4"`                             |
| Trace id                                      | `"4bf92f3577b34da6a3ce929d0e0e4736"`       |
| Span id                                       | `"00f067aa0ba902b7"`                       |
| `gen_ai.provider.name`                        | `"openai"`                                 |
| `gen_ai.operation.name`                       | `"chat"`                                   |
| `gen_ai.request.model`                        | `"gpt-4"`                                  |
| `gen_ai.request.max_tokens`                   | `200`                                      |
| `gen_ai.request.top_p`                        | `1.0`                                      |
| `gen_ai.response.id`                          | `"chatcmpl-9J3uIL87gldCFtiIbyaOvTeYBRA3l"` |
| `gen_ai.response.model`                       | `"gpt-4-0613"`                             |
| `gen_ai.usage.input_tokens`                   | `52`                                       |
| `gen_ai.usage.output_tokens`                  | `47`                                       |
| `gen_ai.usage.cache_read.input_tokens`        | `20`                                       |
| `gen_ai.response.finish_reasons`              | `["stop"]`                                 |

Event:

| Property                                      | Value                                                     |
| --------------------------------------------- | --------------------------------------------------------- |
| Trace id                                      | `"4bf92f3577b34da6a3ce929d0e0e4736"`                      |
| Span id                                       | `"00f067aa0ba902b7"`                                      |
| `gen_ai.provider.name`                        | `"openai"`                                                |
| `gen_ai.operation.name`                       | `"chat"`                                                  |
| `gen_ai.request.model`                        | `"gpt-4"`                                                 |
| `gen_ai.request.max_tokens`                   | `200`                                                     |
| `gen_ai.request.top_p`                        | `1.0`                                                     |
| `gen_ai.response.id`                          | `"chatcmpl-9J3uIL87gldCFtiIbyaOvTeYBRA3l"`                |
| `gen_ai.response.model`                       | `"gpt-4-0613"`                                            |
| `gen_ai.usage.input_tokens`                   | `52`                                                      |
| `gen_ai.usage.output_tokens`                  | `47`                                                      |
| `gen_ai.usage.cache_read.input_tokens`        | `20`                                                      |
| `gen_ai.response.finish_reasons`              | `["stop"]`                                                |
| `gen_ai.input.messages`          | [`gen_ai.input.messages`](#gen-ai-input-messages-event)   |
| `gen_ai.output.messages`         | [`gen_ai.output.messages`](#gen-ai-output-messages-event) |

<span id="gen-ai-input-messages-event">`gen_ai.input.messages` value</span>

```json
[
  {
    "role": "system",
    "parts": [
      {
        "type": "text",
        "content": "You are a helpful bot"
      }
    ]
  },
  {
    "role": "user",
    "parts": [
      {
        "type": "text",
        "content": "Tell me a joke about OpenTelemetry"
      }
    ]
  }
]
```

<span id="gen-ai-output-messages-event">`gen_ai.output.messages` value</span>

```json
[
  {
    "role": "assistant",
    "parts": [
      {
        "type": "text",
        "content": " Why did the developer bring OpenTelemetry to the party? Because it always knows how to trace the fun!"
      }
    ]
  }
]
```

## Background inference

A library or agent framework helper starts an [OpenAI background response](https://developers.openai.com/api/docs/guides/background/)
and polls until it completes. The helper sees where the inference begins and
ends, so it records one [inference span](/docs/gen-ai/registry/spans/gen_ai.client.inference.md)
from the start call to the completed poll. The initial request returns a
response ID before the output is ready. Each poll is a separate
[fetch](/docs/gen-ai/registry/spans/gen_ai.fetch_response.client.md).

```mermaid
sequenceDiagram
    participant A as Application
    participant H as Library helper
    participant C as Instrumented client
    participant P as Provider
    A->>+H: Create and poll
    rect rgba(128, 128, 128, 0.1)
    Note over H,C: chat gpt-4o-mini (inference span)
    H->>+C: Start background inference
    C->>P: POST /responses
    P-->>C: queued, resp_123
    C-->>-H: resp_123
    H->>+C: Retrieve resp_123
    C->>P: GET /responses/resp_123
    P-->>C: in_progress
    C-->>-H: No usage yet
    H->>+C: Retrieve resp_123
    C->>P: GET /responses/resp_123
    P-->>C: completed
    C-->>-H: Output and usage
    end
    H-->>-A: Completed response
    A->>+C: Retrieve resp_123 later
    C->>P: GET /responses/resp_123
    P-->>C: completed
    C-->>-A: Same output and usage
```

The table shows the spans for the helper call. The HTTP client span for the initial
`POST` and both `fetch_response` spans are children of the `chat` span.
HTTP spans for the two reads and content attributes are omitted.

| Property | Inference | First poll | Second poll |
| --- | --- | --- | --- |
| Span name | `"chat gpt-4o-mini"` | `"fetch_response"` | `"fetch_response"` |
| `gen_ai.operation.name` | `"chat"` | `"fetch_response"` | `"fetch_response"` |
| `gen_ai.provider.name` | `"openai"` | `"openai"` | `"openai"` |
| `gen_ai.request.model` | `"gpt-4o-mini"` | | |
| `gen_ai.response.id` | `"resp_123"` | `"resp_123"` | `"resp_123"` |
| `gen_ai.response.status` | | `"in_progress"` | `"completed"` |
| `gen_ai.response.model` | `"gpt-4o-mini"` | `"gpt-4o-mini"` | `"gpt-4o-mini"` |
| `gen_ai.response.finish_reasons` | `["stop"]` | | `["stop"]` |
| `gen_ai.usage.input_tokens` | `25` | | `25` |
| `gen_ai.usage.output_tokens` | `12` | | `12` |

The first poll returns no usage. The second reports the same 25 input
and 12 output tokens as the inference span. Only the inference contributes
to token usage metrics. Each fetch records its own duration.

A later read of `resp_123`, after the helper returns, can return the same
counts again. It starts a new fetch outside the completed inference. If no
layer observes the full operation, the fetches can still be correlated by
`gen_ai.response.id` without reconstructing an inference span from the reads.

## Multimodal chat completion

Multimodal chat completions follow the same sequence and telemetry structure as [simple chat
completion](#simple-chat-completion) above, but contain additional types of Parts in the
`gen_ai.input.messages` and `gen_ai.output.messages` span/event attributes:

- `blob` parts, which represent data sent inline to or from the model.
- `uri` parts, which represent a reference to a remote file by URI.
- `file` parts, which represent a reference to a pre-uploaded file by ID.

These parts contain an optional `modality` field to capture the general category of the
content, and an optional `mime_type` to capture the specific [IANA media
type](https://www.iana.org/assignments/media-types/media-types.xhtml) of the content, if known.
See the [normative JSON schema](/model/gen-ai/gen-ai-input-messages.json) for more details.

### Multimodal inputs example

```jsonc
[
  {
    "role": "user",
    "parts": [
      {
        "type": "text",
        "content": "What is in the attached data?"
      },
      // A image with a URI
      {
        "type": "uri",
        "modality": "image",
        "mime_type": "image/png",
        "uri": "https://raw.githubusercontent.com/open-telemetry/opentelemetry.io/refs/heads/main/static/img/logos/opentelemetry-horizontal-color.png"
      },
      // A video with a vendor specific URI
      {
        "type": "uri",
        "modality": "video",
        "mime_type": "video/mp4",
        "uri": "gs://my-bucket/my-video.mp4"
      },
      // An image with opaque file ID e.g. the OpenAI files api
      {
        "type": "file",
        "file_id": "provider_fileid_123"
      },
      // An image with unknown mime_type but known modality
      {
        "type": "file",
        "modality": "image",
        "file_id": "provider_fileid_123"
      },
      // An inline image
      {
        "type": "blob",
        "modality": "image",
        "mime_type": "image/png",
        "content": "aGVsbG8gd29ybGQgaW1hZ2luZSB0aGlzIGlzIGFuIGltYWdlCg=="
      },
      // Inline audio
      {
        "type": "blob",
        "modality": "audio",
        "mime_type": "audio/wav",
        "content": "aGVsbG8gd29ybGQgaW1hZ2luZSB0aGlzIGlzIGFuIGltYWdlCg=="
      },
      // A document (e.g. a PDF for KYC extraction) referenced by URI
      {
        "type": "uri",
        "modality": "document",
        "mime_type": "application/pdf",
        "uri": "s3://my-bucket/kyc-form.pdf"
      },
      // An inline video without `content`
      {
        "type": "blob",
        "modality": "video",
        "mime_type": "video/mp4"
      }
    ]
  }
]
```

### Multimodal output example

```jsonc
[
  {
    "role": "assistant",
    "parts": [
      // Model generated an inline image
      {
        "type": "blob",
        "modality": "image",
        "mime_type": "image/jpg",
        "content": "aGVsbG8gd29ybGQgaW1hZ2luZSB0aGlzIGlzIGFuIGltYWdlCg=="
      }
    ]
  }
]
```

## Tool calls (functions)

This is an example of telemetry generated for a chat completion call with user message and function definition that results in a model requesting application to call provided function. Application executes a function and requests another completion now with the tool response.

```mermaid
%%{init:
{
  "sequence": { "messageAlign": "left", "htmlLabels":true },
  "themeVariables": { "noteBkgColor" : "green", "noteTextColor": "black", "activationBkgColor": "green", "htmlLabels":true }
}
}%%
sequenceDiagram
    participant A as Application
    participant I as Instrumented Client
    participant M as Model
    A->>+I: #U+200D
    I->>M: input = [user: What's the weather in Paris?]
    Note left of I: GenAI Client span 1
    I-->M: assistant: Call to the get_weather tool with Paris as the location argument.
    I-->>-A: #U+200D
    A -->> A: parse tool parameters<br/>execute tool<br/>update chat history
    A->>+I: #U+200D
    I->>M: input = [user: What's the weather in Paris?, assistant: get_weather tool call, tool: rainy, 57°F]
    Note left of I: GenAI Client span 2
    I-->M: assistant: The weather in Paris is rainy and overcast, with temperatures around 57°F
    I-->>-A: #U+200D
```

### GenAI client spans when content capturing is disabled

The relationship between below spans depends on how user application code is written.
They are likely to be siblings if there is an encompassing span.

**GenAI client span 1:**

| Property                                      | Value                                                                  |
| --------------------------------------------- | ---------------------------------------------------------------------- |
| Span name                                     | `"chat gpt-4"`                                                         |
| `gen_ai.provider.name`                        | `"openai"`                                                             |
| `gen_ai.operation.name`                       | `"chat"`                                                               |
| `gen_ai.request.model`                        | `"gpt-4"`                                                              |
| `gen_ai.request.max_tokens`                   | `200`                                                                  |
| `gen_ai.request.top_p`                        | `1.0`                                                                  |
| `gen_ai.response.id`                          | `"chatcmpl-9J3uIL87gldCFtiIbyaOvTeYBRA3l"`                             |
| `gen_ai.response.model`                       | `"gpt-4-0613"`                                                         |
| `gen_ai.usage.input_tokens`                   | `47`                                                                   |
| `gen_ai.usage.output_tokens`                  | `17`                                                                   |
| `gen_ai.usage.cache_write.input_tokens`       | `47`                                                                   |
| `gen_ai.response.finish_reasons`              | `["tool_calls"]`                                                       |
| `gen_ai.tool.definitions`                     | [`gen_ai.tool.definitions`](#gen-ai-tool-definitions-tool-call-span-0) |

<span id="gen-ai-tool-definitions-tool-call-span-0">`gen_ai.tool.definitions` value</span>

```json
[
  {
    "type": "function",
    "name": "get_weather"
  }
]
```

**Tool call:**

If tool call is [instrumented according to execute-tool span definition](/docs/gen-ai/registry/spans/gen_ai.execute_tool.md), it may look like

| Property                | Value                             |
| ----------------------- | --------------------------------- |
| Span name               | `"execute_tool get_weather"`      |
| `gen_ai.tool.call.id`   | `"call_VSPygqKTWdrhaFErNvMV18Yl"` |
| `gen_ai.tool.name`      | `"get_weather"`                   |
| `gen_ai.operation.name` | `"execute_tool"`                  |
| `gen_ai.tool.type`      | `"function"`                      |

#### Application-specific custom attributes

Applications can attach additional custom attributes to spans when they need to
correlate telemetry with application records outside the OpenTelemetry GenAI
semantic conventions. Such attributes are not defined by this specification and
should not be expected from OpenTelemetry GenAI instrumentations. Applications
should namespace them to avoid conflicts, such as `acme.custom.attribute`.

Custom attributes can be added to any span, including GenAI client spans,
execute-tool spans, or surrounding application spans. They are application
claims only; consumers must independently validate any external record before
treating a custom attribute as authorization, verification, or policy evidence.

For example, an application could add its own custom correlation attributes to
the execute-tool span:

| Property                | Value                             |
| ----------------------- | --------------------------------- |
| `gen_ai.tool.call.id`   | `"call_VSPygqKTWdrhaFErNvMV18Yl"` |
| `gen_ai.tool.name`      | `"get_weather"`                   |
| `gen_ai.operation.name` | `"execute_tool"`                  |
| `acme.custom.attribute` | `"custom-value"`                  |

**GenAI client span 2:**

| Property                                      | Value                                      |
| --------------------------------------------- | ------------------------------------------ |
| Span name                                     | `"chat gpt-4"`                             |
| `gen_ai.provider.name`                        | `"openai"`                                 |
| `gen_ai.request.model`                        | `"gpt-4"`                                  |
| `gen_ai.request.max_tokens`                   | `200`                                      |
| `gen_ai.request.top_p`                        | `1.0`                                      |
| `gen_ai.response.id`                          | `"chatcmpl-call_VSPygqKTWdrhaFErNvMV18Yl"` |
| `gen_ai.response.model`                       | `"gpt-4-0613"`                             |
| `gen_ai.usage.input_tokens`                   | `97`                                       |
| `gen_ai.usage.output_tokens`                  | `52`                                       |
| `gen_ai.usage.cache_read.input_tokens`        | `47`                                       |
| `gen_ai.usage.cache_write.input_tokens`       | `50`                                       |
| `gen_ai.response.finish_reasons`              | `["stop"]`                                 |

### GenAI client spans when content capturing is enabled on span attributes

The relationship between below spans depends on how user application code is written.
They are likely to be siblings if there is an encompassing span.

**GenAI client span 1:**

| Property                         | Value                                                                  |
| -------------------------------- | ---------------------------------------------------------------------- |
| Span name                        | `"chat gpt-4"`                                                         |
| `gen_ai.provider.name`           | `"openai"`                                                             |
| `gen_ai.operation.name`          | `"chat"`                                                               |
| `gen_ai.request.model`           | `"gpt-4"`                                                              |
| `gen_ai.request.max_tokens`      | `200`                                                                  |
| `gen_ai.request.top_p`           | `1.0`                                                                  |
| `gen_ai.response.id`                          | `"chatcmpl-9J3uIL87gldCFtiIbyaOvTeYBRA3l"`                             |
| `gen_ai.response.model`                       | `"gpt-4-0613"`                                                         |
| `gen_ai.usage.input_tokens`                   | `47`                                                                   |
| `gen_ai.usage.output_tokens`                  | `17`                                                                   |
| `gen_ai.usage.cache_write.input_tokens`       | `47`                                                                   |
| `gen_ai.response.finish_reasons`              | `["tool_calls"]`                                                       |
| `gen_ai.input.messages`          | [`gen_ai.input.messages`](#gen-ai-input-messages-tool-call-span-1)     |
| `gen_ai.output.messages`         | [`gen_ai.output.messages`](#gen-ai-output-messages-tool-call-span-1)   |
| `gen_ai.tool.definitions`        | [`gen_ai.tool.definitions`](#gen-ai-tool-definitions-tool-call-span-1) |

<span id="gen-ai-input-messages-tool-call-span-1">`gen_ai.input.messages` value</span>

```json
[
  {
    "role": "user",
    "parts": [
      {
        "type": "text",
        "content": "Weather in Paris?"
      }
    ]
  }
]
```

<span id="gen-ai-output-messages-tool-call-span-1">`gen_ai.output.messages` value</span>

```json
[
  {
    "role": "assistant",
    "parts": [
      {
        "type": "tool_call",
        "id": "call_VSPygqKTWdrhaFErNvMV18Yl",
        "name": "get_weather",
        "arguments": {
          "location": "Paris"
        }
      }
    ]
  }
]
```

<span id="gen-ai-tool-definitions-tool-call-span-1">`gen_ai.tool.definitions` value</span>

```json
[
  {
    "type": "function",
    "name": "get_current_weather",
    "description": "Get the current weather in a given location",
    "parameters": {
      "type": "object",
      "properties": {
        "location": {
          "type": "string",
          "description": "The city and state, e.g. San Francisco, CA"
        },
        "unit": {
          "type": "string",
          "enum": [
            "celsius",
            "fahrenheit"
          ]
        }
      },
      "required": [
        "location",
        "unit"
      ]
    }
  }
]
```

**Tool call:**

If tool call is [instrumented according to execute-tool span definition](/docs/gen-ai/registry/spans/gen_ai.execute_tool.md), it may look like this:

| Property                | Value                             |
| ----------------------- | --------------------------------- |
| Span name               | `"execute_tool get_weather"`      |
| `gen_ai.tool.call.id`   | `"call_VSPygqKTWdrhaFErNvMV18Yl"` |
| `gen_ai.tool.name`      | `"get_weather"`                   |
| `gen_ai.operation.name` | `"execute_tool"`                  |
| `gen_ai.tool.type`      | `"function"`                      |

**GenAI client span 2:**

| Property                         | Value                                                                |
| -------------------------------- | -------------------------------------------------------------------- |
| Span name                        | `"chat gpt-4"`                                                       |
| `gen_ai.provider.name`           | `"openai"`                                                           |
| `gen_ai.request.model`           | `"gpt-4"`                                                            |
| `gen_ai.request.max_tokens`      | `200`                                                                |
| `gen_ai.request.top_p`           | `1.0`                                                                |
| `gen_ai.response.id`                          | `"chatcmpl-call_VSPygqKTWdrhaFErNvMV18Yl"`                           |
| `gen_ai.response.model`                       | `"gpt-4-0613"`                                                       |
| `gen_ai.usage.input_tokens`                   | `97`                                                                 |
| `gen_ai.usage.output_tokens`                  | `52`                                                                 |
| `gen_ai.usage.cache_read.input_tokens`        | `47`                                                                 |
| `gen_ai.usage.cache_write.input_tokens`       | `50`                                                                 |
| `gen_ai.response.finish_reasons`              | `["stop"]`                                                           |
| `gen_ai.input.messages`          | [`gen_ai.input.messages`](#gen-ai-input-messages-tool-call-span-2)   |
| `gen_ai.output.messages`         | [`gen_ai.output.messages`](#gen-ai-output-messages-tool-call-span-2) |

<span id="gen-ai-input-messages-tool-call-span-2">`gen_ai.input.messages` value</span>

```json
[
  {
    "role": "user",
    "parts": [
      {
        "type": "text",
        "content": "Weather in Paris?"
      }
    ]
  },
  {
    "role": "assistant",
    "parts": [
      {
        "type": "tool_call",
        "id": "call_VSPygqKTWdrhaFErNvMV18Yl",
        "name": "get_weather",
        "arguments": {
          "location": "Paris"
        }
      }
    ]
  },
  {
    "role": "tool",
    "parts": [
      {
        "type": "tool_call_response",
        "id": "call_VSPygqKTWdrhaFErNvMV18Yl",
        "response": "rainy, 57°F"
      }
    ]
  }
]
```

<span id="gen-ai-output-messages-tool-call-span-2">`gen_ai.output.messages` value</span>

```json
[
  {
    "role": "assistant",
    "parts": [
      {
        "type": "text",
        "content": "The weather in Paris is currently rainy with a temperature of 57°F."
      }
    ]
  }
]
```

## Tool call results

These examples show how the result a tool returns is recorded in the
`gen_ai.tool.call.result` attribute on the
[execute tool span](/docs/gen-ai/registry/spans/gen_ai.execute_tool.md).

### Object

An OpenAI Agents SDK function tool can return any value. It returns a
dictionary, which is recorded as is. A string it returns would be recorded as a
string, without deserializing.

```py
@function_tool
def get_weather(location: str) -> dict:
    return {"temperature": 57, "conditions": "rainy"}
```

```json
{
  "value": {
    "temperature": 57,
    "conditions": "rainy"
  }
}
```

### Serialized JSON

An Anthropic tool runner tool can return only a string or content blocks, so it
returns structured data serialized. The instrumentation deserializes the
string. A string that isn't valid JSON is recorded as is.

```py
@beta_tool
def get_weather(location: str):
    return json.dumps({"temperature": 57, "conditions": "rainy"})
```

```json
{
  "value": {
    "temperature": 57,
    "conditions": "rainy"
  }
}
```

### Content blocks

An Anthropic tool runner tool returns a list of content blocks. The SDK sends
them to the model as `tool_result` content. The blocks are recorded as message
parts.

```py
@beta_tool
def get_weather_map(location: str):
    return [
        {"type": "text", "text": "Weather map for Seattle"},
        {"type": "image", "source": {"type": "url", "url": "https://example.com/weather-map.png"}},
    ]
```

```json
{
  "parts": [
    {
      "type": "text",
      "content": "Weather map for Seattle"
    },
    {
      "type": "uri",
      "modality": "image",
      "uri": "https://example.com/weather-map.png"
    }
  ]
}
```

### Structured content and content blocks

An MCP tool returns a `CallToolResult` with `structuredContent` and `content`
blocks. The protocol sends both to the client, so both are recorded.

```json
{
  "structuredContent": {"temperature": 57, "conditions": "rainy"},
  "content": [
    {"type": "text", "text": "{\"temperature\": 57, \"conditions\": \"rainy\"}"},
    {"type": "image", "data": "iVBORw0KGgo...", "mimeType": "image/png"}
  ]
}
```

```json
{
  "value": {
    "temperature": 57,
    "conditions": "rainy"
  },
  "parts": [
    {
      "type": "text",
      "content": "{\"temperature\": 57, \"conditions\": \"rainy\"}"
    },
    {
      "type": "blob",
      "modality": "image",
      "mime_type": "image/png",
      "content": "iVBORw0KGgo..."
    }
  ]
}
```

### Unrecognized content blocks

An MCP tool returns a `CallToolResult` with a text block and an embedded
`resource` block. Semantic conventions don't document a `resource` part, so it's
recorded as an `_OTHER` part with its original fields.

```json
{
  "content": [
    {"type": "text", "text": "Weather report for Seattle"},
    {
      "type": "resource",
      "resource": {"uri": "file:///weather/seattle.md", "mimeType": "text/markdown", "text": "# Seattle\n57 degrees and rainy"}
    }
  ]
}
```

```json
{
  "parts": [
    {
      "type": "text",
      "content": "Weather report for Seattle"
    },
    {
      "type": "_OTHER",
      "type_original": "resource",
      "resource": {
        "uri": "file:///weather/seattle.md",
        "mimeType": "text/markdown",
        "text": "# Seattle\n57 degrees and rainy"
      }
    }
  ]
}
```

## System instructions along with chat history (content enabled)

Some providers allow to provide instructions separately from the chat history provided in the inputs
or in addition to `system` (`developer`, etc) message provided in the input.

This example demonstrates en edge case when conflicting instructions are provided
to the OpenAI responses API. In this case instructions are recorded in the `gen_ai.system_instructions` attribute.

```py
response = openai.responses.create(
  model="gpt-4",
  instructions="You must never tell jokes",
  input=[{"role": "system", "content": "You are a helpful assistant"}, {"role": "user", "content": "Tell me a joke"}])
```

Span:

| Property                         | Value                                                            |
| -------------------------------- | ---------------------------------------------------------------- |
| Span name                        | `"chat gpt-4"`                                                   |
| `gen_ai.provider.name`           | `"openai"`                                                       |
| `gen_ai.operation.name`          | `"chat"`                                                         |
| `gen_ai.request.model`           | `"gpt-4"`                                                        |
| `gen_ai.response.id`             | `"chatcmpl-9J3uIL87gldCFtiIbyaOvTeYBRA3l"`                       |
| `gen_ai.response.model`          | `"gpt-4-0613"`                                                   |
| `gen_ai.usage.input_tokens`      | `28`                                                             |
| `gen_ai.usage.output_tokens`     | `10`                                                             |
| `gen_ai.usage.cache_write.input_tokens` | `28`                                                      |
| `gen_ai.response.finish_reasons` | `["stop"]`                                                       |
| `gen_ai.system_instructions`     | [`gen_ai.system_instructions`](#gen-ai-system-instructions)      |
| `gen_ai.input.messages`          | [`gen_ai.input.messages`](#gen-ai-input-messages-instructions)   |
| `gen_ai.output.messages`         | [`gen_ai.output.messages`](#gen-ai-output-messages-instructions) |

<span id="gen-ai-system-instructions">`gen_ai.system_instructions` value</span>

```json
[
  {
    "type": "text",
    "content": "You must never tell jokes"
  }
]
```

<span id="gen-ai-input-messages-instructions">`gen_ai.input.messages` value</span>

```json
[
  {
    "role": "system",
    "parts": [
      {
        "type": "text",
        "content": "You are a helpful bot"
      }
    ]
  },
  {
    "role": "user",
    "parts": [
      {
        "type": "text",
        "content": "Tell me a joke about OpenTelemetry"
      }
    ]
  }
]
```

<span id="gen-ai-output-messages-instructions">`gen_ai.output.messages` value</span>

```json
[
  {
    "role": "assistant",
    "parts": [
      {
        "type": "text",
        "content": "I'm sorry, but I can't assist with that"
      }
    ]
  }
]
```

## Chat completion with reasoning (content enabled)

| Property                         | Value                                                         |
| -------------------------------- | ------------------------------------------------------------- |
| Span name                        | `"chat gpt-4"`                                                |
| Trace id                         | `"4bf92f3577b34da6a3ce929d0e0e4736"`                          |
| Span id                          | `"00f067aa0ba902b7"`                                          |
| `gen_ai.provider.name`           | `"openai"`                                                    |
| `gen_ai.operation.name`          | `"chat"`                                                      |
| `gen_ai.request.model`           | `"gpt-4"`                                                     |
| `gen_ai.request.max_tokens`      | `200`                                                         |
| `gen_ai.request.top_p`           | `1.0`                                                         |
| `gen_ai.response.id`                          | `"chatcmpl-9J3uIL87gldCFtiIbyaOvTeYBRA3l"`                    |
| `gen_ai.response.model`                       | `"gpt-4-0613"`                                                |
| `gen_ai.usage.input_tokens`                   | `52`                                                          |
| `gen_ai.usage.output_tokens`                  | `47`                                                          |
| `gen_ai.usage.cache_read.input_tokens`        | `16`                                                          |
| `gen_ai.usage.reasoning.output_tokens`        | `27`                                                          |
| `gen_ai.response.finish_reasons`              | `["stop"]`                                                    |
| `gen_ai.input.messages`          | [`gen_ai.input.messages`](#gen-ai-input-messages-reasoning)   |
| `gen_ai.output.messages`         | [`gen_ai.output.messages`](#gen-ai-output-messages-reasoning) |

<span id="gen-ai-input-messages-reasoning">`gen_ai.input.messages` value</span>

```json
[
  {
    "role": "system",
    "parts": [
      {
        "type": "text",
        "content": "You are a helpful bot"
      }
    ]
  },
  {
    "role": "user",
    "parts": [
      {
        "type": "text",
        "content": "Tell me a joke about OpenTelemetry"
      }
    ]
  }
]
```

<span id="gen-ai-output-messages-reasoning">`gen_ai.output.messages` value</span>

```json
[
  {
    "role": "assistant",
    "parts": [
      {
        "type": "reasoning",
        "content": "Alright, the user wants a joke about OpenTelemetry… Hmm, OpenTelemetry is all about distributed tracing and metrics, right? So maybe I can play with the word \"trace.\" That's a core concept — tracing requests through systems. But how do I make that funny? What if I take \"trace\" literally and apply it to something unexpected, like a party? If I personify OpenTelemetry as a tool that \"knows where the fun is,\" I can make a pun out of tracing requests vs. tracing enjoyment. Yeah, that could work — let me put it all together."
      },
      {
        "type": "text",
        "content": " Why did the developer bring OpenTelemetry to the party? Because it always knows how to trace the fun!"
      }
    ]
  }
]
```

## Tool calls (built-in)

This is an example of telemetry generated for OpenAI Responses API call with `code_interpreter` tool that results in
a model provider executing a tool and returning response along with tool call details. Built-in tools use
`server_tool_call` and `server_tool_call_response` part types with polymorphic content to separate them from
client-side function tool calls. Semantic conventions don't document `code_interpreter`, so the example assumes
the user opted in to recording undocumented content and records it as `_OTHER`.

```py
response = client.responses.create(
  model="gpt-4",
  input="Write Python code that generates a random number, executes it, and returns the result.",
  tools=[{"type": "code_interpreter"}],
  include=['code_interpreter_call.outputs'],
  tool_choice="required",
)
```

```mermaid
%%{init:
{
  "sequence": { "messageAlign": "left", "htmlLabels":true },
  "themeVariables": { "noteBkgColor" : "green", "noteTextColor": "black", "activationBkgColor": "green", "htmlLabels":true }
}
}%%
sequenceDiagram
  participant A as Application
  participant I as Instrumented Client
  participant M as Model

  A ->>+ I: #U+200D
  I ->> M: input = [system: You are a helpful bot, user: Write Python code that generates a random number, executes it, and returns the result.]
  Note left of I: GenAI Client span
  I --> M: tool:code='import random ....'<br>assistant: The generated random number is 95.
  I -->>- A: #U+200D
```

**GenAI client span:**

| Property                         | Value                                                              |
| -------------------------------- | ------------------------------------------------------------------ |
| Span name                        | `"chat gpt-4"`                                                     |
| `gen_ai.provider.name`           | `"openai"`                                                         |
| `gen_ai.operation.name`          | `"chat"`                                                           |
| `gen_ai.request.model`           | `"gpt-4"`                                                          |
| `gen_ai.request.max_tokens`      | `200`                                                              |
| `gen_ai.request.top_p`           | `1.0`                                                              |
| `gen_ai.response.id`                          | `"chatcmpl-9J3uIL87gldCFtiIbyaOvTeYBRA3l"`                         |
| `gen_ai.response.model`                       | `"gpt-4-0613"`                                                     |
| `gen_ai.usage.input_tokens`                   | `385`                                                              |
| `gen_ai.usage.output_tokens`                  | `44`                                                               |
| `gen_ai.usage.cache_read.input_tokens`        | `128`                                                              |
| `gen_ai.usage.cache_write.input_tokens`       | `257`                                                              |
| `gen_ai.response.finish_reasons`              | `["stop"]`                                                         |
| `gen_ai.input.messages`          | [`gen_ai.input.messages`](#gen-ai-input-messages-built-in-tools)   |
| `gen_ai.output.messages`         | [`gen_ai.output.messages`](#gen-ai-output-messages-built-in-tools) |

<span id="gen-ai-input-messages-built-in-tools">`gen_ai.input.messages` value</span>

```json
[
  {
    "role": "system",
    "parts": [
      {
        "type": "text",
        "content": "You are a helpful bot"
      }
    ]
  },
  {
    "role": "user",
    "parts": [
      {
        "type": "text",
        "content": "Write Python code that generates a random number, executes it, and returns the result."
      }
    ]
  }
]
```

<span id="gen-ai-output-messages-built-in-tools">`gen_ai.output.messages` value</span>

```json
[
  {
    "role": "assistant",
    "parts": [
      {
        "type": "server_tool_call",
        "id": "call_VSPygqKTWdrhaFErNvMV18Yl",
        "name": "code_interpreter",
        "server_tool_call": {
          "type": "_OTHER",
          "type_original": "code_interpreter_call",
          "code": "import random\n\n# Generate a random number\nrandom_number = random.randint(1, 100)\n\n# Execute some operation with the random number (e.g., squaring it)\nresult = random_number ** 2\n\nrandom_number, result",
          "container_id": "cntr_690bdbfed8688190884efd4c7ae6435b0db1f006442e8941"
        }
      },
      {
        "type": "server_tool_call_response",
        "id": "call_VSPygqKTWdrhaFErNvMV18Yl",
        "server_tool_call_response": {
          "type": "_OTHER",
          "type_original": "code_interpreter_call",
          "outputs": [
            {
              "type": "logs",
              "logs": "(10, 20)"
            }
          ]
        }
      },
      {
        "type": "text",
        "content": "The generated random number is **89**, and the result of squaring it is **7921**"
      }
    ]
  }
]
```

## Content without a matching part type

These examples are an Anthropic Messages API call with a `search_result`
content block, which general semantic conventions don't define a part type for.

### Undocumented part

Assuming Anthropic semantic conventions don't document a `search_result` part,
the block is recorded as an `_OTHER` part with its original fields:

```jsonc
[
  {
    "role": "user",
    "parts": [
      {
        "type": "text",
        "content": "Answer using the attached search result."
      },
      // Anthropic search_result block, recorded with its original fields
      {
        "type": "_OTHER",
        "type_original": "search_result",
        "source": "https://example.com/docs/otel",
        "title": "OpenTelemetry overview",
        "content": [
          {
            "type": "text",
            "text": "OpenTelemetry is an observability framework."
          }
        ],
        "citations": {
          "enabled": true
        }
      }
    ]
  }
]
```

### Part documented by provider conventions

Assuming Anthropic semantic conventions document a hypothetical
`anthropic.search_result` part with `source`, `title`, and `content` fields,
the block is recorded with that type and the documented fields:

```jsonc
[
  {
    "role": "user",
    "parts": [
      {
        "type": "text",
        "content": "Answer using the attached search result."
      },
      // Hypothetical part documented by Anthropic semantic conventions
      {
        "type": "anthropic.search_result",
        "source": "https://example.com/docs/otel",
        "title": "OpenTelemetry overview",
        "content": "OpenTelemetry is an observability framework."
      }
    ]
  }
]
```

## Chat completion with multiple choices

This example covers the scenario when user requests model to generate two completions for the same prompt:

```mermaid
%%{init:
{
  "sequence": { "messageAlign": "left", "htmlLabels":true },
  "themeVariables": { "noteBkgColor" : "green", "noteTextColor": "black", "activationBkgColor": "green", "htmlLabels":true }
}
}%%
sequenceDiagram
    participant A as Application
    participant I as Instrumented Client
    participant M as Model
    A->>+I: #U+200D
    I->>M: input = [system: You are a helpful bot, user: Tell me a joke about OpenTelemetry]
    Note left of I: GenAI Client span
    I-->M: assistant: Why did the developer bring OpenTelemetry to the party? Because it always knows how to trace the fun!<br/> assistant: Why did OpenTelemetry get promoted? It had great span of control!
    I-->>-A: #U+200D
```

### GenAI client span when content capturing is enabled on span attributes

| Property                         | Value                                                       |
| -------------------------------- | ----------------------------------------------------------- |
| Span name                        | `"chat gpt-4"`                                              |
| `gen_ai.provider.name`           | `"openai"`                                                  |
| `gen_ai.operation.name`          | `"chat"`                                                    |
| `gen_ai.request.model`           | `"gpt-4"`                                                   |
| `gen_ai.request.max_tokens`      | `200`                                                       |
| `gen_ai.request.top_p`           | `1.0`                                                       |
| `gen_ai.response.id`                          | `"chatcmpl-9J3uIL87gldCFtiIbyaOvTeYBRA3l"`                  |
| `gen_ai.response.model`                       | `"gpt-4-0613"`                                              |
| `gen_ai.usage.input_tokens`                   | `52`                                                        |
| `gen_ai.usage.output_tokens`                  | `77`                                                        |
| `gen_ai.usage.cache_read.input_tokens`        | `32`                                                        |
| `gen_ai.response.finish_reasons`              | `["stop", "stop"]`                                          |
| `gen_ai.input.messages`          | [`gen_ai.input.messages`](#gen-ai-input-messages-choices)   |
| `gen_ai.output.messages`         | [`gen_ai.output.messages`](#gen-ai-output-messages-choices) |

<span id="gen-ai-input-messages-choices">`gen_ai.input.messages` value</span>

```json
[
  {
    "role": "system",
    "parts": [
      {
        "type": "text",
        "content": "You are a helpful bot"
      }
    ]
  },
  {
    "role": "user",
    "parts": [
      {
        "type": "text",
        "content": "Tell me a joke about OpenTelemetry"
      }
    ]
  }
]
```

<span id="gen-ai-output-messages-choices">`gen_ai.output.messages` value</span>

```json
[
  {
    "role": "assistant",
    "parts": [
      {
        "type": "text",
        "content": " Why did the developer bring OpenTelemetry to the party? Because it always knows how to trace the fun!"
      }
    ]
  },
  {
    "role": "assistant",
    "parts": [
      {
        "type": "text",
        "content": " Why did OpenTelemetry get promoted? It had great span of control!"
      }
    ]
  }
]
```

## Realtime inference without tool calls

This example shows one generation in a realtime session. The session lifecycle
is recorded with events rather than a span. The optional `user_speech` span is
recorded only when instrumentation can reliably determine its boundaries.

```mermaid
%%{init:
{
  "sequence": { "messageAlign": "left", "htmlLabels":true },
  "themeVariables": { "noteBkgColor" : "green", "noteTextColor": "black", "activationBkgColor": "green", "htmlLabels":true }
}
}%%
sequenceDiagram
    participant A as Application
    participant I as Instrumented realtime client
    participant S as Realtime service
    A->>I: Open realtime connection
    I->>S: Establish realtime connection
    S-->>I: Connection established
    I-->>A: Connection established
    Note left of I: realtime_session.started event
    A->>I: Stream initial user audio
    I->>S: Stream initial user audio
    S-->>I: Speech started, detected by VAD
    activate I
    Note left of I: user_speech span, opt-in
    loop While user continues speaking
        A->>I: Stream user audio
        I->>S: Stream user audio
    end
    S-->>I: Speech stopped, detected by VAD
    deactivate I
    S-->>I: User input committed
    S-->>I: Generation started
    activate I
    Note left of I: realtime_inference span
    loop While service generates response
        S-->>I: Output audio chunk
        I-->>A: Output audio chunk
        A->>A: Play audio
    end
    S-->>I: Generation completed
    deactivate I
    A->>I: Close realtime connection
    I->>S: Close realtime connection
    S-->>I: Connection closed
    Note left of I: realtime_session.ended event
    I-->>A: Connection closed
```

The session lifecycle events, `user_speech` span, and `realtime_inference` span
use the same `gen_ai.realtime_session.id` when it is available.

### Realtime inference span when content capturing is disabled

| Property                         | Value                               |
| -------------------------------- | ----------------------------------- |
| Span name                        | `"realtime_inference gpt-realtime"` |
| `gen_ai.operation.name`          | `"realtime_inference"`              |
| `gen_ai.realtime_session.id`     | `"sess_5j66UpCpwteGg4YSxUnt7lPY"`   |
| `gen_ai.response.finish_reasons` | `["stop"]`                          |

### Realtime inference span when content capturing is enabled on span attributes

| Property                         | Value                                 |
| -------------------------------- | ------------------------------------- |
| Span name                        | `"realtime_inference gpt-realtime"`   |
| `gen_ai.operation.name`          | `"realtime_inference"`                |
| `gen_ai.realtime_session.id`     | `"sess_5j66UpCpwteGg4YSxUnt7lPY"`     |
| `gen_ai.input.messages`          | [`gen_ai.input.messages`](#gen-ai-input-messages-realtime) |
| `gen_ai.output.messages`         | [`gen_ai.output.messages`](#gen-ai-output-messages-realtime) |
| `gen_ai.response.finish_reasons` | `["stop"]`                            |

<span id="gen-ai-input-messages-realtime">`gen_ai.input.messages` value</span>

```json
[
  {
    "role": "user",
    "parts": [
      {
        "type": "blob",
        "modality": "audio",
        "mime_type": "audio/pcm",
        "content": "UklGRi4uLg=="
      },
      {
        "type": "transcription",
        "content": "What is the weather in Paris?"
      }
    ]
  }
]
```

<span id="gen-ai-output-messages-realtime">`gen_ai.output.messages` value</span>

```json
[
  {
    "role": "assistant",
    "parts": [
      {
        "type": "blob",
        "modality": "audio",
        "mime_type": "audio/pcm",
        "content": "UklGRi4uLg=="
      },
      {
        "type": "transcription",
        "content": "It is rainy and 57 degrees in Paris."
      }
    ]
  }
]
```

## Realtime inference with tool calls

Realtime APIs expose different generation boundaries around tool calls.
Recording tool calls when a single generation covers both the tool request and
the final answer is TBD.

The diagrams include the optional `user_speech` span. Instrumentation records
this span only when it can reliably determine when the user starts and stops
speaking. The session lifecycle events and spans use the same
`gen_ai.realtime_session.id` when it is available. The application or agent
owns tool execution, and the parent of an `execute_tool` span depends on the
active context in that layer.

### Tool execution across two generations

OpenAI Realtime and Gemini Live 2.5 report the tool call as the end of a
generation. The model output after the tool result belongs to a new generation:

```mermaid
%%{init:
{
  "sequence": { "messageAlign": "left", "htmlLabels":true },
  "themeVariables": { "noteBkgColor" : "green", "noteTextColor": "black", "activationBkgColor": "green", "htmlLabels":true }
}
}%%
sequenceDiagram
    participant A as Application or agent
    participant I as Instrumented realtime client
    participant S as Realtime service
    participant T as Tool
    A->>I: Open realtime connection
    I->>S: Establish realtime connection
    S-->>I: Connection established
    I-->>A: Connection established
    Note left of I: realtime_session.started event
    A->>I: Stream initial user audio
    I->>S: Stream initial user audio
    S-->>I: Speech started, detected by VAD
    activate I
    Note left of I: user_speech span, opt-in
    loop While user continues speaking
        A->>I: Stream user audio
        I->>S: Stream user audio
    end
    S-->>I: Speech stopped, detected by VAD
    deactivate I
    S-->>I: User input committed
    S-->>I: Generation started
    activate I
    Note left of I: realtime_inference span 1
    S-->>I: Tool call
    S-->>I: Generation completed
    deactivate I
    I-->>A: Tool call
    activate A
    Note right of A: execute_tool span
    A->>T: Execute tool
    T-->>A: Tool result
    deactivate A
    A->>I: Send tool result
    I->>S: Send tool result
    opt Provider requires an explicit continuation request
        I->>S: Request next generation
    end
    S-->>I: Generation started
    activate I
    Note left of I: realtime_inference span 2
    loop While service generates final answer
        S-->>I: Output audio chunk
        I-->>A: Output audio chunk
        A->>A: Play audio
    end
    S-->>I: Generation completed
    deactivate I
    A->>I: Close realtime connection
    I->>S: Close realtime connection
    S-->>I: Connection closed
    Note left of I: realtime_session.ended event
    I-->>A: Connection closed
```

#### Spans across two generations when content capturing is disabled

The first `realtime_inference` span ends when the service reports generation
completion after requesting the tool:

| Property                         | Value                                 |
| -------------------------------- | ------------------------------------- |
| Span name                        | `"realtime_inference gpt-realtime"`   |
| `gen_ai.operation.name`          | `"realtime_inference"`                |
| `gen_ai.realtime_session.id`     | `"sess_5j66UpCpwteGg4YSxUnt7lPY"`     |
| `gen_ai.response.finish_reasons` | `["tool_call"]`                       |

Application or agent instrumentation may record the tool execution:

| Property                | Value                             |
| ----------------------- | --------------------------------- |
| Span name               | `"execute_tool get_weather"`      |
| `gen_ai.operation.name` | `"execute_tool"`                  |
| `gen_ai.tool.name`      | `"get_weather"`                   |

The second `realtime_inference` span records the model's final answer:

| Property                         | Value                                 |
| -------------------------------- | ------------------------------------- |
| Span name                        | `"realtime_inference gpt-realtime"`   |
| `gen_ai.operation.name`          | `"realtime_inference"`                |
| `gen_ai.realtime_session.id`     | `"sess_5j66UpCpwteGg4YSxUnt7lPY"`     |
| `gen_ai.response.finish_reasons` | `["stop"]`                            |

#### Spans across two generations when content capturing is enabled on span attributes

The first `realtime_inference` span records the tool request:

| Property                         | Value                                 |
| -------------------------------- | ------------------------------------- |
| Span name                        | `"realtime_inference gpt-realtime"` |
| `gen_ai.operation.name`          | `"realtime_inference"`                |
| `gen_ai.realtime_session.id`     | `"sess_5j66UpCpwteGg4YSxUnt7lPY"`     |
| `gen_ai.response.finish_reasons` | `["tool_call"]`                       |
| `gen_ai.input.messages`          | [`gen_ai.input.messages`](#gen-ai-input-messages-realtime-tool-call-1) |
| `gen_ai.output.messages`         | [`gen_ai.output.messages`](#gen-ai-output-messages-realtime-tool-call-1) |

<span id="gen-ai-input-messages-realtime-tool-call-1">`gen_ai.input.messages` value</span>

```json
[
  {
    "role": "user",
    "parts": [
      {
        "type": "blob",
        "modality": "audio",
        "mime_type": "audio/pcm",
        "content": "UklGRi4uLg=="
      },
      {
        "type": "transcription",
        "content": "What is the weather in Paris?"
      }
    ]
  }
]
```

<span id="gen-ai-output-messages-realtime-tool-call-1">`gen_ai.output.messages` value</span>

```json
[
  {
    "parts": [
      {
        "type": "tool_call",
        "id": "call_VSPygqKTWdrhaFErNvMV18Yl",
        "name": "get_weather",
        "arguments": {
          "location": "Paris"
        }
      }
    ]
  }
]
```

Application or agent instrumentation may record the tool execution:

| Property                | Value                        |
| ----------------------- | ---------------------------- |
| Span name               | `"execute_tool get_weather"` |
| `gen_ai.operation.name` | `"execute_tool"`             |
| `gen_ai.tool.name`      | `"get_weather"`              |

The second `realtime_inference` span records the tool result as input and the
model's answer as output:

| Property                         | Value                                 |
| -------------------------------- | ------------------------------------- |
| Span name                        | `"realtime_inference gpt-realtime"` |
| `gen_ai.operation.name`          | `"realtime_inference"`                |
| `gen_ai.realtime_session.id`     | `"sess_5j66UpCpwteGg4YSxUnt7lPY"`     |
| `gen_ai.input.messages`          | [`gen_ai.input.messages`](#gen-ai-input-messages-realtime-tool-call-2) |
| `gen_ai.output.messages`         | [`gen_ai.output.messages`](#gen-ai-output-messages-realtime-tool-call-2) |
| `gen_ai.response.finish_reasons` | `["stop"]`                            |

<span id="gen-ai-input-messages-realtime-tool-call-2">`gen_ai.input.messages` value</span>

```json
[
  {
    "parts": [
      {
        "type": "tool_call_response",
        "id": "call_VSPygqKTWdrhaFErNvMV18Yl",
        "response": {
          "location": "Paris",
          "temperature_f": 57,
          "conditions": "rainy"
        }
      }
    ]
  }
]
```

<span id="gen-ai-output-messages-realtime-tool-call-2">`gen_ai.output.messages` value</span>

```json
[
  {
    "role": "assistant",
    "parts": [
      {
        "type": "blob",
        "modality": "audio",
        "mime_type": "audio/pcm",
        "content": "UklGRi4uLg=="
      },
      {
        "type": "transcription",
        "content": "It is rainy and 57 degrees in Paris."
      }
    ]
  }
]
```
