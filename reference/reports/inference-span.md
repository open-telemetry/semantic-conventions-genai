# Inference Span

> **[Semantic Convention](../../docs/gen-ai/client-inference.md#span-gen_aiclientinference)**

## Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.operation.name | [adk_a2a], [agent-framework], [anthropic], [aws-bedrock], [azure-ai-inference], [azure-openai], [claude-agent-sdk], [cohere], [google-genai], [groq], [litellm], [mistralai], [openai], [vertexai] |
| gen_ai.provider.name | [agent-framework], [anthropic], [aws-bedrock], [azure-ai-inference], [azure-openai], [claude-agent-sdk], [cohere], [google-genai], [groq], [litellm], [mistralai], [openai], [vertexai] |

## Conditionally Required

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.conversation.id | [adk_a2a], [agent-framework] |
| gen_ai.output.type | [openai] |
| gen_ai.prompt.name | [aws-bedrock], [openai] |
| gen_ai.prompt.version | [aws-bedrock], [openai] |
| gen_ai.request.choice.count | [agent-framework], [openai] |
| gen_ai.request.model | [adk_a2a], [agent-framework], [anthropic], [aws-bedrock], [azure-ai-inference], [azure-openai], [cohere], [google-genai], [groq], [litellm], [mistralai], [openai], [vertexai] |
| gen_ai.request.seed | [openai] |
| gen_ai.request.service_tier | [anthropic], [groq], [openai] |
| gen_ai.request.stream | [anthropic], [openai] |
| gen_ai.request.top_k | (none) |
| gen_ai.response.service_tier | [azure-openai], [groq], [openai] |
| gen_ai.usage.cost.currency | [litellm] |
| gen_ai.usage.cost.source | [litellm] |
| server.port | [anthropic], [aws-bedrock], [azure-ai-inference], [azure-openai], [cohere], [google-genai], [litellm], [mistralai], [openai] |

## Recommended

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.conversation.compacted | [anthropic], [openai] |
| gen_ai.request.frequency_penalty | [openai] |
| gen_ai.request.max_tokens | [anthropic], [openai] |
| gen_ai.request.presence_penalty | [openai] |
| gen_ai.request.previous_response.id | [google-genai], [openai] |
| gen_ai.request.reasoning.level | [anthropic], [openai] |
| gen_ai.request.stop_sequences | [openai] |
| gen_ai.request.temperature | [openai] |
| gen_ai.request.top_p | [openai] |
| gen_ai.response.finish_reasons | [adk_a2a], [anthropic], [aws-bedrock], [azure-ai-inference], [azure-openai], [claude-agent-sdk], [cohere], [google-genai], [groq], [litellm], [mistralai], [openai], [vertexai] |
| gen_ai.response.id | [agent-framework], [anthropic], [azure-ai-inference], [azure-openai], [claude-agent-sdk], [cohere], [google-genai], [groq], [litellm], [mistralai], [openai], [vertexai] |
| gen_ai.response.model | [agent-framework], [anthropic], [azure-ai-inference], [azure-openai], [claude-agent-sdk], [google-genai], [groq], [litellm], [mistralai], [openai], [vertexai] |
| gen_ai.response.time_to_first_chunk | [anthropic], [openai] |
| gen_ai.usage.audio.cache_read.input_tokens | [google-genai], [vertexai] |
| gen_ai.usage.audio.input_tokens | [google-genai], [openai], [vertexai] |
| gen_ai.usage.audio.output_tokens | [google-genai], [openai] |
| gen_ai.usage.cache_read.input_tokens | [adk_a2a], [agent-framework], [anthropic], [google-genai], [groq], [litellm], [openai], [vertexai] |
| gen_ai.usage.cache_write.input_tokens | [anthropic], [litellm], [openai] |
| gen_ai.usage.cost.amount | [litellm] |
| gen_ai.usage.cost.cache_read | [litellm] |
| gen_ai.usage.cost.cache_write | [litellm] |
| gen_ai.usage.cost.input | [litellm] |
| gen_ai.usage.cost.output | [litellm] |
| gen_ai.usage.cost.reasoning | [litellm] |
| gen_ai.usage.image.cache_read.input_tokens | [google-genai], [vertexai] |
| gen_ai.usage.image.input_tokens | [google-genai], [vertexai] |
| gen_ai.usage.image.output_tokens | [google-genai] |
| gen_ai.usage.input_tokens | [adk_a2a], [agent-framework], [anthropic], [aws-bedrock], [azure-ai-inference], [azure-openai], [claude-agent-sdk], [cohere], [google-genai], [groq], [litellm], [mistralai], [openai], [vertexai] |
| gen_ai.usage.output_tokens | [adk_a2a], [agent-framework], [anthropic], [aws-bedrock], [azure-ai-inference], [azure-openai], [claude-agent-sdk], [cohere], [google-genai], [groq], [litellm], [mistralai], [openai], [vertexai] |
| gen_ai.usage.reasoning.output_tokens | [adk_a2a], [agent-framework], [google-genai], [groq], [litellm], [openai], [vertexai] |
| gen_ai.usage.text.cache_read.input_tokens | [google-genai], [vertexai] |
| gen_ai.usage.text.input_tokens | [google-genai], [vertexai] |
| gen_ai.usage.text.output_tokens | [google-genai], [vertexai] |
| server.address | [agent-framework], [anthropic], [aws-bedrock], [azure-ai-inference], [azure-openai], [cohere], [google-genai], [groq], [litellm], [mistralai], [openai], [vertexai] |

## Opt-In

| Attribute | Supporting Libraries |
| --- | --- |
| gen_ai.input.messages | [agent-framework], [anthropic], [aws-bedrock], [claude-agent-sdk], [groq], [litellm], [mistralai], [openai] |
| gen_ai.input.messages_ref | [anthropic] |
| gen_ai.output.messages | [agent-framework], [anthropic], [aws-bedrock], [claude-agent-sdk], [litellm], [mistralai], [openai] |
| gen_ai.output.messages_ref | [anthropic] |
| gen_ai.prompt.variables | [aws-bedrock], [openai] |
| gen_ai.system_instructions | [agent-framework], [anthropic] |
| gen_ai.system_instructions_ref | [anthropic] |
| gen_ai.tool.definitions | [anthropic], [aws-bedrock], [azure-ai-inference], [cohere], [google-genai], [groq], [litellm], [mistralai], [openai], [vertexai] |
| gen_ai.tool.definitions_ref | [anthropic] |

[adk_a2a]: ../scenarios/adk_a2a/scenario.py
[agent-framework]: ../scenarios/agent-framework/scenario.py
[anthropic]: ../scenarios/anthropic/scenario.py
[aws-bedrock]: ../scenarios/aws-bedrock/scenario.py
[azure-ai-inference]: ../scenarios/azure-ai-inference/scenario.py
[azure-openai]: ../scenarios/azure-openai/scenario.py
[claude-agent-sdk]: ../scenarios/claude-agent-sdk/scenario.py
[cohere]: ../scenarios/cohere/scenario.py
[google-genai]: ../scenarios/google-genai/scenario.py
[groq]: ../scenarios/groq/scenario.py
[litellm]: ../scenarios/litellm/scenario.py
[mistralai]: ../scenarios/mistralai/scenario.py
[openai]: ../scenarios/openai/scenario.py
[vertexai]: ../scenarios/vertexai/scenario.py
