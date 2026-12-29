# openai-realtime

The OpenAI Realtime API (part of the `openai` SDK) is a **model-call boundary**:
the client streams audio to and from the model over a single WebSocket session,
so it owns the server-side generations and the user's speech turns. Tools run in
application code.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| realtime_inference | Yes — server-side generation within the Realtime session | ✅ Implemented |
| user_speech | Yes — bounded by server voice-activity events (`input_audio_buffer.speech_started` / `speech_stopped`) | ✅ Implemented |
| execute_tool | No — the tool runs in application code; captured as `tool_call` / `tool_call_response` parts on the generations | ➖ Not instrumentable |
