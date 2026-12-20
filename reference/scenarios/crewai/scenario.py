"""Reference implementation for CrewAI.

Exercises: agent task execution, agent planning (CrewPlanner)
against a mock OpenAI server, with manual OTel spans.
"""

import os

from opentelemetry._logs import SeverityNumber
from opentelemetry.trace import StatusCode
from reference_shared import flush_and_shutdown, reference_event_logger, reference_tracer, setup_otel

MOCK_BASE_URL = os.environ["MOCK_LLM_URL"] + "/v1"

_reference_tracer = reference_tracer()


def run_crew():
    """Run a sequential crew with implicit and explicit task context."""
    print("  [crew] agent tasks with implicit and explicit context")
    os.environ["CREWAI_DISABLE_TELEMETRY"] = "true"
    os.environ["CREWAI_DISABLE_TRACKING"] = "true"
    os.environ["CREWAI_TRACING_ENABLED"] = "false"
    from crewai import LLM, Agent, Crew, Task
    from crewai.events import LLMCallCompletedEvent, crewai_event_bus
    from crewai.tools import tool

    request_model = "gpt-4o-mini"
    request_choice_count = 2
    request_temperature = 0.2
    request_top_p = 0.9
    request_max_tokens = 64
    request_seed = 7
    request_stop_sequences = ["<END>"]
    request_frequency_penalty = 0.1
    request_presence_penalty = 0.2
    system_prompt = "You are a helpful research assistant."
    os.environ["OPENAI_API_KEY"] = "mock-key"
    os.environ["OPENAI_API_BASE"] = MOCK_BASE_URL
    os.environ["OPENAI_MODEL_NAME"] = request_model
    llm = LLM(
        model=request_model,
        provider="openai",
        base_url=MOCK_BASE_URL,
        api_key="mock-key",
        temperature=request_temperature,
        top_p=request_top_p,
        n=request_choice_count,
        max_completion_tokens=request_max_tokens,
        seed=request_seed,
        stop=request_stop_sequences,
        frequency_penalty=request_frequency_penalty,
        presence_penalty=request_presence_penalty,
    )

    @tool
    def get_weather(location: str) -> str:
        """Get the current weather for a location."""
        tool_span_attributes = {
            "gen_ai.operation.name": "execute_tool",
        }
        with _reference_tracer.start_as_current_span(
            "execute_tool get_weather", attributes=tool_span_attributes, record_exception=False
        ) as tool_span:
            try:
                tool_span.set_attribute("gen_ai.tool.name", "get_weather")
                tool_span.set_attribute("gen_ai.tool.description", get_weather.func.__doc__ or "")
                tool_span.set_attribute("gen_ai.tool.type", "function")
                tool_span.set_attribute("gen_ai.tool.call.arguments", {"location": location})
                result = "Sunny, 72°F"
                # TODO: Determine how to represent this string result in the object-only schema.
                tool_span.set_attribute("gen_ai.tool.call.result", result)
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

    tools = [get_weather]
    agent_spans = {}

    class TracedAgent(Agent):
        def execute_task(self, task: Task, context=None, tools=None):
            attributes = {
                "gen_ai.operation.name": "invoke_agent",
                "gen_ai.agent.name": self.role,
                "gen_ai.request.model": self.llm.model,
                "gen_ai.task.id": str(task.id),
            }
            if self.llm.n is not None and self.llm.n != 1:
                attributes["gen_ai.request.choice.count"] = self.llm.n
            if self.llm.seed is not None:
                attributes["gen_ai.request.seed"] = self.llm.seed
            # CrewAI also passes rendered context for implicit sequential inputs.
            # Only Task.context identifies tasks explicitly selected by the caller.
            if isinstance(task.context, list) and task.context:
                attributes["gen_ai.request.reference_task_ids"] = [str(ref.id) for ref in task.context]

            with _reference_tracer.start_as_current_span(f"invoke_agent {self.role}", attributes=attributes) as span:
                before = self.llm.get_token_usage_summary()

                @crewai_event_bus.on(LLMCallCompletedEvent)
                def on_completion(source, event):
                    if event.task_id == str(task.id) and event.finish_reason:
                        span.set_attribute("gen_ai.response.finish_reasons", [event.finish_reason])

                try:
                    result = super().execute_task(task, context=context, tools=tools)
                    crewai_event_bus.flush()
                finally:
                    crewai_event_bus.off(LLMCallCompletedEvent, on_completion)
                usage = self.llm.get_token_usage_summary().delta_since(before)
                span.set_attribute("gen_ai.usage.input_tokens", usage.prompt_tokens)
                span.set_attribute("gen_ai.usage.output_tokens", usage.completion_tokens)
            agent_spans[self.role] = span
            return result

    researcher = TracedAgent(
        role="Weather researcher",
        goal="Find information",
        backstory=system_prompt,
        tools=tools,
        llm=llm,
        verbose=False,
        allow_delegation=False,
    )

    task = Task(
        description="Use the get_weather tool to report the weather in Seattle.",
        expected_output="The current weather.",
        agent=researcher,
    )
    planner = TracedAgent(role="Travel planner", goal="Plan a day trip", backstory="Local guide", llm=llm)
    plan = Task(
        description="Suggest an activity in Seattle given the weather.",
        expected_output="A suggested activity.",
        agent=planner,
    )
    editor = TracedAgent(role="Editor", goal="Summarize the trip", backstory="Travel writer", llm=llm)
    summary = Task(
        description="Combine the weather report and the suggested activity.",
        expected_output="A one-sentence itinerary.",
        agent=editor,
        context=[task, plan],
    )

    # CrewAI names every crew "crew" unless the application names it, and that default
    # identifies nothing, so the crew gets an application-defined name.
    crew = Crew(name="weather_crew", agents=[researcher, planner, editor], tasks=[task, plan, summary], verbose=False)

    workflow_span_attributes = {
        "gen_ai.operation.name": "invoke_workflow",
        "gen_ai.agent.name": crew.name,
    }
    with _reference_tracer.start_as_current_span(
        f"invoke_workflow {crew.name}", attributes=workflow_span_attributes
    ) as workflow_span:
        workflow_span.set_attribute(
            "gen_ai.input.messages",
            [{"role": "user", "parts": [{"type": "text", "content": task.description}]}],
        )
        # CrewAI delegates the LLM call to the underlying LLM client, whose
        # own instrumentation owns the inference span.
        result = crew.kickoff()
        workflow_span.set_attribute(
            "gen_ai.output.messages",
            [
                {
                    "role": "assistant",
                    "parts": [{"type": "text", "content": str(result)}],
                }
            ],
        )
        print(f"    -> {str(result)[:60]}")

    # CrewAI assigns the IDs at runtime, so compare them with the finished spans here.
    for assigned in crew.tasks:
        assert agent_spans[assigned.agent.role].attributes["gen_ai.task.id"] == str(assigned.id)
    assert agent_spans[editor.role].attributes["gen_ai.request.reference_task_ids"] == (str(task.id), str(plan.id))


def run_agent():
    """Scenario: basic agent task execution without crew with reference implementation."""
    print("  [agent] basic agent task execution (reference implementation)")
    os.environ["CREWAI_DISABLE_TELEMETRY"] = "true"
    os.environ["CREWAI_DISABLE_TRACKING"] = "true"
    os.environ["CREWAI_TRACING_ENABLED"] = "false"
    from crewai import LLM, Agent
    from crewai.tools import tool

    request_model = "gpt-4o-mini"
    request_choice_count = 2
    request_temperature = 0.2
    request_top_p = 0.9
    request_max_tokens = 64
    request_seed = 7
    request_stop_sequences = ["<END>"]
    request_frequency_penalty = 0.1
    request_presence_penalty = 0.2
    system_prompt = "You are a helpful research assistant."
    os.environ["OPENAI_API_KEY"] = "mock-key"
    os.environ["OPENAI_API_BASE"] = MOCK_BASE_URL
    os.environ["OPENAI_MODEL_NAME"] = request_model
    llm = LLM(
        model=request_model,
        provider="openai",
        base_url=MOCK_BASE_URL,
        api_key="mock-key",
        temperature=request_temperature,
        top_p=request_top_p,
        n=request_choice_count,
        max_completion_tokens=request_max_tokens,
        seed=request_seed,
        stop=request_stop_sequences,
        frequency_penalty=request_frequency_penalty,
        presence_penalty=request_presence_penalty,
    )
    captured_completion = None

    @tool
    def get_weather(location: str) -> str:
        """Get the current weather for a location."""
        tool_span_attributes = {
            "gen_ai.operation.name": "execute_tool",
        }
        with _reference_tracer.start_as_current_span(
            "execute_tool get_weather", attributes=tool_span_attributes, record_exception=False
        ) as tool_span:
            try:
                tool_span.set_attribute("gen_ai.tool.name", "get_weather")
                tool_span.set_attribute("gen_ai.tool.description", get_weather.func.__doc__ or "")
                tool_span.set_attribute("gen_ai.tool.type", "function")
                tool_span.set_attribute("gen_ai.tool.call.arguments", {"location": location})
                result = "Sunny, 72°F"
                # TODO: Determine how to represent this string result in the object-only schema.
                tool_span.set_attribute("gen_ai.tool.call.result", result)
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

    tools = [get_weather]

    researcher_role = "Researcher"
    researcher = Agent(
        role=researcher_role,
        goal="Find information",
        backstory=system_prompt,
        tools=tools,
        llm=llm,
        verbose=False,
        allow_delegation=False,
    )

    task_description = "Use the get_weather tool to report the weather in Seattle."

    agent_span_attributes = {
        "gen_ai.operation.name": "invoke_agent",
        "gen_ai.request.model": request_model,
        "gen_ai.agent.name": researcher_role,
    }

    with _reference_tracer.start_as_current_span(
        f"invoke_agent {researcher_role}", attributes=agent_span_attributes, record_exception=False
    ) as agent_span:
        try:
            agent_span.set_attribute("gen_ai.request.choice.count", request_choice_count)
            agent_span.set_attribute("gen_ai.request.max_tokens", request_max_tokens)
            agent_span.set_attribute("gen_ai.request.temperature", request_temperature)
            agent_span.set_attribute("gen_ai.request.seed", request_seed)
            agent_span.set_attribute("gen_ai.request.stop_sequences", request_stop_sequences)
            agent_span.set_attribute("gen_ai.request.frequency_penalty", request_frequency_penalty)
            agent_span.set_attribute("gen_ai.request.presence_penalty", request_presence_penalty)
            agent_span.set_attribute("gen_ai.request.top_p", request_top_p)
            agent_span.set_attribute("gen_ai.system_instructions", [{"type": "text", "content": system_prompt}])
            agent_span.set_attribute(
                "gen_ai.input.messages",
                [{"role": "user", "parts": [{"type": "text", "content": task_description}]}],
            )
            agent_span.set_attribute(
                "gen_ai.tool.definitions",
                [
                    {
                        "type": "function",
                        "name": t.name,
                        "description": t.func.__doc__,
                        "parameters": t.args_schema.model_json_schema(),
                    }
                    for t in researcher.tools
                ],
            )
            original_create = researcher.llm._client.chat.completions.create

            def _capture_completion(*args, **kwargs):
                nonlocal captured_completion
                response = original_create(*args, **kwargs)
                captured_completion = response
                return response

            researcher.llm._client.chat.completions.create = _capture_completion
            try:
                result = researcher.kickoff(task_description)
            finally:
                researcher.llm._client.chat.completions.create = original_create

            if captured_completion is not None:
                if hasattr(captured_completion, "parse"):
                    captured_completion = captured_completion.parse()
                agent_span.set_attribute("gen_ai.response.model", captured_completion.model)
                agent_span.set_attribute("gen_ai.response.id", captured_completion.id)
                agent_span.set_attribute(
                    "gen_ai.response.finish_reasons",
                    [choice.finish_reason or "error" for choice in captured_completion.choices],
                )
                if captured_completion.usage:
                    agent_span.set_attribute("gen_ai.usage.input_tokens", captured_completion.usage.prompt_tokens)
                    agent_span.set_attribute("gen_ai.usage.output_tokens", captured_completion.usage.completion_tokens)

            agent_span.set_attribute(
                "gen_ai.output.messages",
                [
                    {
                        "role": "assistant",
                        "parts": [{"type": "text", "content": str(result)}],
                    }
                ],
            )
            print(f"    -> {str(result)[:60]}")
        except Exception as e:
            agent_span.set_status(StatusCode.ERROR, str(e))
            agent_span.set_attribute("error.type", f"{type(e).__module__}.{type(e).__qualname__}")
            reference_event_logger().emit(
                event_name="gen_ai.invoke_agent.exception",
                severity_number=SeverityNumber.WARN,
                exception=e,
            )
            raise


def _run_crew_planning_scenario(*, header, task_description):
    """Shared body for the plan-span scenarios.

    The two scenarios (run_crew_planning, run_crew_planning_multi_call)
    differ only by the task description string they pass in: the
    `[FORCE_PLANNER_MULTI_CALL]` sentinel routes the mock through the
    refusal -> fall-through -> converter sequence. Everything else --
    LLM/Agent/Crew construction, plan-span and chat-span wiring,
    teardown -- is identical. Attribute emission stays inline in this
    function so reviewers can see, in one place, exactly what the
    plan-span scenarios emit.
    """
    print(header)
    os.environ["CREWAI_DISABLE_TELEMETRY"] = "true"
    os.environ["CREWAI_DISABLE_TRACKING"] = "true"
    os.environ["CREWAI_TRACING_ENABLED"] = "false"
    from crewai import LLM, Agent, Crew, Task
    from crewai.utilities.planning_handler import CrewPlanner

    request_model = "gpt-4o-mini"
    system_prompt = "You are a helpful research assistant."
    os.environ["OPENAI_API_KEY"] = "mock-key"
    os.environ["OPENAI_API_BASE"] = MOCK_BASE_URL
    os.environ["OPENAI_MODEL_NAME"] = request_model
    llm = LLM(
        model=request_model,
        provider="openai",
        base_url=MOCK_BASE_URL,
        api_key="mock-key",
    )

    researcher = Agent(
        role="Researcher",
        goal="Find information",
        backstory=system_prompt,
        llm=llm,
        verbose=False,
        allow_delegation=False,
    )

    task = Task(
        description=task_description,
        expected_output="A short summary of forecasting techniques.",
        agent=researcher,
    )

    crew = Crew(
        agents=[researcher],
        tasks=[task],
        planning=True,
        planning_llm=llm,
        verbose=False,
    )

    # Class-level patch on CrewPlanner._handle_crew_planning to open
    # the plan span around it. Patching private CrewPlanner internals
    # is OK; the scenario's entry point is the public
    # Crew(...planning=True).kickoff() below.
    #
    # We pre-build the planner agent (CrewPlanner._create_planning_agent
    # is deterministic and arg-less) so we can record gen_ai.agent.name
    # on the plan span at creation time, then inject the same
    # instance back via an instance-level override so CrewAI uses the
    # agent whose name we just recorded.
    original_handle = CrewPlanner._handle_crew_planning
    original_create_planning_agent = CrewPlanner._create_planning_agent

    def _wrapped_handle_crew_planning(self):
        planner_agent = original_create_planning_agent(self)
        plan_span_attributes = {
            "gen_ai.operation.name": "plan",
            "gen_ai.agent.name": planner_agent.role,
        }
        with _reference_tracer.start_as_current_span(f"plan {planner_agent.role}", attributes=plan_span_attributes):
            self._create_planning_agent = lambda: planner_agent
            try:
                return original_handle(self)
            finally:
                del self._create_planning_agent

    # CrewAI delegates the planner and worker LLM calls to the underlying
    # openai client, whose own instrumentation owns those inference spans. This
    # scenario emits only the plan operation.
    CrewPlanner._handle_crew_planning = _wrapped_handle_crew_planning
    try:
        result = crew.kickoff()
    finally:
        CrewPlanner._handle_crew_planning = original_handle

    print(f"    -> {str(result)[:60]}")


def run_crew_planning():
    """Scenario: agent planning phase via Crew(planning=True).kickoff().

    Uses the public CrewAI entry point: `Crew(..., planning=True,
    planning_llm=llm).kickoff()`. CrewAI's CrewPlanner synthesizes its
    own internal Agent(role="Task Execution Planner", ...) to actually
    run the planning LLM call (see CrewPlanner._create_planning_agent in
    crewai/utilities/planning_handler.py); that planner agent -- not
    the worker agent owning the surrounding tasks -- is what
    `gen_ai.agent.id` and `gen_ai.agent.name` identify on the plan span.

    The plan span and chat-under-plan span are wired in by patching the
    private `CrewPlanner._handle_crew_planning` and
    `CrewPlanner._create_planning_agent` (private patches are fine; the
    entry point stays public). After planning succeeds, `kickoff()` also
    runs the Researcher worker task, which issues an additional LLM
    round-trip; that call is captured as a sibling chat span -- a normal
    inference span that contributes to the crewai inference-span coverage,
    not part of the plan-span demo itself.
    """
    _run_crew_planning_scenario(
        header="  [crew] agent planning phase via Crew(planning=True).kickoff() (reference implementation)",
        task_description="Research the weather forecasting techniques used by meteorologists.",
    )


def run_crew_planning_multi_call():
    """Scenario: planning that exercises CrewAI's natural multi-call path.

    Same public entry point and wiring as `run_crew_planning()`; the
    only difference is the `[FORCE_PLANNER_MULTI_CALL]` sentinel in the
    task description, which routes the mock through three planner-side
    branches in sequence:

    1. The planner's first call uses
       `output_pydantic=PlannerTaskPydanticOutput`, so CrewAI routes it
       through `beta.chat.completions.parse` (response_format set in
       body). The mock returns a refusal payload, which causes
       `_handle_completion` (crewai/llms/providers/openai/completion.py)
       to fall through to a plain `chat.completions.create`.
    2. The fall-through `chat.completions.create` carries the planner's
       prompt with no `response_format`. The mock returns plain text the
       converter cannot validate as `PlannerTaskPydanticOutput`. CrewAI's
       `Task._export_output -> convert_to_model -> handle_partial_json
       -> convert_with_instructions` then constructs a Converter that
       issues a third LLM call.
    3. The Converter's call carries the schema-conversion system prompt
       ("Format your final answer ..."). The mock returns valid Pydantic
       JSON and planning succeeds.

    Three real LLM round-trips for one planning operation, all under
    one plan span via 100% library-native code paths. After planning
    succeeds, `kickoff()` also runs the Researcher worker task (one
    additional LLM round-trip captured as a sibling chat span). The
    sentinel is gated together with "Task Execution Planner" in the
    mock so it never affects the worker agent's chat call.
    """
    _run_crew_planning_scenario(
        header="  [crew] planner natural multi-call fall-through via Crew(planning=True).kickoff() (reference implementation)",
        task_description="[FORCE_PLANNER_MULTI_CALL] Research the weather forecasting techniques used by meteorologists.",
    )


def main():
    print("=== Reference Implementation: CrewAI Reference Implementation ===")

    tp, lp, mp = setup_otel()
    # NO instrument() call - reference implementation only

    run_crew()
    run_agent()
    run_crew_planning()
    run_crew_planning_multi_call()

    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()
