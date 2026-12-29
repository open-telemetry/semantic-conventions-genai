"""Self-contained mock server for the Gemini Live reference scenario.

The conformance runner starts this via ``conformance.yaml``'s ``server.run``,
telling it which port to listen on through ``${PORT}`` and probing
``http://127.0.0.1:${PORT}/health`` before it runs the scenario. The
``google-genai`` live client always upgrades the WebSocket scheme to ``wss``
(TLS), while the runner's health probe is plain HTTP, so this process serves two
things on two ports:

- a plain-HTTP ``/health`` endpoint on ``${PORT}`` for the runner probe, and
- the Gemini Live ``BidiGenerateContent`` protocol over a secure WebSocket on
  ``${PORT} + 1``.

The scenario derives the WebSocket URL as the health port plus one (see
``scenario.py``), so the two stay in lock-step.

The WebSocket half speaks a deterministic subset of the Gemini Live
``BidiGenerateContent`` protocol against the real ``google-genai`` live client
(``client.aio.live.connect``). It runs as a standalone ``websockets`` asyncio
server (not Flask) because the client uses the ``websockets`` library over its
own bidi framing. The client always upgrades the connection to ``wss`` (TLS)
regardless of the configured base URL, so this server terminates TLS using an
ephemeral self-signed certificate generated in memory at startup. The scenario
connects with an unverified SSL context, so the certificate's contents and
hostname are irrelevant, and nothing needs to be checked into the repository.

Server -> client turn sequence for one voice response:

1. ``voiceActivity`` signals report ``ACTIVITY_START`` and ``ACTIVITY_END`` for
   the user's speech.
2. ``{"serverContent": {"outputTranscription": {"text": ...}}}`` deltas -- the
   spoken audio transcript, streamed incrementally.
3. ``{"serverContent": {"modelTurn": {"parts": [{"inlineData": ...}]}}}`` -- the
   generated audio (PCM) for the turn.
4. ``{"serverContent": {"generationComplete": true}}``.
5. ``{"serverContent": {"turnComplete": true}, "usageMetadata": {...}}`` -- ends
   the turn and reports token usage with an ``AUDIO`` / ``TEXT`` modality
   breakdown for both prompt and response.

The first ``audioStreamEnd`` drives a simple spoken turn. The second simulates
barge-in by emitting partial output followed by ``interrupted`` and
``turnComplete`` without ``generationComplete``. Its ``ACTIVITY_END`` follows
``turnComplete`` so the SDK delivers it through the next receive iterator. A
subsequent ``audioStreamEnd`` drives a tool-calling turn: the server emits a
``toolCall`` (and nothing else) so the client runs the tool and replies with a
``toolResponse``; the server then produces the spoken answer as a new
generation, matching Gemini Live 2.5.

"""

import argparse
import asyncio
import itertools
import json
import os
import ssl
import tempfile
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import websockets

_connection_counter = itertools.count(1)

# Deterministic base64 stand-in for the PCM audio the model "speaks". The client
# decodes it to bytes; the scenario re-encodes it for the output message.
OUTPUT_AUDIO_B64 = "bW9jay1nZW1pbmktYXVkaW8="

TRANSCRIPT_DELTAS = ["It is ", "sunny and ", "about 72 degrees ", "in Seattle."]
INPUT_TRANSCRIPT_DELTAS = ["What is the ", "weather in Seattle?"]

# The tool the model asks the client to run on the tool-calling turn.
FUNCTION_CALL = {"id": "fc_mock_gemini_001", "name": "get_weather", "args": {"location": "Seattle"}}

# Penalty values passed via the deprecated LiveConnectConfig.generation_config
# path in scenario.py; google-genai forwards them under setup.generationConfig
# using their snake_case field names.
EXPECTED_SETUP_PENALTIES = {
    "frequency_penalty": 0.2,
    "presence_penalty": 0.3,
}


async def _send(ws, obj):
    await ws.send(json.dumps(obj))


def _usage():
    """Live usage with an AUDIO/TEXT modality breakdown for a voice turn."""
    return {
        "promptTokenCount": 42,
        "responseTokenCount": 28,
        "thoughtsTokenCount": 6,
        "totalTokenCount": 76,
        "promptTokensDetails": [
            {"modality": "AUDIO", "tokenCount": 25},
            {"modality": "TEXT", "tokenCount": 17},
        ],
        "responseTokensDetails": [
            {"modality": "AUDIO", "tokenCount": 20},
            {"modality": "TEXT", "tokenCount": 8},
        ],
    }


async def _run_turn(ws):
    for delta in TRANSCRIPT_DELTAS:
        await _send(ws, {"serverContent": {"outputTranscription": {"text": delta}}})
    await _send(
        ws,
        {
            "serverContent": {
                "modelTurn": {
                    "role": "model",
                    "parts": [{"inlineData": {"mimeType": "audio/pcm", "data": OUTPUT_AUDIO_B64}}],
                }
            }
        },
    )
    await _send(ws, {"serverContent": {"generationComplete": True}})
    await _send(ws, {"serverContent": {"turnComplete": True}, "usageMetadata": _usage()})


async def _send_partial_output(ws):
    """Begin model output without completing the generation."""
    await _send(ws, {"serverContent": {"outputTranscription": {"text": "It is "}}})
    await _send(
        ws,
        {
            "serverContent": {
                "modelTurn": {
                    "role": "model",
                    "parts": [{"inlineData": {"mimeType": "audio/pcm", "data": OUTPUT_AUDIO_B64}}],
                }
            }
        },
    )


async def _send_input_transcription(ws):
    for index, delta in enumerate(INPUT_TRANSCRIPT_DELTAS):
        await _send(
            ws,
            {
                "serverContent": {
                    "inputTranscription": {
                        "text": delta,
                        "finished": index == len(INPUT_TRANSCRIPT_DELTAS) - 1,
                    }
                }
            },
        )


async def _send_activity_end(ws):
    await _send(
        ws,
        {
            "voiceActivity": {
                "type": "ACTIVITY_END",
                "audioOffset": "1s",
            }
        },
    )


async def _run_tool_call(ws):
    """Emit a tool call and nothing else; the client must reply with a toolResponse."""
    await _send(ws, {"toolCall": {"functionCalls": [FUNCTION_CALL]}})


async def _handler(ws):
    connection_number = next(_connection_counter)
    audio_turns = 0
    voice_activity_active = False
    async for raw in ws:
        message = json.loads(raw)
        if "setup" in message:
            generation_config = (message["setup"] or {}).get("generationConfig") or {}
            for field, expected in EXPECTED_SETUP_PENALTIES.items():
                actual = generation_config.get(field)
                if actual != expected:
                    reason = f"expected setup.generationConfig.{field}={expected!r}, got {actual!r}"
                    await ws.close(code=1008, reason=reason[:123])
                    raise AssertionError(reason)
            await _send(ws, {"setupComplete": {}})
        elif connection_number == 2:
            realtime_input = message.get("realtime_input") or {}
            if realtime_input.get("audioStreamEnd"):
                await _send(
                    ws,
                    {
                        "voiceActivity": {
                            "type": "ACTIVITY_START",
                            "audioOffset": "0s",
                        }
                    },
                )
                await _send_input_transcription(ws)
                await _send_partial_output(ws)
                await ws.close(code=1011, reason="mock connection failure")
                return
        elif "tool_response" in message or "toolResponse" in message:
            # The client returned the tool result; the model now speaks its answer.
            await _run_turn(ws)
        elif "realtime_input" in message:
            realtime_input = message["realtime_input"] or {}
            # The client signals the end of the user's utterance; the model then
            # generates its spoken response for the accumulated audio.
            if realtime_input.get("audioStreamEnd"):
                await _send_input_transcription(ws)
                output_started = audio_turns == 1
                if output_started:
                    # Interleave model output before ACTIVITY_END to prove the
                    # client does not discard generation events while tracking
                    # the active user-speech span.
                    await _send_partial_output(ws)
                audio_turns += 1
                if audio_turns == 1:
                    if voice_activity_active:
                        await _send_activity_end(ws)
                        voice_activity_active = False
                    await _run_turn(ws)
                elif audio_turns == 2:
                    await _send(ws, {"serverContent": {"interrupted": True}})
                    await _send(ws, {"serverContent": {"turnComplete": True}, "usageMetadata": _usage()})
                    if voice_activity_active:
                        await _send_activity_end(ws)
                        voice_activity_active = False
                else:
                    if voice_activity_active:
                        await _send_activity_end(ws)
                        voice_activity_active = False
                    await _run_tool_call(ws)
            elif not voice_activity_active:
                await _send(
                    ws,
                    {
                        "voiceActivity": {
                            "type": "ACTIVITY_START",
                            "audioOffset": "0s",
                        }
                    },
                )
                voice_activity_active = True


class _HealthHandler(BaseHTTPRequestHandler):
    """Answers the runner's plain-HTTP health probe on the base port."""

    def do_GET(self):
        if self.path == "/health":
            body = b'{"status": "ok"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *args):
        # Silence the default stderr access log; the runner captures our output.
        pass


def _start_health_server(host, port):
    server = ThreadingHTTPServer((host, port), _HealthHandler)
    thread = threading.Thread(target=server.serve_forever, name="health-server", daemon=True)
    thread.start()
    return server


def _generate_self_signed_cert():
    """Generate an ephemeral self-signed certificate and key as PEM bytes.

    The client connects with certificate validation disabled, so the
    certificate's contents and hostname are irrelevant -- it only needs to
    exist so the server can terminate TLS. Generating it at startup avoids
    committing throwaway PEM files to the repository.
    """
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    cert_pem = cert.public_bytes(serialization.Encoding.PEM)
    key_pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    )
    return cert_pem, key_pem


def _build_ssl_context():
    """Build a server SSL context backed by a freshly generated certificate.

    ``load_cert_chain`` only accepts file paths, so the generated PEMs are
    written to temporary files that are deleted immediately after loading; the
    context retains the parsed certificate and key in memory.
    """
    cert_pem, key_pem = _generate_self_signed_cert()
    with tempfile.NamedTemporaryFile("wb", suffix=".pem", delete=False) as cert_file:
        cert_file.write(cert_pem)
        cert_path = cert_file.name
    with tempfile.NamedTemporaryFile("wb", suffix=".pem", delete=False) as key_file:
        key_file.write(key_pem)
        key_path = key_file.name
    try:
        ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ssl_ctx.load_cert_chain(certfile=cert_path, keyfile=key_path)
    finally:
        os.unlink(cert_path)
        os.unlink(key_path)
    return ssl_ctx


async def _serve_ws(host, websocket_port, health_port):
    ssl_ctx = _build_ssl_context()
    async with websockets.serve(_handler, host, websocket_port, ssl=ssl_ctx):
        health_server = _start_health_server(host, health_port)
        try:
            await asyncio.Future()
        finally:
            health_server.shutdown()
            health_server.server_close()


def main():
    parser = argparse.ArgumentParser(description="Mock Google Gemini Live server")
    parser.add_argument("--host", type=str, default="127.0.0.1", help="Host to bind to")
    parser.add_argument("--port", type=int, required=True, help="Health port; the WebSocket serves on port + 1")
    args = parser.parse_args()
    asyncio.run(_serve_ws(args.host, args.port + 1, args.port))


if __name__ == "__main__":
    main()
