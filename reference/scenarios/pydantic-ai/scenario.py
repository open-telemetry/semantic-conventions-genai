"""Reference implementation for Pydantic AI.

Exercises: agent run with tool calling
against a mock OpenAI server, with manual OTel spans (no logfire/Agent.instrument_all).
"""

import os
from contextlib import contextmanager
from time import time_ns

from opentelemetry._logs import LogRecord, SeverityNumber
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
def _trace_tool_calls(*, decisions: dict[str | None, tuple[str, bool]] | None = None, capture_content=False):
    """Trace each SDK dispatch once. Approval state belongs to this resumption only."""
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
        export_call_id = True
        if decisions is not None:
            # Match the SDK's executing call to its own approval, even for
            # parallel calls with identical arguments. A generated id can
            # select a decision without appearing in exported telemetry.
            assert ctx.tool_call_approved
            decision_id, export_call_id = decisions[ctx.tool_call_id]
            tool_span_attributes["gen_ai.authorization.decision.id"] = decision_id
        with _reference_tracer.start_as_current_span(
            f"execute_tool {name}", attributes=tool_span_attributes, record_exception=False
        ) as tool_span:
            try:
                if tool.tool_def.description:
                    tool_span.set_attribute("gen_ai.tool.description", tool.tool_def.description)
                if export_call_id and ctx.tool_call_id is not None:
                    tool_span.set_attribute("gen_ai.tool.call.id", ctx.tool_call_id)
                if capture_content:
                    tool_span.set_attribute("gen_ai.tool.call.arguments", tool_args)
                result = await original_call_tool(self, name, tool_args, ctx, tool)
                if capture_content:
                    tool_span.set_attribute("gen_ai.tool.call.result", {"value": result})
                if decisions is not None:
                    # Check the actual span, including the absence of withheld ids.
                    _TOOL_SPAN_RECORDS.append(
                        {
                            "attributes": dict(tool_span.attributes or {}),
                            "trace_id": tool_span.get_span_context().trace_id,
                            "span_id": tool_span.get_span_context().span_id,
                            "parent_span_id": tool_span.parent.span_id if tool_span.parent is not None else None,
                        }
                    )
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
        "gen_ai.agent.invocation.root": True,
    }
    with (
        _trace_tool_calls(capture_content=True),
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


# --- Authorization decision cases -------------------------------------------
#
# Pydantic AI defers a tool call that requires approval: the run ends with a
# DeferredToolRequests output and only continues when the caller supplies a
# ToolApproved / ToolDenied result per call. The reference instrumentation
# records one gen_ai.authorization.decision log event per decision evaluation
# and carries the decision id on the execute_tool span of an approved call, so
# the decision joins the dispatch it governed. A FunctionModel scripts the
# model's tool calls; the approval flow, deferral and tool execution are the
# library's own.

# Decisions are keyed by the deferred call's run-scoped identity: its
# runtime tool_call_id. The framework itself matches deferred results to
# calls by that identity (DeferredToolResults is keyed by tool_call_id,
# and ctx.tool_call_id carries it into the tool), so a decision registered
# for a call is exactly the one that call's execution reads back —
# regardless of the call's argument values. Keying by arguments instead
# would conflate distinct calls that happen to share arguments.
#
# A call id has three possible origins, and the cases below keep them
# distinct:
#
# - supplied: the model/provider sent the id; it is the call's runtime
#   identity and is exported on the decision event and the tool span.
# - generated: the model sent no id and the framework generated one
#   (pydantic-ai's `pyd_ai_<hex>` default when a ToolCallPart is built
#   without a tool_call_id argument; the provider paths, the streaming
#   parts manager and the provider adapters fill a missing id in the
#   same way). The id exists at runtime and keys the decision mapping,
#   but the instrumentation deliberately does not export it: the
#   exported join for such a call is the decision id alone. Withholding
#   an available id is not the absence of one.
# - absent: the scripted model passes an explicit tool_call_id=None, so
#   the runtime identity itself is None and there is nothing to export.
#   Pydantic-ai never produces this on its own — it arises only when
#   code passes None explicitly — so it is exercised only as a
#   single-call instrumentation edge case below. Two such calls in one
#   deferred batch share the None key, and the framework rejects the
#   batch first ("duplicate ids: [None]"); that rejection is an
#   artifact of the explicit-None construction, not a framework
#   limitation on calls whose ids the model omitted.
# Scripted-call marker: build the ToolCallPart without a tool_call_id
# argument, so the framework generates the runtime id (the "generated"
# origin above).
_UNEXPORTED = object()
_DECISION_RECORDS: list[dict] = []
_TOOL_SPAN_RECORDS: list[dict] = []
_AGENT_SPAN_RECORDS: list[dict] = []


def _start_invocation_span(parent_context=None):
    """Start the invoke_agent span for ONE Agent.run_sync invocation.

    spans.yaml defines the internal invoke_agent span per framework
    entrypoint invocation, so each run_sync call gets its own span whose
    lifetime is that call. A multi-invocation approval flow (defer,
    application-side decision, resume) is not one invocation and must not
    be wrapped in a single span, and no span is extended over the approval
    latency between calls. Later invocations of a flow are parented to
    the first invocation's span so the whole flow stays in one trace.
    The caller ends the returned span when its invocation returns.
    """
    span = _reference_tracer.start_span(
        "invoke_agent weather_agent",
        context=parent_context,
        attributes={
            "gen_ai.operation.name": "invoke_agent",
            "gen_ai.agent.name": "weather_agent",
            # Every invocation here runs outside another active
            # invocation — including resumed calls, whose originating
            # invocation has already ended — so each is a root
            # invocation in the spans.yaml sense.
            "gen_ai.agent.invocation.root": True,
        },
    )
    _AGENT_SPAN_RECORDS.append(
        {
            "span": span,
            "trace_id": span.get_span_context().trace_id,
            "span_id": span.get_span_context().span_id,
            "parent_span_id": span.parent.span_id if span.parent is not None else None,
        }
    )
    return span


def _record_invocation_usage(span, result):
    """Copy the run's reported usage onto its invocation span.

    The scripted FunctionModel fills estimated usage into every response
    it returns — its request() estimates usage whenever the scripted
    response carries none — so each run_sync result reports input and
    output counts for that invocation's own model calls. This is the
    same source the base tool-calling case records from; the counts are
    available and must not be waived as unreported.
    """
    usage = result.usage
    if usage.total_tokens:
        span.set_attribute("gen_ai.usage.input_tokens", usage.input_tokens)
        span.set_attribute("gen_ai.usage.output_tokens", usage.output_tokens)


def _assert_invocation_spans(agent_spans_before, first_span, dispatch_spans):
    """Assert one flow produced exactly its per-invocation spans.

    The count must equal the number of run_sync invocations, every span
    must share the first invocation's trace, the first span must be the
    trace root, and each later invocation must be parented to it.
    """
    new_spans = _AGENT_SPAN_RECORDS[agent_spans_before:]
    expected = [first_span, *dispatch_spans]
    assert [record["span_id"] for record in new_spans] == [span.get_span_context().span_id for span in expected], (
        "invoke_agent span count does not match run_sync invocation count"
    )
    trace_id = first_span.get_span_context().trace_id
    assert all(record["trace_id"] == trace_id for record in new_spans)
    assert new_spans[0]["parent_span_id"] is None
    for record in new_spans[1:]:
        assert record["parent_span_id"] == first_span.get_span_context().span_id
    # Every invocation span records the attributes spans.yaml and the
    # run results make available: the root-invocation marker (no
    # invocation here is nested inside another active one) and the
    # usage counts the model reported for that invocation.
    for record in new_spans:
        attributes = record["span"].attributes or {}
        assert attributes.get("gen_ai.agent.invocation.root") is True
        assert attributes.get("gen_ai.usage.input_tokens") is not None
        assert attributes.get("gen_ai.usage.output_tokens") is not None


def _emit_decision(decision_id, call, approval, export_call_id):
    from pydantic_ai import ToolApproved, ToolDenied

    assert isinstance(approval, ToolApproved | ToolDenied)
    tool_call_id = call.tool_call_id
    attributes = {
        "gen_ai.authorization.decision.id": decision_id,
        "gen_ai.authorization.decision.outcome": "approved" if isinstance(approval, ToolApproved) else "denied",
        "gen_ai.tool.name": call.tool_name,
        # The scenario models a human approval source. The SDK cannot infer the decider type.
        "gen_ai.authorization.decider.type": "human",
    }
    if export_call_id:
        # A model/provider-supplied id: exported on the event.
        assert tool_call_id is not None
        attributes["gen_ai.tool.call.id"] = tool_call_id
    else:
        # No call id is exported for this call: either the framework
        # generated one the instrumentation withholds, or the runtime id
        # is genuinely None (the explicit-None edge case). The attribute
        # is omitted entirely, never nulled.
        assert "gen_ai.tool.call.id" not in attributes
    record = LogRecord(
        timestamp=time_ns(),
        event_name="gen_ai.authorization.decision",
        severity_number=SeverityNumber.INFO,
        attributes=attributes,
    )
    reference_event_logger().emit(record)
    # Record the attributes the emitted log record itself carries, not
    # the dictionary handed to the logger: the decision checks below must
    # validate the recorded telemetry, so a decision attribute that never
    # reached the log record fails them instead of passing against the
    # intended values. (The tool-span records follow the same rule.) The
    # record's own trace/span ids and timestamp are retained alongside
    # the attributes — the span records retain theirs the same way — so
    # the delayed-decision case can assert the event's correlation and
    # timing instead of only its attributes.
    _DECISION_RECORDS.append(
        {
            "attributes": dict(record.attributes or {}),
            "trace_id": record.trace_id,
            "span_id": record.span_id,
            "timestamp": record.timestamp,
        }
    )


def _assert_exact_decision_join(tool_records, expected):
    """Assert approved tool spans carry exactly the expected decision joins.

    expected is a list of (decision_id, tool_call_id) pairs, with
    tool_call_id None when no call id is exported for the call (a
    framework-generated id withheld from telemetry, or a genuinely absent
    one). Matching is exact: a different decision id, a different call id,
    a near-miss id, a missing span or an extra span all fail.
    """
    actual = sorted(
        (
            record["attributes"].get("gen_ai.authorization.decision.id"),
            record["attributes"].get("gen_ai.tool.call.id"),
        )
        for record in tool_records
    )
    assert actual == sorted(expected), f"decision join mismatch: {actual} != {sorted(expected)}"
    for record in tool_records:
        attributes = record["attributes"]
        assert attributes.get("gen_ai.agent.name") == "weather_agent"
        if attributes.get("gen_ai.tool.call.id") is None:
            assert "gen_ai.tool.call.id" not in attributes


def _check_exact_join_rejects_mismatches():
    """Negative checks: only an exact decision/call join may pass."""
    good = [
        {
            "attributes": {
                "gen_ai.authorization.decision.id": "decision_a1",
                "gen_ai.tool.call.id": "call_1",
                "gen_ai.agent.name": "weather_agent",
            }
        }
    ]
    _assert_exact_decision_join(good, [("decision_a1", "call_1")])
    for bad_expected in [
        [("decision_other", "call_1")],
        [("decision_a1", "call_other")],
        [("decision_a1x", "call_1")],
        [("decision_a1", "call_1x")],
        [],
        [("decision_a1", "call_1"), ("decision_a2", None)],
    ]:
        try:
            _assert_exact_decision_join(good, bad_expected)
        except AssertionError:
            continue
        raise AssertionError(f"exact join check accepted mismatch: {bad_expected}")


def _approval_agent(call_ids, locations=None):
    """Build the scripted approval agent.

    call_ids entries script each call's id origin: a string is a
    model-supplied id passed explicitly, _UNEXPORTED omits the
    tool_call_id argument so the framework generates the runtime id,
    and None passes an explicit None (the edge case).
    """
    from pydantic_ai import Agent, DeferredToolRequests, RunContext, Tool
    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
    from pydantic_ai.models.function import FunctionModel

    if locations is None:
        locations = [f"City {i}" for i in range(len(call_ids))]
    state = {"calls_made": False}

    def model_fn(messages, info):
        # First model response: the tool calls. Every later response (after
        # the deferred calls are resolved and the tool results return): text.
        if state["calls_made"]:
            return ModelResponse(parts=[TextPart("done")])
        state["calls_made"] = True
        parts = []
        for location, cid in zip(locations, call_ids, strict=True):
            if cid is _UNEXPORTED:
                # No tool_call_id argument at all: the framework generates
                # the call's runtime id, which the instrumentation then
                # withholds from the exported telemetry.
                parts.append(ToolCallPart("get_weather", {"location": location}))
            else:
                parts.append(ToolCallPart("get_weather", {"location": location}, tool_call_id=cid))
        return ModelResponse(parts=parts)

    def get_weather(ctx: RunContext[None], location: str) -> str:
        """Get the current weather for a location."""
        return "Sunny, 72°F"

    return Agent(
        FunctionModel(model_fn),
        tools=[Tool(get_weather, requires_approval=True)],
        name="weather_agent",
        output_type=[str, DeferredToolRequests],
    )


def _run_approval_case(
    label, outcomes, call_id_modes, decision_ids, resume=True, decide_after_span_end=False, locations=None
):
    """Run one approval case.

    outcomes / call_id_modes / decision_ids are parallel lists, one entry
    per tool call the model makes. call_id_modes gives each call's id
    origin — "supplied", "generated" or "absent" (see the note above
    _UNEXPORTED). Denied calls produce no execute_tool span.
    locations, when given, scripts the calls' location arguments (used to
    exercise distinct calls with identical arguments).
    """
    from opentelemetry import context as otel_context
    from opentelemetry import trace
    from pydantic_ai import DeferredToolRequests, DeferredToolResults, ToolApproved, ToolDenied

    print(f"  [authorization_decision] {label}")
    call_ids = [
        f"{label}_call_{i}" if mode == "supplied" else (_UNEXPORTED if mode == "generated" else None)
        for i, mode in enumerate(call_id_modes)
    ]
    # The call id as the exported telemetry represents it: the supplied
    # id, or None when no call id is exported for the call
    # (generated-but-withheld, or genuinely absent).
    exported_call_ids = [cid if mode == "supplied" else None for cid, mode in zip(call_ids, call_id_modes, strict=True)]
    agent = _approval_agent(call_ids, locations=locations)
    approvals = {}
    decisions = {}
    tool_records_before = len(_TOOL_SPAN_RECORDS)
    decision_records_before = len(_DECISION_RECORDS)
    agent_spans_before = len(_AGENT_SPAN_RECORDS)
    # Invocation 1: the entrypoint call that defers. Its invoke_agent span
    # covers only this call and ends when the call returns. (trace.use_span
    # does not end a manually started span, so each invocation span is
    # ended explicitly when its call returns.)
    first_span = _start_invocation_span()
    try:
        with trace.use_span(first_span, end_on_exit=False):
            result = agent.run_sync("What's the weather?")
            _record_invocation_usage(first_span, result)
    finally:
        first_span.end()
    assert isinstance(result.output, DeferredToolRequests)
    deferred = list(zip(result.output.approvals, outcomes, call_id_modes, decision_ids, strict=True))
    # Application-side approval handling happens between invocations,
    # outside any invoke_agent span. The decision log events keep the
    # originating invocation's context so they stay correlated with the
    # trace the deferred calls belong to — the same treatment the delayed
    # path below uses when a decision arrives after the span has ended.
    for call, outcome, mode, decision_id in deferred:
        if outcome == "approved":
            decisions[call.tool_call_id] = (decision_id, mode == "supplied")
        if mode == "supplied":
            assert call.tool_call_id is not None
        elif mode == "generated":
            # The runtime id exists — the framework generated it — even
            # though it is withheld from the exported telemetry.
            assert call.tool_call_id is not None and call.tool_call_id.startswith("pyd_ai_")
        else:
            assert call.tool_call_id is None
        approvals[call.tool_call_id] = ToolApproved() if outcome == "approved" else ToolDenied()
    if not decide_after_span_end:
        with trace.use_span(first_span, end_on_exit=False):
            for call, _, mode, decision_id in deferred:
                _emit_decision(decision_id, call, approvals[call.tool_call_id], mode == "supplied")
    message_history = result.all_messages()
    dispatch_span = None
    if resume and not decide_after_span_end:
        # Invocation 2: the resumed entrypoint call, with its own span,
        # parented to the invocation that deferred so the flow shares
        # one trace and approved tool spans parent to the dispatching
        # invocation.
        dispatch_span = _start_invocation_span(parent_context=trace.set_span_in_context(first_span))
        try:
            with trace.use_span(dispatch_span, end_on_exit=False), _trace_tool_calls(decisions=decisions):
                resumed = agent.run_sync(
                    message_history=message_history,
                    deferred_tool_results=DeferredToolResults(approvals=approvals),
                )
                _record_invocation_usage(dispatch_span, resumed)
        finally:
            dispatch_span.end()
    if decide_after_span_end:
        # The decision arrives after the first invocation's span has ended;
        # the log event and resumed run use the original trace context.
        token = otel_context.attach(trace.set_span_in_context(first_span))
        try:
            for call, _, mode, decision_id in deferred:
                _emit_decision(decision_id, call, approvals[call.tool_call_id], mode == "supplied")
            if resume:
                dispatch_span = _start_invocation_span()
                try:
                    with trace.use_span(dispatch_span, end_on_exit=False), _trace_tool_calls(decisions=decisions):
                        resumed = agent.run_sync(
                            message_history=message_history,
                            deferred_tool_results=DeferredToolResults(approvals=approvals),
                        )
                        _record_invocation_usage(dispatch_span, resumed)
                finally:
                    dispatch_span.end()
        finally:
            otel_context.detach(token)
    _assert_invocation_spans(agent_spans_before, first_span, [dispatch_span] if dispatch_span is not None else [])
    # The decision events are asserted for every case, including one that
    # never resumes: an approved decision with no subsequent execution is
    # still one decision evaluation with its own event, and a missing or
    # misattributed event must fail the case even when no tool span is
    # expected at all.
    new_decisions = _DECISION_RECORDS[decision_records_before:]
    actual_decisions = sorted(
        (
            record["attributes"]["gen_ai.authorization.decision.id"],
            record["attributes"]["gen_ai.authorization.decision.outcome"],
            record["attributes"].get("gen_ai.tool.call.id"),
        )
        for record in new_decisions
    )
    expected_decisions = sorted(
        (decision_id, outcome, call_id)
        for outcome, decision_id, call_id in zip(outcomes, decision_ids, exported_call_ids, strict=True)
    )
    assert actual_decisions == expected_decisions
    for record in new_decisions:
        if record["attributes"].get("gen_ai.tool.call.id") is None:
            assert "gen_ai.tool.call.id" not in record["attributes"]
    if decide_after_span_end:
        # The delayed decision is emitted under the originating
        # invocation's context after that invocation's span has ended.
        # The event must carry that span's trace and span ids and a
        # timestamp after the span ended: a decision event with zero or
        # foreign context, or one timestamped before the span ended,
        # does not record the delayed correlation this case exists to
        # exercise, however correct its attributes are.
        first_context = first_span.get_span_context()
        for record in new_decisions:
            assert record["trace_id"] != 0 and record["trace_id"] == first_context.trace_id, (
                "delayed decision event does not carry the originating invocation's trace id"
            )
            assert record["span_id"] != 0 and record["span_id"] == first_context.span_id, (
                "delayed decision event does not carry the originating invocation's span id"
            )
            assert record["timestamp"] is not None and record["timestamp"] > first_span.end_time, (
                "delayed decision event is not timestamped after the originating span ended"
            )
    if resume:
        new_records = _TOOL_SPAN_RECORDS[tool_records_before:]
        assert len(new_records) == outcomes.count("approved")
        assert all(record["trace_id"] == first_span.get_span_context().trace_id for record in new_records)
        assert all(record["parent_span_id"] == dispatch_span.get_span_context().span_id for record in new_records)
        _assert_exact_decision_join(
            new_records,
            [
                (decision_id, call_id)
                for outcome, decision_id, call_id in zip(outcomes, decision_ids, exported_call_ids, strict=True)
                if outcome == "approved"
            ],
        )


def _run_repeated_dispatch_case():
    """One decision evaluation, the same call dispatched twice.

    The caller approves the deferred call once (one decision event), then
    drives the dispatch twice from the same pre-execution history with the
    same approval artifact — the second drive is a retry that relies on the
    earlier decision, so no second decision is evaluated or recorded. Both
    execute_tool spans carry the one decision's id.
    """
    from opentelemetry import trace
    from pydantic_ai import DeferredToolRequests, DeferredToolResults, ToolApproved

    label = "retry_reused_decision_repeated_dispatch"
    print(f"  [authorization_decision] {label}")
    decision_id = "decision_reused"
    call_id = f"{label}_call_0"
    agent = _approval_agent([call_id])
    tool_records_before = len(_TOOL_SPAN_RECORDS)
    decision_records_before = len(_DECISION_RECORDS)
    agent_spans_before = len(_AGENT_SPAN_RECORDS)
    # Invocation 1: the entrypoint call that defers; its span covers only
    # this call.
    first_span = _start_invocation_span()
    try:
        with trace.use_span(first_span, end_on_exit=False):
            result = agent.run_sync("What's the weather?")
            _record_invocation_usage(first_span, result)
    finally:
        first_span.end()
    assert isinstance(result.output, DeferredToolRequests)
    assert len(result.output.approvals) == 1
    call = result.output.approvals[0]
    decisions = {call.tool_call_id: (decision_id, True)}
    assert call.tool_call_id == call_id
    # The single decision evaluation is application-side, between
    # invocations; its log event keeps the originating invocation's
    # context.
    approvals = {call.tool_call_id: ToolApproved()}
    with trace.use_span(first_span, end_on_exit=False):
        _emit_decision(decision_id, call, approvals[call.tool_call_id], True)
    message_history = result.all_messages()
    # Dispatch the approved call twice from the same history with the
    # same approval: the retry reuses the decision, so this loop must
    # not evaluate or record another decision. Each dispatch is its own
    # entrypoint invocation with its own invoke_agent span, parented to
    # the first invocation so all three share one trace.
    dispatch_spans = []
    for _ in range(2):
        dispatch_span = _start_invocation_span(parent_context=trace.set_span_in_context(first_span))
        dispatch_spans.append(dispatch_span)
        try:
            with trace.use_span(dispatch_span, end_on_exit=False), _trace_tool_calls(decisions=decisions):
                dispatched = agent.run_sync(
                    message_history=list(message_history),
                    deferred_tool_results=DeferredToolResults(approvals=approvals),
                )
                _record_invocation_usage(dispatch_span, dispatched)
        finally:
            dispatch_span.end()
    _assert_invocation_spans(agent_spans_before, first_span, dispatch_spans)
    new_records = _TOOL_SPAN_RECORDS[tool_records_before:]
    assert len(new_records) == 2
    assert all(record["trace_id"] == first_span.get_span_context().trace_id for record in new_records)
    # Each execute_tool span is parented to the invocation that
    # dispatched it — not to the deferring invocation.
    assert [record["parent_span_id"] for record in new_records] == [
        span.get_span_context().span_id for span in dispatch_spans
    ]
    new_decisions = _DECISION_RECORDS[decision_records_before:]
    assert len(new_decisions) == 1
    assert new_decisions[0]["attributes"]["gen_ai.authorization.decision.id"] == decision_id
    _assert_exact_decision_join(new_records, [(decision_id, call_id), (decision_id, call_id)])


def _run_fresh_evaluation_case():
    """The same request evaluated twice: two decisions, two dispatches.

    Each run defers, is decided on its own (a new decision event with a new
    id) and then dispatches, so each execute_tool span carries the id of the
    evaluation that authorized that dispatch — the contrast to the
    repeated-dispatch case above.
    """
    print("  [authorization_decision] retry_fresh_evaluation")
    tool_records_before = len(_TOOL_SPAN_RECORDS)
    decision_records_before = len(_DECISION_RECORDS)
    _run_approval_case("retry_fresh_evaluation_first", ["approved"], ["supplied"], ["decision_r1"])
    _run_approval_case("retry_fresh_evaluation_second", ["approved"], ["supplied"], ["decision_r2"])
    new_decisions = _DECISION_RECORDS[decision_records_before:]
    assert [r["attributes"]["gen_ai.authorization.decision.id"] for r in new_decisions] == [
        "decision_r1",
        "decision_r2",
    ]
    new_records = _TOOL_SPAN_RECORDS[tool_records_before:]
    assert [r["attributes"]["gen_ai.authorization.decision.id"] for r in new_records] == [
        "decision_r1",
        "decision_r2",
    ]


def run_authorization_decisions():
    """Scenario: authorization decisions on tool calls (deferred approval)."""
    _check_exact_join_rejects_mismatches()
    # Approved call with a model-supplied call id.
    _run_approval_case("approved_with_call_id", ["approved"], ["supplied"], ["decision_a1"])
    # Denied call: decision event only, no execute_tool span.
    _run_approval_case("denied_no_tool_span", ["denied"], ["supplied"], ["decision_d1"])
    # Approved call whose scripted model passes an explicit
    # tool_call_id=None. Pydantic-ai never passes None itself — a call
    # built without the argument gets a framework-generated id instead
    # (the "generated" cases below) — so this single-call case is an
    # instrumentation-robustness edge case: the runtime identity is
    # genuinely None, nothing is exported, and the decision id on the
    # tool span is the only join.
    _run_approval_case("approved_explicit_none_call_id", ["approved"], ["absent"], ["decision_a2"])
    # Two parallel calls to the same tool: one approved whose id the
    # framework generated (the model supplied none) and one denied with
    # a model-supplied id. The generated id exists at runtime and keys
    # the decision mapping, but the instrumentation does not export it,
    # so the approved span's only exported join is its decision id.
    _run_approval_case(
        "parallel_same_tool_mixed_ids",
        ["approved", "denied"],
        ["generated", "supplied"],
        ["decision_p1", "decision_p2"],
    )
    # A denied call in a parallel batch whose id the framework
    # generated: the denial is recorded on its decision event (with no
    # exported call id) and the call produces no span, while the
    # model-supplied call is approved and executes with its id exported.
    _run_approval_case(
        "parallel_generated_denied_supplied_approved",
        ["denied", "approved"],
        ["generated", "supplied"],
        ["decision_p3", "decision_p4"],
    )
    # Distinct calls with identical arguments, decided independently. The
    # decision-to-call mapping is by the deferred call's own identity, never
    # by argument values, so neither call may inherit the other's decision:
    # the executed spans below must carry exactly their own decision ids,
    # and the denied calls must produce no span at all.
    _run_approval_case(
        "identical_args_approved_then_denied",
        ["approved", "denied"],
        ["supplied", "supplied"],
        ["decision_s1", "decision_s2"],
        locations=["Same City", "Same City"],
    )
    _run_approval_case(
        "identical_args_denied_then_approved",
        ["denied", "approved"],
        ["supplied", "supplied"],
        ["decision_s3", "decision_s4"],
        locations=["Same City", "Same City"],
    )
    _run_approval_case(
        "identical_args_both_approved_distinct_decisions",
        ["approved", "approved"],
        ["supplied", "supplied"],
        ["decision_s5", "decision_s6"],
        locations=["Same City", "Same City"],
    )
    _run_approval_case(
        "identical_args_both_denied",
        ["denied", "denied"],
        ["supplied", "supplied"],
        ["decision_s7", "decision_s8"],
        locations=["Same City", "Same City"],
    )
    # Identical arguments with mixed id origin: the approved call's id
    # was generated by the framework and is withheld from telemetry; the
    # denied call carries a model-supplied id. The executed call's
    # withheld runtime id must still select its own decision.
    _run_approval_case(
        "identical_args_approved_without_id_denied_with_id",
        ["approved", "denied"],
        ["generated", "supplied"],
        ["decision_s9", "decision_s10"],
        locations=["Same City", "Same City"],
    )
    # Identical arguments, both ids framework-generated, split decision:
    # the distinct generated runtime ids keep the two calls apart, only
    # the approved one executes, and neither the event nor the span
    # exports a call id — the decision ids are the only exported join.
    _run_approval_case(
        "identical_args_generated_ids_split_decision",
        ["approved", "denied"],
        ["generated", "generated"],
        ["decision_s11", "decision_s12"],
        locations=["Same City", "Same City"],
    )
    # Retry of the same request after a fresh evaluation: two decision
    # evaluations, each dispatch carrying its own decision's id.
    _run_fresh_evaluation_case()
    # Retry relying on the same authorization: one decision evaluation, the
    # call dispatched twice, both execute_tool spans carrying the same id.
    _run_repeated_dispatch_case()
    # Async approval that completes after the agent span has ended.
    _run_approval_case(
        "async_after_agent_span", ["approved"], ["supplied"], ["decision_async"], decide_after_span_end=True
    )
    # Approved decision with no subsequent execution: event only.
    _run_approval_case("approved_no_execution", ["approved"], ["supplied"], ["decision_a3"], resume=False)


def main():
    print("=== Reference Implementation: Pydantic AI Reference Implementation ===")

    tp, lp, mp = setup_otel()
    # NO logfire.configure() or Agent.instrument_all() - reference implementation only

    run_tool_call()
    run_authorization_decisions()

    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()
