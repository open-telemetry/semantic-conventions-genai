# openai-realtime

The OpenAI Realtime API (part of the `openai` SDK) is a **model-call boundary**:
the client streams audio to and from the model over a single WebSocket session,
so it owns the server-side generations and the user's speech turns. It returns
tool calls but does not run them — the tool executes in app code, which is not a
model operation and so is not instrumented here; the model's request and the
app's result are captured as `tool_call` / `tool_call_response` message parts on
the generations instead. The session itself is not an operation; it is reported
through the `gen_ai.client.realtime_session.started` / `.ended` events. The
scenario also records an SDK-visible connection failure on active speech,
generation, and session signals.

The first voice turn demonstrates speech-attributed audio capture. Later turns
demonstrate that `gen_ai.input.messages` is omitted when input exceeds the
bounded capture limit or when the provider commits audio without reliable
speech boundaries. A separate turn disables VAD, explicitly commits the client-buffered
audio, and references the acknowledged item in the generation request.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| realtime_inference | Yes — server-side generation within the Realtime session | ✅ Implemented |
| user_speech | Yes — bounded by server voice-activity events (`input_audio_buffer.speech_started` / `speech_stopped`) | ✅ Implemented |
| execute_tool | No — the tool runs in application code; captured as `tool_call` / `tool_call_response` parts on the generations | ➖ Not instrumentable |

When `response.create` omits `tools`, the `realtime_inference` span records the
session's tool list in `gen_ai.tool.definitions`. When the request sends
`tools: []`, the span records `[]` for that generation.
