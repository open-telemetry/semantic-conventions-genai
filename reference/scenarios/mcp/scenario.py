"""Reference implementation for the Model Context Protocol (MCP) Python SDK."""

import asyncio
import contextlib
import contextvars
import json
import socket
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any
from unittest.mock import patch

import anyio
import mcp.shared._otel as _mcp_otel
import uvicorn
from mcp.client.session import ClientSession
from mcp.client.streamable_http import StreamableHTTPTransport, create_mcp_http_client
from mcp.server import MCPServer
from mcp.server.connection import Connection
from mcp.server.context import CallNext, HandlerResult, ServerMiddleware, ServerRequestContext
from mcp.server.runner import serve_connection
from mcp.shared._context_streams import create_context_streams
from mcp.shared._otel import extract_trace_context
from mcp.shared.exceptions import MCPError
from mcp.shared.jsonrpc_dispatcher import JSONRPCDispatcher
from mcp.shared.message import SessionMessage
from mcp_types import INVALID_PARAMS, CallToolResult
from opentelemetry import trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode
from pydantic import ValidationError
from reference_shared import (
    flush_and_shutdown,
    mock_server_host_port,
    reference_meter,
    reference_tracer,
    setup_otel,
)

# Suppress the SDK's built-in non-semconv spans ("MCP send ...") so the
# scenario validates the MCP semantic convention spans directly.
_mcp_otel._tracer = trace.NoOpTracer()

_reference_tracer = reference_tracer()
_reference_meter = reference_meter()

_MCP_DURATION_BUCKETS = [0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 300]

_client_operation_duration = _reference_meter.create_histogram(
    "mcp.client.operation.duration",
    unit="s",
    description=(
        "The duration of the MCP request or notification as observed on the sender "
        "from the time it was sent until the response or ack is received."
    ),
    explicit_bucket_boundaries_advisory=_MCP_DURATION_BUCKETS,
)
_server_operation_duration = _reference_meter.create_histogram(
    "mcp.server.operation.duration",
    unit="s",
    description=(
        "MCP request or notification duration as observed on the receiver "
        "from the time it was received until the result or ack is sent."
    ),
    explicit_bucket_boundaries_advisory=_MCP_DURATION_BUCKETS,
)
_client_operation_active = _reference_meter.create_up_down_counter(
    "mcp.client.operation.active",
    unit="{operation}",
    description="The number of MCP requests in progress as observed on the sender.",
)
_server_operation_active = _reference_meter.create_up_down_counter(
    "mcp.server.operation.active",
    unit="{operation}",
    description="The number of MCP requests in progress as observed on the receiver.",
)
_client_session_duration = _reference_meter.create_histogram(
    "mcp.client.session.duration",
    unit="s",
    description="The duration of the MCP session as observed on the MCP client.",
    explicit_bucket_boundaries_advisory=_MCP_DURATION_BUCKETS,
)
_server_session_duration = _reference_meter.create_histogram(
    "mcp.server.session.duration",
    unit="s",
    description="The duration of the MCP session as observed on the MCP server.",
    explicit_bucket_boundaries_advisory=_MCP_DURATION_BUCKETS,
)


@dataclass
class _ServerActiveRequestSlot:
    """Pairs `_server_operation_active` increment with response-send, cancellation, or disconnect."""

    active_attrs: dict[str, Any] | None = None
    closed: bool = False
    decremented: bool = False

    def increment(self, active_attrs: dict[str, Any]) -> None:
        if self.closed or self.active_attrs is not None:
            return
        self.active_attrs = active_attrs
        _server_operation_active.add(1, active_attrs)

    def decrement_once(self) -> None:
        self.closed = True
        if self.active_attrs is not None and not self.decremented:
            self.decremented = True
            _server_operation_active.add(-1, self.active_attrs)


_current_server_slot: contextvars.ContextVar[_ServerActiveRequestSlot | None] = contextvars.ContextVar(
    "_current_server_slot", default=None
)


class _ServerActiveASGIWrapper:
    """Decrements `mcp.server.operation.active` on HTTP response completion or client disconnect."""

    def __init__(self, app: Any) -> None:
        self._app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http" or scope.get("method") != "POST":
            await self._app(scope, receive, send)
            return

        slot = _ServerActiveRequestSlot()
        disconnect_task: asyncio.Task[dict[str, Any]] | None = None

        async def watch_disconnect() -> dict[str, Any]:
            while True:
                message = await receive()
                if message.get("type") == "http.disconnect":
                    slot.decrement_once()
                    return message

        async def wrapped_receive() -> dict[str, Any]:
            nonlocal disconnect_task
            if disconnect_task is not None:
                return await asyncio.shield(disconnect_task)
            message = await receive()
            msg_type = message.get("type")
            if msg_type == "http.disconnect":
                slot.decrement_once()
            elif msg_type == "http.request" and not message.get("more_body", False):
                disconnect_task = asyncio.create_task(watch_disconnect())
            return message

        async def wrapped_send(message: dict[str, Any]) -> None:
            await send(message)
            if message.get("type") == "http.response.body" and not message.get("more_body", False):
                slot.decrement_once()

        token = _current_server_slot.set(slot)
        try:
            await self._app(scope, wrapped_receive, wrapped_send)
        finally:
            if disconnect_task is not None:
                if not disconnect_task.done():
                    disconnect_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await disconnect_task
            slot.decrement_once()
            _current_server_slot.reset(token)


async def _serve_reference_connection(server, dispatcher, *, connection: Connection, **kwargs: Any) -> None:
    """Measure a stateful Streamable HTTP session around the SDK connection loop."""
    started_at = time.perf_counter()
    attributes = {"network.protocol.name": "http"}
    try:
        await serve_connection(server, dispatcher, connection=connection, **kwargs)
    except Exception as error:
        attributes["error.type"] = type(error).__qualname__
        raise
    finally:
        if connection.session_id is not None and connection.initialized.is_set():
            attributes["mcp.protocol.version"] = connection.protocol_version
            _server_session_duration.record(time.perf_counter() - started_at, attributes)


class ReferenceMCPServerMiddleware(ServerMiddleware[Any]):
    """MCP server middleware that emits `mcp.server` spans and server operation metrics."""

    async def __call__(self, ctx: ServerRequestContext[Any, Any], call_next: CallNext) -> HandlerResult:
        if ctx.method == "notifications/initialized":
            return await call_next(ctx)

        params = ctx.params or {}
        name = params.get("name")
        target = name if isinstance(name, str) else None

        active_attrs: dict[str, Any] = {
            "mcp.method.name": ctx.method,
            "network.transport": "tcp",
            "network.protocol.name": "http",
        }
        protocol_version = ctx.protocol_version or params.get("protocolVersion")
        if isinstance(protocol_version, str) and protocol_version:
            active_attrs["mcp.protocol.version"] = protocol_version
        if ctx.request is not None:
            http_version = ctx.request.scope.get("http_version")
            if http_version:
                active_attrs["network.protocol.version"] = str(http_version)

        if ctx.method == "tools/call":
            active_attrs["gen_ai.operation.name"] = "execute_tool"
            if target is not None:
                active_attrs["gen_ai.tool.name"] = target
        elif ctx.method == "prompts/get" and target is not None:
            active_attrs["gen_ai.prompt.name"] = target

        slot = _current_server_slot.get()
        if ctx.request_id is not None:
            if slot is not None:
                slot.increment(active_attrs)
            else:
                _server_operation_active.add(1, active_attrs)

        if ctx.method == "initialize":
            try:
                return await call_next(ctx)
            except asyncio.CancelledError:
                if slot is not None:
                    slot.decrement_once()
                raise
            finally:
                if ctx.request_id is not None and slot is None:
                    _server_operation_active.add(-1, active_attrs)

        span_name = f"{ctx.method} {target}" if target else ctx.method
        metric_attrs = dict(active_attrs)
        if ctx.method == "resources/read" and params.get("uri") is not None:
            metric_attrs["mcp.resource.uri"] = str(params["uri"])

        span_attrs = dict(metric_attrs)
        if ctx.request_id is not None:
            span_attrs["jsonrpc.request.id"] = str(ctx.request_id)
        if ctx.request is not None:
            session_id = ctx.request.headers.get("mcp-session-id")
            if session_id:
                span_attrs["mcp.session.id"] = session_id
            if ctx.request.client:
                span_attrs["client.address"] = ctx.request.client.host
                span_attrs["client.port"] = ctx.request.client.port

        start_time = time.perf_counter()
        with _reference_tracer.start_as_current_span(
            span_name,
            kind=SpanKind.SERVER,
            attributes=span_attrs,
            context=extract_trace_context(ctx.meta),
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            try:
                if ctx.method == "tools/call":
                    arguments = params.get("arguments")
                    if arguments is not None:
                        span.set_attribute("gen_ai.tool.call.arguments", arguments)
                elif ctx.method == "prompts/get":
                    prompt_args = params.get("arguments")
                    if isinstance(prompt_args, dict) and prompt_args:
                        span.set_attribute("gen_ai.prompt.variables", prompt_args)

                try:
                    result = await call_next(ctx)
                except asyncio.CancelledError:
                    if slot is not None:
                        slot.decrement_once()
                    raise
                except MCPError as error:
                    code = str(error.error.code)
                    span.set_attribute("rpc.status_code", code)
                    metric_attrs["rpc.status_code"] = code
                    # Per mcp.server.status.attributes, caller errors (-32700, -32600,
                    # -32601, -32602, -32002) are not server errors, while other codes are.
                    if error.error.code not in (-32700, -32600, -32601, -32602, -32002):
                        span.set_attribute("error.type", code)
                        metric_attrs["error.type"] = code
                        span.set_status(StatusCode.ERROR, error.error.message)
                    raise
                except ValidationError:
                    code = str(INVALID_PARAMS)
                    span.set_attribute("rpc.status_code", code)
                    metric_attrs["rpc.status_code"] = code
                    raise
                except Exception as error:
                    error_type = type(error).__qualname__
                    span.set_attribute("error.type", error_type)
                    metric_attrs["error.type"] = error_type
                    span.set_status(StatusCode.ERROR, str(error))
                    raise

                if ctx.method == "tools/call":
                    is_error = (
                        result.is_error
                        if isinstance(result, CallToolResult)
                        else bool(result.get("isError"))
                        if isinstance(result, dict)
                        else False
                    )
                    structured_content = (
                        result.structured_content
                        if isinstance(result, CallToolResult)
                        else result.get("structuredContent")
                        if isinstance(result, dict)
                        else None
                    )
                    if is_error:
                        span.set_attribute("error.type", "tool_error")
                        metric_attrs["error.type"] = "tool_error"
                        span.set_status(StatusCode.ERROR)
                    elif structured_content is not None:
                        span.set_attribute("gen_ai.tool.call.result", structured_content)
                return result
            finally:
                assert "gen_ai.prompt.variables" not in metric_attrs
                if ctx.request_id is not None and slot is None:
                    _server_operation_active.add(-1, active_attrs)
                _server_operation_duration.record(time.perf_counter() - start_time, metric_attrs)


def _build_mcp_server() -> MCPServer:
    mcp_server = MCPServer("weather-mcp")
    mcp_server._lowlevel_server.middleware[:] = [ReferenceMCPServerMiddleware()]

    @mcp_server.tool()
    def get_weather(location: str) -> dict[str, object]:
        """Get the current weather for a location."""
        return {"location": location, "temperature_f": 72, "conditions": "sunny"}

    @mcp_server.prompt()
    def analyze_weather(user_name: str, language: str) -> str:
        """Build a localized weather analysis prompt."""
        return f"Summarize the weather forecast for {user_name} in {language}."

    @mcp_server.resource("file:///weather/seattle.json")
    def seattle_weather() -> str:
        """Current weather snapshot for Seattle."""
        return json.dumps({"location": "Seattle", "temperature_f": 72, "conditions": "sunny"})

    return mcp_server


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@contextlib.asynccontextmanager
async def _serve_mcp(mcp_server: MCPServer) -> AsyncIterator[str]:
    port = _free_port()
    app = _ServerActiveASGIWrapper(mcp_server.streamable_http_app(json_response=True))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    serving = asyncio.create_task(server.serve())
    while not server.started:
        if serving.done():
            await serving
            raise RuntimeError("MCP server exited before starting")
        await asyncio.sleep(0.01)
    try:
        yield f"http://127.0.0.1:{port}/mcp"
    finally:
        server.should_exit = True
        await serving


class ReferenceMCPClientSession(ClientSession):
    """MCP client session that emits `mcp.client` spans and client operation metrics per request."""

    def __init__(
        self,
        read_stream: Any,
        write_stream: Any,
        *,
        transport: StreamableHTTPTransport,
        host: str | None,
        port: int | None,
    ) -> None:
        super().__init__(read_stream, write_stream)
        self._transport = transport
        self._host = host
        self._port = port

    async def send_request(
        self,
        request: Any,
        result_type: Any,
        request_read_timeout_seconds: float | None = None,
        metadata: Any = None,
        progress_callback: Any = None,
    ) -> Any:
        data = request.model_dump(by_alias=True, mode="json", exclude_none=True)
        method: str = data["method"]
        params: dict[str, Any] = data.get("params") or {}
        name = params.get("name")
        target = name if isinstance(name, str) else None

        active_attrs: dict[str, Any] = {
            "mcp.method.name": method,
            "network.transport": "tcp",
            "network.protocol.name": "http",
            "network.protocol.version": "1.1",
        }
        protocol_version = self._negotiated_version or params.get("protocolVersion")
        if isinstance(protocol_version, str) and protocol_version:
            active_attrs["mcp.protocol.version"] = protocol_version
        if self._host:
            active_attrs["server.address"] = self._host
        if self._port is not None:
            active_attrs["server.port"] = self._port

        if method == "tools/call":
            active_attrs["gen_ai.operation.name"] = "execute_tool"
            if target is not None:
                active_attrs["gen_ai.tool.name"] = target
        elif method == "prompts/get" and target is not None:
            active_attrs["gen_ai.prompt.name"] = target

        if method == "initialize":
            _client_operation_active.add(1, active_attrs)
            try:
                return await super().send_request(
                    request,
                    result_type,
                    request_read_timeout_seconds=request_read_timeout_seconds,
                    metadata=metadata,
                    progress_callback=progress_callback,
                )
            finally:
                _client_operation_active.add(-1, active_attrs)

        span_name = f"{method} {target}" if target else method
        metric_attrs = dict(active_attrs)
        if method == "resources/read" and params.get("uri") is not None:
            metric_attrs["mcp.resource.uri"] = str(params["uri"])

        span_attrs = dict(metric_attrs)
        # JSONRPCDispatcher._allocate_id() increments _next_id before returning the wire id.
        if isinstance(self._dispatcher, JSONRPCDispatcher):
            span_attrs["jsonrpc.request.id"] = str(self._dispatcher._next_id + 1)
        if self._transport.session_id:
            span_attrs["mcp.session.id"] = self._transport.session_id

        _client_operation_active.add(1, active_attrs)
        start_time = time.perf_counter()
        with _reference_tracer.start_as_current_span(
            span_name,
            kind=SpanKind.CLIENT,
            attributes=span_attrs,
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            try:
                if method == "tools/call":
                    arguments = params.get("arguments")
                    if arguments is not None:
                        span.set_attribute("gen_ai.tool.call.arguments", arguments)
                elif method == "prompts/get":
                    prompt_args = params.get("arguments")
                    if isinstance(prompt_args, dict) and prompt_args:
                        span.set_attribute("gen_ai.prompt.variables", prompt_args)

                try:
                    result = await super().send_request(
                        request,
                        result_type,
                        request_read_timeout_seconds=request_read_timeout_seconds,
                        metadata=metadata,
                        progress_callback=progress_callback,
                    )
                except MCPError as error:
                    code = str(error.error.code)
                    span.set_attribute("error.type", code)
                    span.set_attribute("rpc.status_code", code)
                    metric_attrs["error.type"] = code
                    metric_attrs["rpc.status_code"] = code
                    span.set_status(StatusCode.ERROR, error.error.message)
                    raise
                except Exception as error:
                    error_type = type(error).__qualname__
                    span.set_attribute("error.type", error_type)
                    metric_attrs["error.type"] = error_type
                    span.set_status(StatusCode.ERROR, str(error))
                    raise

                if method == "tools/call" and isinstance(result, CallToolResult):
                    if result.is_error:
                        span.set_attribute("error.type", "tool_error")
                        metric_attrs["error.type"] = "tool_error"
                        span.set_status(StatusCode.ERROR)
                    elif result.structured_content is not None:
                        span.set_attribute("gen_ai.tool.call.result", result.structured_content)
                return result
            finally:
                assert "gen_ai.prompt.variables" not in metric_attrs
                _client_operation_active.add(-1, active_attrs)
                _client_operation_duration.record(time.perf_counter() - start_time, metric_attrs)


@contextlib.asynccontextmanager
async def _connect_session(
    url: str,
    host: str | None,
    port: int | None,
) -> AsyncIterator[ReferenceMCPClientSession]:
    http_client = create_mcp_http_client()
    transport = StreamableHTTPTransport(url)
    async with http_client:
        read_stream_writer, read_stream = create_context_streams[SessionMessage | Exception](0)
        write_stream, write_stream_reader = create_context_streams[SessionMessage](0)
        async with (
            read_stream_writer,
            read_stream,
            write_stream,
            write_stream_reader,
            anyio.create_task_group() as tg,
        ):

            def start_get_stream() -> None:
                tg.start_soon(transport.handle_get_stream, http_client, read_stream_writer)

            tg.start_soon(
                transport.post_writer,
                http_client,
                write_stream_reader,
                read_stream_writer,
                write_stream,
                start_get_stream,
                tg,
            )
            session_attributes: dict[str, Any] = {"network.protocol.name": "http"}
            if host:
                session_attributes["server.address"] = host
            if port is not None:
                session_attributes["server.port"] = port
            session_started_at = time.perf_counter()
            try:
                try:
                    async with ReferenceMCPClientSession(
                        read_stream,
                        write_stream,
                        transport=transport,
                        host=host,
                        port=port,
                    ) as session:
                        initialization = await session.initialize()
                        if transport.session_id:
                            session_attributes["mcp.protocol.version"] = initialization.protocol_version
                        yield session
                finally:
                    if transport.session_id:
                        await transport.terminate_session(http_client)
            except Exception as error:
                session_attributes["error.type"] = type(error).__qualname__
                raise
            finally:
                if "mcp.protocol.version" in session_attributes:
                    _client_session_duration.record(time.perf_counter() - session_started_at, session_attributes)
                tg.cancel_scope.cancel()


async def run_tool_list_reference(session: ReferenceMCPClientSession) -> None:
    """Scenario: MCP tools/list (populates client output-schema cache before tools/call)."""
    print("  [tools/list] MCP tool listing")
    result = await session.list_tools()
    print(f"    -> {len(result.tools)} tool(s)")


async def run_tool_call_reference(session: ReferenceMCPClientSession) -> None:
    """Scenario: MCP tools/call."""
    print("  [tools/call] MCP tool call")
    result = await session.call_tool("get_weather", {"location": "Seattle"})
    print(f"    -> {result.structured_content}")


async def run_prompt_get_reference(session: ReferenceMCPClientSession) -> None:
    """Scenario: MCP prompts/get with prompt variables."""
    print("  [prompts/get] MCP prompt retrieval")
    prompt_result = await session.get_prompt("analyze_weather", {"user_name": "Alice", "language": "French"})
    print(f"    -> {len(prompt_result.messages)} prompt message(s)")


async def run_resource_read_reference(session: ReferenceMCPClientSession) -> None:
    """Scenario: MCP resources/read."""
    print("  [resources/read] MCP resource read")
    resource_result = await session.read_resource("file:///weather/seattle.json")
    print(f"    -> {len(resource_result.contents)} resource content item(s)")


async def run_tool_call_error_reference(session: ReferenceMCPClientSession) -> None:
    """Scenario: MCP tool call error (`isError=True`) and JSON-RPC resource error."""
    print("  [tools/call error] MCP unknown tool error")
    result = await session.call_tool("missing_tool", {"location": "Seattle"})
    assert result.is_error
    print("    -> CallToolResult isError=True (error.type=tool_error)")

    missing_uri = "file:///weather/missing.json"
    try:
        await session.read_resource(missing_uri)
    except MCPError as error:
        print(f"    -> JSON-RPC error {error.error.code}: {error.error.message}")
    else:
        raise AssertionError(f"Expected MCPError for {missing_uri}")


async def run_scenarios() -> None:
    mcp_server = _build_mcp_server()
    async with _serve_mcp(mcp_server) as url:
        host, port = mock_server_host_port(url)
        async with _connect_session(url, host, port) as session:
            await run_tool_list_reference(session)
            await run_tool_call_reference(session)
            await run_prompt_get_reference(session)
            await run_resource_read_reference(session)
            await run_tool_call_error_reference(session)


async def _run_server_active_disconnect_check() -> None:
    """Verify `mcp.server.operation.active` drops on POST disconnect while the handler is still blocked."""
    reader = InMemoryMetricReader()
    meter_provider = MeterProvider(metric_readers=[reader])
    meter = meter_provider.get_meter("gen_ai.reference")
    active_counter = meter.create_up_down_counter(
        "mcp.server.operation.active",
        unit="{operation}",
        description="The number of MCP requests in progress as observed on the receiver.",
    )
    duration_histogram = meter.create_histogram(
        "mcp.server.operation.duration",
        unit="s",
        description=(
            "MCP request or notification duration as observed on the receiver "
            "from the time it was received until the result or ack is sent."
        ),
        explicit_bucket_boundaries_advisory=_MCP_DURATION_BUCKETS,
    )

    def server_active_count(tool_name: str) -> int:
        data = reader.get_metrics_data()
        if data is None:
            return 0
        total = 0
        for resource_metrics in data.resource_metrics:
            for scope_metrics in resource_metrics.scope_metrics:
                for metric in scope_metrics.metrics:
                    if metric.name != "mcp.server.operation.active":
                        continue
                    for point in metric.data.data_points:
                        if point.attributes and point.attributes.get("gen_ai.tool.name") == tool_name:
                            total += int(point.value)
        return total

    handler_entered = asyncio.Event()
    release_handler = asyncio.Event()
    handler_exited = asyncio.Event()

    mcp_server = _build_mcp_server()

    @mcp_server.tool()
    async def blocking_weather(location: str) -> dict[str, object]:
        handler_entered.set()
        try:
            await release_handler.wait()
            return {"location": location, "temperature_f": 72, "conditions": "sunny"}
        finally:
            handler_exited.set()

    try:
        with (
            patch(f"{__name__}._reference_tracer", trace.NoOpTracer()),
            patch(f"{__name__}._server_operation_active", active_counter),
            patch(f"{__name__}._server_operation_duration", duration_histogram),
        ):
            async with _serve_mcp(mcp_server) as url:
                host, port = mock_server_host_port(url)
                assert host is not None and port is not None
                headers = {
                    "Accept": "application/json, text/event-stream",
                    "Content-Type": "application/json",
                }
                async with create_mcp_http_client() as http_client:
                    init_resp = await http_client.post(
                        url,
                        headers=headers,
                        json={
                            "jsonrpc": "2.0",
                            "id": 1,
                            "method": "initialize",
                            "params": {
                                "protocolVersion": "2025-11-25",
                                "capabilities": {},
                                "clientInfo": {"name": "disconnect-check", "version": "0.1"},
                            },
                        },
                    )
                    init_resp.raise_for_status()
                    session_id = init_resp.headers["mcp-session-id"]
                    protocol_version = init_resp.json()["result"]["protocolVersion"]

                    notif_resp = await http_client.post(
                        url,
                        headers={
                            **headers,
                            "mcp-session-id": session_id,
                            "mcp-protocol-version": protocol_version,
                        },
                        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                    )
                    notif_resp.raise_for_status()

                call_body = json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {"name": "blocking_weather", "arguments": {"location": "Seattle"}},
                    }
                ).encode()
                _, writer = await asyncio.open_connection(host, port)
                try:
                    writer.write(
                        (
                            f"POST /mcp HTTP/1.1\r\n"
                            f"Host: {host}:{port}\r\n"
                            f"Content-Type: application/json\r\n"
                            f"Accept: application/json, text/event-stream\r\n"
                            f"Mcp-Session-Id: {session_id}\r\n"
                            f"Mcp-Protocol-Version: {protocol_version}\r\n"
                            f"Content-Length: {len(call_body)}\r\n"
                            f"\r\n"
                        ).encode()
                        + call_body
                    )
                    await writer.drain()
                    await asyncio.wait_for(handler_entered.wait(), timeout=5.0)
                    assert not handler_exited.is_set()
                    assert server_active_count("blocking_weather") == 1, (
                        "Expected mcp.server.operation.active == 1 while handler is blocked"
                    )

                    writer.close()
                    await writer.wait_closed()

                    deadline = time.monotonic() + 5.0
                    while server_active_count("blocking_weather") != 0 and time.monotonic() < deadline:
                        await asyncio.sleep(0.01)
                    assert not handler_exited.is_set(), "Handler exited before disconnect decrement was observed"
                    assert server_active_count("blocking_weather") == 0, (
                        "Expected mcp.server.operation.active == 0 on POST disconnect before handler exits"
                    )
                finally:
                    if not writer.is_closing():
                        writer.close()
                        await writer.wait_closed()
                    release_handler.set()

                await asyncio.wait_for(handler_exited.wait(), timeout=5.0)

            assert server_active_count("blocking_weather") == 0, (
                "Expected mcp.server.operation.active to stay 0 after handler exits (no double decrement)"
            )
    finally:
        meter_provider.shutdown()


def main() -> None:
    print("=== Reference Implementation: MCP Python SDK ===")
    # Keep disconnect lifecycle check separate from the OTLP-exported reference run.
    asyncio.run(_run_server_active_disconnect_check())
    tp, lp, mp = setup_otel()
    span_exporter = InMemorySpanExporter()
    tp.add_span_processor(SimpleSpanProcessor(span_exporter))
    with patch("mcp.server.runner.serve_connection", _serve_reference_connection):
        asyncio.run(run_scenarios())

    finished_spans = span_exporter.get_finished_spans()
    client_spans = [s for s in finished_spans if s.kind == SpanKind.CLIENT and s.attributes]
    server_spans = [s for s in finished_spans if s.kind == SpanKind.SERVER and s.attributes]
    assert len(client_spans) == len(server_spans), (
        f"Expected 1:1 client/server spans, got {len(client_spans)} client and {len(server_spans)} server"
    )
    client_span_ids = {s.context.span_id for s in client_spans}
    assert all(s.parent is None or s.parent.span_id not in client_span_ids for s in client_spans), (
        "Client MCP spans should not nest one JSON-RPC request inside another"
    )
    client_ids = {
        (s.context.span_id, s.attributes["mcp.method.name"]): s.attributes["jsonrpc.request.id"] for s in client_spans
    }
    server_ids = {
        (s.parent.span_id, s.attributes["mcp.method.name"]): s.attributes["jsonrpc.request.id"]
        for s in server_spans
        if s.parent
    }
    assert client_ids == server_ids, f"Mismatched client/server request IDs: {client_ids} != {server_ids}"

    prompt_spans = [s for s in finished_spans if s.attributes and s.attributes.get("mcp.method.name") == "prompts/get"]
    assert len(prompt_spans) == 2, f"Expected client and server prompts/get spans, got {len(prompt_spans)}"
    for prompt_span in prompt_spans:
        assert prompt_span.attributes and "gen_ai.prompt.variables" in prompt_span.attributes

    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()
