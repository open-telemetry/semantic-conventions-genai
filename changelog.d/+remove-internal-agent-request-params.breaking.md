Remove the `attributes.gen_ai.request.params` group and the following request-parameter attributes from the `gen_ai.invoke_agent.internal` span:

- `gen_ai.request.max_tokens`

- `gen_ai.request.choice.count`

- `gen_ai.request.temperature`

- `gen_ai.request.top_p`

- `gen_ai.request.stop_sequences`

- `gen_ai.request.frequency_penalty`

- `gen_ai.request.presence_penalty`

- `gen_ai.request.seed`

- `gen_ai.output.type`

The `gen_ai.request.model` attribute remains on the span.