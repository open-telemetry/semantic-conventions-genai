"""Reference spans for server-initiated MCP 2025-11-25 elicitation."""

import asyncio
import time
from collections import Counter
from typing import Any
from unittest.mock import patch

from mcp.client.session import ClientSession
from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.session import ServerSession
from mcp.shared._otel import extract_trace_context
from mcp.shared.exceptions import ConnectionClosedError, MCPError, NoBackChannelError, RequestTimeoutError
from mcp.shared.jsonrpc_dispatcher import JSONRPCDispatcher
from mcp.shared.message import ServerMessageMetadata
from mcp_types import INVALID_PARAMS, REQUEST_TIMEOUT, ElicitRequest, ElicitRequestFormParams, ElicitResult, ErrorData
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode
from pydantic import ValidationError
from reference_shared import flush_and_shutdown, mock_server_host_port, setup_otel
from scenario import (
    ReferenceMCPServerMiddleware,
    _client_operation_duration,
    _connect_session,
    _reference_tracer,
    _serve_mcp,
    _serve_reference_connection,
    _server_operation_duration,
)

_ORIGINAL_SEND = ServerSession.send_request
_ORIGINAL_RECEIVE = ClientSession._on_request
_ACTION = "mcp.elicitation.action"
_METHOD = "elicitation/create"
_VERSION = "2025-11-25"


async def _send_elicitation(self: ServerSession, request: Any, result_type: Any, *args: Any, **kwargs: Any) -> Any:
    if request.method != _METHOD or self.protocol_version != _VERSION:
        return await _ORIGINAL_SEND(self, request, result_type, *args, **kwargs)
    metric_attrs = {
        "mcp.method.name": request.method,
        "mcp.protocol.version": self.protocol_version,
        "network.transport": "tcp",
        "network.protocol.name": "http",
        "network.protocol.version": "1.1",
    }
    span_attrs = dict(metric_attrs)
    dispatcher = self._request_outbound._dispatcher
    # The SDK allocates the next request ID sequentially in this scenario.
    if isinstance(dispatcher, JSONRPCDispatcher):
        span_attrs["jsonrpc.request.id"] = str(dispatcher._next_id + 1)
    if self._connection.session_id:
        span_attrs["mcp.session.id"] = self._connection.session_id
    started = time.perf_counter()
    with _reference_tracer.start_as_current_span(
        request.method,
        kind=SpanKind.CLIENT,
        attributes=span_attrs,
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        try:
            result = await _ORIGINAL_SEND(self, request, result_type, *args, **kwargs)
            if isinstance(result, ElicitResult):
                span.set_attribute(_ACTION, result.action)
            return result
        except (RequestTimeoutError, ConnectionClosedError, NoBackChannelError) as error:
            error_type = type(error).__qualname__
            span.set_attribute("error.type", error_type)
            metric_attrs["error.type"] = error_type
            span.set_status(StatusCode.ERROR)
            raise
        except MCPError as error:
            code = str(error.error.code)
            span.set_attribute("rpc.status_code", code)
            span.set_attribute("error.type", code)
            metric_attrs.update({"rpc.status_code": code, "error.type": code})
            span.set_status(StatusCode.ERROR, error.error.message)
            raise
        finally:
            _client_operation_duration.record(time.perf_counter() - started, metric_attrs)


async def _receive_elicitation(self: ClientSession, dctx: Any, method: str, params: Any) -> Any:
    if method != _METHOD or self.protocol_version != _VERSION:
        return await _ORIGINAL_RECEIVE(self, dctx, method, params)
    metric_attrs = {
        "mcp.method.name": method,
        "mcp.protocol.version": self.protocol_version,
        "network.transport": "tcp",
        "network.protocol.name": "http",
        "network.protocol.version": "1.1",
    }
    span_attrs = dict(metric_attrs)
    if dctx.request_id is not None:
        span_attrs["jsonrpc.request.id"] = str(dctx.request_id)
    if self._transport.session_id:
        span_attrs["mcp.session.id"] = self._transport.session_id
    started = time.perf_counter()
    with _reference_tracer.start_as_current_span(
        method,
        kind=SpanKind.SERVER,
        attributes=span_attrs,
        context=extract_trace_context((params or {}).get("_meta")),
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        try:
            # The SDK checks the negotiated protocol's wire result before returning it.
            result = await _ORIGINAL_RECEIVE(self, dctx, method, params)
            if "action" in result:
                try:
                    elicitation = ElicitResult.model_validate(result)
                except ValidationError:
                    pass
                else:
                    span.set_attribute(_ACTION, elicitation.action)
            return result
        except MCPError as error:
            code = str(error.error.code)
            span.set_attribute("rpc.status_code", code)
            metric_attrs["rpc.status_code"] = code
            if error.error.code not in (-32700, -32600, -32601, -32602, -32002):
                span.set_attribute("error.type", code)
                metric_attrs["error.type"] = code
                span.set_status(StatusCode.ERROR, error.error.message)
            raise
        finally:
            _server_operation_duration.record(time.perf_counter() - started, metric_attrs)


async def run() -> None:
    server = MCPServer("elicitation-reference")
    server._lowlevel_server.middleware[:] = [ReferenceMCPServerMiddleware()]
    cases = iter(("accept", "decline", "cancel", "error", "no-response"))
    observed = []

    @server.tool()
    async def request_label(ctx: Context, wait_for_reply: bool = True) -> str:
        reply = await ctx.request_context.session.send_request(
            ElicitRequest(
                params=ElicitRequestFormParams(
                    message="Choose a label",
                    requested_schema={"type": "object", "properties": {"label": {"type": "string"}}},
                )
            ),
            ElicitResult,
            request_read_timeout_seconds=None if wait_for_reply else 0.1,
            metadata=ServerMessageMetadata(related_request_id=ctx.request_id),
        )
        observed.append(reply.action)
        return "Label requested"

    async def respond(ctx: Any, params: Any) -> ElicitResult | ErrorData:
        case = next(cases)
        if case == "error":
            return ErrorData(code=INVALID_PARAMS, message="Elicitation unavailable in this example")
        if case == "no-response":
            await asyncio.sleep(10)
            raise AssertionError("The request should have timed out before a response")
        return ElicitResult(action=case, content={"label": "synthetic label"} if case == "accept" else None)

    async with _serve_mcp(server, json_response=False) as url:
        host, port = mock_server_host_port(url)
        async with _connect_session(url, host, port, elicitation_callback=respond) as session:
            assert session.protocol_version == _VERSION
            await session.list_tools()
            for action in ("accept", "decline", "cancel"):
                result = await session.call_tool("request_label", {"wait_for_reply": True})
                assert not result.is_error and observed[-1] == action
            for wait_for_reply, expected_code in ((True, INVALID_PARAMS), (False, REQUEST_TIMEOUT)):
                try:
                    await session.call_tool("request_label", {"wait_for_reply": wait_for_reply})
                except MCPError as error:
                    assert error.code == expected_code, error
                else:
                    raise AssertionError(f"Expected JSON-RPC error {expected_code}")
            assert observed == ["accept", "decline", "cancel"]


def main() -> None:
    tp, lp, mp = setup_otel()
    exporter = InMemorySpanExporter()
    tp.add_span_processor(SimpleSpanProcessor(exporter))
    with (
        patch("mcp.server.runner.serve_connection", _serve_reference_connection),
        patch.object(ServerSession, "send_request", _send_elicitation),
        patch.object(ClientSession, "_on_request", _receive_elicitation),
    ):
        asyncio.run(run())
    spans = exporter.get_finished_spans()
    elicitation = [span for span in spans if span.attributes and span.attributes.get("mcp.method.name") == _METHOD]
    for kind in (SpanKind.CLIENT, SpanKind.SERVER):
        matching = [span for span in elicitation if span.kind == kind]
        assert len(matching) == 5, matching
        actual = Counter(span.attributes.get(_ACTION) for span in matching)
        assert actual == Counter({"accept": 1, "decline": 1, "cancel": 1, None: 2}), actual
        assert all(
            "gen_ai.tool.call.arguments" not in span.attributes and "gen_ai.tool.call.result" not in span.attributes
            for span in matching
        )
    sent = {span.context.span_id: span for span in elicitation if span.kind == SpanKind.CLIENT}
    for span in elicitation:
        if span.kind == SpanKind.SERVER:
            assert span.parent and span.parent.span_id in sent
            peer = sent[span.parent.span_id]
            assert span.attributes["jsonrpc.request.id"] == peer.attributes["jsonrpc.request.id"]
            assert span.attributes.get(_ACTION) == peer.attributes.get(_ACTION)
    assert all(_ACTION not in span.attributes for span in spans if span not in elicitation and span.attributes)
    print("Elicitation outcomes: 3 success + error + no response, on both span kinds")
    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()
