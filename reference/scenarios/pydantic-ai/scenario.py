"""Reference implementation for Pydantic AI.

Exercises: agent run with tool calling
against a mock OpenAI server, with manual OTel spans (no logfire/Agent.instrument_all).
"""

import os
from contextlib import contextmanager

from opentelemetry._logs import SeverityNumber
from opentelemetry.trace import StatusCode
from reference_shared import (
    flush_and_shutdown,
    reference_event_logger,
    reference_tracer,
    setup_otel,
)

MOCK_BASE_URL = os.environ["MOCK_LLM_URL"] + "/v1"

_reference_tracer = reference_tracer()


@contextmanager
def _trace_tool_calls():
    from pydantic_ai.toolsets.function import FunctionToolset

    original_call_tool = FunctionToolset.call_tool

    async def _call_tool_with_span(self, name, tool_args, ctx, tool):
        tool_span_attributes = {
            "gen_ai.operation.name": "execute_tool",
            "gen_ai.tool.name": name,
            "gen_ai.tool.type": "function",
        }
        if ctx.agent is not None and ctx.agent.name:
            tool_span_attributes["gen_ai.agent.name"] = ctx.agent.name
        with _reference_tracer.start_as_current_span(
            f"execute_tool {name}", attributes=tool_span_attributes, record_exception=False
        ) as tool_span:
            try:
                if tool.tool_def.description:
                    tool_span.set_attribute("gen_ai.tool.description", tool.tool_def.description)
                if ctx.tool_call_id:
                    tool_span.set_attribute("gen_ai.tool.call.id", ctx.tool_call_id)
                tool_span.set_attribute("gen_ai.tool.call.arguments", tool_args)
                result = await original_call_tool(self, name, tool_args, ctx, tool)
                tool_span.set_attribute("gen_ai.tool.call.result", {"value": result})
                return result
            except Exception as e:
                tool_span.set_status(StatusCode.ERROR, str(e))
                tool_span.set_attribute("error.type", f"{type(e).__module__}.{type(e).__qualname__}")
                reference_event_logger().emit(
                    event_name="gen_ai.execute_tool.exception",
                    severity_number=SeverityNumber.WARN,
                    exception=e,
                )
                raise

    FunctionToolset.call_tool = _call_tool_with_span
    try:
        yield
    finally:
        FunctionToolset.call_tool = original_call_tool


def run_tool_call():
    """Scenario: tool calling via Pydantic AI Agent with reference implementation."""
    print("  [chat_tool_call] tool calling via Pydantic AI Agent (reference implementation)")
    from pydantic_ai import Agent, RunContext, Tool
    from pydantic_ai.messages import TextPart
    from pydantic_ai.models.openai import OpenAIChatModel
    from pydantic_ai.providers.openai import OpenAIProvider

    provider = OpenAIProvider(base_url=MOCK_BASE_URL, api_key="mock-key")
    request_model = "gpt-4o-mini"
    request_temperature = 0.2
    request_top_p = 0.9
    request_max_tokens = 32
    request_seed = 7
    request_stop_sequences = ["###", "<END>"]
    request_frequency_penalty = 0.1
    request_presence_penalty = 0.2
    system_prompt = "You are a helpful assistant."
    prompt_text = "What's the weather in Seattle?"
    model = OpenAIChatModel(request_model, provider=provider)

    def get_weather(ctx: RunContext[None], location: str) -> str:
        """Get the current weather for a location."""
        return "Sunny, 72°F"

    tools = [Tool(get_weather)]
    agent = Agent(model, system_prompt=system_prompt, tools=tools, name="weather_agent")
    agent_name = agent.name
    model_settings = {
        "temperature": request_temperature,
        "top_p": request_top_p,
        "max_tokens": request_max_tokens,
        "seed": request_seed,
        "stop_sequences": request_stop_sequences,
        "frequency_penalty": request_frequency_penalty,
        "presence_penalty": request_presence_penalty,
    }
    system_instructions = [{"type": "text", "content": system_prompt}]

    agent_span_attributes = {
        "gen_ai.operation.name": "invoke_agent",
        "gen_ai.request.model": request_model,
        "gen_ai.agent.name": agent_name,
    }
    with (
        _trace_tool_calls(),
        _reference_tracer.start_as_current_span(
            "invoke_agent weather_agent", attributes=agent_span_attributes, record_exception=False
        ) as agent_span,
    ):
        try:
            agent_span.set_attribute("gen_ai.request.temperature", request_temperature)
            agent_span.set_attribute("gen_ai.request.top_p", request_top_p)
            agent_span.set_attribute("gen_ai.request.max_tokens", request_max_tokens)
            agent_span.set_attribute("gen_ai.request.seed", request_seed)
            agent_span.set_attribute("gen_ai.request.stop_sequences", request_stop_sequences)
            agent_span.set_attribute("gen_ai.request.frequency_penalty", request_frequency_penalty)
            agent_span.set_attribute("gen_ai.request.presence_penalty", request_presence_penalty)
            agent_span.set_attribute("gen_ai.system_instructions", system_instructions)
            agent_span.set_attribute(
                "gen_ai.input.messages",
                [{"role": "user", "parts": [{"type": "text", "content": prompt_text}]}],
            )
            agent_span.set_attribute(
                "gen_ai.tool.definitions",
                [
                    {
                        "type": "function",
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.function_schema.json_schema,
                    }
                    for t in tools
                ],
            )
            result = agent.run_sync(prompt_text, model_settings=model_settings)
            if result.response.finish_reason is not None:
                agent_span.set_attribute(
                    "gen_ai.response.finish_reasons",
                    [result.response.finish_reason],
                )
            output_parts = [
                {"type": "text", "content": part.content}
                for part in result.response.parts
                if isinstance(part, TextPart) and part.content
            ]
            if output_parts:
                output_messages = [
                    {
                        "role": "assistant",
                        "parts": output_parts,
                    }
                ]
                agent_span.set_attribute("gen_ai.output.messages", output_messages)
            usage = result.usage
            if usage.total_tokens:
                agent_span.set_attribute("gen_ai.usage.input_tokens", usage.input_tokens)
                agent_span.set_attribute("gen_ai.usage.output_tokens", usage.output_tokens)
            print(f"    -> {str(result.response)[:60]}")
        except Exception as e:
            agent_span.set_status(StatusCode.ERROR, str(e))
            agent_span.set_attribute("error.type", f"{type(e).__module__}.{type(e).__qualname__}")
            reference_event_logger().emit(
                event_name="gen_ai.invoke_agent.exception",
                severity_number=SeverityNumber.WARN,
                exception=e,
            )
            raise


def main():
    print("=== Reference Implementation: Pydantic AI Reference Implementation ===")

    tp, lp, mp = setup_otel()
    # NO logfire.configure() or Agent.instrument_all() - reference implementation only

    run_tool_call()

    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()
