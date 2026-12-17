"""Reference implementation for Haystack retrieval and workflow execution."""

import time

from haystack import Document, Pipeline
from haystack.components.builders import PromptBuilder
from haystack.components.retrievers.in_memory import InMemoryBM25Retriever
from haystack.document_stores.in_memory import InMemoryDocumentStore
from haystack.telemetry._telemetry import telemetry
from opentelemetry.trace import StatusCode, use_span
from reference_shared import (
    flush_and_shutdown,
    invocation_scope,
    is_root_invocation,
    reference_meter,
    reference_tracer,
    setup_otel,
)

SEATTLE_DOCUMENT = "Seattle weather is rainy and cool."

_reference_tracer = reference_tracer()
_reference_meter = reference_meter()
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

_workflow_duration = _reference_meter.create_histogram(
    "gen_ai.invoke_agent.duration",
    unit="s",
    description="The end-to-end duration of a single in-process agent, workflow, or framework entrypoint invocation.",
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


def run_retrieval(document_store: InMemoryDocumentStore, query_text: str) -> None:
    """Scenario: in-memory document retrieval via Haystack with reference implementation."""
    print("  [retrieval] in-memory document retrieval (reference implementation)")
    retriever = InMemoryBM25Retriever(document_store=document_store, top_k=2)
    # run() accepts a per-call top_k that overrides the component setting.
    top_k = 1

    metric_attributes = {"gen_ai.operation.name": "retrieval"}
    start_time = time.perf_counter()
    with _reference_tracer.start_as_current_span(
        "retrieval", attributes=metric_attributes, record_exception=False
    ) as span:
        try:
            span.set_attribute("gen_ai.retrieval.top_k", top_k)
            span.set_attribute("gen_ai.retrieval.query.text", query_text)
            result = retriever.run(query=query_text, top_k=top_k)
            documents = result["documents"]
            span.set_attribute(
                "gen_ai.retrieval.documents",
                [{"id": document.id, "score": document.score} for document in documents],
            )
            print(f"    -> {documents[0].content[:60]}")
        except Exception as e:
            span.set_status(StatusCode.ERROR, str(e))
            span.set_attribute("error.type", type(e).__qualname__)
            metric_attributes = {**metric_attributes, "error.type": type(e).__qualname__}
            raise
        finally:
            _retrieval_duration.record(time.perf_counter() - start_time, metric_attributes)


def run_workflow(document_store: InMemoryDocumentStore, query_text: str) -> None:
    """Scenario: pipeline execution with a retrieval-to-prompt graph."""
    print("  [workflow] Haystack retrieval-to-prompt pipeline (reference implementation)")
    pipeline = Pipeline()
    pipeline.add_component("retriever", InMemoryBM25Retriever(document_store=document_store))
    pipeline.add_component(
        "prompt_builder",
        PromptBuilder(
            template="Context: {% for document in documents %}{{ document.content }}{% endfor %}",
            required_variables=["documents"],
        ),
    )
    pipeline.connect("retriever.documents", "prompt_builder.documents")

    span_attributes: dict[str, str | bool] = {"gen_ai.operation.name": "invoke_workflow"}
    if is_root_invocation():
        span_attributes["gen_ai.agent.invocation.root"] = True
    start_time = time.time_ns()
    start_tick = time.perf_counter_ns()
    span = _reference_tracer.start_span("invoke_workflow", attributes=span_attributes, start_time=start_time)
    try:
        with use_span(span), invocation_scope():
            result = pipeline.run({"retriever": {"query": query_text, "top_k": 1}})
    except Exception as error:
        error_type = type(error).__qualname__
        span.set_attribute("error.type", error_type)
        span_attributes["error.type"] = error_type
        raise
    finally:
        elapsed_ns = time.perf_counter_ns() - start_tick
        span.end(end_time=start_time + elapsed_ns)
        _workflow_duration.record(elapsed_ns / 1_000_000_000, span_attributes)

    prompt = result["prompt_builder"]["prompt"]
    assert prompt == f"Context: {SEATTLE_DOCUMENT}", prompt
    print(f"    -> {prompt}")


def main():
    assert telemetry is None, "Haystack usage telemetry must be disabled before import"
    print("=== Reference Implementation: Haystack ===")
    document_store = InMemoryDocumentStore()
    document_store.write_documents(
        [
            Document(content=SEATTLE_DOCUMENT),
            Document(content="Paris weather is mild and breezy."),
            Document(content="London weather is cloudy and damp."),
        ]
    )
    query_text = "Seattle weather"
    tp, lp, mp = setup_otel()
    run_retrieval(document_store, query_text)
    run_workflow(document_store, query_text)

    flush_and_shutdown(tp, lp, mp)


if __name__ == "__main__":
    main()
