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
import json
import os
from collections import deque
from contextlib import suppress

from opentelemetry._logs import SeverityNumber
from opentelemetry.trace import SpanKind, Status, StatusCode
from reference_shared import (
    flush_and_shutdown,
    mock_server_host_port,
    reference_event_logger,
    reference_tracer,
    setup_otel,
)
from websockets.exceptions import ConnectionClosedError

MOCK_BASE_URL = os.environ["MOCK_LLM_URL"] + "/v1"

_reference_tracer = reference_tracer()

# Tiny base64 stand-ins for the PCM16 audio the user "speaks". The mock does not
# decode them; they only need to be valid base64 audio payloads.
INPUT_AUDIO_B64 = "bW9jay11c2VyLWF1ZGlvAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
BARGE_IN_AUDIO_B64 = "bW9jay1iYXJnZS1pbi1hdWRpbwAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
UNATTRIBUTED_AUDIO_B64 = "bm8tdmFkAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
OVERSIZED_INPUT_AUDIO_B64 = base64.b64encode(b"x" * 192).decode()
# Realtime PCM16 mono at 24 kHz: 48 bytes per millisecond.
PCM_BYTES_PER_MS = 48
ATTRIBUTED_AUDIO_B64 = base64.b64encode(b"P" * 48 + b"S" * 48 + b"T" * 48).decode()
MANUAL_AUDIO_B64 = base64.b64encode(b"M" * 48).decode()
MAX_CAPTURED_INPUT_AUDIO_BYTES = 144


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
        self, conn, provider, request_model, response_model, session_id, host, port, output_type, session_tools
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
        # What the mock should do for each committed user utterance, in order:
        # an attributed answer, an interrupted answer, the interrupted turn's
        # follow-up answer, an oversized capture, a turn with no reliable
        # boundaries, then a tool call.
        self._behaviors = deque(
            ["attributed", "interrupted", "complete", "oversized", "unattributed", "manual", "function_call"]
        )
        self._new_turn_audio = deque(
            [
                ATTRIBUTED_AUDIO_B64,
                INPUT_AUDIO_B64,
                OVERSIZED_INPUT_AUDIO_B64,
                UNATTRIBUTED_AUDIO_B64,
                MANUAL_AUDIO_B64,
                INPUT_AUDIO_B64,
            ]
        )
        self._speech_span = None
        self._gen = None
        self._function_call = None
        self._pending_audio_captures = deque()
        self._done = False
        self._manual_mode = False
        self._audio_offset = 0

    def run(self):
        # The user speaks first; every span boundary after this is driven by the
        # received events.
        self._send_user_audio(self._new_turn_audio.popleft())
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
        generation_span = self._gen["span"] if self._gen is not None else None
        for span in (self._speech_span, generation_span):
            if span is not None:
                span.set_attribute("error.type", error_type)
                span.set_status(Status(StatusCode.ERROR, str(error)))
                span.end()
        self._speech_span = None
        self._gen = None

    def _send_user_audio(self, audio):
        manual = audio == MANUAL_AUDIO_B64
        if manual != self._manual_mode:
            detection = None if manual else {"type": "server_vad", "create_response": False}
            self.conn.session.update(session={"type": "realtime", "audio": {"input": {"turn_detection": detection}}})
            self._manual_mode = manual
        audio_bytes = base64.b64decode(audio)
        self._pending_audio_captures.append(
            {
                "audio": audio_bytes if len(audio_bytes) <= MAX_CAPTURED_INPUT_AUDIO_BYTES else None,
                "offset": self._audio_offset,
                "manual": manual,
                "start": None,
                "end": None,
            }
        )
        self._audio_offset += len(audio_bytes)
        self.conn.send({"type": "input_audio_buffer.append", "audio": audio})
        if manual:
            self.conn.send({"type": "input_audio_buffer.commit"})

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
        if self._pending_audio_captures:
            self._pending_audio_captures[0]["start"] = (event.item_id, event.audio_start_ms)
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
        if self._pending_audio_captures:
            self._pending_audio_captures[0]["end"] = (event.item_id, event.audio_end_ms)
        self._speech_span.end()
        self._speech_span = None

    def _on_committed(self, event):
        # The user finished an utterance; ask the model to respond to it.
        behavior = self._behaviors.popleft()
        capture = self._pending_audio_captures.popleft()
        item_id = event.item_id
        audio = capture["audio"]
        captured = None
        if audio is not None and item_id:
            if capture["manual"]:
                captured = audio
            elif capture["start"] and capture["end"]:
                start_id, start_ms = capture["start"]
                end_id, end_ms = capture["end"]
                first = start_ms * PCM_BYTES_PER_MS - capture["offset"]
                last = end_ms * PCM_BYTES_PER_MS - capture["offset"]
                if start_id == end_id == item_id and 0 <= first < last <= len(audio):
                    captured = audio[first:last]
        input_messages = _user_audio_message(base64.b64encode(captured).decode()) if captured else None
        # The tool-call turn inherits the session tools; the spoken turns disable them.
        self._start_generation(
            behavior,
            input_messages,
            tools=None if behavior == "function_call" else [],
            item_id=item_id if capture["manual"] else None,
        )

    def _start_generation(self, behavior, input_messages, *, tools, item_id=None):
        response = {"metadata": {"mock_behavior": behavior}}
        if item_id is not None:
            response["input"] = [{"type": "item_reference", "id": item_id}]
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
        span = _reference_tracer.start_span(
            f"realtime_inference {self.request_model}", kind=SpanKind.CLIENT, attributes=attributes
        )
        if self._gen["input_messages"] is not None:
            span.set_attribute("gen_ai.input.messages", self._gen["input_messages"])
        span.set_attribute("gen_ai.tool.definitions", self._gen["tools"])
        span.set_attribute("gen_ai.response.model", self.response_model)
        self._gen["span"] = span
        self._gen["response_id"] = event.response.id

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
        self._set_usage(span, usage)
        span.end()
        self._gen = None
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
        self._set_usage(span, usage)
        span.end()
        self._gen = None
        print(f"    -> {transcript[:60]}")

        # A cancelled generation is an interruption: the barge-in utterance is
        # still in flight and is answered when it commits, so no new turn starts
        # here. Only a normal completion advances to the next user turn.
        if status == "completed":
            if self._new_turn_audio:
                self._send_user_audio(self._new_turn_audio.popleft())
            else:
                self._done = True

    @staticmethod
    def _set_usage(span, usage):
        if not usage:
            return
        span.set_attribute("gen_ai.usage.input_tokens", usage.input_tokens)
        span.set_attribute("gen_ai.usage.output_tokens", usage.output_tokens)
        if usage.input_token_details and usage.input_token_details.audio_tokens is not None:
            span.set_attribute("gen_ai.usage.audio.input_tokens", usage.input_token_details.audio_tokens)
        if usage.output_token_details and usage.output_token_details.audio_tokens is not None:
            span.set_attribute("gen_ai.usage.audio.output_tokens", usage.output_token_details.audio_tokens)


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
            conn.session.update(session={"type": "realtime", "tools": [_WEATHER_TOOL]})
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

    tp, lp, mp = setup_otel()

    client = openai.OpenAI(
        base_url=MOCK_BASE_URL,
        websocket_base_url=_realtime_ws_url(MOCK_BASE_URL),
        api_key="mock-key",
    )
    run_realtime_reference(client)

    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()
