"""Reference implementation for Pydantic AI.

Exercises: agent run with tool calling
against a mock OpenAI server, with manual OTel spans (no logfire/Agent.instrument_all).
"""

import asyncio
import os
from contextlib import contextmanager
from time import perf_counter_ns, time_ns
from unittest.mock import patch

from opentelemetry._logs import SeverityNumber
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode
from reference_shared import (
    flush_and_shutdown,
    reference_event_logger,
    reference_meter,
    reference_tracer,
    setup_otel,
)

MOCK_BASE_URL = os.environ["MOCK_LLM_URL"] + "/v1"

_reference_tracer = reference_tracer()
_tool_duration = reference_meter().create_histogram(
    "gen_ai.execute_tool.duration",
    unit="s",
    description="The duration of a single tool execution.",
    explicit_bucket_boundaries_advisory=[0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60],
)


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
        metric_attributes = {
            key: tool_span_attributes[key]
            for key in ("gen_ai.tool.name", "gen_ai.tool.type", "gen_ai.agent.name")
            if key in tool_span_attributes
        }
        start_time = time_ns()
        start = perf_counter_ns()
        with _reference_tracer.start_as_current_span(
            f"execute_tool {name}",
            attributes=tool_span_attributes,
            start_time=start_time,
            record_exception=False,
            end_on_exit=False,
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
            except (Exception, asyncio.CancelledError) as e:
                tool_span.set_status(StatusCode.ERROR, str(e))
                error_type = f"{type(e).__module__}.{type(e).__qualname__}"
                tool_span.set_attribute("error.type", error_type)
                metric_attributes["error.type"] = error_type
                reference_event_logger().emit(
                    event_name="gen_ai.execute_tool.exception",
                    severity_number=SeverityNumber.WARN,
                    exception=e,
                )
                raise
            finally:
                elapsed = perf_counter_ns() - start
                tool_span.end(end_time=start_time + elapsed)
                _tool_duration.record(elapsed / 1_000_000_000, metric_attributes)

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


async def run_tool_failure_reference():
    """Exercise errors and cancellation at the same Pydantic AI tool boundary."""
    from pydantic_ai import RunContext
    from pydantic_ai.models.test import TestModel
    from pydantic_ai.toolsets.function import FunctionToolset
    from pydantic_ai.usage import RunUsage

    async def failing_tool() -> str:
        raise ValueError("tool failed")

    started = asyncio.Event()

    async def cancelled_tool() -> str:
        started.set()
        await asyncio.Event().wait()
        return "unreachable"

    toolset = FunctionToolset([failing_tool, cancelled_tool])
    ctx = RunContext(deps=None, model=TestModel(), usage=RunUsage())
    tools = await toolset.get_tools(ctx)
    with _trace_tool_calls():
        try:
            await toolset.call_tool("failing_tool", {}, ctx, tools["failing_tool"])
        except ValueError:
            pass
        else:
            raise AssertionError("Expected ValueError from failing_tool")
        task = asyncio.create_task(toolset.call_tool("cancelled_tool", {}, ctx, tools["cancelled_tool"]))
        await started.wait()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        else:
            raise AssertionError("Expected cancellation from cancelled_tool")


def main():
    print("=== Reference Implementation: Pydantic AI Reference Implementation ===")

    metric_reader = InMemoryMetricReader()
    tp, lp, mp = setup_otel(metric_readers=(metric_reader,))
    # NO logfire.configure() or Agent.instrument_all() - reference implementation only

    span_exporter = InMemorySpanExporter()
    tp.add_span_processor(SimpleSpanProcessor(span_exporter))
    with patch.object(_tool_duration, "record", wraps=_tool_duration.record) as durations:
        run_tool_call()
        asyncio.run(run_tool_failure_reference())

    spans = [
        span
        for span in span_exporter.get_finished_spans()
        if span.attributes.get("gen_ai.operation.name") == "execute_tool"
    ]
    assert len(spans) == len(durations.call_args_list) == 3
    assert [span.attributes.get("error.type") for span in spans] == [
        None,
        "builtins.ValueError",
        "asyncio.exceptions.CancelledError",
    ]
    for span, measurement in zip(spans, durations.call_args_list, strict=True):
        duration, attributes = measurement.args
        assert duration == (span.end_time - span.start_time) / 1_000_000_000
        keys = ("gen_ai.tool.name", "gen_ai.tool.type", "gen_ai.agent.name", "error.type")
        assert attributes == {key: span.attributes[key] for key in keys if key in span.attributes}
        if "error.type" in attributes:
            assert span.status.status_code == StatusCode.ERROR

    metrics = metric_reader.get_metrics_data()
    points = [
        point
        for resource in metrics.resource_metrics
        for scope in resource.scope_metrics
        for metric in scope.metrics
        if metric.name == "gen_ai.execute_tool.duration"
        for point in metric.data.data_points
    ]
    assert sum(point.count for point in points) == 3
    assert {frozenset(point.attributes.items()) for point in points} == {
        frozenset(call.args[1].items()) for call in durations.call_args_list
    }
    for point in points:
        measurement = next(call for call in durations.call_args_list if call.args[1] == point.attributes)
        assert point.count == 1
        assert point.sum == measurement.args[0]

    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()
