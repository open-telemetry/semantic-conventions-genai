"""Invoke a Google ADK agent over A2A with its AgentCard as resource metadata."""

import asyncio
import os
from collections.abc import AsyncGenerator
from contextlib import aclosing
from unittest.mock import patch

import httpx
from opentelemetry import _logs, metrics, trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from reference_shared import flush_and_shutdown, invocation_scope, is_root_invocation, reference_tracer, setup_otel

MOCK_BASE_URL = os.environ["MOCK_LLM_URL"]

# Address the agent is served at; also the AgentCard `url`.
AGENT_HOST = "a2a-server"
AGENT_BASE_URL = f"http://{AGENT_HOST}"


async def invoke_a2a_agent(tracer: trace.Tracer):
    from a2a.client import ClientConfig, ClientFactory
    from a2a.types import Message, Part, Role, SendMessageRequest
    from google.adk.a2a.utils.agent_card_builder import AgentCardBuilder
    from google.adk.a2a.utils.agent_to_a2a import to_a2a
    from google.adk.agents import Agent
    from google.adk.agents.invocation_context import InvocationContext
    from google.adk.events import Event
    from google.adk.models.google_llm import Gemini
    from google.protobuf.json_format import MessageToDict

    class ReferenceAgent(Agent):
        async def run_async(self, parent_context: InvocationContext) -> AsyncGenerator[Event, None]:
            attributes: dict[str, str | bool] = {
                "gen_ai.operation.name": "invoke_agent",
                "gen_ai.agent.name": self.name,
                "gen_ai.agent.description": self.description,
                "gen_ai.conversation.id": parent_context.session.id,
            }
            if is_root_invocation():
                attributes["gen_ai.agent.invocation.root"] = True
            with (
                tracer.start_as_current_span(f"invoke_agent {self.name}", attributes=attributes) as span,
                invocation_scope(),
            ):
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

    os.environ.setdefault("GOOGLE_API_KEY", "mock-key")
    agent = ReferenceAgent(
        name="travel_assistant",
        model=Gemini(model="gemini-2.0-flash", base_url=MOCK_BASE_URL),
        instruction="You are a helpful travel planning assistant.",
        description="Top-level travel planning A2A agent service.",
    )
    card = await AgentCardBuilder(agent=agent, rpc_url=f"{AGENT_BASE_URL}/").build()
    resource = Resource.create(
        {
            "gen_ai.main_agent.id": os.environ.get("GEN_AI_MAIN_AGENT_ID") or card.supported_interfaces[0].url,
            "gen_ai.main_agent.name": card.name,
            "gen_ai.main_agent.description": card.description,
        }
    )
    tp, lp, mp = setup_otel(resource=resource)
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
    assert span.resource.attributes["gen_ai.main_agent.description"] == card.description
    flush_and_shutdown(tp, lp, mp)


async def run():
    tracer = reference_tracer()
    # ADK acquires instruments on import. Give the SDKs no-op handles before
    # importing them and for the rest of the call; the reference tracer is separate.
    with (
        patch.object(trace, "get_tracer", return_value=trace.NoOpTracer()),
        patch.object(metrics, "get_meter", return_value=metrics.NoOpMeter("adk_a2a")),
        patch.object(_logs, "get_logger", return_value=_logs.NoOpLogger("adk_a2a")),
    ):
        await invoke_a2a_agent(tracer)


def main():
    print("=== A2A + gen_ai.main_agent showcase (real Google ADK agent) ===")
    asyncio.run(run())


if __name__ == "__main__":
    main()
