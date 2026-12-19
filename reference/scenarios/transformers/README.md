# transformers

Transformers Serve owns model loading, request handling, and token generation
for its OpenAI-compatible endpoints, so it owns server-side inference metrics.

| Operation | Should be instrumented here | Status |
| --- | --- | --- |
| `gen_ai.server.request.duration` | Yes - completion handler entry through stream completion, failure, or disconnect | ✅ Implemented |
| `gen_ai.server.time_to_first_token` | Yes - first generated token received by the server's `Detokenizer` | ✅ Implemented |
| `gen_ai.server.time_per_output_token` | Yes - server request time after the first token, divided by the remaining generated tokens | ✅ Implemented |
