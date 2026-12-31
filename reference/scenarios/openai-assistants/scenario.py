"""Reference implementation: OpenAI Assistants invoke_agent with manual instrumentation.

Exercises: invoke_agent (OpenAI Assistants API: create thread, run, poll)
against a mock OpenAI server, with manual span instrumentation.
"""

import json
import os
import threading
import time
from contextlib import contextmanager

from openai import OpenAI
from opentelemetry._logs import SeverityNumber
from opentelemetry.trace import SpanKind, StatusCode
from reference_shared import (
    flush_and_shutdown,
    mock_server_host_port,
    reference_event_logger,
    reference_meter,
    reference_tracer,
    setup_otel,
)

MOCK_BASE_URL = os.environ["MOCK_LLM_URL"]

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


def run_invoke_agent(client, *, request_model="gpt-4o-mini"):
    """Exercise OpenAI Assistants API with manual OTel spans.

    Wraps the SDK call that starts the run and waits for its response.
    Application tool execution, run resumption, and message retrieval are separate.
    """
    print("  [invoke_agent] OpenAI Assistants: create + run")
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
    host, port = mock_server_host_port(str(client.base_url))
    span_attributes = {
        "gen_ai.operation.name": "create_agent",
        "gen_ai.provider.name": "openai",
        "gen_ai.request.model": request_model,
        "gen_ai.agent.name": assistant_name,
    }
    if host:
        span_attributes["server.address"] = host
    if port is not None:
        span_attributes["server.port"] = port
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

    run_attributes = {
        "gen_ai.operation.name": "invoke_agent",
        "gen_ai.provider.name": "openai",
        "gen_ai.request.model": request_model,
        "gen_ai.agent.name": assistant.name or "",
    }
    if host:
        run_attributes["server.address"] = host
    if port is not None:
        run_attributes["server.port"] = port
    metric_attributes = dict(run_attributes)
    start_time = time.perf_counter()
    with tracer.start_as_current_span(
        f"invoke_agent {assistant.name}", kind=SpanKind.CLIENT, attributes=run_attributes, record_exception=False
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
            run = client.beta.threads.runs.create_and_poll(
                thread_id=thread.id,
                assistant_id=assistant.id,
                model=request_model,
                max_completion_tokens=request_max_tokens,
                temperature=request_temperature,
                top_p=request_top_p,
            )
            if run.usage:
                span.set_attribute("gen_ai.usage.input_tokens", run.usage.prompt_tokens)
                span.set_attribute("gen_ai.usage.output_tokens", run.usage.completion_tokens)
        except Exception as e:
            span.set_status(StatusCode.ERROR, str(e))
            span.set_attribute("error.type", f"{type(e).__module__}.{type(e).__qualname__}")
            metric_attributes["error.type"] = f"{type(e).__module__}.{type(e).__qualname__}"
            reference_event_logger().emit(
                event_name="gen_ai.client.invoke_agent.exception",
                severity_number=SeverityNumber.WARN,
                exception=e,
            )
            raise
        finally:
            _invoke_agent_duration.record(time.perf_counter() - start_time, metric_attributes)

    if run.status == "requires_action":
        tool_outputs = []
        required_action = getattr(run, "required_action", None)
        submit_tool_outputs = getattr(required_action, "submit_tool_outputs", None)
        tool_calls = getattr(submit_tool_outputs, "tool_calls", []) or []

        for tool_call in tool_calls:
            function_call = getattr(tool_call, "function", None)
            tool_call_id = getattr(tool_call, "id", None)
            arguments_json = getattr(function_call, "arguments", "{}") or "{}"
            arguments = json.loads(arguments_json)
            result = get_weather(arguments["location"])

            tool_outputs.append(
                {
                    "tool_call_id": tool_call_id,
                    "output": result,
                }
            )

        # Submitting tool outputs resumes the same run, not a new invocation.
        client.beta.threads.runs.submit_tool_outputs_and_poll(
            thread_id=thread.id,
            run_id=run.id,
            tool_outputs=tool_outputs,
        )

    messages = client.beta.threads.messages.list(thread_id=thread.id)
    assistant_messages = [m for m in messages.data if m.role == "assistant"]
    if assistant_messages:
        text = assistant_messages[0].content[0].text.value
        print(f"    -> {text[:60]}")
    else:
        print("    -> (no assistant response)")

    # Clean up
    client.beta.assistants.delete(assistant.id)


def run_invoke_agent_streaming(client, *, request_model="gpt-4o-mini"):
    """Exercise OpenAI Assistants API streaming run with manual OTel spans."""
    print("  [invoke_agent_streaming] OpenAI Assistants: streaming run")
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

    host, port = mock_server_host_port(str(client.base_url))
    span_attributes = {
        "gen_ai.operation.name": "invoke_agent",
        "gen_ai.provider.name": "openai",
        "gen_ai.request.model": request_model,
        "gen_ai.agent.name": assistant.name or "",
    }
    if host:
        span_attributes["server.address"] = host
    if port is not None:
        span_attributes["server.port"] = port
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
        except Exception as e:
            span.set_status(StatusCode.ERROR, str(e))
            span.set_attribute("error.type", f"{type(e).__module__}.{type(e).__qualname__}")
            metric_attributes["error.type"] = f"{type(e).__module__}.{type(e).__qualname__}"
            reference_event_logger().emit(
                event_name="gen_ai.client.invoke_agent.exception",
                severity_number=SeverityNumber.WARN,
                exception=e,
            )
            raise
        finally:
            _invoke_agent_duration.record(time.perf_counter() - start_time, metric_attributes)

    print("    -> streaming run completed")

    # Clean up
    client.beta.assistants.delete(assistant.id)


@contextmanager
def _endpoint_forwarder(target_base_url):
    """Forward HTTP requests through a local gateway to the mock backend."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import urlsplit

    import httpx2

    target = urlsplit(target_base_url)
    target_origin = f"{target.scheme}://{target.netloc}"

    class ForwardHandler(BaseHTTPRequestHandler):
        def _forward(self):
            request_body = self.rfile.read(int(self.headers.get("content-length", "0")))
            self.server.forwarded_requests.append(self.path)
            headers = {
                name: value
                for name, value in self.headers.items()
                if name.lower() not in {"connection", "content-length", "host", "transfer-encoding"}
            }
            target_url = f"{target_origin}{self.path}"
            with httpx2.Client(trust_env=False, timeout=30) as client:
                response = client.request(self.command, target_url, content=request_body, headers=headers)

            self.send_response(response.status_code)
            for name, value in response.headers.items():
                if name.lower() not in {"connection", "content-encoding", "content-length", "transfer-encoding"}:
                    self.send_header(name, value)
            self.send_header("Content-Length", str(len(response.content)))
            self.end_headers()
            self.wfile.write(response.content)

        do_DELETE = _forward
        do_GET = _forward
        do_PATCH = _forward
        do_POST = _forward
        do_PUT = _forward

        def log_message(self, format, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), ForwardHandler)
    server.forwarded_requests = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def main():
    print("=== Manual: OpenAI Assistants Invoke Agent Reference Implementation ===")
    from opentelemetry.sdk.metrics.export import InMemoryMetricReader
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    metric_reader = InMemoryMetricReader()
    tp, lp, mp = setup_otel(metric_readers=(metric_reader,))
    span_exporter = InMemorySpanExporter()
    tp.add_span_processor(SimpleSpanProcessor(span_exporter))
    _, backend_port = mock_server_host_port(MOCK_BASE_URL)

    with _endpoint_forwarder(MOCK_BASE_URL) as gateway:
        gateway_port = gateway.server_address[1]
        gateway_host = "localhost"
        assert gateway_port != backend_port
        gateway_url = f"http://{gateway_host}:{gateway_port}/v1"
        with OpenAI(api_key="mock-key", base_url=gateway_url, max_retries=0) as client:
            run_invoke_agent(client, request_model="gpt-4o-mini-gateway-assistants")
            run_invoke_agent_streaming(client, request_model="gpt-4o-mini-gateway-assistants-streaming")

        assert any(path.startswith("/v1/assistants") for path in gateway.forwarded_requests)
        assert any(path.startswith("/v1/threads") for path in gateway.forwarded_requests)

    expected_models = {
        "gpt-4o-mini-gateway-assistants",
        "gpt-4o-mini-gateway-assistants-streaming",
    }
    relevant_spans = [
        span
        for span in span_exporter.get_finished_spans()
        if span.attributes.get("gen_ai.operation.name") in {"create_agent", "invoke_agent"}
    ]
    assert len(relevant_spans) == 3
    for span in relevant_spans:
        assert span.kind.name == "CLIENT"
        assert span.attributes["server.address"] == gateway_host
        assert span.attributes["server.port"] == gateway_port
    assert {
        span.attributes["gen_ai.request.model"]
        for span in relevant_spans
        if span.attributes.get("gen_ai.operation.name") == "invoke_agent"
    } == expected_models

    metric_data = metric_reader.get_metrics_data()
    assert metric_data is not None
    duration_points = [
        point
        for resource_metrics in metric_data.resource_metrics
        for scope_metrics in resource_metrics.scope_metrics
        for metric in scope_metrics.metrics
        if metric.name == "gen_ai.client.invoke_agent.duration"
        for point in metric.data.data_points
    ]
    assert len(duration_points) == 2
    for point in duration_points:
        assert point.attributes["server.address"] == gateway_host
        assert point.attributes["server.port"] == gateway_port

    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()
