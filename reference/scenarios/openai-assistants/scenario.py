"""Reference implementation: OpenAI Assistants invoke_agent with manual instrumentation.

Exercises: invoke_agent (OpenAI Assistants API: create thread, run, poll)
against a mock OpenAI server, with manual span instrumentation.
"""

import json
import os
import time
from urllib.parse import urlparse

from openai import OpenAI
from opentelemetry._logs import SeverityNumber
from opentelemetry.trace import SpanKind, StatusCode
from reference_shared import (
    flush_and_shutdown,
    reference_event_logger,
    reference_meter,
    reference_tracer,
    setup_otel,
)

MOCK_BASE_URL = os.environ["MOCK_LLM_URL"]
_parsed = urlparse(MOCK_BASE_URL)
_SERVER_ADDRESS = _parsed.hostname or "localhost"
_SERVER_PORT = _parsed.port or 443

tracer = reference_tracer("gen_ai.client.openai")
_reference_meter = reference_meter()

_invoke_agent_duration = _reference_meter.create_histogram(
    "gen_ai.client.invoke_agent.duration",
    unit="s",
    description="GenAI client invoke agent operation duration.",
    explicit_bucket_boundaries_advisory=[
        0.1,
        0.25,
        0.5,
        1,
        2.5,
        5,
        10,
        30,
        60,
        120,
        300,
        600,
        1800,
        3600,
        7200,
        21600,
        43200,
        86400,
    ],
)


def run_invoke_agent(client):
    """Exercise OpenAI Assistants API with manual OTel spans.

    Creates a CLIENT span with gen_ai invoke_agent attributes to demonstrate
    what an instrumentation library should capture for the Assistants API
    (create assistant, create thread, add message, create run, poll, get messages).
    """
    print("  [invoke_agent] OpenAI Assistants: create + run")
    request_model = "gpt-4o-mini"
    assistant_name = "refimpl-test-assistant"
    assistant_instructions = "You are a helpful assistant."
    assistant_description = "Reference assistant for the OpenAI Assistants API flow."
    request_temperature = 0.2
    request_top_p = 0.9
    request_max_tokens = 128

    def get_weather(location):
        return f"Sunny in {location}"

    tool_defs = [
        {
            "type": "function",
            "function": {
                "name": "get_weather",
                "description": "Get the current weather",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "location": {"type": "string", "description": "City name"},
                    },
                    "required": ["location"],
                },
            },
        }
    ]

    # Create assistant
    span_attributes = {
        "gen_ai.operation.name": "create_agent",
        "gen_ai.provider.name": "openai",
        "gen_ai.request.model": request_model,
        "gen_ai.agent.name": assistant_name,
        "server.address": _SERVER_ADDRESS,
        "server.port": _SERVER_PORT,
    }
    with tracer.start_as_current_span(
        f"create_agent {assistant_name}", kind=SpanKind.CLIENT, attributes=span_attributes
    ) as span:
        span.set_attribute("gen_ai.agent.description", assistant_description)
        span.set_attribute("gen_ai.system_instructions", [{"type": "text", "content": assistant_instructions}])
        assistant = client.beta.assistants.create(
            model=request_model,
            name=assistant_name,
            description=assistant_description,
            instructions=assistant_instructions,
            tools=tool_defs,
        )
        span.set_attribute("gen_ai.agent.id", assistant.id)

    # Create thread
    thread = client.beta.threads.create()

    # Add message
    user_message = "Hello, assistant!"
    client.beta.threads.messages.create(
        thread_id=thread.id,
        role="user",
        content=user_message,
    )

    # Create run and wrap in manual invoke_agent span
    span_attributes_2 = {
        "gen_ai.operation.name": "invoke_agent",
        "gen_ai.provider.name": "openai",
        "gen_ai.request.model": request_model,
        "gen_ai.agent.name": assistant.name or "",
        "server.address": _SERVER_ADDRESS,
        "server.port": _SERVER_PORT,
    }
    metric_attributes = dict(span_attributes_2)
    start_time = time.perf_counter()
    with tracer.start_as_current_span(
        f"invoke_agent {assistant.name}", kind=SpanKind.CLIENT, attributes=span_attributes_2, record_exception=False
    ) as span:
        span.set_attribute("gen_ai.agent.id", assistant.id)
        span.set_attribute("gen_ai.request.temperature", request_temperature)
        span.set_attribute("gen_ai.request.top_p", request_top_p)
        span.set_attribute("gen_ai.request.max_tokens", request_max_tokens)
        span.set_attribute("gen_ai.conversation.id", thread.id)
        if assistant.description:
            span.set_attribute("gen_ai.agent.description", assistant.description)
        span.set_attribute(
            "gen_ai.input.messages",
            [{"role": "user", "parts": [{"type": "text", "content": user_message}]}],
        )
        span.set_attribute("gen_ai.tool.definitions", [{"type": t["type"], **t["function"]} for t in tool_defs])
        if getattr(assistant, "instructions", None):
            span.set_attribute(
                "gen_ai.system_instructions",
                [{"type": "text", "content": assistant.instructions}],
            )
        try:
            run = client.beta.threads.runs.create(
                thread_id=thread.id,
                assistant_id=assistant.id,
                model=request_model,
                max_completion_tokens=request_max_tokens,
                temperature=request_temperature,
                top_p=request_top_p,
            )

            if run.status == "requires_action":
                tool_outputs = []
                required_action = getattr(run, "required_action", None)
                submit_tool_outputs = getattr(required_action, "submit_tool_outputs", None)
                tool_calls = getattr(submit_tool_outputs, "tool_calls", []) or []

                for tool_call in tool_calls:
                    function_call = getattr(tool_call, "function", None)
                    tool_call_id = getattr(tool_call, "id", None)
                    tool_name = getattr(function_call, "name", "get_weather")
                    arguments_json = getattr(function_call, "arguments", "{}") or "{}"
                    arguments = json.loads(arguments_json)

                    tool_span_attributes = {
                        "gen_ai.operation.name": "execute_tool",
                    }
                    with tracer.start_as_current_span(
                        f"execute_tool {tool_name}", kind=SpanKind.INTERNAL, attributes=tool_span_attributes
                    ) as tool_span:
                        tool_span.set_attribute("gen_ai.conversation.id", thread.id)
                        tool_span.set_attribute("gen_ai.tool.name", tool_name)
                        tool_span.set_attribute(
                            "gen_ai.tool.description",
                            next(
                                (
                                    d["function"].get("description", "")
                                    for d in tool_defs
                                    if d["function"]["name"] == tool_name
                                ),
                                "",
                            ),
                        )
                        tool_span.set_attribute("gen_ai.tool.type", "function")
                        if tool_call_id:
                            tool_span.set_attribute("gen_ai.tool.call.id", tool_call_id)
                        tool_span.set_attribute("gen_ai.tool.call.arguments", arguments)
                        result = get_weather(arguments["location"])
                        # TODO: Determine how to represent this string result in the object-only schema.
                        tool_span.set_attribute("gen_ai.tool.call.result", result)

                    tool_outputs.append(
                        {
                            "tool_call_id": tool_call_id,
                            "output": result,
                        }
                    )

                run = client.beta.threads.runs.submit_tool_outputs(
                    thread_id=thread.id,
                    run_id=run.id,
                    tool_outputs=tool_outputs,
                )

            # Poll for completion (mock returns completed immediately)
            if run.status != "completed":
                run = client.beta.threads.runs.retrieve(
                    thread_id=thread.id,
                    run_id=run.id,
                )

            op_status = {
                "incomplete": "incomplete",
                "in_progress": "in_progress",
                "queued": "in_progress",
                "requires_action": "requires_action",
                "cancelling": "cancelled",
                "cancelled": "cancelled",
                "failed": "error",
                "expired": "incomplete",
            }.get(run.status)
            if op_status is not None:
                span.set_attribute("gen_ai.operation.status", op_status)
                metric_attributes["gen_ai.operation.status"] = op_status

            if run.usage:
                span.set_attribute("gen_ai.usage.input_tokens", run.usage.prompt_tokens)
                span.set_attribute("gen_ai.usage.output_tokens", run.usage.completion_tokens)

            # Get messages
            messages = client.beta.threads.messages.list(thread_id=thread.id)
            assistant_messages = [m for m in messages.data if m.role == "assistant"]
            if assistant_messages:
                text = assistant_messages[0].content[0].text.value
                span.set_attribute(
                    "gen_ai.output.messages",
                    [
                        {
                            "role": "assistant",
                            "parts": [{"type": "text", "content": text}],
                        }
                    ],
                )
                print(f"    -> {text[:60]}")
            else:
                print("    -> (no assistant response)")
        except Exception as e:
            span.set_status(StatusCode.ERROR, str(e))
            span.set_attribute("error.type", f"{type(e).__module__}.{type(e).__qualname__}")
            span.set_attribute("gen_ai.operation.status", "error")
            metric_attributes["error.type"] = f"{type(e).__module__}.{type(e).__qualname__}"
            metric_attributes["gen_ai.operation.status"] = "error"
            reference_event_logger().emit(
                event_name="gen_ai.client.invoke_agent.exception",
                severity_number=SeverityNumber.WARN,
                exception=e,
            )
            raise
        finally:
            _invoke_agent_duration.record(time.perf_counter() - start_time, metric_attributes)

    # Clean up
    client.beta.assistants.delete(assistant.id)


def run_invoke_agent_streaming(client):
    """Exercise OpenAI Assistants API streaming run with manual OTel spans."""
    print("  [invoke_agent_streaming] OpenAI Assistants: streaming run")
    request_model = "gpt-4o-mini"
    assistant_name = "refimpl-test-assistant"

    # Create assistant
    assistant = client.beta.assistants.create(
        model=request_model,
        name=assistant_name,
        instructions="You are a helpful assistant.",
    )

    # Create thread
    thread = client.beta.threads.create()

    # Add message
    user_message = "Hello, assistant!"
    client.beta.threads.messages.create(
        thread_id=thread.id,
        role="user",
        content=user_message,
    )

    span_attributes = {
        "gen_ai.operation.name": "invoke_agent",
        "gen_ai.provider.name": "openai",
        "gen_ai.request.model": request_model,
        "gen_ai.agent.name": assistant.name or "",
        "server.address": _SERVER_ADDRESS,
        "server.port": _SERVER_PORT,
    }
    metric_attributes = dict(span_attributes)
    span_attributes["gen_ai.request.stream"] = True
    start_time = time.perf_counter()
    with tracer.start_as_current_span(
        f"invoke_agent {assistant.name}", kind=SpanKind.CLIENT, attributes=span_attributes, record_exception=False
    ) as span:
        span.set_attribute("gen_ai.agent.id", assistant.id)
        span.set_attribute("gen_ai.conversation.id", thread.id)
        span.set_attribute(
            "gen_ai.input.messages",
            [{"role": "user", "parts": [{"type": "text", "content": user_message}]}],
        )
        try:
            stream = client.beta.threads.runs.create(
                thread_id=thread.id,
                assistant_id=assistant.id,
                model=request_model,
                stream=True,
            )
            output_messages = []
            for event in stream:
                if event.event == "thread.message.completed" and event.data.role == "assistant":
                    parts = [{"type": "text", "content": c.text.value} for c in event.data.content if c.type == "text"]
                    output_messages.append({"role": "assistant", "parts": parts})
                elif event.event == "thread.run.completed":
                    span.set_attribute("gen_ai.response.id", event.data.id)
                    if event.data.usage:
                        span.set_attribute("gen_ai.usage.input_tokens", event.data.usage.prompt_tokens)
                        span.set_attribute("gen_ai.usage.output_tokens", event.data.usage.completion_tokens)
            if output_messages:
                span.set_attribute("gen_ai.output.messages", output_messages)
            print("    -> streaming run completed")
        except Exception as e:
            span.set_status(StatusCode.ERROR, str(e))
            span.set_attribute("error.type", f"{type(e).__module__}.{type(e).__qualname__}")
            span.set_attribute("gen_ai.operation.status", "error")
            metric_attributes["error.type"] = f"{type(e).__module__}.{type(e).__qualname__}"
            metric_attributes["gen_ai.operation.status"] = "error"
            reference_event_logger().emit(
                event_name="gen_ai.client.invoke_agent.exception",
                severity_number=SeverityNumber.WARN,
                exception=e,
            )
            raise
        finally:
            _invoke_agent_duration.record(time.perf_counter() - start_time, metric_attributes)

    # Clean up
    client.beta.assistants.delete(assistant.id)


if __name__ == "__main__":
    print("=== Manual: OpenAI Assistants Invoke Agent Reference Implementation ===")
    tp, lp, mp = setup_otel()

    client = OpenAI(
        api_key="mock-key",
        base_url=f"{MOCK_BASE_URL}/v1",
    )

    run_invoke_agent(client)
    run_invoke_agent_streaming(client)

    flush_and_shutdown(tp, lp, mp)
