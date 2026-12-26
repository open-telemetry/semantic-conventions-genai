"""Reference implementation for LlamaIndex."""

import os
import time
from unittest.mock import patch

from opentelemetry._logs import SeverityNumber
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode
from reference_shared import (
    flush_and_shutdown,
    reference_event_logger,
    reference_meter,
    reference_tracer,
    setup_otel,
)

MOCK_BASE_URL = os.environ["MOCK_LLM_URL"] + "/v1"
EMBEDDING_MODEL = "text-embedding-3-small"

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


def run_agent_reference(llm):
    """Scenario: agent with tool calling and reference implementation."""
    print("  [chat_tool_call] agent with tool calling (reference implementation)")
    import llama_index.core.tools.calling as tool_calling
    from llama_index.core.llms.llm import ToolSelection
    from llama_index.core.tools import FunctionTool

    def get_weather(location: str) -> str:
        """Get the current weather for a location."""
        if not location:
            raise ValueError("Location is required")
        return "Sunny, 72°F"

    weather_tool = FunctionTool.from_defaults(fn=get_weather)
    original_call_tool_with_selection = tool_calling.call_tool_with_selection

    def _call_tool_with_span(tool_call, tools, verbose=False):
        tool = next((t for t in reversed(tools) if t.metadata.name == tool_call.tool_name), None)
        if tool is None:
            # Let LlamaIndex report the lookup failure. No tool ran.
            return original_call_tool_with_selection(tool_call, tools, verbose=verbose)

        metric_attributes = {"gen_ai.tool.name": tool_call.tool_name, "gen_ai.tool.type": "function"}
        start_time = time.time_ns()
        start = time.perf_counter_ns()
        with _reference_tracer.start_as_current_span(
            f"execute_tool {tool_call.tool_name}",
            attributes={"gen_ai.operation.name": "execute_tool", **metric_attributes},
            start_time=start_time,
            record_exception=False,
            end_on_exit=False,
        ) as tool_span:
            exception = None
            try:
                if tool_call.tool_id:
                    tool_span.set_attribute("gen_ai.tool.call.id", tool_call.tool_id)
                tool_span.set_attribute("gen_ai.tool.call.arguments", tool_call.tool_kwargs)
                tool_span.set_attribute("gen_ai.tool.description", tool.metadata.description)
                result = original_call_tool_with_selection(tool_call, tools, verbose=verbose)
                tool_span.set_attribute("gen_ai.tool.call.result", {"value": result.raw_output})
                if result.is_error:
                    exception = result.exception
                    if exception is None:
                        metric_attributes["error.type"] = "_OTHER"
                        tool_span.set_attribute("error.type", "_OTHER")
                        tool_span.set_status(StatusCode.ERROR)
                return result
            except Exception as exc:
                exception = exc
                raise
            finally:
                if exception is not None:
                    error_type = f"{type(exception).__module__}.{type(exception).__qualname__}"
                    metric_attributes["error.type"] = error_type
                    tool_span.set_attribute("error.type", error_type)
                    tool_span.set_status(StatusCode.ERROR, str(exception))
                    reference_event_logger().emit(
                        event_name="gen_ai.execute_tool.exception",
                        severity_number=SeverityNumber.WARN,
                        exception=exception,
                    )
                elapsed = time.perf_counter_ns() - start
                tool_span.end(end_time=start_time + elapsed)
                _tool_duration.record(elapsed / 1_000_000_000, metric_attributes)

    with patch.object(tool_calling, "call_tool_with_selection", _call_tool_with_span):
        response = llm.predict_and_call(
            tools=[weather_tool],
            user_msg="What's the weather in Seattle?",
            verbose=False,
        )
        # LlamaIndex returns tool exceptions in ToolOutput instead of raising them.
        selection = ToolSelection(
            tool_id="call_empty_location", tool_name=weather_tool.metadata.name, tool_kwargs={"location": ""}
        )
        result = tool_calling.call_tool_with_selection(selection, [weather_tool])
        assert result.is_error and isinstance(result.exception, ValueError)
        try:
            tool_calling.call_tool_with_selection(selection, [])
        except KeyError as exc:
            assert exc.args == (selection.tool_name,)
        else:
            raise AssertionError("Expected LlamaIndex to reject the missing tool")
    print(f"    -> {str(response)[:60]}")


def retrieve_reference(retriever, query_text):
    """Wrap a LlamaIndex retriever call in a retrieval span and duration metric."""
    # The query embeddings call inside retrieve() belongs to the embeddings
    # instrumentation, so the retrieval span carries no provider, model, or server.
    metric_attributes = {"gen_ai.operation.name": "retrieval"}
    start_time = time.perf_counter()
    with _reference_tracer.start_as_current_span(
        "retrieval", attributes=metric_attributes, record_exception=False
    ) as span:
        try:
            span.set_attribute("gen_ai.retrieval.top_k", retriever.similarity_top_k)
            span.set_attribute("gen_ai.retrieval.query.text", query_text)
            nodes = retriever.retrieve(query_text)
            span.set_attribute(
                "gen_ai.retrieval.documents",
                [{"id": node.node_id, "score": node.score} for node in nodes],
            )
            return nodes
        except Exception as e:
            span.set_status(StatusCode.ERROR, str(e))
            span.set_attribute("error.type", type(e).__qualname__)
            metric_attributes = {**metric_attributes, "error.type": type(e).__qualname__}
            raise
        finally:
            _retrieval_duration.record(time.perf_counter() - start_time, metric_attributes)


def build_index():
    from llama_index.core import Document, VectorStoreIndex
    from llama_index.embeddings.openai import OpenAIEmbedding

    documents = [
        Document(text="Seattle weather is rainy and cool."),
        Document(text="Paris weather is mild and breezy."),
        Document(text="London weather is cloudy and damp."),
    ]
    embed_model = OpenAIEmbedding(
        model_name=EMBEDDING_MODEL,
        api_base=MOCK_BASE_URL,
        api_key="mock-key",
    )
    return VectorStoreIndex.from_documents(documents, embed_model=embed_model)


def run_retrieval_reference(index):
    """Scenario: vector retrieval via LlamaIndex retriever with reference implementation."""
    print("  [retrieval] vector retrieval (reference implementation)")
    nodes = retrieve_reference(index.as_retriever(similarity_top_k=2), "Seattle weather")
    print(f"    -> {nodes[0].text[:60]}")


def run_retrieval_error_reference(index):
    """Scenario: retrieval fails when the query embeddings call is rejected."""
    print("  [retrieval] query embeddings error (reference implementation)")
    import httpx
    import openai
    from llama_index.embeddings.openai import OpenAIEmbedding

    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            400,
            json={"error": {"message": "Invalid input", "type": "invalid_request_error", "code": "invalid_input"}},
        )
    )
    failing_embed_model = OpenAIEmbedding(
        model_name=EMBEDDING_MODEL,
        api_base=MOCK_BASE_URL,
        api_key="mock-key",
        max_retries=0,
        http_client=httpx.Client(transport=transport),
    )
    retriever = index.as_retriever(similarity_top_k=1, embed_model=failing_embed_model)
    try:
        retrieve_reference(retriever, "Seattle weather")
    except openai.BadRequestError:
        print("    -> retrieval failed as expected")
    else:
        raise AssertionError("Expected the query embeddings request to be rejected")


def main():
    print("=== Reference Implementation: LlamaIndex Reference Implementation ===")

    tp, lp, mp = setup_otel()

    from llama_index.llms.openai import OpenAI as LlamaOpenAI

    request_model = "gpt-4o-mini"
    request_temperature = 0.1
    llm = LlamaOpenAI(
        model=request_model,
        temperature=request_temperature,
        api_base=MOCK_BASE_URL,
        api_key="mock-key",
    )

    span_exporter = InMemorySpanExporter()
    tp.add_span_processor(SimpleSpanProcessor(span_exporter))
    with patch.object(_tool_duration, "record", wraps=_tool_duration.record) as durations:
        run_agent_reference(llm)

    tool_spans = [
        span
        for span in span_exporter.get_finished_spans()
        if span.attributes.get("gen_ai.operation.name") == "execute_tool"
    ]
    success, failed = tool_spans
    assert "error.type" not in success.attributes
    assert failed.status.status_code == StatusCode.ERROR
    assert failed.attributes["error.type"] == "builtins.ValueError"
    for span, measurement in zip(tool_spans, durations.call_args_list, strict=True):
        duration, attributes = measurement.args
        assert duration == (span.end_time - span.start_time) / 1_000_000_000
        expected = {key: span.attributes[key] for key in ("gen_ai.tool.name", "gen_ai.tool.type")}
        if "error.type" in span.attributes:
            expected["error.type"] = span.attributes["error.type"]
        assert attributes == expected

    index = build_index()
    run_retrieval_reference(index)
    run_retrieval_error_reference(index)

    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()
