"""Verify the committed data files survive into the reports.

How a run is reduced into ``data.json`` is the conformance runner's business
and is tested there; what is left here is this repo's own view of it -- the
specs the reports are built from, and the mapping from the registry names a
data file uses onto the shorter keys the reports address signals by.

Runnable directly (``python tests/test_metrics.py``) or under pytest.
"""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from semconv_genai.data_files import _normalize_scenario_data_entry, load_scenario_data_files
from semconv_genai.report import SEMCONV_DOC_LINKS, _entities_of, _render_signal_section, generate_index_markdown
from semconv_genai.semconv_model import entity_specs, metric_specs, span_specs

_TOOL_CALLS = "gen_ai.invoke_agent.tool_calls"
_INFERENCE_CALLS = "gen_ai.invoke_agent.inference_calls"
_INFERENCE_USAGE_COUNTERS = (
    "gen_ai.client.inference.usage.input_tokens",
    "gen_ai.client.inference.usage.output_tokens",
    "gen_ai.client.inference.usage.cache_read.input_tokens",
    "gen_ai.client.inference.usage.cache_write.input_tokens",
    "gen_ai.client.inference.usage.reasoning.output_tokens",
)
_INFERENCE_USAGE_ROLLUP_COUNTERS = (
    "gen_ai.client.inference.usage.rollup.input_tokens",
    "gen_ai.client.inference.usage.rollup.output_tokens",
)


def test_metric_specs_expose_conditionally_required_agent_name():
    specs = metric_specs()
    assert specs, "expected at least one tracked metric"
    for name in (_INFERENCE_CALLS, _TOOL_CALLS, *_INFERENCE_USAGE_COUNTERS):
        assert "gen_ai.agent.name" in specs[name].conditionally_required, name
    for name in _INFERENCE_USAGE_ROLLUP_COUNTERS:
        assert "gen_ai.agent.name" in specs[name].required, name


def test_metric_specs_are_named_as_the_registry_names_them():
    for name, spec in metric_specs().items():
        assert spec.registry_id == name, name


def test_committed_google_adk_metrics_round_trip():
    entries = {e.library: e for e in load_scenario_data_files()}
    adk = entries["google-adk"]
    for name in (_INFERENCE_CALLS, _TOOL_CALLS):
        assert adk.metrics[name]["gen_ai.agent.name"] == "present", name


def test_inference_scenarios_report_inference_duration():
    entries = {entry.library: entry for entry in load_scenario_data_files()}
    for library in ("agent-framework", "anthropic", "groq"):
        metrics = entries[library].metrics
        assert "gen_ai.client.inference.duration" in metrics, library
        assert "gen_ai.client.operation.duration" not in metrics, library
        assert metrics["gen_ai.client.inference.duration"]["gen_ai.operation.name"] == "present", library
        assert metrics["gen_ai.client.inference.duration"]["gen_ai.provider.name"] == "present", library


def test_embeddings_scenarios_report_embeddings_metrics():
    entries = {entry.library: entry for entry in load_scenario_data_files()}
    libraries = (
        "aws-bedrock",
        "azure-ai-inference",
        "azure-openai",
        "cohere",
        "google-genai",
        "litellm",
        "mistralai",
        "openai",
    )
    for library in libraries:
        metrics = entries[library].metrics
        assert "gen_ai.client.embeddings.duration" in metrics, library
        assert metrics["gen_ai.client.embeddings.duration"]["gen_ai.operation.name"] == "present", library
    for library in set(libraries) - {"google-genai"}:
        assert "gen_ai.client.embeddings.operation.input_tokens" in entries[library].metrics, library


def test_execute_tool_scenario_reports_duration():
    entries = load_scenario_data_files()
    adk = next(entry for entry in entries if entry.library == "google-adk")
    for attribute in ("error.type", "gen_ai.agent.name", "gen_ai.tool.name", "gen_ai.tool.type"):
        assert adk.metrics["gen_ai.execute_tool.duration"][attribute] == "present", attribute
    assert (
        "| [Execute Tool Duration](reports/gen-ai-execute-tool-duration-metric.md) | google-adk |"
        in generate_index_markdown(entries)
    )
    assert (
        SEMCONV_DOC_LINKS["gen_ai.execute_tool.duration"]
        == "../../docs/gen-ai/execute-tool.md#metric-gen_aiexecute_toolduration"
    )


def test_retrieval_scenarios_report_retrieval_metrics():
    entries = {entry.library: entry for entry in load_scenario_data_files()}
    for library in ("haystack", "langchain", "llamaindex"):
        metrics = entries[library].metrics
        assert "gen_ai.client.operation.duration" not in metrics, library
        assert metrics["gen_ai.retrieval.duration"]["gen_ai.operation.name"] == "present", library
    assert entries["llamaindex"].metrics["gen_ai.retrieval.duration"]["error.type"] == "present"


def test_invoke_agent_client_scenarios_report_invoke_agent_duration():
    entries = {entry.library: entry for entry in load_scenario_data_files()}
    for library in ("aws-bedrock-agent", "azure-ai-foundry", "google-genai", "openai-assistants"):
        metrics = entries[library].metrics
        assert "gen_ai.client.invoke_agent.duration" in metrics, library
        assert metrics["gen_ai.client.invoke_agent.duration"]["gen_ai.operation.name"] == "present", library


def test_entity_specs_expose_required_id():
    specs = entity_specs()
    assert "gen_ai.main_agent" in specs
    assert "gen_ai.main_agent.id" in specs["gen_ai.main_agent"].required


def test_entities_keep_their_registry_names():
    entry = _normalize_scenario_data_entry(
        {"entities": {"gen_ai.main_agent": ["gen_ai.main_agent.id"]}},
        "fake",
    )
    assert entry.entities["gen_ai.main_agent"]["gen_ai.main_agent.id"] == "present"


def test_entities_with_sections_round_trip():
    entry = _normalize_scenario_data_entry(
        {
            "entities": {
                "gen_ai.main_agent": {
                    "identity": ["gen_ai.main_agent.id"],
                    "description": ["gen_ai.main_agent.description", "gen_ai.main_agent.name"],
                }
            }
        },
        "fake",
    )
    assert entry.entities["gen_ai.main_agent"]["gen_ai.main_agent.id"] == "present"
    assert entry.entities["gen_ai.main_agent"]["gen_ai.main_agent.description"] == "present"
    assert entry.entities["gen_ai.main_agent"]["gen_ai.main_agent.name"] == "present"


def test_scenarios_for_one_library_merge_entities():
    with TemporaryDirectory() as directory:
        scenarios = Path(directory)
        for name, attributes in {
            "first": ["gen_ai.main_agent.id"],
            "second": ["gen_ai.main_agent.name"],
        }.items():
            scenario = scenarios / name
            scenario.mkdir()
            (scenario / "conformance.yaml").write_text("instrumented_library: shared\n", encoding="utf-8")
            (scenario / "data.json").write_text(
                json.dumps({"entities": {"gen_ai.main_agent": attributes}}),
                encoding="utf-8",
            )
        with patch("semconv_genai.data_files.SCENARIOS_DIR", scenarios):
            entries = load_scenario_data_files()

    assert len(entries) == 1
    assert entries[0].library == "shared"
    entity = entries[0].entities["gen_ai.main_agent"]
    assert entity["gen_ai.main_agent.id"] == "present"
    assert entity["gen_ai.main_agent.name"] == "present"
    assert entity["gen_ai.main_agent.description"] == "absent"
    sources = entries[0].sources["entities"]["gen_ai.main_agent"]
    assert sources["gen_ai.main_agent.id"] == ("first",)
    assert sources["gen_ai.main_agent.name"] == ("second",)


def test_report_links_attributes_to_contributing_scenarios():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        scenarios = root / "scenarios"
        reports = root / "reports"
        reports.mkdir()
        for name, attributes in {
            "first": ["gen_ai.main_agent.id"],
            "second": ["gen_ai.main_agent.name"],
        }.items():
            scenario = scenarios / name
            scenario.mkdir(parents=True)
            (scenario / "conformance.yaml").write_text("instrumented_library: shared\n", encoding="utf-8")
            (scenario / "scenario.py").write_text("", encoding="utf-8")
            (scenario / "data.json").write_text(
                json.dumps({"entities": {"gen_ai.main_agent": attributes}}),
                encoding="utf-8",
            )
        with (
            patch("semconv_genai.data_files.SCENARIOS_DIR", scenarios),
            patch("semconv_genai.report.SCENARIOS_DIR", scenarios),
        ):
            entries = load_scenario_data_files()
            lines = _render_signal_section(
                entries,
                "gen_ai.main_agent",
                entity_specs()["gen_ai.main_agent"],
                reports,
                "Entity",
                _entities_of,
            )

    report = "\n".join(lines)
    assert "[shared][shared@first]" in report
    assert "[shared][shared@second]" in report
    assert "[shared@first]: ../scenarios/first/scenario.py" in report
    assert "[shared@second]: ../scenarios/second/scenario.py" in report


def test_registry_span_names_map_onto_report_keys():
    """A data file names spans as the registry does; reports use short keys."""
    entry = _normalize_scenario_data_entry(
        {"spans": {"gen_ai.client.inference": ["gen_ai.operation.name"]}},
        "fake",
    )
    assert set(entry.spans) == {"inference"}
    assert entry.spans["inference"]["gen_ai.operation.name"] == "present"
    # Everything else the span type declares is reported as absent, not missing.
    assert entry.spans["inference"]["gen_ai.provider.name"] == "absent"


def test_events_keep_their_registry_names():
    entry = _normalize_scenario_data_entry(
        {"events": {"gen_ai.evaluation.result": ["gen_ai.evaluation.name"]}},
        "fake",
    )
    assert entry.events["gen_ai.evaluation.result"]["gen_ai.evaluation.name"] == "present"


def test_span_types_absent_from_a_data_file_are_not_reported():
    entry = _normalize_scenario_data_entry({"spans": {}}, "fake")
    assert entry.spans == {}


def test_span_specs_are_named_in_recognized_registry_namespaces():
    for key, spec in span_specs().items():
        assert spec.registry_id.startswith(("a2a.", "gen_ai.", "mcp.")), key


def test_mcp_scenario_reports_operation_duration_without_prompt_variables():
    entries = {entry.library: entry for entry in load_scenario_data_files()}
    mcp_entry = entries["mcp"]
    for span_key in ("mcp_client", "mcp_server"):
        assert mcp_entry.spans[span_key]["gen_ai.prompt.name"] == "present", span_key
        assert mcp_entry.spans[span_key]["gen_ai.prompt.variables"] == "present", span_key
    for metric_name in ("mcp.client.operation.duration", "mcp.server.operation.duration"):
        assert mcp_entry.metrics[metric_name]["gen_ai.prompt.name"] == "present", metric_name
        assert "gen_ai.prompt.variables" not in mcp_entry.metrics[metric_name], metric_name


if __name__ == "__main__":
    test_metric_specs_expose_conditionally_required_agent_name()
    test_metric_specs_are_named_as_the_registry_names_them()
    test_committed_google_adk_metrics_round_trip()
    test_inference_scenarios_report_inference_duration()
    test_embeddings_scenarios_report_embeddings_metrics()
    test_invoke_agent_client_scenarios_report_invoke_agent_duration()
    test_execute_tool_scenario_reports_duration()
    test_entity_specs_expose_required_id()
    test_entities_keep_their_registry_names()
    test_entities_with_sections_round_trip()
    test_scenarios_for_one_library_merge_entities()
    test_report_links_attributes_to_contributing_scenarios()
    test_registry_span_names_map_onto_report_keys()
    test_events_keep_their_registry_names()
    test_span_types_absent_from_a_data_file_are_not_reported()
    test_span_specs_are_named_in_recognized_registry_namespaces()
    test_mcp_scenario_reports_operation_duration_without_prompt_variables()
    print("ok")
