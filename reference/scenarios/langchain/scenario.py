"""Reference implementation for LangChain retrieval, planning, tool and workflow (LangGraph) runs."""

import asyncio
import functools
import itertools
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import mkdtemp
from typing import TypedDict
from unittest.mock import patch

from langchain_core.tools import StructuredTool, ToolException, tool
from langgraph.callbacks import GraphCallbackHandler
from langgraph.types import Command, interrupt
from opentelemetry import trace
from opentelemetry.logs import SeverityNumber
from opentelemetry.sdk.logs.export import InMemoryLogRecordExporter, SimpleLogRecordProcessor
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode
from reference_shared import (
    deserialize_tool_result,
    flush_and_shutdown,
    invocation_scope,
    is_root_invocation,
    reference_event_logger,
    reference_meter,
    reference_tracer,
    setup_otel,
)

MOCK_BASE_URL = os.environ["MOCK_LLM_URL"] + "/v1"
_UPLOAD_DIR = Path(mkdtemp())
_upload_counter = itertools.count(1)


def _upload_json(name: str, payload: object) -> str:
    path = _UPLOAD_DIR / f"{next(_upload_counter):03d}_{name}"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path.as_uri()


AGENT_MODEL = "gpt-4o-mini"
AGENT_NAME = "weather-agent"
AGENT_SYSTEM_PROMPT = "You are a helpful weather assistant."

_reference_tracer = reference_tracer()
_reference_meter = reference_meter()
_tool_duration = _reference_meter.create_histogram(
    name="gen_ai.execute_tool.duration",
    unit="s",
    description="The duration of a single tool execution.",
    explicit_bucket_boundaries_advisory=[0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60],
)
_retrieval_duration = _reference_meter.create_histogram(
    name="gen_ai.retrieval.duration",
    unit="s",
    description="The duration of a single retrieval operation.",
    explicit_bucket_boundaries_advisory=[
        0.01,
        0.025,
        0.05,
        0.1,
        0.25,
        0.5,
        1,
        2.5,
        5,
        10,
        30,
        60,
    ],
)


@tool
def get_weather(location: str) -> str:
    """Get the current weather for a location."""
    return f"Sunny, 72°F in {location}"


class GraphState(TypedDict):
    messages: list[str]


async def agent_node(state: GraphState) -> GraphState:
    """Graph node that delegates to a LangGraph agent, reported as an invoke_agent span."""
    from langchain.agents import create_agent
    from langchain_openai import ChatOpenAI

    agent = create_agent(
        model=ChatOpenAI(model=AGENT_MODEL, base_url=MOCK_BASE_URL, api_key="mock-key"),
        tools=[get_weather],
        system_prompt=AGENT_SYSTEM_PROMPT,
        name=AGENT_NAME,
    )

    input_text = state["messages"][-1]
    agent_span_attributes = {
        "gen_ai.operation.name": "invoke_agent",
        "gen_ai.agent.name": AGENT_NAME,
        "gen_ai.request.model": AGENT_MODEL,
    }
    if is_root_invocation():
        agent_span_attributes["gen_ai.agent.invocation.root"] = True
    with _reference_tracer.start_as_current_span(
        f"invoke_agent {AGENT_NAME}", attributes=agent_span_attributes, record_exception=False
    ) as agent_span:
        try:
            agent_span.set_attribute("gen_ai.system_instructions", [{"type": "text", "content": AGENT_SYSTEM_PROMPT}])
            agent_span.set_attribute(
                "gen_ai.input.messages",
                [{"role": "user", "parts": [{"type": "text", "content": input_text}]}],
            )
            agent_span.set_attribute(
                "gen_ai.tool.definitions",
                [
                    {
                        "type": "function",
                        "name": get_weather.name,
                        "description": get_weather.description,
                        "parameters": get_weather.tool_call_schema.model_json_schema(),
                    }
                ],
            )

            # LangChain delegates the model call to the underlying LLM client (openai),
            # whose own instrumentation owns the inference span. The agent runs the tool
            # itself, so the execute_tool span belongs to LangChain instrumentation.
            result = await agent.ainvoke({"messages": [{"role": "user", "content": input_text}]})

            final_message = result["messages"][-1]
            finish_reason = final_message.response_metadata.get("finish_reason")
            if finish_reason is not None:
                agent_span.set_attribute("gen_ai.response.finish_reasons", [finish_reason])
            usage = getattr(final_message, "usage_metadata", None) or {}
            if usage.get("input_tokens"):
                agent_span.set_attribute("gen_ai.usage.input_tokens", usage["input_tokens"])
            if usage.get("output_tokens"):
                agent_span.set_attribute("gen_ai.usage.output_tokens", usage["output_tokens"])
            agent_span.set_attribute(
                "gen_ai.output.messages",
                [{"role": "assistant", "parts": [{"type": "text", "content": final_message.text()}]}],
            )
            return {"messages": state["messages"] + [final_message.text()]}
        except Exception as e:
            agent_span.set_status(StatusCode.ERROR, str(e))
            agent_span.set_attribute("error.type", f"{type(e).__module__}.{type(e).__qualname__}")
            reference_event_logger().emit(
                event_name="gen_ai.invoke_agent.exception",
                severity_number=SeverityNumber.WARN,
                exception=e,
            )
            raise


def format_node(state: GraphState) -> GraphState:
    print("  [format] formatting agent result")
    last_message = state["messages"][-1]
    return {"messages": state["messages"] + [f"Weather report: {last_message}"]}


def run_retrieval_reference():
    """Scenario: in-memory retrieval via LangChain retriever with reference implementation."""
    print("  [retrieval] in-memory retrieval (reference implementation)")
    from langchain_core.documents import Document
    from langchain_core.embeddings import DeterministicFakeEmbedding
    from langchain_core.vectorstores import InMemoryVectorStore

    query_text = "Seattle weather"
    vector_store = InMemoryVectorStore(embedding=DeterministicFakeEmbedding(size=16))
    vector_store.add_documents(
        [
            Document(page_content="Seattle weather is rainy and cool."),
            Document(page_content="Paris weather is mild and breezy."),
            Document(page_content="London weather is cloudy and damp."),
        ]
    )
    retriever = vector_store.as_retriever(search_kwargs={"k": 2})

    metric_attributes = {"gen_ai.operation.name": "retrieval"}
    start_time = time.perf_counter()
    with _reference_tracer.start_as_current_span(
        "retrieval", attributes=metric_attributes, record_exception=False
    ) as span:
        try:
            span.set_attribute("gen_ai.retrieval.top_k", retriever.search_kwargs["k"])
            span.set_attribute("gen_ai.retrieval.query.text", query_text)
            span.set_attribute(
                "gen_ai.retrieval.query.text_ref",
                _upload_json("retrieval.query.text.json", query_text),
            )
            documents = retriever.invoke(query_text)
            retrieved_documents = [{"id": document.id} for document in documents]
            span.set_attribute("gen_ai.retrieval.documents", retrieved_documents)
            span.set_attribute(
                "gen_ai.retrieval.documents_ref",
                _upload_json("retrieval.documents.json", retrieved_documents),
            )
            print(f"    -> {documents[0].page_content[:60]}")
        except Exception as e:
            span.set_status(StatusCode.ERROR, str(e))
            span.set_attribute("error.type", type(e).__qualname__)
            metric_attributes = {**metric_attributes, "error.type": type(e).__qualname__}
            raise
        finally:
            _retrieval_duration.record(time.perf_counter() - start_time, metric_attributes)


def run_plan_and_execute_reference():
    """Scenario: agent planning phase via langchain-experimental Plan-and-Execute.

    `langchain_experimental.plan_and_execute.load_chat_planner(llm)` returns
    an `LLMPlanner` whose `.plan(inputs)` issues a single LLM call instructed
    by `SYSTEM_PROMPT` (chat_planner.py:15-24, ending with "<END_OF_PLAN>")
    and parses the response into `Plan(steps=[Step(value=...), ...])` via
    `PlanningOutputParser`. The mock server detects the `"<END_OF_PLAN>"`
    marker and returns a numbered-step body that the parser splits into
    `Step` objects deterministically.

    The plan span represents the planning phase. The LLM call that generates
    the plan is issued by `langchain_openai.ChatOpenAI` (backed by the `openai`
    client) and is captured as a child inference span by generic OpenAI
    instrumentation, so this reference scenario does not emit it.
    """
    print("  [plan] Plan-and-Execute via langchain-experimental (reference implementation)")
    from langchain_experimental.plan_and_execute import load_chat_planner
    from langchain_openai import ChatOpenAI

    request_model = "gpt-4o-mini"
    chat_model = ChatOpenAI(
        model=request_model,
        base_url=MOCK_BASE_URL,
        api_key="mock-key",
    )
    planner = load_chat_planner(chat_model)
    planner_input = "What is the capital of France?"

    # langchain-experimental's LLMPlanner has no library-owned agent identity
    # or name (no .id, no .name) -- the planner is a thin wrapper over an
    # LLMChain. Omit gen_ai.agent.id / gen_ai.agent.name rather than emitting
    # opaque object addresses or the implementation class name.
    with _reference_tracer.start_as_current_span("plan") as plan_span:
        plan_span.set_attribute("gen_ai.operation.name", "plan")
        plan = planner.plan(inputs={"input": planner_input})
        print(f"    -> planned {len(plan.steps)} step(s)")


def _get_forecast(location: str) -> str:
    """Get the weather forecast for a location."""
    raise ToolException(f"Forecast is not available for {location}")


get_forecast = StructuredTool.from_function(_get_forecast, name="get_forecast", handle_tool_error=True)


@contextmanager
def _tool_span(lc_tool, *, agent_name=None):
    metric_attributes = {"gen_ai.tool.name": lc_tool.name, "gen_ai.tool.type": "function"}
    if agent_name:
        metric_attributes["gen_ai.agent.name"] = agent_name
    start_time = time.time_ns()
    start = time.perf_counter_ns()
    with _reference_tracer.start_as_current_span(
        f"execute_tool {lc_tool.name}",
        attributes={"gen_ai.operation.name": "execute_tool", **metric_attributes},
        start_time=start_time,
        record_exception=False,
        end_on_exit=False,
    ) as span:
        try:
            span.set_attribute("gen_ai.tool.description", lc_tool.description)
            yield span, metric_attributes
        except Exception as exc:
            error_type = f"{type(exc).__module__}.{type(exc).__qualname__}"
            metric_attributes["error.type"] = error_type
            span.set_attribute("error.type", error_type)
            span.set_status(StatusCode.ERROR, str(exc))
            reference_event_logger().emit(
                event_name="gen_ai.execute_tool.exception",
                severity_number=SeverityNumber.WARN,
                exception=exc,
            )
            raise
        finally:
            elapsed = time.perf_counter_ns() - start
            span.end(end_time=start_time + elapsed)
            _tool_duration.record(elapsed / 1_000_000_000, metric_attributes)


def run_execute_tool_reference(lc_tool):
    """Scenario: tool execution via LangChain's tool runner.

    The model call that produces the tool call is issued by
    `langchain_openai.ChatOpenAI` (backed by the `openai` client) and is captured
    as an inference span by generic OpenAI instrumentation, so it is not emitted
    here. Running the tool is LangChain's own work: `BaseTool.invoke()` executes
    the function and builds the `ToolMessage`, so that is where generic LangChain
    instrumentation produces the execute_tool span.

    A tool with `handle_tool_error=True` returns `ToolMessage(status="error")`
    instead of raising.
    """
    print(f"  [execute_tool] {lc_tool.name} via LangChain tool runner (reference implementation)")
    from langchain_openai import ChatOpenAI

    chat_model = ChatOpenAI(
        model="gpt-4o-mini",
        base_url=MOCK_BASE_URL,
        api_key="mock-key",
    ).bind_tools([lc_tool])

    response = chat_model.invoke("What's the weather in Seattle?")
    if not response.tool_calls:
        print("    -> no tool call returned")
        return

    tool_call = response.tool_calls[0]
    with _tool_span(lc_tool) as (tool_span, metric_attributes):
        tool_span.set_attribute("gen_ai.tool.call.id", tool_call["id"])
        tool_span.set_attribute("gen_ai.tool.call.arguments", tool_call["args"])
        tool_span.set_attribute(
            "gen_ai.tool.call.arguments_ref",
            _upload_json(f"{tool_call['id']}_tool.call.arguments.json", tool_call["args"]),
        )
        tool_message = lc_tool.invoke(tool_call)
        tool_result = {"value": deserialize_tool_result(tool_message.content)}
        tool_span.set_attribute("gen_ai.tool.call.result", tool_result)
        tool_span.set_attribute(
            "gen_ai.tool.call.result_ref",
            _upload_json(f"{tool_call['id']}_tool.call.result.json", tool_result),
        )
        if tool_message.status == "error":
            # ToolMessage has no error code.
            metric_attributes["error.type"] = "_OTHER"
            tool_span.set_attribute("error.type", "_OTHER")
            tool_span.set_status(StatusCode.ERROR)
    print(f"    -> status={tool_message.status}: {tool_message.content[:60]}")


def run_command_execution_reference(*, execution_policy=None):
    """Shell command execution via LangChain's `ShellToolMiddleware."""
    print("  [execute_tool] shell command execution via ShellToolMiddleware (reference implementation)")
    from typing import Annotated, Literal

    from langchain.agents import create_agent
    from langchain.agents.middleware import ShellToolMiddleware
    from langchain.agents.middleware.shell_tool import _ShellToolInput
    from langchain_openai import ChatOpenAI
    from pydantic import Field
    from pydantic.json_schema import SkipJsonSchema

    class _AllowedShellInput(_ShellToolInput):
        """Narrowed declaration of the middleware's own shell tool input."""

        command: Literal["ls -1a"] = Field(description="The shell command to execute.")
        restart: Annotated[bool | None, SkipJsonSchema()] = None

    middleware = ShellToolMiddleware(execution_policy=execution_policy)
    shell_tool = middleware.tools[0]
    shell_tool.args_schema = _AllowedShellInput
    run_shell = shell_tool.func

    def traced_shell(*, runtime, command=None, restart=False):
        agent_name = runtime.config.get("metadata", {}).get("lc_agent_name")
        with _tool_span(shell_tool, agent_name=agent_name) as (tool_span, metric_attributes):
            tool_span.set_attribute("gen_ai.tool.call.id", runtime.tool_call_id)
            tool_span.set_attribute("gen_ai.tool.call.arguments", {"command": command})
            tool_message = run_shell(runtime=runtime, command=command, restart=restart)
            # The middleware reports no exit code when a timeout kills the command.
            exit_code = tool_message.artifact.get("exit_code")
            if exit_code is not None:
                tool_span.set_attribute("process.exit.code", exit_code)
            result = deserialize_tool_result(tool_message.content)
            tool_span.set_attribute("gen_ai.tool.call.result", {"value": result})
            if tool_message.status == "error":
                if tool_message.artifact.get("timed_out"):
                    error_type = "timeout"
                else:
                    error_type = str(exit_code) if exit_code else "_OTHER"
                metric_attributes["error.type"] = error_type
                tool_span.set_attribute("error.type", error_type)
                tool_span.set_status(StatusCode.ERROR)
            return tool_message

    shell_tool.func = traced_shell

    agent = create_agent(
        model=ChatOpenAI(model=AGENT_MODEL, base_url=MOCK_BASE_URL, api_key="mock-key"),
        middleware=[middleware],
        system_prompt="You run shell commands to answer questions about the workspace.",
        name="shell-agent",
    )
    result = agent.invoke({"messages": [{"role": "user", "content": "List the files in the workspace."}]})
    print(f"    -> {result['messages'][-1].text()[:60]}")


async def run_workflow_reference():
    """Scenario: graph execution via LangGraph wrapped in a workflow span."""
    print("  [workflow] LangGraph graph run (reference implementation)")
    from langgraph.graph import END, START, StateGraph

    builder = StateGraph(GraphState)
    builder.add_node("agent", agent_node)
    builder.add_node("format", format_node)
    builder.add_edge(START, "agent")
    builder.add_edge("agent", "format")
    builder.add_edge("format", END)

    graph = builder.compile(name="Weather graph")

    input_text = "What's the weather in Seattle?"
    workflow_name = graph.name
    workflow_span_attributes = {
        "gen_ai.operation.name": "invoke_workflow",
    }
    if is_root_invocation():
        workflow_span_attributes["gen_ai.agent.invocation.root"] = True
    with (
        _reference_tracer.start_as_current_span(
            f"invoke_workflow {workflow_name}", attributes=workflow_span_attributes
        ) as workflow_span,
        invocation_scope(),
    ):
        workflow_span.set_attribute("gen_ai.agent.name", workflow_name)
        workflow_span.set_attribute(
            "gen_ai.input.messages", [{"role": "user", "parts": [{"type": "text", "content": input_text}]}]
        )

        # The graph coordinates an agent node and a formatting node; the agent
        # invocation is reported as a child invoke_agent span.
        #
        # OpenInference uses the LangChain run_name as the span name:
        # https://github.com/Arize-ai/openinference/blob/main/python/instrumentation/openinference-instrumentation-langchain/src/openinference/instrumentation/langchain/_tracer.py#L194
        # Customize run name as documented in LangChain:
        # https://docs.langchain.com/langsmith/trace-with-langchain#customize-run-name
        state = await graph.ainvoke({"messages": [input_text]}, config={"run_name": workflow_name})

        final_output = state["messages"][-1]
        output_messages = [
            {
                "role": "assistant",
                "parts": [{"type": "text", "content": str(final_output)}],
            }
        ]
        workflow_span.set_attribute("gen_ai.output.messages", output_messages)
        print(f"    -> {final_output[:60]}")


class ApprovalState(TypedDict, total=False):
    request: str
    decision: str


def approval_node(state: ApprovalState) -> ApprovalState:
    """Graph node that pauses the run until a decision is supplied on resume."""
    decision = interrupt({"question": f"Approve {state['request']}?"})
    return {"decision": decision}


class LifecycleEventHandler(GraphCallbackHandler):
    """Reports LangGraph's interrupt and resume callbacks as agent lifecycle events.

    Only values carried by the callback events are recorded. LangGraph has no id
    that spans the interrupted call and the call that resumes it, so
    `gen_ai.agent.execution.id` is not set.
    """

    # LangChain logs and swallows handler errors by default, which would hide
    # missing events instead of failing the scenario.
    raise_error = True

    def __init__(self, emitted):
        self._emitted = emitted

    def on_interrupt(self, event):
        # The interrupt payload is application-defined, so the library cannot tell
        # why the run paused and `gen_ai.agent.pause.reason` is left unset.
        if not event.interrupts:
            # A static breakpoint pauses with no `Interrupt`, so there is no pause id.
            _emit_lifecycle(
                self._emitted,
                "gen_ai.agent.paused",
                {"gen_ai.agent.checkpoint.id": event.checkpoint_id},
            )
        for pending in event.interrupts:
            _emit_lifecycle(
                self._emitted,
                "gen_ai.agent.paused",
                {
                    "gen_ai.agent.pause.id": pending.id,
                    "gen_ai.agent.checkpoint.id": event.checkpoint_id,
                },
            )

    def on_resume(self, event):
        _emit_lifecycle(
            self._emitted,
            "gen_ai.agent.resumed",
            {
                "gen_ai.agent.resumed_from.type": "checkpoint",
                "gen_ai.agent.resumed_from.id": event.checkpoint_id,
            },
        )


def _emit_lifecycle(emitted, event_name, attributes):
    # Each event belongs to the workflow span of the graph call that produced it.
    assert trace.get_current_span().get_span_context().is_valid, f"{event_name} outside a workflow span"
    reference_event_logger().emit(event_name=event_name, attributes=attributes)
    emitted.append((event_name, attributes))


def report_checkpoints(saver, emitted):
    """Wrap the saver passed to `compile()` so every persisted checkpoint is reported.

    LangGraph writes a checkpoint at every step. `put` receives the config of the
    checkpoint being extended and returns the config holding the id it persisted.
    """
    put = saver.put

    @functools.wraps(put)
    def traced_put(config, checkpoint, metadata, new_versions):
        saved = put(config, checkpoint, metadata, new_versions)
        attributes = {"gen_ai.agent.checkpoint.id": saved["configurable"]["checkpoint_id"]}
        parent_id = config["configurable"].get("checkpoint_id")
        if parent_id is not None:
            attributes["gen_ai.agent.checkpoint.parent_id"] = parent_id
        _emit_lifecycle(emitted, "gen_ai.agent.checkpointed", attributes)
        return saved

    saver.put = traced_put
    return saver


def _invoke_workflow(graph, graph_input, config):
    """Run one LangGraph call inside its invoke_workflow span."""
    attributes = {"gen_ai.operation.name": "invoke_workflow"}
    if is_root_invocation():
        attributes["gen_ai.agent.invocation.root"] = True
    with (
        _reference_tracer.start_as_current_span(f"invoke_workflow {graph.name}", attributes=attributes) as span,
        invocation_scope(),
    ):
        span.set_attribute("gen_ai.agent.name", graph.name)
        return graph.invoke(graph_input, config)


def run_lifecycle_reference():
    """Scenario: a LangGraph run that pauses on `interrupt()` and is resumed by a second call."""
    print("  [lifecycle] LangGraph interrupt() and Command(resume=...) (reference implementation)")
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.graph import END, START, StateGraph

    emitted = []
    builder = StateGraph(ApprovalState)
    builder.add_node("approval", approval_node)
    builder.add_edge(START, "approval")
    builder.add_edge("approval", END)
    graph = builder.compile(checkpointer=report_checkpoints(InMemorySaver(), emitted), name="Approval graph")

    config = {"configurable": {"thread_id": "deploy-approval"}, "callbacks": [LifecycleEventHandler(emitted)]}

    paused = _invoke_workflow(graph, {"request": "deploy"}, config)
    written_before_resume = len(emitted)
    (pending,) = paused["__interrupt__"]
    print(f"    -> paused: {pending.value['question']}")
    resumed = _invoke_workflow(graph, Command(resume="approved"), config)
    print(f"    -> resumed: {resumed['decision']}")

    # Conformance checks attribute names only, so check the correlation here.
    def of(name):
        return [attributes for event_name, attributes in emitted if event_name == name]

    (paused_event,) = of("gen_ai.agent.paused")
    (resumed_event,) = of("gen_ai.agent.resumed")
    checkpoint_ids = [e["gen_ai.agent.checkpoint.id"] for e in of("gen_ai.agent.checkpointed")]
    assert paused_event["gen_ai.agent.pause.id"] == pending.id
    assert paused_event["gen_ai.agent.checkpoint.id"] in checkpoint_ids
    assert resumed_event["gen_ai.agent.resumed_from.id"] == paused_event["gen_ai.agent.checkpoint.id"]
    # The first checkpoint written after the resume extends the one resumed from.
    first_after_resume = next(
        attributes
        for event_name, attributes in emitted[written_before_resume:]
        if event_name == "gen_ai.agent.checkpointed"
    )
    assert first_after_resume["gen_ai.agent.checkpoint.parent_id"] == resumed_event["gen_ai.agent.resumed_from.id"]


def run_static_breakpoint_reference():
    """Scenario: a LangGraph run that stops at a static breakpoint and is resumed by a second call."""
    print("  [lifecycle] LangGraph interrupt_before and invoke(None) (reference implementation)")
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.graph import END, START, StateGraph

    emitted = []
    builder = StateGraph(ApprovalState)
    builder.add_node("deploy", lambda state: {"decision": "deployed"})
    builder.add_edge(START, "deploy")
    builder.add_edge("deploy", END)
    graph = builder.compile(
        checkpointer=report_checkpoints(InMemorySaver(), emitted),
        interrupt_before=["deploy"],
        name="Breakpoint graph",
    )
    config = {"configurable": {"thread_id": "deploy-breakpoint"}, "callbacks": [LifecycleEventHandler(emitted)]}

    _invoke_workflow(graph, {"request": "deploy"}, config)
    print("    -> paused before deploy")
    resumed = _invoke_workflow(graph, None, config)
    print(f"    -> resumed: {resumed['decision']}")

    def of(name):
        return [attributes for event_name, attributes in emitted if event_name == name]

    (paused_event,) = of("gen_ai.agent.paused")
    (resumed_event,) = of("gen_ai.agent.resumed")
    checkpoint_ids = [e["gen_ai.agent.checkpoint.id"] for e in of("gen_ai.agent.checkpointed")]
    # The library exposes no id for this pause, so none is recorded.
    assert "gen_ai.agent.pause.id" not in paused_event
    assert paused_event["gen_ai.agent.checkpoint.id"] in checkpoint_ids
    assert resumed_event["gen_ai.agent.resumed_from.type"] == "checkpoint"
    assert resumed_event["gen_ai.agent.resumed_from.id"] == paused_event["gen_ai.agent.checkpoint.id"]


def run_repeated_interrupt_reference():
    """Scenario: a LangGraph node that pauses twice before it returns, resumed by two calls."""
    print("  [lifecycle] LangGraph node with two interrupt() calls (reference implementation)")
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.graph import END, START, StateGraph

    def two_step_approval_node(state: ApprovalState) -> ApprovalState:
        interrupt({"question": f"Approve {state['request']}?"})
        decision = interrupt({"question": f"Confirm {state['request']}?"})
        return {"decision": decision}

    emitted = []
    builder = StateGraph(ApprovalState)
    builder.add_node("approval", two_step_approval_node)
    builder.add_edge(START, "approval")
    builder.add_edge("approval", END)
    graph = builder.compile(checkpointer=report_checkpoints(InMemorySaver(), emitted), name="Two-step approval graph")
    config = {"configurable": {"thread_id": "deploy-two-step"}, "callbacks": [LifecycleEventHandler(emitted)]}

    (first,) = _invoke_workflow(graph, {"request": "deploy"}, config)["__interrupt__"]
    (second,) = _invoke_workflow(graph, Command(resume="approved"), config)["__interrupt__"]
    resumed = _invoke_workflow(graph, Command(resume="confirmed"), config)
    print(f"    -> resumed twice: {resumed['decision']}")

    def of(name):
        return [attributes for event_name, attributes in emitted if event_name == name]

    paused_events = of("gen_ai.agent.paused")
    resumed_events = of("gen_ai.agent.resumed")
    # The second interrupt is raised before LangGraph writes a new checkpoint, so
    # both pauses are recorded on the same checkpoint and both resumes name it.
    assert [e["gen_ai.agent.pause.id"] for e in paused_events] == [first.id, second.id]
    assert first.id != second.id
    (shared_checkpoint,) = {e["gen_ai.agent.checkpoint.id"] for e in paused_events}
    assert [e["gen_ai.agent.resumed_from.id"] for e in resumed_events] == [shared_checkpoint] * 2


def _run_and_check_tools(tp, lp):
    from langchain.agents.middleware import HostExecutionPolicy

    span_exporter = InMemorySpanExporter()
    tp.add_span_processor(SimpleSpanProcessor(span_exporter))
    log_exporter = InMemoryLogRecordExporter()
    lp.add_log_record_processor(SimpleLogRecordProcessor(log_exporter))
    with patch.object(_tool_duration, "record", wraps=_tool_duration.record) as durations:
        run_execute_tool_reference(get_weather)
        run_execute_tool_reference(get_forecast)
        # Run the same tool with LangChain error handling disabled.
        try:
            run_execute_tool_reference(get_forecast.model_copy(update={"handle_tool_error": False}))
        except ToolException:
            pass
        else:
            raise AssertionError("Expected get_forecast to raise ToolException")
        run_command_execution_reference()
        # Expire the command immediately without relying on a slow shell command.
        run_command_execution_reference(execution_policy=HostExecutionPolicy(command_timeout=0.0))

    tool_spans = [
        span
        for span in span_exporter.get_finished_spans()
        if span.attributes.get("gen_ai.operation.name") == "execute_tool"
    ]
    metric_keys = ("gen_ai.tool.name", "gen_ai.tool.type", "gen_ai.agent.name", "error.type")
    for span, measurement in zip(tool_spans, durations.call_args_list, strict=True):
        duration, attributes = measurement.args
        assert duration == (span.end_time - span.start_time) / 1_000_000_000
        assert attributes == {key: span.attributes[key] for key in metric_keys if key in span.attributes}

    weather, handled, raised, shell, timed_out = tool_spans
    assert "error.type" not in weather.attributes and "error.type" not in shell.attributes
    assert shell.attributes["gen_ai.agent.name"] == "shell-agent"
    assert timed_out.status.status_code == StatusCode.ERROR
    assert timed_out.attributes["error.type"] == "timeout"
    assert "process.exit.code" not in timed_out.attributes
    assert handled.status.status_code == raised.status.status_code == StatusCode.ERROR
    assert handled.attributes["error.type"] == "_OTHER"
    assert raised.attributes["error.type"] == f"{ToolException.__module__}.{ToolException.__qualname__}"
    (record,) = log_exporter.get_finished_logs()
    log = record.log_record
    assert log.event_name == "gen_ai.execute_tool.exception"
    assert log.severity_number == SeverityNumber.WARN
    assert log.trace_id == raised.context.trace_id and log.span_id == raised.context.span_id


def main():
    print("=== Reference Implementation: LangChain Reference ===")

    tp, lp, mp = setup_otel()
    run_retrieval_reference()
    run_plan_and_execute_reference()
    _run_and_check_tools(tp, lp)
    asyncio.run(run_workflow_reference())
    run_lifecycle_reference()
    run_static_breakpoint_reference()
    run_repeated_interrupt_reference()

    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()
