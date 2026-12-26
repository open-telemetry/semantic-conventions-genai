"""Reference implementation for OpenAI Realtime (voice-native) inference.

Exercises a realtime speech-to-speech session against the mock realtime WebSocket
server. The session emits ``gen_ai.client.realtime_session.started`` /
``gen_ai.client.realtime_session.ended`` events (a realtime session is long-lived and
mostly idle, so it is not modeled as a span) and ``gen_ai.realtime_session.id`` (the
OpenAI realtime session id) correlates everything within it.

All events are handled by a single continuous dispatch loop (see
``_RealtimeDriver``) that keeps independent user-speech and generation state, so
interleaved events are handled as they arrive rather than following a fixed
speech-then-generation sequence. Three turns run inside the one session:

1. A simple voice turn. The user's utterance is captured as a
   ``gen_ai.user_speech.internal`` span bounded by OpenAI Realtime's server
   voice-activity events -- the span starts at ``input_audio_buffer.speech_started``
   and ends at ``speech_stopped`` -- and the model response is a
   ``realtime_inference`` span carrying the audio-modality messages and audio
   token usage.
2. An interrupted (barge-in) turn. While the model is still streaming its
   response, the server detects new user speech (``input_audio_buffer.speech_started``
   arrives mid-response) and cancels the generation. Because speech and
   generation state are tracked independently, the barge-in opens its own
   ``user_speech`` span even though a generation span is still open; the
   cancelled generation ends with ``gen_ai.response.finish_reasons`` set to the
   provider-reported ``turn_detected`` reason, and the barge-in utterance is then
   answered by a follow-up generation.
3. A tool-calling turn where OpenAI Realtime reports the function call as the
   end of one generation. The application sends the tool result, then a second
   ``realtime_inference`` span records the answer. The model's request is a
   ``tool_call`` output part on the first generation, and the application's
   result is a ``tool_call_response`` input part on the answer generation.
   Application tool execution does not produce an ``execute_tool`` span.

Turn-level containers (a full user-and-model exchange) are intentionally out of
scope: turn boundaries cannot be detected reliably across providers.
"""

import base64
import itertools
import json
import os
import time
from collections import deque
from contextlib import suppress
from pathlib import Path
from tempfile import mkdtemp
from unittest.mock import patch

from opentelemetry._logs import SeverityNumber
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, Status, StatusCode
from reference_shared import (
    flush_and_shutdown,
    mock_server_host_port,
    reference_event_logger,
    reference_meter,
    reference_tracer,
    setup_otel,
)
from websockets.exceptions import ConnectionClosedError

MOCK_BASE_URL = os.environ["MOCK_LLM_URL"] + "/v1"
_UPLOAD_DIR = Path(mkdtemp())
_upload_counter = itertools.count(1)

_reference_tracer = reference_tracer()
_reference_meter = reference_meter()

_duration = _reference_meter.create_histogram(
    "gen_ai.client.realtime_inference.duration",
    unit="s",
    description="GenAI client realtime inference operation duration.",
    explicit_bucket_boundaries_advisory=[0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60],
)
_input_tokens = _reference_meter.create_counter(
    "gen_ai.client.realtime_inference.usage.input_tokens",
    unit="{token}",
    description="The number of input (prompt) tokens used, including cached tokens.",
)
_output_tokens = _reference_meter.create_counter(
    "gen_ai.client.realtime_inference.usage.output_tokens",
    unit="{token}",
    description="The number of output (completion) tokens used, including reasoning tokens.",
)
_cache_read_input_tokens = _reference_meter.create_counter(
    "gen_ai.client.realtime_inference.usage.cache_read.input_tokens",
    unit="{token}",
    description="The number of input tokens served from a provider-managed cache.",
)


def _upload_json(name: str, payload: object) -> str:
    path = _UPLOAD_DIR / f"{next(_upload_counter):03d}_{name}"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path.as_uri()


# Tiny base64 stand-in for the PCM16 audio the user "speaks". The mock does not
# decode it; it only needs to be a valid base64 audio payload.
INPUT_AUDIO_B64 = "bW9jay11c2VyLWF1ZGlv"
BARGE_IN_AUDIO_B64 = "bW9jay1iYXJnZS1pbi1hdWRpbw=="


def _realtime_ws_url(http_base_url):
    """Derive the realtime WebSocket base URL from the HTTP mock base URL.

    The mock serves the realtime WebSocket on the next port up from its HTTP
    endpoint (see the mock server), so ``http://host:8080/v1`` maps to
    ``ws://host:8081/v1``.
    """
    host, port = mock_server_host_port(http_base_url)
    return f"ws://{host}:{port + 1}/v1"


def _user_audio_message(audio):
    """The user's spoken input as an audio-modality input message."""
    return [
        {
            "role": "user",
            "parts": [
                {
                    "type": "blob",
                    "modality": "audio",
                    "mime_type": "audio/pcm",
                    "content": audio,
                }
            ],
        }
    ]


def _output_type(output_modalities):
    """Map the effective SDK session output configuration to the convention."""
    modalities = {str(modality).lower() for modality in output_modalities or []}
    if "audio" in modalities:
        return "speech"
    if "text" in modalities:
        return "text"
    return None


def _live_attributes(provider, request_model, session_id, host, port, operation, output_type=None):
    """Common attributes shared by the user_speech and realtime_inference spans."""
    attributes = {
        "gen_ai.operation.name": operation,
        "gen_ai.provider.name": provider,
        "gen_ai.request.model": request_model,
    }
    if output_type:
        attributes["gen_ai.output.type"] = output_type
    if session_id:
        attributes["gen_ai.realtime_session.id"] = session_id
    if host:
        attributes["server.address"] = host
    if port is not None:
        attributes["server.port"] = port
    return attributes


_WEATHER_TOOL = {
    "type": "function",
    "name": "get_weather",
    "description": "Get the current weather for a location.",
    "parameters": {
        "type": "object",
        "properties": {"location": {"type": "string"}},
        "required": ["location"],
    },
}


class _RealtimeDriver:
    """Continuous, event-driven dispatch for one realtime session.

    A single loop consumes provider events and keeps independent user-speech and
    generation state, so events that interleave -- most importantly a user
    barge-in (``input_audio_buffer.speech_started``) while a response is still
    streaming -- are handled as they arrive instead of being forced into a fixed
    speech-then-generation order. This mirrors how generic instrumentation
    observing the realtime event stream keys spans off the events themselves.

    The scenario only chooses *when the user speaks* and *what the mock should do*
    for each utterance (a normal answer, an interrupted answer, or a tool call);
    every span boundary is driven by the received events, not by the call order.
    """

    def __init__(
        self,
        conn,
        provider,
        request_model,
        response_model,
        session_id,
        host,
        port,
        output_type,
        session_tools,
        session_instructions=None,
    ):
        self.conn = conn
        self.provider = provider
        self.request_model = request_model
        self.response_model = response_model
        self.session_id = session_id
        self.host = host
        self.port = port
        self.output_type = output_type
        self.session_tools = [tool.model_dump(exclude_none=True) for tool in session_tools or []]
        self.session_instructions = session_instructions
        # The session id is left out because it is different for every session.
        self._metric_attributes = {
            **_live_attributes(provider, request_model, None, host, port, "realtime_inference"),
            "gen_ai.response.model": response_model,
        }
        # What the mock should do for each committed user utterance, in order:
        # a normal answer, an interrupted answer, the interrupted turn's follow-up
        # answer, then a tool call.
        self._behaviors = deque(["complete", "interrupted", "complete", "function_call"])
        # User turns still to be started after a spoken answer completes.
        self._turns_remaining = 2
        self._speech_span = None
        self._gen = None
        self._function_call = None
        self._pending_user_inputs = deque()
        self._done = False

    def run(self):
        # The user speaks first; every span boundary after this is driven by the
        # received events.
        self._send_user_audio(INPUT_AUDIO_B64)
        try:
            for event in self.conn:
                self._dispatch(event)
                if self._done:
                    break
        except Exception as error:
            self._end_active_spans(error)
            raise

    def _end_active_spans(self, error):
        error_type = type(error).__qualname__
        failure_time = time.time_ns()
        generation = self._gen or {}
        generation_span = generation.get("span")
        generation_end = generation.get("end_time", failure_time)
        for span, end_time in ((self._speech_span, failure_time), (generation_span, generation_end)):
            if span is not None:
                span.set_attribute("error.type", error_type)
                span.set_status(Status(StatusCode.ERROR, str(error)))
                span.end(end_time=end_time)
        if generation_span is not None:
            _duration.record(
                (generation_end - generation["start_time"]) / 1e9, {**self._metric_attributes, "error.type": error_type}
            )
        self._speech_span = None
        self._gen = None

    def _send_user_audio(self, audio):
        # Streaming audio makes the server emit its own voice-activity events;
        # there is no manual commit in server-VAD mode.
        self._pending_user_inputs.append(_user_audio_message(audio))
        self.conn.send({"type": "input_audio_buffer.append", "audio": audio})

    def _dispatch(self, event):
        handler = {
            "input_audio_buffer.speech_started": self._on_speech_started,
            "input_audio_buffer.speech_stopped": self._on_speech_stopped,
            "input_audio_buffer.committed": self._on_committed,
            "response.created": self._on_response_created,
            "response.output_audio_transcript.delta": self._on_transcript_delta,
            "response.output_audio.delta": self._on_audio_delta,
            "response.output_audio_transcript.done": self._on_transcript_done,
            "response.output_item.done": self._on_output_item_done,
            "response.done": self._on_response_done,
        }.get(event.type)
        if handler is not None:
            handler(event)

    def _on_speech_started(self, event):
        attributes = {
            "gen_ai.operation.name": "user_speech",
            "gen_ai.provider.name": self.provider,
        }
        if self.session_id:
            attributes["gen_ai.realtime_session.id"] = self.session_id
        # A speech_started received while a generation is still open is a
        # barge-in; the new utterance and the in-flight generation are tracked
        # independently.
        self._speech_span = _reference_tracer.start_span("user_speech", attributes=attributes)

    def _on_speech_stopped(self, event):
        self._speech_span.end()
        self._speech_span = None

    def _on_committed(self, event):
        # The user finished an utterance; ask the model to respond to it.
        behavior = self._behaviors.popleft()
        # The tool-call turn inherits the session tools; the spoken turns disable them.
        self._start_generation(
            behavior,
            self._pending_user_inputs.popleft(),
            tools=None if behavior == "function_call" else [],
        )

    def _start_generation(self, behavior, input_messages, *, tools):
        response = {"metadata": {"mock_behavior": behavior}}
        if tools is not None:
            response["tools"] = tools
        self._gen = {
            "span": None,
            "behavior": behavior,
            "tools": response.get("tools", self.session_tools),
            "barge_in_sent": False,
            "input_messages": input_messages,
            "response_id": None,
            "transcript_deltas": [],
            "audio_deltas": [],
            "final_transcript": None,
        }
        self.conn.response.create(response=response)

    def _on_response_created(self, event):
        attributes = _live_attributes(
            self.provider,
            self.request_model,
            self.session_id,
            self.host,
            self.port,
            "realtime_inference",
            output_type=self.output_type,
        )
        start_time = time.time_ns()
        span = _reference_tracer.start_span(
            f"realtime_inference {self.request_model}",
            kind=SpanKind.CLIENT,
            attributes=attributes,
            start_time=start_time,
        )
        response_id = event.response.id
        span.set_attribute("gen_ai.input.messages", self._gen["input_messages"])
        span.set_attribute(
            "gen_ai.input.messages_ref",
            _upload_json(f"{response_id}_input.messages.json", self._gen["input_messages"]),
        )
        if self.session_instructions:
            system_instructions = [{"type": "text", "content": self.session_instructions}]
            span.set_attribute("gen_ai.system_instructions", system_instructions)
            span.set_attribute(
                "gen_ai.system_instructions_ref",
                _upload_json(f"{response_id}_system_instructions.json", system_instructions),
            )
        span.set_attribute("gen_ai.tool.definitions", self._gen["tools"])
        if self._gen["tools"]:
            span.set_attribute(
                "gen_ai.tool.definitions_ref",
                _upload_json(f"{response_id}_tool.definitions.json", self._gen["tools"]),
            )
        span.set_attribute("gen_ai.response.model", self.response_model)
        self._gen["span"] = span
        self._gen["start_time"] = start_time
        self._gen["response_id"] = response_id

    def _on_transcript_delta(self, event):
        self._gen["transcript_deltas"].append(event.delta)
        if self._gen["behavior"] == "interrupted" and not self._gen["barge_in_sent"]:
            self._gen["barge_in_sent"] = True
            self._send_user_audio(BARGE_IN_AUDIO_B64)

    def _on_audio_delta(self, event):
        self._gen["audio_deltas"].append(base64.b64decode(event.delta))

    def _on_transcript_done(self, event):
        self._gen["final_transcript"] = event.transcript

    def _on_output_item_done(self, event):
        if getattr(event.item, "type", None) == "function_call":
            self._function_call = {
                "name": event.item.name,
                "call_id": event.item.call_id,
                "arguments": event.item.arguments,
            }

    def _on_response_done(self, event):
        self._gen["end_time"] = time.time_ns()
        span = self._gen["span"]
        if span is None:
            raise RuntimeError("Received response.done before response.created")
        if self._gen["response_id"]:
            span.set_attribute("gen_ai.response.id", self._gen["response_id"])
        if self._function_call is not None:
            self._finish_tool_call_generation(span, event.response.usage)
        else:
            self._finish_spoken_generation(
                span,
                event.response.status,
                event.response.status_details,
                event.response.usage,
            )

    def _finish_tool_call_generation(self, span, usage):
        function_call = self._function_call
        output_messages = [
            {
                "parts": [
                    {
                        "type": "tool_call",
                        "id": function_call["call_id"],
                        "name": function_call["name"],
                        "arguments": json.loads(function_call["arguments"]),
                    }
                ],
            }
        ]
        span.set_attribute("gen_ai.response.finish_reasons", ["tool_call"])
        span.set_attribute("gen_ai.output.messages", output_messages)
        span.set_attribute(
            "gen_ai.output.messages_ref",
            _upload_json(f"{self._gen['response_id']}_output.messages.json", output_messages),
        )
        self._end_generation(span, usage)
        self._function_call = None

        # The client runs the tool and returns the result; a follow-up generation
        # speaks the answer. The exchange is carried as message parts, not a span.
        result = _execute_tool(function_call)
        self.conn.send(
            {
                "type": "conversation.item.create",
                "item": {
                    "type": "function_call_output",
                    "call_id": function_call["call_id"],
                    "output": json.dumps(result),
                },
            }
        )
        self._start_generation("complete", _tool_result_message(function_call, result), tools=[])

    def _finish_spoken_generation(self, span, status, status_details, usage):
        gen = self._gen
        transcript = (
            gen["final_transcript"] if gen["final_transcript"] is not None else "".join(gen["transcript_deltas"])
        )
        output_audio = base64.b64encode(b"".join(gen["audio_deltas"])).decode()
        finish_reason = _finish_reason(status, status_details)
        output_messages = [
            {
                "role": "assistant",
                "parts": [
                    {"type": "blob", "modality": "audio", "mime_type": "audio/pcm", "content": output_audio},
                    {"type": "transcription", "content": transcript},
                ],
            }
        ]
        span.set_attribute("gen_ai.response.finish_reasons", [finish_reason])
        span.set_attribute("gen_ai.output.messages", output_messages)
        span.set_attribute(
            "gen_ai.output.messages_ref",
            _upload_json(f"{gen['response_id']}_output.messages.json", output_messages),
        )
        self._end_generation(span, usage)
        print(f"    -> {transcript[:60]}")

        # A cancelled generation is an interruption: the barge-in utterance is
        # still in flight and is answered when it commits, so no new turn starts
        # here. Only a normal completion advances to the next user turn.
        if status == "completed":
            if self._turns_remaining > 0:
                self._turns_remaining -= 1
                self._send_user_audio(INPUT_AUDIO_B64)
            else:
                self._done = True

    def _end_generation(self, span, usage):
        if usage:
            input_details = usage.input_token_details
            self._record_tokens(span, _input_tokens, "input_tokens", usage.input_tokens, input_details)
            self._record_tokens(span, _output_tokens, "output_tokens", usage.output_tokens, usage.output_token_details)
            if input_details and input_details.cached_tokens:
                self._record_tokens(
                    span,
                    _cache_read_input_tokens,
                    "cache_read.input_tokens",
                    input_details.cached_tokens,
                    input_details.cached_tokens_details,
                )
        end_time = self._gen["end_time"]
        span.end(end_time=end_time)
        _duration.record((end_time - self._gen["start_time"]) / 1e9, self._metric_attributes)
        self._gen = None

    def _record_tokens(self, span, counter, suffix, total, details):
        """Record a reported count on the span and, split by modality, on the counter."""
        span.set_attribute(f"gen_ai.usage.{suffix}", total)
        unknown = total
        for modality in ("text", "image", "audio"):
            count = getattr(details, f"{modality}_tokens", None)
            if count:
                span.set_attribute(f"gen_ai.usage.{modality}.{suffix}", count)
                counter.add(count, {**self._metric_attributes, "gen_ai.token.modality": modality})
                unknown -= count
        if unknown > 0:
            counter.add(unknown, {**self._metric_attributes, "gen_ai.token.modality": "unknown"})


# Realtime response ``status`` is a transport/lifecycle value; map it to a model
# stop reason for ``gen_ai.response.finish_reasons`` so emitted values match the
# semantic-convention definition rather than the raw protocol string.
_STATUS_TO_FINISH_REASON = {
    "completed": "stop",
    "incomplete": "length",
    "failed": "error",
}


def _finish_reason(status, status_details):
    if status == "cancelled":
        return getattr(status_details, "reason", None) or "error"
    return _STATUS_TO_FINISH_REASON.get(status, "error")


def _execute_tool(function_call):
    """Run the requested tool on the client and return its result.

    In the realtime APIs the application executes tool calls and sends the
    result back to the model, so this client-side work is not itself a model
    operation and is not wrapped in a span. The request and result are captured
    as message parts on the generations instead: a ``tool_call`` output part on
    the requesting generation and a ``tool_call_response`` input part on the
    answer generation.
    """
    arguments = json.loads(function_call["arguments"])
    return {"location": arguments.get("location"), "temperature_f": 72, "conditions": "sunny"}


def _tool_result_message(function_call, result):
    """The tool result as the input message for the answer generation."""
    return [
        {
            "parts": [
                {
                    "type": "tool_call_response",
                    "id": function_call["call_id"],
                    "response": result,
                }
            ],
        }
    ]


def _emit_session_ended(session_attributes, error):
    attributes = dict(session_attributes)
    severity = SeverityNumber.INFO
    if error is not None:
        attributes["error.type"] = type(error).__qualname__
        severity = SeverityNumber.WARN
    reference_event_logger().emit(
        event_name="gen_ai.client.realtime_session.ended",
        severity_number=severity,
        body="Realtime session ended",
        attributes=attributes,
    )


def _run_failed_realtime_session(client, provider, request_model, host, port):
    """Exercise an SDK failure while speech and generation spans are active."""
    session_attributes = {
        "gen_ai.provider.name": provider,
        "gen_ai.request.model": request_model,
    }
    if host:
        session_attributes["server.address"] = host
    if port is not None:
        session_attributes["server.port"] = port
    session_started = False
    session_error = None
    try:
        with client.realtime.connect(model=request_model) as conn:
            session_event = conn.recv()
            response_model = session_event.session.model or request_model
            session_id = session_event.session.id
            output_type = _output_type(session_event.session.output_modalities)
            if session_id:
                session_attributes["gen_ai.realtime_session.id"] = session_id
            reference_event_logger().emit(
                event_name="gen_ai.client.realtime_session.started",
                severity_number=SeverityNumber.INFO,
                body="Realtime session started",
                attributes=session_attributes,
            )
            session_started = True
            _RealtimeDriver(
                conn,
                provider,
                request_model,
                response_model,
                session_id,
                host,
                port,
                output_type,
                session_event.session.tools,
            ).run()
    except Exception as error:
        session_error = error
        raise
    finally:
        if session_started:
            _emit_session_ended(session_attributes, session_error)


def run_realtime_reference(client):
    """Scenario: two voice-native turns within a single realtime session."""
    print("  [realtime] voice-native inference (reference implementation)")
    request_model = "gpt-realtime"
    provider = "openai"
    host, http_port = mock_server_host_port(MOCK_BASE_URL)
    # The realtime inference runs over the WebSocket endpoint (health port + 1),
    # so server.port reflects the actual remote endpoint the requests reach.
    port = http_port + 1
    session_attributes = {
        "gen_ai.provider.name": provider,
        "gen_ai.request.model": request_model,
    }
    if host:
        session_attributes["server.address"] = host
    if port is not None:
        session_attributes["server.port"] = port
    session_started = False
    session_error = None
    try:
        with client.realtime.connect(model=request_model) as conn:
            session_event = conn.recv()  # session.created
            response_model = session_event.session.model or request_model
            session_id = session_event.session.id
            output_type = _output_type(session_event.session.output_modalities)

            if session_id:
                session_attributes["gen_ai.realtime_session.id"] = session_id
            reference_event_logger().emit(
                event_name="gen_ai.client.realtime_session.started",
                severity_number=SeverityNumber.INFO,
                body="Realtime session started",
                attributes=session_attributes,
            )
            session_started = True
            conn.session.update(
                session={
                    "type": "realtime",
                    "instructions": "You are a helpful voice assistant.",
                    "tools": [_WEATHER_TOOL],
                }
            )
            session_updated = conn.recv()
            if session_updated.type != "session.updated":
                raise RuntimeError(f"Expected session.updated, got {session_updated.type}")
            _RealtimeDriver(
                conn,
                provider,
                request_model,
                response_model,
                session_id,
                host,
                port,
                output_type,
                session_updated.session.tools,
                session_instructions=getattr(session_updated.session, "instructions", None),
            ).run()
    except Exception as error:
        session_error = error
        raise
    finally:
        if session_started:
            _emit_session_ended(session_attributes, session_error)

    with suppress(ConnectionClosedError):
        _run_failed_realtime_session(client, provider, request_model, host, port)


def main():
    print("=== Reference Implementation: OpenAI Realtime (voice-native) Reference Implementation ===")

    import openai

    metric_reader = InMemoryMetricReader()
    tp, lp, mp = setup_otel(metric_readers=(metric_reader,))
    span_exporter = InMemorySpanExporter()
    tp.add_span_processor(SimpleSpanProcessor(span_exporter))

    client = openai.OpenAI(
        base_url=MOCK_BASE_URL,
        websocket_base_url=_realtime_ws_url(MOCK_BASE_URL),
        api_key="mock-key",
    )
    with patch.object(_duration, "record", wraps=_duration.record) as durations:
        run_realtime_reference(client)

    generations = [
        span
        for span in span_exporter.get_finished_spans()
        if span.attributes["gen_ai.operation.name"] == "realtime_inference"
    ]
    metric_keys = (
        "gen_ai.operation.name",
        "gen_ai.provider.name",
        "gen_ai.request.model",
        "gen_ai.response.model",
        "server.address",
        "server.port",
        "error.type",
    )
    for span, measurement in zip(generations, durations.call_args_list, strict=True):
        duration, attributes = measurement.args
        assert duration == (span.end_time - span.start_time) / 1e9
        assert attributes == {key: span.attributes[key] for key in metric_keys if key in span.attributes}

    usage = "gen_ai.client.realtime_inference.usage."
    tokens = {
        (metric.name.removeprefix(usage), point.attributes.get("gen_ai.token.modality")): point.value
        for resource in metric_reader.get_metrics_data().resource_metrics
        for scope in resource.scope_metrics
        for metric in scope.metrics
        if metric.name.startswith(usage)
        for point in metric.data.data_points
    }
    # Five of the six generations report usage, including the interrupted one.
    assert tokens == {
        ("input_tokens", "text"): 5 * 17,
        ("input_tokens", "audio"): 5 * 25,
        ("output_tokens", "text"): 5 * 8,
        ("output_tokens", "audio"): 5 * 20,
        ("cache_read.input_tokens", "text"): 5 * 10,
    }

    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()
