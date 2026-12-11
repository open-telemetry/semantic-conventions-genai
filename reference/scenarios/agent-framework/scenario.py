"""Reference instrumentation for Microsoft Agent Framework."""

import asyncio
import json
import os
import pathlib
import subprocess
import sys
from contextvars import ContextVar
from functools import wraps
from typing import Annotated

from agent_framework import (
    Agent,
    AgentContext,
    Message,
    SkillsProvider,
    WorkflowBuilder,
    agent_middleware,
    tool,
)
from agent_framework.observability import disable_instrumentation
from agent_framework.openai import OpenAIChatClient, OpenAIChatCompletionClient
from pydantic import BaseModel
from reference_shared import (
    flush_and_shutdown,
    invocation_scope,
    is_root_invocation,
    reference_tracer,
    setup_otel,
)

MOCK_BASE_URL = os.environ["MOCK_LLM_URL"] + "/v1"
SKILLS_DIR = pathlib.Path(__file__).parent / "skills"
TRACER = reference_tracer()
AGENT_NAME = ContextVar("agent_name", default=None)
# What the skill under SKILLS_DIR actually holds, keyed by the tool that takes it.
SKILL_TOOL_ENUMS = {
    "load_skill": {"skill_name": ["code-review"]},
    "read_skill_resource": {
        "skill_name": ["code-review"],
        "resource_name": ["references/review_policy.md"],
    },
    "run_skill_script": {
        "skill_name": ["code-review"],
        "script_name": ["scripts/run_checks.py"],
    },
}


def message_parts(contents):
    parts = []
    for content in contents:
        if content.type == "text":
            parts.append({"type": "text", "content": content.text})
        elif content.type == "function_call":
            arguments = content.arguments
            parts.append(
                {
                    "type": "tool_call",
                    "id": content.call_id,
                    "name": content.name,
                    "arguments": json.loads(arguments) if isinstance(arguments, str) else arguments,
                }
            )
        elif content.type == "function_result":
            parts.append({"type": "tool_call_response", "id": content.call_id, "response": content.result})
    return parts


@agent_middleware
async def trace_agent_run(context: AgentContext, call_next):
    agent = context.agent
    attributes = {
        "gen_ai.operation.name": "invoke_agent",
        "gen_ai.agent.name": agent.name,
    }
    if agent.description:
        attributes["gen_ai.agent.description"] = agent.description
    if is_root_invocation():
        attributes["gen_ai.agent.invocation.root"] = True
    if context.messages:
        attributes["gen_ai.input.messages"] = [
            {"role": message.role, "parts": message_parts(message.contents)} for message in context.messages
        ]
    run_options = context.options or {}
    options = agent.default_options | run_options
    model = run_options.get("model")
    if model is None:
        model = agent.default_options.get("model")
    if request_model := model or agent.client.model:
        attributes["gen_ai.request.model"] = request_model
    for option, attribute in (
        ("frequency_penalty", "gen_ai.request.frequency_penalty"),
        ("max_tokens", "gen_ai.request.max_tokens"),
        ("presence_penalty", "gen_ai.request.presence_penalty"),
        ("seed", "gen_ai.request.seed"),
        ("stop", "gen_ai.request.stop_sequences"),
        ("temperature", "gen_ai.request.temperature"),
        ("top_p", "gen_ai.request.top_p"),
    ):
        value = options.get(option)
        if value is not None:
            attributes[attribute] = value
    if instructions := options.get("instructions"):
        attributes["gen_ai.system_instructions"] = [{"type": "text", "content": instructions}]
    if tools := context.tools or options.get("tools"):
        attributes["gen_ai.tool.definitions"] = [
            {
                "type": "function",
                "name": function.name,
                "description": function.description,
                "parameters": function.parameters(),
            }
            for function in tools
        ]

    with TRACER.start_as_current_span(f"invoke_agent {agent.name}", attributes=attributes) as span, invocation_scope():
        token = AGENT_NAME.set(agent.name)
        try:
            await call_next()
        except Exception:
            span.set_attribute("gen_ai.operation.status", "error")
            raise
        finally:
            AGENT_NAME.reset(token)
        result = context.result
        if result.messages:
            span.set_attribute(
                "gen_ai.output.messages",
                [{"role": message.role, "parts": message_parts(message.contents)} for message in result.messages],
            )
        if result.user_input_requests:
            span.set_attribute("gen_ai.operation.status", "requires_action")
        elif result.continuation_token:
            span.set_attribute("gen_ai.operation.status", "in_progress")
        usage = result.usage_details or {}
        for key, attribute in (
            ("input_token_count", "gen_ai.usage.input_tokens"),
            ("output_token_count", "gen_ai.usage.output_tokens"),
        ):
            if usage.get(key) is not None:
                span.set_attribute(attribute, usage[key])


def instrument_tool(function, *, find_skill=None):
    invoke = function.invoke

    @wraps(invoke)
    async def invoke_with_span(*, arguments=None, tool_call_id=None, **kwargs):
        attributes = {
            "gen_ai.operation.name": "execute_tool",
            "gen_ai.tool.name": function.name,
            "gen_ai.tool.type": "function",
            "gen_ai.tool.description": function.description,
        }
        if tool_call_id is not None:
            attributes["gen_ai.tool.call.id"] = tool_call_id
        if agent_name := AGENT_NAME.get():
            attributes["gen_ai.agent.name"] = agent_name
        parameters = arguments.model_dump(mode="json") if isinstance(arguments, BaseModel) else arguments
        if parameters is not None:
            attributes["gen_ai.tool.call.arguments"] = parameters
        span_name = f"execute_tool {function.name}"
        if find_skill is not None and parameters is not None:
            skill_name = parameters.get("skill_name")
            resource_name = parameters.get("resource_name") or parameters.get("script_name")
            if skill_name:
                attributes["gen_ai.skill.name"] = skill_name
                skill = find_skill(skill_name)
                if skill is not None:
                    attributes["gen_ai.skill.description"] = skill.frontmatter.description
                    attributes["gen_ai.skill.source.uri"] = pathlib.Path(skill.path).as_uri()
            if resource_name:
                attributes["gen_ai.skill.resource.name"] = resource_name
                span_name = " ".join(part for part in (span_name, skill_name, resource_name) if part)
            elif function.name == SkillsProvider.LOAD_SKILL_TOOL_NAME and skill_name:
                span_name += f" {skill_name}"

        with TRACER.start_as_current_span(span_name, attributes=attributes) as span:
            result = await invoke(arguments=arguments, tool_call_id=tool_call_id, **kwargs)
            if len(result) == 1 and result[0].type == "text" and (text := result[0].text):
                # The SDK serializes structured tool results into a text item.
                try:
                    decoded = json.loads(text)
                except json.JSONDecodeError:
                    pass
                else:
                    if isinstance(decoded, dict):
                        span.set_attribute("gen_ai.tool.call.result", decoded)
            return result

    function.invoke = invoke_with_span
    return function


def weather_tool():
    @tool(approval_mode="never_require")
    def get_weather(location: Annotated[str, "The location to get the weather for."]) -> dict[str, str]:
        """Get the weather for a given location."""
        return {"location": location, "forecast": "sunny"}

    return instrument_tool(get_weather)


async def run_agent_tool_call():
    print("  [agent_run] agent with tool calling")

    client = OpenAIChatClient(
        model="gpt-4o-mini",
        base_url=MOCK_BASE_URL,
        api_key="mock-key",
    )
    agent = Agent(
        client=client,
        id="weather-agent",
        name="WeatherAgent",
        description="Answers weather questions with a function tool.",
        instructions="You are a helpful weather agent.",
        tools=[weather_tool()],
        middleware=[trace_agent_run],
    )

    result = await agent.run(
        "What's the weather in Seattle?",
        options={
            # The mock matches completed tool calls against inline history.
            "store": False,
            "temperature": 0.2,
            "top_p": 0.9,
            "max_tokens": 64,
        },
    )
    print(f"    -> {result.text[:60]}")


async def run_tool_call():
    print("  [chat_tool_call] chat client with tool calling")

    client = OpenAIChatCompletionClient(
        model="gpt-4o-mini",
        base_url=MOCK_BASE_URL,
        api_key="mock-key",
    )
    response = await client.get_response(
        [Message(role="user", contents=["What's the weather in Seattle?"])],
        options={
            "tools": [weather_tool()],
            "temperature": 0.2,
            "top_p": 0.9,
            "max_tokens": 64,
            "seed": 7,
            "stop": ["<END>"],
            "frequency_penalty": 0.1,
            "presence_penalty": 0.2,
        },
    )
    print(f"    -> {response.text[:60]}")


async def run_chat_completion_agent_tool_call():
    print("  [agent_chat_completion] agent with Chat Completions")

    client = OpenAIChatCompletionClient(
        model="gpt-4o-mini",
        base_url=MOCK_BASE_URL,
        api_key="mock-key",
    )
    agent = Agent(
        client=client,
        id="weather-agent-chat-completions",
        name="WeatherAgentChatCompletions",
        description="Answers weather questions with a function tool.",
        instructions="You are a helpful weather agent.",
        tools=[weather_tool()],
        middleware=[trace_agent_run],
    )

    result = await agent.run(
        "What's the weather in Seattle?",
        options={
            "temperature": 0.2,
            "top_p": 0.9,
            "max_tokens": 64,
            "seed": 7,
            "stop": ["<END>"],
            "frequency_penalty": 0.1,
            "presence_penalty": 0.2,
        },
    )
    print(f"    -> {result.text[:60]}")


async def run_agent_workflow():
    print("  [workflow] two-agent workflow")

    client = OpenAIChatClient(
        model="gpt-4o-mini",
        base_url=MOCK_BASE_URL,
        api_key="mock-key",
    )
    writer_agent = Agent(
        client=client,
        name="writer",
        instructions="You are a concise copy writer.",
        middleware=[trace_agent_run],
    )
    reviewer_agent = Agent(
        client=client,
        name="reviewer",
        instructions="You review slogans and suggest one short improvement.",
        middleware=[trace_agent_run],
    )
    workflow = (
        WorkflowBuilder(
            start_executor=writer_agent,
            name="slogan_review_workflow",
            description="Drafts and reviews a short slogan.",
            output_from=[reviewer_agent],
        )
        .add_edge(writer_agent, reviewer_agent)
        .build()
    )

    prompt = Message(role="user", contents=["Create a slogan for a compact electric van."])
    attributes = {
        "gen_ai.operation.name": "invoke_workflow",
        "gen_ai.agent.name": workflow.name,
        "gen_ai.agent.description": workflow.description,
        "gen_ai.agent.invocation.root": True,
        "gen_ai.input.messages": [{"role": prompt.role, "parts": message_parts(prompt.contents)}],
    }
    with (
        TRACER.start_as_current_span(f"invoke_workflow {workflow.name}", attributes=attributes) as span,
        invocation_scope(),
    ):
        result = await workflow.run(prompt)
        outputs = result.get_outputs()
        output_messages = [
            {"role": message.role, "parts": message_parts(message.contents)}
            for response in outputs
            for message in response.messages
        ]
        if output_messages:
            span.set_attribute("gen_ai.output.messages", output_messages)
    if outputs:
        print(f"    -> {str(outputs[0])[:60]}")


async def run_skills():
    print("  [skills] SkillsProvider skill lifecycle")

    def run_script(skill, script, args=None):
        """Application-supplied runner for file-based skill scripts.

        Agent Framework hands file-based script execution to the caller and takes
        back whatever it returns, so the process the script runs in is the
        application's to define and is not in the framework's contract.
        `process.exit.code` and `process.executable.*` are therefore not
        capturable here.
        """
        completed = subprocess.run(
            [sys.executable, str(pathlib.Path(skill.path) / script.name)],
            capture_output=True,
            text=True,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        return completed.stdout.strip()

    class _InstrumentedSkillsProvider(SkillsProvider):
        stage_tool: str | None = None

        def _create_tools(self, skills):
            def find_skill(name):
                return self._find_skill(skills, name)

            tools = []
            for base in super()._create_tools(skills):
                if self.stage_tool is not None and base.name != self.stage_tool:
                    continue
                # Narrow the declared parameters to the values that exist. A
                # deployment does this to stop a model inventing names, and it is
                # what lets the mock model server choose a resolvable one. Only
                # the declaration changes; the handler stays the provider's own.
                properties = base.parameters()["properties"]
                for parameter, values in SKILL_TOOL_ENUMS[base.name].items():
                    properties[parameter]["enum"] = values
                tools.append(instrument_tool(base, find_skill=find_skill))
            return tools

    provider = _InstrumentedSkillsProvider.from_paths(
        str(SKILLS_DIR),
        script_runner=run_script,
        disable_load_skill_approval=True,
        disable_read_skill_resource_approval=True,
        disable_run_skill_script_approval=True,
    )

    # Each stage gets a fresh transcript. The mock checks inline history for
    # the original call to the offered tool.
    stages = [
        ("Review the pending change.", SkillsProvider.LOAD_SKILL_TOOL_NAME),
        ("What does the review policy require?", SkillsProvider.READ_SKILL_RESOURCE_TOOL_NAME),
        ("Run the bundled checks.", SkillsProvider.RUN_SKILL_SCRIPT_TOOL_NAME),
    ]
    for prompt, stage_tool in stages:
        provider.stage_tool = stage_tool
        async with Agent(
            client=OpenAIChatClient(model="gpt-4o-mini", base_url=MOCK_BASE_URL, api_key="mock-key"),
            id="skill-agent",
            name="SkillAgent",
            description="Reviews code changes with Agent Skills.",
            instructions="You review code changes.",
            context_providers=[provider],
            middleware=[trace_agent_run],
        ) as agent:
            result = await agent.run(prompt, options={"store": False})
            print(f"    -> {result.text[:60]}")


def main():
    print("=== Reference Instrumentation: Microsoft Agent Framework ===")

    disable_instrumentation()
    tp, lp, mp = setup_otel()

    asyncio.run(run_agent_tool_call())
    asyncio.run(run_tool_call())
    asyncio.run(run_chat_completion_agent_tool_call())
    asyncio.run(run_agent_workflow())
    asyncio.run(run_skills())

    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()
