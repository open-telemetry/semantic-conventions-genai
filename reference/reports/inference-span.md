# Inference Span

> **[Semantic Convention](../../docs/gen-ai/registry/spans/gen_ai.client.inference.md)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [anthropic], [aws-bedrock], [azure-ai-inference], [azure-openai], [claude-agent-sdk], [cohere], [dspy], [google-genai], [groq], [litellm], [mistralai], [ollama], [openai], [vertexai] |
| gen_ai.provider.name | [anthropic], [aws-bedrock], [azure-ai-inference], [azure-openai], [claude-agent-sdk], [cohere], [dspy], [google-genai], [groq], [litellm], [mistralai], [ollama], [openai], [vertexai] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.conversation.id | (none) |
| gen_ai.output.type | [ollama], [openai] |
| gen_ai.prompt.name | [aws-bedrock], [openai] |
| gen_ai.prompt.version | [aws-bedrock], [openai] |
| gen_ai.request.choice.count | [openai] |
| gen_ai.request.model | [anthropic], [aws-bedrock], [azure-ai-inference], [azure-openai], [cohere], [dspy], [google-genai], [groq], [litellm], [mistralai], [ollama], [openai], [vertexai] |
| gen_ai.request.seed | [ollama], [openai] |
| gen_ai.request.service_tier | [anthropic], [groq], [openai] |
| gen_ai.request.stream | [anthropic], [azure-ai-inference], [litellm], [ollama], [openai] |
| gen_ai.request.top_k | [ollama] |
| gen_ai.response.service_tier | [azure-openai], [groq], [openai] |
| server.port | [anthropic], [aws-bedrock], [azure-ai-inference], [azure-openai], [cohere], [dspy], [google-genai], [litellm], [mistralai], [ollama], [openai] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.conversation.compacted | [anthropic], [openai] |
| gen_ai.request.frequency_penalty | [ollama], [openai] |
| gen_ai.request.max_tokens | [anthropic], [ollama], [openai] |
| gen_ai.request.presence_penalty | [ollama], [openai] |
| gen_ai.request.previous_response.id | [google-genai], [openai] |
| gen_ai.request.reasoning.level | [anthropic], [ollama], [openai] |
| gen_ai.request.stop_sequences | [ollama], [openai] |
| gen_ai.request.temperature | [ollama], [openai] |
| gen_ai.request.top_p | [ollama], [openai] |
| gen_ai.response.cached | [dspy], [litellm] |
| gen_ai.response.finish_reasons | [anthropic], [aws-bedrock], [azure-ai-inference], [azure-openai], [claude-agent-sdk], [cohere], [dspy], [google-genai], [groq], [litellm], [mistralai], [ollama], [openai], [vertexai] |
| gen_ai.response.id | [anthropic], [azure-ai-inference], [azure-openai], [claude-agent-sdk], [cohere], [dspy], [google-genai], [groq], [litellm], [mistralai], [openai], [vertexai] |
| gen_ai.response.model | [anthropic], [azure-ai-inference], [azure-openai], [claude-agent-sdk], [dspy], [google-genai], [groq], [litellm], [mistralai], [ollama], [openai], [vertexai] |
| gen_ai.response.time_to_first_chunk | [anthropic], [litellm], [ollama], [openai] |
| gen_ai.usage.audio.cache_read.input_tokens | [google-genai], [vertexai] |
| gen_ai.usage.audio.input_tokens | [google-genai], [openai], [vertexai] |
| gen_ai.usage.audio.output_tokens | [google-genai], [openai] |
| gen_ai.usage.cache_read.input_tokens | [anthropic], [google-genai], [groq], [litellm], [ollama], [openai], [vertexai] |
| gen_ai.usage.cache_write.input_tokens | [anthropic], [litellm], [openai] |
| gen_ai.usage.image.cache_read.input_tokens | [google-genai], [vertexai] |
| gen_ai.usage.image.input_tokens | [google-genai], [vertexai] |
| gen_ai.usage.image.output_tokens | [google-genai] |
| gen_ai.usage.input_tokens | [anthropic], [aws-bedrock], [azure-ai-inference], [azure-openai], [claude-agent-sdk], [cohere], [dspy], [google-genai], [groq], [litellm], [mistralai], [ollama], [openai], [vertexai] |
| gen_ai.usage.output_tokens | [anthropic], [aws-bedrock], [azure-ai-inference], [azure-openai], [claude-agent-sdk], [cohere], [dspy], [google-genai], [groq], [litellm], [mistralai], [ollama], [openai], [vertexai] |
| gen_ai.usage.reasoning.output_tokens | [anthropic], [google-genai], [groq], [litellm], [openai], [vertexai] |
| gen_ai.usage.text.cache_read.input_tokens | [google-genai], [vertexai] |
| gen_ai.usage.text.input_tokens | [google-genai], [vertexai] |
| gen_ai.usage.text.output_tokens | [google-genai], [vertexai] |
| server.address | [anthropic], [aws-bedrock], [azure-ai-inference], [azure-openai], [cohere], [dspy], [google-genai], [groq], [litellm], [mistralai], [ollama], [openai], [vertexai] |

## Opt-In

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.input.messages | [anthropic], [aws-bedrock], [claude-agent-sdk], [dspy], [groq], [litellm], [mistralai], [ollama], [openai] |
| gen_ai.input.messages_ref | [anthropic] |
| gen_ai.output.messages | [anthropic], [aws-bedrock], [claude-agent-sdk], [dspy], [litellm], [mistralai], [ollama], [openai] |
| gen_ai.output.messages_ref | [anthropic] |
| gen_ai.prompt.variables | [aws-bedrock], [openai] |
| gen_ai.prompt.variables_ref | [openai] |
| gen_ai.system_instructions | [anthropic], [aws-bedrock], [google-genai] |
| gen_ai.system_instructions_ref | [anthropic] |
| gen_ai.tool.definitions | [anthropic], [aws-bedrock], [azure-ai-inference], [cohere], [google-genai], [groq], [litellm], [mistralai], [ollama], [openai], [vertexai] |
| gen_ai.tool.definitions_ref | [anthropic] |

[anthropic]: ../scenarios/anthropic/scenario.py
[aws-bedrock]: ../scenarios/aws-bedrock/scenario.py
[azure-ai-inference]: ../scenarios/azure-ai-inference/scenario.py
[azure-openai]: ../scenarios/azure-openai/scenario.py
[claude-agent-sdk]: ../scenarios/claude-agent-sdk/scenario.py
[cohere]: ../scenarios/cohere/scenario.py
[dspy]: ../scenarios/dspy/scenario.py
[google-genai]: ../scenarios/google-genai/scenario.py
[groq]: ../scenarios/groq/scenario.py
[litellm]: ../scenarios/litellm/scenario.py
[mistralai]: ../scenarios/mistralai/scenario.py
[ollama]: ../scenarios/ollama/scenario.py
[openai]: ../scenarios/openai/scenario.py
[vertexai]: ../scenarios/vertexai/scenario.py
