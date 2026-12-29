import importlib.util
import sys
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType, SimpleNamespace

SCENARIO_PATH = Path(__file__).resolve().parents[1] / "scenarios" / "google-genai" / "scenario.py"


class _FakeSpan:
    def __init__(self, name, span_id, kind=None, attributes=None, links=None):
        self.name = name
        self.span_id = span_id
        self.kind = kind
        self.attributes = dict(attributes or {})
        self.links = list(links or [])
        self.status = None

    def set_attribute(self, key, value):
        self.attributes[key] = value

    def set_status(self, status):
        self.status = status

    def record_exception(self, exc):
        self.exception = exc

    def get_span_context(self):
        return SimpleNamespace(span_id=self.span_id, is_valid=True)


def _load_google_genai_scenario(monkeypatch):
    spans = []
    events = []
    next_span_id = [1]

    class FakeTracer:
        @contextmanager
        def start_as_current_span(self, name, kind=None, attributes=None, links=None, record_exception=True):
            span = _FakeSpan(name, next_span_id[0], kind=kind, attributes=attributes, links=links)
            next_span_id[0] += 1
            spans.append(span)
            yield span

    class FakeInstrument:
        def record(self, value, attributes=None):
            pass

        def add(self, value, attributes=None):
            pass

    class FakeMeter:
        def create_histogram(self, *args, **kwargs):
            return FakeInstrument()

        def create_counter(self, *args, **kwargs):
            return FakeInstrument()

    class FakeEventLogger:
        def emit(self, event_name, body, attributes):
            events.append({"event_name": event_name, "body": body, "attributes": attributes})

    class FakeLink:
        def __init__(self, context, attributes=None):
            self.context = context
            self.attributes = dict(attributes or {})

    otel_mod = ModuleType("opentelemetry")
    otel_logs_mod = ModuleType("opentelemetry._logs")
    otel_logs_mod.SeverityNumber = SimpleNamespace(INFO=9)
    otel_trace_mod = ModuleType("opentelemetry.trace")
    otel_trace_mod.Link = FakeLink
    otel_trace_mod.SpanKind = SimpleNamespace(CLIENT="CLIENT")
    otel_trace_mod.StatusCode = SimpleNamespace(ERROR="ERROR")
    ref_shared_mod = ModuleType("reference_shared")
    ref_shared_mod.flush_and_shutdown = lambda: None
    ref_shared_mod.reference_event_logger = lambda: FakeEventLogger()
    ref_shared_mod.reference_meter = lambda: FakeMeter()
    ref_shared_mod.reference_tracer = lambda: FakeTracer()
    ref_shared_mod.setup_otel = lambda *args, **kwargs: None

    monkeypatch.setenv("MOCK_LLM_URL", "http://localhost:8080")
    monkeypatch.setitem(sys.modules, "opentelemetry", otel_mod)
    monkeypatch.setitem(sys.modules, "opentelemetry._logs", otel_logs_mod)
    monkeypatch.setitem(sys.modules, "opentelemetry.trace", otel_trace_mod)
    monkeypatch.setitem(sys.modules, "reference_shared", ref_shared_mod)

    spec = importlib.util.spec_from_file_location("google_genai_scenario_under_test", SCENARIO_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, spans, events


def _install_fake_google_genai(monkeypatch, responses):
    class FakeResponse:
        def __init__(self, response_id, parts, prompt_tokens, candidate_tokens, text=None):
            self.response_id = response_id
            self.model_version = "gemini-2.0-flash-001"
            self.text = text
            self.candidates = [
                SimpleNamespace(
                    finish_reason="STOP",
                    content=SimpleNamespace(role="model", parts=list(parts)),
                )
            ]
            self.usage_metadata = SimpleNamespace(
                prompt_token_count=prompt_tokens,
                candidates_token_count=candidate_tokens,
            )

        def model_copy(self, deep=False):
            return FakeResponse(
                self.response_id,
                list(self.candidates[0].content.parts),
                self.usage_metadata.prompt_token_count,
                self.usage_metadata.candidates_token_count,
                text=self.text,
            )

    turn = [0]

    class FakeModels:
        def _generate_content_with_continuation(self, *, model, contents, config=None):
            resp = responses[turn[0]]
            turn[0] += 1
            return resp

    def fake_get_function_response_parts(response, function_map):
        out = []
        for part in response.candidates[0].content.parts:
            call = part.function_call
            result = function_map[call.name](**dict(call.args))
            out.append(
                SimpleNamespace(
                    function_response=SimpleNamespace(
                        id=call.id,
                        name=call.name,
                        response={"result": result},
                    )
                )
            )
        return out

    google_mod = ModuleType("google")
    genai_mod = ModuleType("google.genai")
    extra_utils_mod = ModuleType("google.genai._extra_utils")
    extra_utils_mod.get_function_response_parts = fake_get_function_response_parts
    models_mod = ModuleType("google.genai.models")
    models_mod.Models = FakeModels
    genai_mod._extra_utils = extra_utils_mod
    genai_mod.models = models_mod
    google_mod.genai = genai_mod

    monkeypatch.setitem(sys.modules, "google", google_mod)
    monkeypatch.setitem(sys.modules, "google.genai", genai_mod)
    monkeypatch.setitem(sys.modules, "google.genai._extra_utils", extra_utils_mod)
    monkeypatch.setitem(sys.modules, "google.genai.models", models_mod)
    return FakeModels, extra_utils_mod, FakeResponse


def test_tool_call_events_emit_request_history_and_multiple_tool_calls(monkeypatch):
    scenario, spans, events = _load_google_genai_scenario(monkeypatch)
    responses = []
    FakeModels, extra_utils, FakeResponse = _install_fake_google_genai(monkeypatch, responses)

    call_seattle = SimpleNamespace(
        function_call=SimpleNamespace(id="call-1", name="get_weather", args={"location": "Seattle"})
    )
    call_boston = SimpleNamespace(
        function_call=SimpleNamespace(id="call-2", name="get_weather", args={"location": "Boston"})
    )
    call_denver = SimpleNamespace(
        function_call=SimpleNamespace(id="call-3", name="get_weather", args={"location": "Denver"})
    )

    resp1 = FakeResponse("resp-1", [call_seattle, call_boston], prompt_tokens=10, candidate_tokens=2)
    resp2 = FakeResponse("resp-2", [call_denver], prompt_tokens=20, candidate_tokens=2)
    resp3 = FakeResponse(
        "resp-3", [SimpleNamespace(text="All clear.")], prompt_tokens=30, candidate_tokens=2, text="All clear."
    )
    responses.extend([resp1, resp2, resp3])

    def get_weather(location: str) -> str:
        """Get the current weather."""
        return f"Sunny in {location}"

    function_map = {"get_weather": get_weather}

    def emit_event(model, contents, resp, usage):
        scenario._emit_inference_event(
            model,
            scenario._serialize_contents(contents),
            scenario._serialize_output_messages(resp),
            resp,
            usage,
        )

    history = [SimpleNamespace(role="user", parts=[SimpleNamespace(text="Weather in Seattle, Boston, Denver?")])]
    models = FakeModels()

    with scenario._patch_automatic_function_calling(emit_event=emit_event):
        r1 = models._generate_content_with_continuation(model="gemini-2.0-flash", contents=history)
        tool_parts_1 = extra_utils.get_function_response_parts(r1, function_map)
        history.append(r1.candidates[0].content)
        history.append(SimpleNamespace(role="user", parts=tool_parts_1))

        r2 = models._generate_content_with_continuation(model="gemini-2.0-flash", contents=history)
        tool_parts_2 = extra_utils.get_function_response_parts(r2, function_map)
        history.append(r2.candidates[0].content)
        history.append(SimpleNamespace(role="user", parts=tool_parts_2))

        models._generate_content_with_continuation(model="gemini-2.0-flash", contents=history)

    assert len(events) == 3
    assert [len(e["attributes"]["gen_ai.input.messages"]) for e in events] == [1, 3, 5]

    # First generation event includes both tool calls from the same response.
    first_output_parts = events[0]["attributes"]["gen_ai.output.messages"][0]["parts"]
    assert first_output_parts == [
        {"type": "tool_call", "id": "call-1", "name": "get_weather", "arguments": {"location": "Seattle"}},
        {"type": "tool_call", "id": "call-2", "name": "get_weather", "arguments": {"location": "Boston"}},
    ]

    # Second generation input history includes the model's two tool calls and their two responses.
    second_inputs = events[1]["attributes"]["gen_ai.input.messages"]
    assert second_inputs[1]["role"] == "model"
    assert len(second_inputs[1]["parts"]) == 2
    assert second_inputs[2]["role"] == "user"
    assert second_inputs[2]["parts"] == [
        {"type": "tool_call_response", "id": "call-1", "response": {"result": "Sunny in Seattle"}},
        {"type": "tool_call_response", "id": "call-2", "response": {"result": "Sunny in Boston"}},
    ]

    # Both tool spans from the first response link back to the first generation span.
    gen_spans = [s for s in spans if s.name.startswith("generate_content ")]
    tool_spans = [s for s in spans if s.name.startswith("execute_tool ")]
    assert len(gen_spans) == 3
    assert len(tool_spans) == 3
    assert tool_spans[0].links[0].context.span_id == gen_spans[0].span_id
    assert tool_spans[1].links[0].context.span_id == gen_spans[0].span_id
    assert tool_spans[2].links[0].context.span_id == gen_spans[1].span_id
    assert all(s.links[0].attributes == {"gen_ai.attribution.link_type": "CAUSED_BY_GENERATION"} for s in tool_spans)
