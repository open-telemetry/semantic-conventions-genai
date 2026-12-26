"""Reference implementation: AWS Bedrock AgentCore runtime and memory APIs."""

import argparse
import json
import os
import time
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from tempfile import mkdtemp
from unittest.mock import patch

import boto3
from botocore.awsrequest import AWSResponse
from opentelemetry.trace import SpanKind, use_span
from reference_shared import flush_and_shutdown, mock_server_host_port, reference_meter, reference_tracer, setup_otel
from urllib3.response import HTTPResponse

MOCK_BASE_URL = os.environ["MOCK_LLM_URL"]
_UPLOAD_DIR = Path(os.environ.get("OTEL_INSTRUMENTATION_GENAI_UPLOAD_BASE_PATH") or mkdtemp())


def _upload_json(filename: str, payload: object) -> str:
    path = _UPLOAD_DIR / filename
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path.as_uri()


_reference_tracer = reference_tracer()
_invoke_agent_duration = reference_meter().create_histogram(
    "gen_ai.client.invoke_agent.duration",
    unit="s",
    description="GenAI client invoke agent operation duration.",
    explicit_bucket_boundaries_advisory=[
        0.1,
        0.25,
        0.5,
        1,
        2.5,
        5,
        10,
        30,
        60,
        120,
        300,
        600,
        1800,
        3600,
        7200,
        21600,
        43200,
        86400,
    ],
)

MEMORY_NAME = "customer-support-memory"
MEMORY_STRATEGY_ID = "strategy-user-preferences"
NAMESPACE = "/users/test-user/preferences"
CREATE_MEMORY_TEXT = "User prefers vegetarian meals."
UPDATED_MEMORY_TEXT = "User prefers vegetarian meals and dark mode."
QUERY_TEXT = "vegetarian meal preference"
TIMESTAMP = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)


def should_capture_content_on_spans() -> bool:
    mode = (
        (
            os.environ.get("OTEL_INSTRUMENTATION_GENAI_CAPTURE_CONTENT")
            or os.environ.get("OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT")
            or ""
        )
        .strip()
        .upper()
    )
    return mode in ("SPAN_ONLY", "SPAN_AND_EVENT")


def should_upload_content() -> bool:
    hook = (os.environ.get("OTEL_INSTRUMENTATION_GENAI_CONTENT_HOOK") or "").strip().lower()
    return hook == "upload"


def create_agentcore_control_client():
    """Create an AgentCore control client."""
    return boto3.client(
        "bedrock-agentcore-control",
        endpoint_url=MOCK_BASE_URL,
        region_name="us-east-1",
        aws_access_key_id="mock",
        aws_secret_access_key="mock",
    )


def create_agentcore_data_client():
    """Create an AgentCore data-plane client."""
    return boto3.client(
        "bedrock-agentcore",
        endpoint_url=MOCK_BASE_URL,
        region_name="us-east-1",
        aws_access_key_id="mock",
        aws_secret_access_key="mock",
    )


def run_invoke_agent_reference(client, *, user_id=None):
    """Invoke a remote agent using the SDK's distinct session and user parameters."""
    request = {
        "agentRuntimeArn": "arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/reference_agent-0123456789",
        "runtimeSessionId": "reference-session-01234567890123456789",
        "contentType": "application/json",
        "accept": "application/json",
        "payload": b'{"prompt":"Hello, agent!"}',
    }
    if user_id is not None:
        request["runtimeUserId"] = user_id

    # The pinned mock server has no Runtime endpoint. Mock only the HTTP response
    # so boto3 still validates and serializes the real InvokeAgentRuntime parameters.
    mock_response = AWSResponse(
        url=client.meta.endpoint_url,
        status_code=200,
        headers={
            "content-type": "application/json",
            "x-amzn-bedrock-agentcore-runtime-session-id": request["runtimeSessionId"],
        },
        raw=HTTPResponse(body=BytesIO(b'{"reply":"Hello!"}'), preload_content=False),
    )
    host, port = mock_server_host_port(client.meta.endpoint_url)
    metric_attributes = {
        "gen_ai.operation.name": "invoke_agent",
        "gen_ai.provider.name": "aws.bedrock",
    }
    if host:
        metric_attributes["server.address"] = host
    if port is not None:
        metric_attributes["server.port"] = port
    span_attributes = {
        **metric_attributes,
        "gen_ai.agent.id": request["agentRuntimeArn"],
        "gen_ai.conversation.id": request["runtimeSessionId"],
    }
    if "runtimeUserId" in request:
        span_attributes["gen_ai.user.id"] = request["runtimeUserId"]

    with patch.object(client._endpoint.http_session, "send", return_value=mock_response) as send:
        start_time = time.time_ns()
        start = time.perf_counter_ns()
        span = _reference_tracer.start_span(
            "invoke_agent", kind=SpanKind.CLIENT, attributes=span_attributes, start_time=start_time
        )
        try:
            with use_span(span, record_exception=False):
                response = client.invoke_agent_runtime(**request)
                with response["response"] as stream:
                    stream.read()
        except Exception as exc:
            error_type = f"{type(exc).__module__}.{type(exc).__qualname__}"
            metric_attributes["error.type"] = error_type
            span.set_attribute("error.type", error_type)
            raise
        finally:
            elapsed = time.perf_counter_ns() - start
            span.end(end_time=start_time + elapsed)
            _invoke_agent_duration.record(elapsed / 1_000_000_000, metric_attributes)

    # Check the SDK actually sends the user parameter, independently of credentials.
    headers = send.call_args.args[0].headers
    expected_user = user_id.encode() if user_id is not None else None
    assert headers.get("X-Amzn-Bedrock-AgentCore-Runtime-User-Id") == expected_user


def run_create_memory_store_reference(client):
    """Scenario: Bedrock AgentCore create_memory_store operation."""
    print("  [create_memory_store] Bedrock AgentCore create_memory_store")
    event_expiry_duration = 30
    host, port = mock_server_host_port(MOCK_BASE_URL)
    span_attributes = {
        "gen_ai.operation.name": "create_memory_store",
        "gen_ai.provider.name": "aws.bedrock",
    }
    if host:
        span_attributes["server.address"] = host
    if port is not None:
        span_attributes["server.port"] = port
    with _reference_tracer.start_as_current_span(
        "create_memory_store", kind=SpanKind.CLIENT, attributes=span_attributes
    ) as span:
        response = client.create_memory(
            name=MEMORY_NAME,
            eventExpiryDuration=event_expiry_duration,
        )
        memory_id = response["memory"]["id"]
        span.set_attribute("gen_ai.memory.store.id", memory_id)
    return memory_id


def run_create_and_update_memory_reference(client, memory_id):
    """Scenario: AgentCore BatchCreateMemoryRecords and BatchUpdateMemoryRecords."""
    print("  [create_memory] Bedrock AgentCore BatchCreateMemoryRecords")
    create_records = [
        {
            "requestIdentifier": "create-record-1",
            "namespaces": [NAMESPACE],
            "content": {"text": CREATE_MEMORY_TEXT},
            "timestamp": TIMESTAMP,
            "memoryStrategyId": MEMORY_STRATEGY_ID,
            "metadata": {"author": {"stringValue": "user"}},
        }
    ]

    host, port = mock_server_host_port(MOCK_BASE_URL)
    span_attributes = {
        "gen_ai.operation.name": "create_memory",
        "gen_ai.provider.name": "aws.bedrock",
        "gen_ai.memory.store.id": memory_id,
    }
    if host:
        span_attributes["server.address"] = host
    if port is not None:
        span_attributes["server.port"] = port
    with _reference_tracer.start_as_current_span(
        "create_memory", kind=SpanKind.CLIENT, attributes=span_attributes
    ) as span:
        response = client.batch_create_memory_records(
            memoryId=memory_id,
            records=create_records,
        )
        memory_record_id = response["successfulRecords"][0]["memoryRecordId"]
        span.set_attribute("gen_ai.memory.record.count", len(create_records))
        capture_content = should_capture_content_on_spans()
        upload_content = should_upload_content()
        if capture_content or upload_content:
            created_records = [
                {
                    "content": create_records[0]["content"]["text"],
                    "id": memory_record_id,
                    "metadata": {"author": create_records[0]["metadata"]["author"]["stringValue"]},
                }
            ]
            if capture_content:
                span.set_attribute("gen_ai.memory.records", created_records)
            if upload_content:
                span.set_attribute(
                    "gen_ai.memory.records_ref",
                    _upload_json("create_memory.records.json", created_records),
                )

    print("  [update_memory] Bedrock AgentCore BatchUpdateMemoryRecords")
    update_records = [
        {
            "memoryRecordId": memory_record_id,
            "timestamp": TIMESTAMP,
            "content": {"text": UPDATED_MEMORY_TEXT},
            "namespaces": [NAMESPACE],
            "memoryStrategyId": MEMORY_STRATEGY_ID,
            "metadata": {"author": {"stringValue": "assistant"}},
        }
    ]

    span_attributes_2 = {
        "gen_ai.operation.name": "update_memory",
        "gen_ai.provider.name": "aws.bedrock",
        "gen_ai.memory.store.id": memory_id,
    }
    if host:
        span_attributes_2["server.address"] = host
    if port is not None:
        span_attributes_2["server.port"] = port
    with _reference_tracer.start_as_current_span(
        "update_memory", kind=SpanKind.CLIENT, attributes=span_attributes_2
    ) as span:
        client.batch_update_memory_records(
            memoryId=memory_id,
            records=update_records,
        )
        span.set_attribute("gen_ai.memory.record.count", len(update_records))
        capture_content = should_capture_content_on_spans()
        upload_content = should_upload_content()
        if capture_content or upload_content:
            updated_records = [
                {
                    "content": update_records[0]["content"]["text"],
                    "id": update_records[0]["memoryRecordId"],
                    "metadata": {"author": update_records[0]["metadata"]["author"]["stringValue"]},
                }
            ]
            if capture_content:
                span.set_attribute("gen_ai.memory.records", updated_records)
            if upload_content:
                span.set_attribute(
                    "gen_ai.memory.records_ref",
                    _upload_json("update_memory.records.json", updated_records),
                )
    return memory_record_id


def run_search_memory_reference(client, memory_id):
    """Scenario: AgentCore RetrieveMemoryRecords."""
    print("  [search_memory] Bedrock AgentCore RetrieveMemoryRecords")
    search_criteria = {
        "searchQuery": QUERY_TEXT,
        "memoryStrategyId": MEMORY_STRATEGY_ID,
        "topK": 3,
    }

    host, port = mock_server_host_port(MOCK_BASE_URL)
    span_attributes = {
        "gen_ai.operation.name": "search_memory",
        "gen_ai.provider.name": "aws.bedrock",
        "gen_ai.memory.store.id": memory_id,
    }
    if host:
        span_attributes["server.address"] = host
    if port is not None:
        span_attributes["server.port"] = port
    with _reference_tracer.start_as_current_span(
        "search_memory", kind=SpanKind.CLIENT, attributes=span_attributes
    ) as span:
        if should_capture_content_on_spans():
            span.set_attribute("gen_ai.memory.query.text", search_criteria["searchQuery"])
        if should_upload_content():
            span.set_attribute(
                "gen_ai.memory.query.text_ref",
                _upload_json("search_memory.query.text.json", search_criteria["searchQuery"]),
            )
        response = client.retrieve_memory_records(
            memoryId=memory_id,
            namespace=NAMESPACE,
            searchCriteria=search_criteria,
        )
        memory_records = []
        for summary in response["memoryRecordSummaries"]:
            memory_records.append(
                {
                    "content": summary["content"]["text"],
                    "id": summary["memoryRecordId"],
                    "score": summary["score"],
                    "metadata": {
                        "author": summary["metadata"]["author"]["stringValue"],
                        "namespace": summary["namespaces"][0],
                    },
                }
            )
        span.set_attribute("gen_ai.memory.record.count", len(memory_records))
        if should_capture_content_on_spans():
            span.set_attribute("gen_ai.memory.records", memory_records)
        if should_upload_content():
            span.set_attribute(
                "gen_ai.memory.records_ref",
                _upload_json("search_memory.records.json", memory_records),
            )


def run_delete_memory_reference(client, memory_id, memory_record_id):
    """Scenario: AgentCore DeleteMemoryRecord."""
    print("  [delete_memory] Bedrock AgentCore DeleteMemoryRecord")
    host, port = mock_server_host_port(MOCK_BASE_URL)
    span_attributes = {
        "gen_ai.operation.name": "delete_memory",
        "gen_ai.provider.name": "aws.bedrock",
        "gen_ai.memory.store.id": memory_id,
    }
    if host:
        span_attributes["server.address"] = host
    if port is not None:
        span_attributes["server.port"] = port
    with _reference_tracer.start_as_current_span(
        "delete_memory", kind=SpanKind.CLIENT, attributes=span_attributes
    ) as span:
        span.set_attribute("gen_ai.memory.record.id", memory_record_id)
        span.set_attribute("gen_ai.memory.record.count", 1)
        client.delete_memory_record(
            memoryId=memory_id,
            memoryRecordId=memory_record_id,
        )


def run_delete_memory_store_reference(client, memory_id):
    """Scenario: Bedrock AgentCore delete_memory_store operation."""
    print("  [delete_memory_store] Bedrock AgentCore delete_memory_store")
    client_token = "delete-memory-store-token"
    host, port = mock_server_host_port(MOCK_BASE_URL)
    span_attributes = {
        "gen_ai.operation.name": "delete_memory_store",
        "gen_ai.provider.name": "aws.bedrock",
        "gen_ai.memory.store.id": memory_id,
    }
    if host:
        span_attributes["server.address"] = host
    if port is not None:
        span_attributes["server.port"] = port
    with _reference_tracer.start_as_current_span(
        "delete_memory_store", kind=SpanKind.CLIENT, attributes=span_attributes
    ):
        client.delete_memory(
            memoryId=memory_id,
            clientToken=client_token,
        )


def main(*, upload_only: bool = False, without_user: bool = False):
    print("=== Reference Implementation: AWS Bedrock AgentCore ===")
    os.environ["OTEL_INSTRUMENTATION_GENAI_CAPTURE_CONTENT"] = "NO_CONTENT" if upload_only else "SPAN_ONLY"
    os.environ["OTEL_INSTRUMENTATION_GENAI_CONTENT_HOOK"] = "upload"
    tp, lp, mp = setup_otel()

    data_client = create_agentcore_data_client()
    if without_user:
        run_invoke_agent_reference(data_client)
        flush_and_shutdown(tp, lp, mp)
        return

    if not upload_only:
        run_invoke_agent_reference(data_client, user_id="usr_7f32a")
    control_client = create_agentcore_control_client()
    memory_id = run_create_memory_store_reference(control_client)
    memory_record_id = run_create_and_update_memory_reference(data_client, memory_id)
    run_search_memory_reference(data_client, memory_id)
    run_delete_memory_reference(data_client, memory_id, memory_record_id)
    run_delete_memory_store_reference(control_client, memory_id)

    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--upload-only", action="store_true")
    main(upload_only=parser.parse_args().upload_only)
