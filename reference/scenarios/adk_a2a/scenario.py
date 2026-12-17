"""Invoke a Google ADK agent over A2A with its AgentCard as resource metadata."""

import asyncio
import os
import time
from collections.abc import AsyncGenerator
from contextlib import aclosing
from contextvars import ContextVar
from dataclasses import dataclass
from unittest.mock import patch
from urllib.parse import urlparse

import httpx
from opentelemetry import _logs, metrics, trace
from opentelemetry.sdk.metrics.export import Histogram, InMemoryMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from reference_shared import (
    agent_context,
    flush_and_shutdown,
    get_main_agent_name,
    invocation_scope,
    is_root_invocation,
    reference_meter,
    reference_tracer,
    setup_otel,
)

MOCK_BASE_URL = os.environ["MOCK_LLM_URL"]

# Address the agent is served at; also the AgentCard `url`.
AGENT_HOST = "a2a-server"
AGENT_BASE_URL = f"http://{AGENT_HOST}"


@dataclass
class InvocationCallCounts:
    inference: int = 0
    tool: int = 0


async def invoke_a2a_agent(tracer: trace.Tracer, meter: metrics.Meter):
    from a2a.client import ClientConfig, ClientFactory
    from a2a.types import Message, Part, Role, SendMessageRequest
    from google.adk.a2a.utils.agent_card_builder import AgentCardBuilder
    from google.adk.a2a.utils.agent_to_a2a import to_a2a
    from google.adk.agents import Agent
    from google.adk.agents.invocation_context import InvocationContext
    from google.adk.events import Event
    from google.adk.models.google_llm import Gemini
    from google.protobuf.json_format import MessageToDict

    invoke_duration = meter.create_histogram(
        "gen_ai.invoke_agent.duration",
        unit="s",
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
    inference_calls = meter.create_histogram(
        "gen_ai.invoke_agent.inference_calls",
        unit="{inference_call}",
        explicit_bucket_boundaries_advisory=[1, 2, 4, 8, 16, 32, 64, 128],
    )
    invocation_calls = ContextVar[InvocationCallCounts]("invocation_calls")

    def count_inference_call(**kwargs: object) -> None:
        invocation_calls.get().inference += 1

    class ReferenceAgent(Agent):
        async def run_async(self, parent_context: InvocationContext) -> AsyncGenerator[Event, None]:
            with agent_context(self.name):
                main_agent_name = get_main_agent_name()
            call_metric_attributes = {
                "gen_ai.operation.name": "invoke_agent",
                "gen_ai.agent.name": self.name,
            }
            if main_agent_name:
                call_metric_attributes["gen_ai.main_agent.name"] = main_agent_name
            duration_attributes: dict[str, str | bool] = dict(call_metric_attributes)
            if is_root_invocation():
                duration_attributes["gen_ai.agent.invocation.root"] = True
            configured_model = self.model
            if configured_model:
                duration_attributes["gen_ai.request.model"] = (
                    configured_model if isinstance(configured_model, str) else configured_model.model
                )
            span_attributes = {
                **duration_attributes,
                "gen_ai.agent.description": self.description,
                "gen_ai.conversation.id": parent_context.session.id,
            }
            calls = InvocationCallCounts()
            start_time = time.time_ns()
            span = tracer.start_span(f"invoke_agent {self.name}", attributes=span_attributes, start_time=start_time)
            token = invocation_calls.set(calls)
            try:
                with trace.use_span(span), invocation_scope(), agent_context(self.name):
                    input_tokens = None
                    output_tokens = None
                    finish_reason = None
                    async with aclosing(super().run_async(parent_context)) as events:
                        async for event in events:
                            if event.author == self.name and not event.partial:
                                if usage := event.usage_metadata:
                                    prompt = usage.prompt_token_count
                                    tool_prompt = usage.tool_use_prompt_token_count
                                    candidates = usage.candidates_token_count
                                    thoughts = usage.thoughts_token_count
                                    if prompt is not None or tool_prompt is not None:
                                        input_tokens = (input_tokens or 0) + (prompt or 0) + (tool_prompt or 0)
                                    if candidates is not None or thoughts is not None:
                                        output_tokens = (output_tokens or 0) + (candidates or 0) + (thoughts or 0)
                                if event.is_final_response() and event.finish_reason is not None:
                                    finish_reason = event.finish_reason.value.lower()
                            yield event
                    if input_tokens is not None:
                        span.set_attribute("gen_ai.usage.input_tokens", input_tokens)
                    if output_tokens is not None:
                        span.set_attribute("gen_ai.usage.output_tokens", output_tokens)
                    if finish_reason is not None:
                        span.set_attribute("gen_ai.response.finish_reasons", [finish_reason])
            finally:
                end_time = time.time_ns()
                span.end(end_time=end_time)
                invocation_calls.reset(token)
            invoke_duration.record((end_time - start_time) / 1e9, duration_attributes)
            inference_calls.record(calls.inference, call_metric_attributes)

    os.environ.setdefault("GOOGLE_API_KEY", "mock-key")
    agent = ReferenceAgent(
        name="travel_assistant",
        model=Gemini(model="gemini-2.0-flash", base_url=MOCK_BASE_URL),
        instruction="You are a helpful travel planning assistant.",
        description="Top-level travel planning A2A agent service.",
        before_model_callback=count_inference_call,
    )
    card = await AgentCardBuilder(agent=agent, rpc_url=f"{AGENT_BASE_URL}/").build()
    resource = Resource.create(
        {
            "gen_ai.main_agent.id": os.environ.get("GEN_AI_MAIN_AGENT_ID") or card.supported_interfaces[0].url,
            "gen_ai.main_agent.name": card.name,
            "gen_ai.main_agent.description": card.description,
        }
    )
    metric_reader = InMemoryMetricReader()
    tp, lp, mp = setup_otel(resource=resource, metric_readers=(metric_reader,))
    span_exporter = InMemorySpanExporter()
    tp.add_span_processor(SimpleSpanProcessor(span_exporter))

    app = to_a2a(agent, agent_card=card, host=AGENT_HOST, port=80, protocol="http")
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=AGENT_BASE_URL) as httpx_client,
    ):
        print("  [a2a_showcase] A2A client invoking the ADK agent over ASGI transport")
        client = ClientFactory(ClientConfig(httpx_client=httpx_client, streaming=False)).create(card)
        request = SendMessageRequest(
            message=Message(
                role=Role.ROLE_USER,
                message_id="msg-req-1",
                parts=[Part(text="Find me a flight to Seattle.")],
            )
        )
        async for response in client.send_message(request):
            print(f"    -> {MessageToDict(response)}"[:120])

    (span,) = span_exporter.get_finished_spans()
    assert span.resource.attributes["gen_ai.main_agent.id"] == (
        os.environ.get("GEN_AI_MAIN_AGENT_ID") or card.supported_interfaces[0].url
    )
    assert span.resource.attributes["gen_ai.main_agent.name"] == card.name
    assert span.attributes is not None
    assert span.attributes["gen_ai.main_agent.name"] == "travel_assistant"
    assert span.resource.attributes["gen_ai.main_agent.description"] == card.description
    assert span.start_time is not None and span.end_time is not None
    duration = (span.end_time - span.start_time) / 1e9
    assert duration > 0
    metrics_data = metric_reader.get_metrics_data()
    assert metrics_data is not None
    histograms = {
        metric.name: metric.data
        for resource_metrics in metrics_data.resource_metrics
        for scope_metrics in resource_metrics.scope_metrics
        for metric in scope_metrics.metrics
    }
    for name, value in {
        "gen_ai.invoke_agent.duration": duration,
        "gen_ai.invoke_agent.inference_calls": 1,
    }.items():
        histogram = histograms[name]
        assert isinstance(histogram, Histogram)
        (point,) = histogram.data_points
        assert point.count == 1 and point.sum == value, (name, point)
        assert point.attributes is not None
        assert point.attributes["gen_ai.main_agent.name"] == "travel_assistant"
        if name == "gen_ai.invoke_agent.duration":
            assert span.attributes is not None
            assert point.attributes["gen_ai.request.model"] == span.attributes["gen_ai.request.model"]
    flush_and_shutdown(tp, lp, mp)


async def invoke_remote_a2a_delegation(tracer: trace.Tracer, meter: metrics.Meter):
    """Local ADK agent delegating to a remote A2A agent via RemoteA2aAgent."""
    from google.adk.a2a.utils.agent_card_builder import AgentCardBuilder
    from google.adk.a2a.utils.agent_to_a2a import to_a2a
    from google.adk.agents import Agent
    from google.adk.agents.invocation_context import InvocationContext
    from google.adk.agents.remote_a2a_agent import RemoteA2aAgent
    from google.adk.events import Event
    from google.adk.models.google_llm import Gemini
    from google.adk.runners import Runner
    from google.adk.sessions import InMemorySessionService
    from google.adk.tools.agent_tool import AgentTool
    from google.genai import types

    invoke_duration_buckets = [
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
    ]
    invoke_duration = meter.create_histogram(
        "gen_ai.invoke_agent.duration",
        unit="s",
        explicit_bucket_boundaries_advisory=invoke_duration_buckets,
    )
    inference_calls = meter.create_histogram(
        "gen_ai.invoke_agent.inference_calls",
        unit="{inference_call}",
        explicit_bucket_boundaries_advisory=[1, 2, 4, 8, 16, 32, 64, 128],
    )
    tool_calls = meter.create_histogram(
        "gen_ai.invoke_agent.tool_calls",
        unit="{tool_call}",
        explicit_bucket_boundaries_advisory=[1, 2, 4, 8, 16, 32, 64, 128],
    )
    client_invoke_duration = meter.create_histogram(
        "gen_ai.client.invoke_agent.duration",
        unit="s",
        explicit_bucket_boundaries_advisory=invoke_duration_buckets,
    )
    invocation_calls = ContextVar[InvocationCallCounts]("invocation_calls")

    def count_inference_call(**kwargs: object) -> None:
        invocation_calls.get().inference += 1

    def count_tool_call(**kwargs: object) -> None:
        invocation_calls.get().tool += 1

    os.environ.setdefault("GOOGLE_API_KEY", "mock-key")
    served_agent = Agent(
        name="travel_assistant",
        model=Gemini(model="gemini-2.0-flash", base_url=MOCK_BASE_URL),
        instruction="You report flight options.",
        description="Remote travel assistant served over A2A.",
    )
    card = await AgentCardBuilder(agent=served_agent, rpc_url=f"{AGENT_BASE_URL}/").build()

    metric_reader = InMemoryMetricReader()
    tp, lp, mp = setup_otel(metric_readers=(metric_reader,))

    original_remote_run_async = RemoteA2aAgent.run_async

    async def traced_remote_run_async(
        self: RemoteA2aAgent, parent_context: InvocationContext
    ) -> AsyncGenerator[Event, None]:
        assert self._agent_card is not None
        parsed_url = urlparse(self._agent_card.supported_interfaces[0].url)
        attributes: dict[str, str | int] = {
            "gen_ai.operation.name": "invoke_agent",
            "gen_ai.agent.name": self.name,
        }
        if parsed_url.hostname:
            attributes["server.address"] = parsed_url.hostname
            if parsed_url.port is not None:
                attributes["server.port"] = parsed_url.port
            elif parsed_url.scheme == "http":
                attributes["server.port"] = 80
            elif parsed_url.scheme == "https":
                attributes["server.port"] = 443
        if main_agent := get_main_agent_name():
            attributes["gen_ai.main_agent.name"] = main_agent
        span_attributes = dict(attributes)
        if self._agent_card.description:
            span_attributes["gen_ai.agent.description"] = self._agent_card.description
        start_time = time.time_ns()
        span = tracer.start_span(
            f"invoke_agent {self.name}",
            kind=trace.SpanKind.CLIENT,
            attributes=span_attributes,
            start_time=start_time,
        )
        try:
            with trace.use_span(span):
                async with aclosing(original_remote_run_async(self, parent_context)) as events:
                    async for event in events:
                        yield event
        finally:
            end_time = time.time_ns()
            span.end(end_time=end_time)
        client_invoke_duration.record((end_time - start_time) / 1e9, attributes)

    class CoordinatorAgent(Agent):
        async def run_async(self, parent_context: InvocationContext) -> AsyncGenerator[Event, None]:
            with agent_context(self.name):
                main_agent_name = get_main_agent_name()
            call_metric_attributes = {
                "gen_ai.operation.name": "invoke_agent",
                "gen_ai.agent.name": self.name,
            }
            if main_agent_name:
                call_metric_attributes["gen_ai.main_agent.name"] = main_agent_name
            duration_attributes: dict[str, str | bool] = dict(call_metric_attributes)
            if is_root_invocation():
                duration_attributes["gen_ai.agent.invocation.root"] = True
            configured_model = self.model
            if configured_model:
                duration_attributes["gen_ai.request.model"] = (
                    configured_model if isinstance(configured_model, str) else configured_model.model
                )
            span_attributes = {
                **duration_attributes,
                "gen_ai.conversation.id": parent_context.session.id,
            }
            calls = InvocationCallCounts()
            start_time = time.time_ns()
            span = tracer.start_span(f"invoke_agent {self.name}", attributes=span_attributes, start_time=start_time)
            input_tokens = None
            output_tokens = None
            finish_reason = None
            try:
                events = super().run_async(parent_context)
                try:
                    while True:
                        token = invocation_calls.set(calls)
                        try:
                            with trace.use_span(span), invocation_scope(), agent_context(self.name):
                                event = await anext(events, None)
                        finally:
                            invocation_calls.reset(token)
                        if event is None:
                            break
                        if event.author == self.name and not event.partial:
                            if usage := event.usage_metadata:
                                prompt = usage.prompt_token_count
                                tool_prompt = usage.tool_use_prompt_token_count
                                candidates = usage.candidates_token_count
                                thoughts = usage.thoughts_token_count
                                if prompt is not None or tool_prompt is not None:
                                    input_tokens = (input_tokens or 0) + (prompt or 0) + (tool_prompt or 0)
                                if candidates is not None or thoughts is not None:
                                    output_tokens = (output_tokens or 0) + (candidates or 0) + (thoughts or 0)
                            if event.is_final_response() and event.finish_reason is not None:
                                finish_reason = event.finish_reason.value.lower()
                        yield event
                finally:
                    token = invocation_calls.set(calls)
                    try:
                        with trace.use_span(span), invocation_scope(), agent_context(self.name):
                            await events.aclose()
                    finally:
                        invocation_calls.reset(token)
                if input_tokens is not None:
                    span.set_attribute("gen_ai.usage.input_tokens", input_tokens)
                if output_tokens is not None:
                    span.set_attribute("gen_ai.usage.output_tokens", output_tokens)
                if finish_reason is not None:
                    span.set_attribute("gen_ai.response.finish_reasons", [finish_reason])
            finally:
                end_time = time.time_ns()
                span.end(end_time=end_time)
            invoke_duration.record((end_time - start_time) / 1e9, duration_attributes)
            inference_calls.record(calls.inference, call_metric_attributes)
            tool_calls.record(calls.tool, call_metric_attributes)

    app = to_a2a(served_agent, agent_card=card, host=AGENT_HOST, port=80, protocol="http")
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=AGENT_BASE_URL) as httpx_client,
    ):
        print("  [remote_delegation] local ADK coordinator invoking remote A2A agent")
        remote_agent = RemoteA2aAgent(
            name=card.name,
            description=card.description,
            agent_card=card,
            httpx_client=httpx_client,
        )
        coordinator = CoordinatorAgent(
            name="travel_coordinator",
            model=Gemini(model="gemini-2.0-flash", base_url=MOCK_BASE_URL),
            instruction="Delegate travel questions to the travel_assistant tool.",
            tools=[AgentTool(agent=remote_agent)],
            before_model_callback=count_inference_call,
            before_tool_callback=count_tool_call,
        )
        session_service = InMemorySessionService()
        runner = Runner(agent=coordinator, app_name="remote_delegation_app", session_service=session_service)
        session = await session_service.create_session(app_name="remote_delegation_app", user_id="test_user")
        with patch.object(RemoteA2aAgent, "run_async", traced_remote_run_async):
            async for event in runner.run_async(
                user_id=session.user_id,
                session_id=session.id,
                new_message=types.Content(role="user", parts=[types.Part(text="Find me a flight to Seattle.")]),
            ):
                if event.content and event.content.parts:
                    text = "".join(part.text for part in event.content.parts if part.text)
                    if text:
                        print(f"    -> {text[:60]}")

    metrics_data = metric_reader.get_metrics_data()
    assert metrics_data is not None
    histograms = {
        metric.name: metric.data
        for resource_metrics in metrics_data.resource_metrics
        for scope_metrics in resource_metrics.scope_metrics
        for metric in scope_metrics.metrics
    }
    for name, expected_count in {
        "gen_ai.invoke_agent.inference_calls": 2,
        "gen_ai.invoke_agent.tool_calls": 1,
    }.items():
        histogram = histograms[name]
        assert isinstance(histogram, Histogram)
        (point,) = histogram.data_points
        assert point.count == 1 and point.sum == expected_count, (name, point)
        assert point.attributes is not None
        assert point.attributes["gen_ai.agent.name"] == "travel_coordinator"
        assert point.attributes["gen_ai.main_agent.name"] == "travel_coordinator"
    client_histogram = histograms["gen_ai.client.invoke_agent.duration"]
    assert isinstance(client_histogram, Histogram)
    (client_point,) = client_histogram.data_points
    assert client_point.attributes is not None
    assert client_point.attributes["gen_ai.agent.name"] == "travel_assistant"
    assert client_point.attributes["gen_ai.main_agent.name"] == "travel_coordinator"
    flush_and_shutdown(tp, lp, mp)


async def run(*, remote_delegation: bool = False):
    tracer = reference_tracer()
    meter = reference_meter()
    # ADK acquires instruments on import. Give the SDKs no-op handles before
    # importing them and for the rest of the call.
    with (
        patch.object(trace, "get_tracer", return_value=trace.NoOpTracer()),
        patch.object(metrics, "get_meter", return_value=metrics.NoOpMeter("adk_a2a")),
        patch.object(_logs, "get_logger", return_value=_logs.NoOpLogger("adk_a2a")),
    ):
        if remote_delegation:
            await invoke_remote_a2a_delegation(tracer, meter)
        else:
            await invoke_a2a_agent(tracer, meter)


def main(*, remote_delegation: bool = False):
    print("=== A2A + gen_ai.main_agent showcase (real Google ADK agent) ===")
    asyncio.run(run(remote_delegation=remote_delegation))


if __name__ == "__main__":
    main()
