#!/usr/bin/env python3
"""Report generation: README.md index and per-type detail pages.

Usage:
    uv run update-reports [--output FILE]
    python -m semconv_genai.report [--output FILE]

Builds deterministic markdown pages from committed scenarios/*/data.json files:
  - Injects a summary index between markers in README.md.
  - Writes one detail page per span/event type under reports/.
"""

from __future__ import annotations

import argparse
import os
from collections.abc import Callable
from pathlib import Path

from semconv_genai import (
    REFERENCE_ROOT,
    SCENARIOS_DIR,
)
from semconv_genai.attribute_spec import AttributeSpec, RequirementLevel
from semconv_genai.data_files import (
    ENTITY_TYPE_ORDER,
    EVENT_TYPE_ORDER,
    SPAN_TYPE_ORDER,
    ScenarioDataEntry,
    load_scenario_data_files,
    metric_type_order,
)
from semconv_genai.semconv_model import (
    entity_specs,
    event_specs,
    metric_specs,
    span_specs,
)

# ── Report page generation ───────────────────────────────────────────


DISPLAY_HIDDEN_ATTRS = frozenset({"error.type"})
EMPTY_TABLE_VALUE = "(none)"

OUTPUT_FILE = REFERENCE_ROOT / "README.md"
BEGIN_MARKER = "<!-- status:begin -->"
END_MARKER = "<!-- status:end -->"
LEVEL_ORDER = (
    RequirementLevel.REQUIRED,
    RequirementLevel.CONDITIONALLY_REQUIRED,
    RequirementLevel.RECOMMENDED,
    RequirementLevel.OPT_IN,
)
LEVEL_LABELS = {
    RequirementLevel.REQUIRED: "Required",
    RequirementLevel.CONDITIONALLY_REQUIRED: "Conditionally Required",
    RequirementLevel.RECOMMENDED: "Recommended",
    RequirementLevel.OPT_IN: "Opt-In",
}


def _spans_of(entry: ScenarioDataEntry) -> dict[str, dict[str, str]]:
    return entry.spans


def _events_of(entry: ScenarioDataEntry) -> dict[str, dict[str, str]]:
    return entry.events


def _entities_of(entry: ScenarioDataEntry) -> dict[str, dict[str, str]]:
    return entry.entities


def _metrics_of(entry: ScenarioDataEntry) -> dict[str, dict[str, str]]:
    return entry.metrics


# Relative paths from reports/ to the semantic convention doc page + anchor.
SEMCONV_DOC_LINKS: dict[str, str] = {
    "a2a_client": "../../docs/a2a/registry/spans/a2a.client.md",
    "a2a_server": "../../docs/a2a/registry/spans/a2a.server.md",
    "mcp_client": "../../docs/mcp/registry/spans/mcp.client.md",
    "mcp_server": "../../docs/mcp/registry/spans/mcp.server.md",
    "create_agent": "../../docs/gen-ai/registry/spans/gen_ai.create_agent.client.md",
    "invoke_agent_client": "../../docs/gen-ai/registry/spans/gen_ai.client.invoke_agent.md",
    "invoke_agent_internal": "../../docs/gen-ai/registry/spans/gen_ai.invoke_agent.internal.md",
    "plan": "../../docs/gen-ai/registry/spans/gen_ai.plan.internal.md",
    "inference": "../../docs/gen-ai/registry/spans/gen_ai.client.inference.md",
    "embeddings": "../../docs/gen-ai/registry/spans/gen_ai.client.embeddings.md",
    "retrieval": "../../docs/gen-ai/registry/spans/gen_ai.retrieval.md",
    "fetch_response": "../../docs/gen-ai/registry/spans/gen_ai.fetch_response.client.md",
    "memory": "../../docs/gen-ai/registry/spans/gen_ai.memory.client.md",
    "execute_tool": "../../docs/gen-ai/registry/spans/gen_ai.execute_tool.md",
    "gen_ai.client.embeddings.exception": "../../docs/gen-ai/registry/events/gen_ai.client.embeddings.exception.md",
    "gen_ai.client.fetch_response.exception": "../../docs/gen-ai/registry/events/gen_ai.client.fetch_response.exception.md",
    "gen_ai.client.inference.exception": "../../docs/gen-ai/registry/events/gen_ai.client.inference.exception.md",
    "gen_ai.client.inference.operation.details": "../../docs/gen-ai/registry/events/gen_ai.client.inference.operation.details.md",
    "gen_ai.client.invoke_agent.exception": "../../docs/gen-ai/registry/events/gen_ai.client.invoke_agent.exception.md",
    "gen_ai.evaluation.result": "../../docs/gen-ai/registry/events/gen_ai.evaluation.result.md",
    "gen_ai.execute_tool.exception": "../../docs/gen-ai/registry/events/gen_ai.execute_tool.exception.md",
    "gen_ai.invoke_agent.exception": "../../docs/gen-ai/registry/events/gen_ai.invoke_agent.exception.md",
    "gen_ai.main_agent": "../../docs/gen-ai/registry/entities/gen_ai.main_agent.md",
    "gen_ai.client.inference.usage.input_tokens": "../../docs/gen-ai/registry/metrics/gen_ai.client.inference.usage.input_tokens.md",
    "gen_ai.client.inference.usage.output_tokens": "../../docs/gen-ai/registry/metrics/gen_ai.client.inference.usage.output_tokens.md",
    "gen_ai.client.inference.usage.cache_read.input_tokens": "../../docs/gen-ai/registry/metrics/gen_ai.client.inference.usage.cache_read.input_tokens.md",
    "gen_ai.client.inference.usage.cache_write.input_tokens": "../../docs/gen-ai/registry/metrics/gen_ai.client.inference.usage.cache_write.input_tokens.md",
    "gen_ai.client.inference.usage.reasoning.output_tokens": "../../docs/gen-ai/registry/metrics/gen_ai.client.inference.usage.reasoning.output_tokens.md",
    "gen_ai.client.inference.operation.input_tokens": "../../docs/gen-ai/registry/metrics/gen_ai.client.inference.operation.input_tokens.md",
    "gen_ai.client.inference.operation.output_tokens": "../../docs/gen-ai/registry/metrics/gen_ai.client.inference.operation.output_tokens.md",
    "gen_ai.client.operation.duration": "../../docs/gen-ai/registry/metrics/gen_ai.client.operation.duration.md",
    "gen_ai.client.inference.duration": "../../docs/gen-ai/registry/metrics/gen_ai.client.inference.duration.md",
    "gen_ai.client.inference.time_to_first_chunk": "../../docs/gen-ai/registry/metrics/gen_ai.client.inference.time_to_first_chunk.md",
    "gen_ai.client.inference.time_per_output_chunk": "../../docs/gen-ai/registry/metrics/gen_ai.client.inference.time_per_output_chunk.md",
    "gen_ai.client.embeddings.duration": "../../docs/gen-ai/registry/metrics/gen_ai.client.embeddings.duration.md",
    "gen_ai.client.embeddings.operation.input_tokens": "../../docs/gen-ai/registry/metrics/gen_ai.client.embeddings.operation.input_tokens.md",
    "gen_ai.client.realtime_inference.duration": "../../docs/gen-ai/registry/metrics/gen_ai.client.realtime_inference.duration.md",
    "gen_ai.client.realtime_inference.usage.input_tokens": "../../docs/gen-ai/registry/metrics/gen_ai.client.realtime_inference.usage.input_tokens.md",
    "gen_ai.client.realtime_inference.usage.output_tokens": "../../docs/gen-ai/registry/metrics/gen_ai.client.realtime_inference.usage.output_tokens.md",
    "gen_ai.client.realtime_inference.usage.cache_read.input_tokens": "../../docs/gen-ai/registry/metrics/gen_ai.client.realtime_inference.usage.cache_read.input_tokens.md",
    "gen_ai.client.realtime_inference.usage.reasoning.output_tokens": "../../docs/gen-ai/registry/metrics/gen_ai.client.realtime_inference.usage.reasoning.output_tokens.md",
    "gen_ai.server.request.duration": "../../docs/gen-ai/registry/metrics/gen_ai.server.request.duration.md",
    "gen_ai.server.time_to_first_token": "../../docs/gen-ai/registry/metrics/gen_ai.server.time_to_first_token.md",
    "gen_ai.server.time_per_output_token": "../../docs/gen-ai/registry/metrics/gen_ai.server.time_per_output_token.md",
    "gen_ai.execute_tool.duration": "../../docs/gen-ai/registry/metrics/gen_ai.execute_tool.duration.md",
    "gen_ai.retrieval.duration": "../../docs/gen-ai/registry/metrics/gen_ai.retrieval.duration.md",
    "gen_ai.client.invoke_agent.duration": "../../docs/gen-ai/registry/metrics/gen_ai.client.invoke_agent.duration.md",
    "gen_ai.invoke_agent.duration": "../../docs/gen-ai/registry/metrics/gen_ai.invoke_agent.duration.md",
    "gen_ai.invoke_agent.inference_calls": "../../docs/gen-ai/registry/metrics/gen_ai.invoke_agent.inference_calls.md",
    "gen_ai.invoke_agent.tool_calls": "../../docs/gen-ai/registry/metrics/gen_ai.invoke_agent.tool_calls.md",
    "mcp.client.operation.duration": "../../docs/mcp/registry/metrics/mcp.client.operation.duration.md",
    "mcp.server.operation.duration": "../../docs/mcp/registry/metrics/mcp.server.operation.duration.md",
    "mcp.client.session.duration": "../../docs/mcp/registry/metrics/mcp.client.session.duration.md",
    "mcp.server.session.duration": "../../docs/mcp/registry/metrics/mcp.server.session.duration.md",
}


def _entry_sort_key(entry: ScenarioDataEntry) -> tuple[str, str]:
    return (entry.library.lower(), entry.library)


def _table_escape(value: str) -> str:
    return value.replace("|", "\\|")


def _supporting_libraries(
    entries: list[ScenarioDataEntry],
    type_key: str,
    attr_name: str,
    by_signal: Callable[[ScenarioDataEntry], dict[str, dict[str, str]]],
) -> list[ScenarioDataEntry]:
    return [entry for entry in entries if by_signal(entry).get(type_key, {}).get(attr_name) == "present"]


def _scenario_reference_path(scenario: str, output_dir: Path) -> str:
    scenario_path = SCENARIOS_DIR / scenario / "scenario.py"
    return Path(os.path.relpath(scenario_path, output_dir)).as_posix()


def _reference_key(library: str, scenario: str) -> str:
    return library if library == scenario else f"{library}@{scenario}"


def _supporting_library_refs(
    entries: list[ScenarioDataEntry],
    signal_kind: str,
    type_key: str,
    attr_name: str,
    used_references: set[tuple[str, str]],
) -> str:
    """Return a comma-separated list of short reference-style library links.

    The visible label remains the grouped instrumented library. The reference
    key also includes the scenario so two scenarios for one library can link to
    different files on the same report page.
    """
    if not entries:
        return EMPTY_TABLE_VALUE
    references = []
    for entry in entries:
        scenarios = entry.sources.get(signal_kind, {}).get(type_key, {}).get(attr_name, (entry.library,))
        for scenario in scenarios:
            used_references.add((entry.library, scenario))
            reference_key = _reference_key(entry.library, scenario)
            if reference_key == entry.library:
                references.append(f"[{entry.library}]")
            else:
                references.append(f"[{entry.library}][{reference_key}]")
    return ", ".join(references)


def _link_reference_block(references: set[tuple[str, str]], output_dir: Path) -> list[str]:
    """Return scenario-specific link-reference definitions."""
    if not references:
        return []
    return [
        f"[{_reference_key(library, scenario)}]: {_scenario_reference_path(scenario, output_dir)}"
        for library, scenario in sorted(references)
    ]


def _render_signal_section(
    entries: list[ScenarioDataEntry],
    type_key: str,
    spec: AttributeSpec,
    output_dir: Path,
    signal_kind: str,
    by_signal: Callable[[ScenarioDataEntry], dict[str, dict[str, str]]],
) -> list[str]:
    lines = [f"# {spec.label} {signal_kind}", ""]
    doc_link = SEMCONV_DOC_LINKS.get(type_key)
    if doc_link:
        lines.append(f"> **[Semantic Convention]({doc_link})**")
        lines.append("")

    signal_kind_key = {
        "Span": "spans",
        "Event": "events",
        "Entity": "entities",
        "Metric": "metrics",
    }[signal_kind]
    used_references: set[tuple[str, str]] = set()
    for level in LEVEL_ORDER:
        attr_names = [a for a in spec.attrs_for_requirement_level(level) if a not in DISPLAY_HIDDEN_ATTRS]
        if not attr_names:
            continue

        lines.extend(
            [
                f"## {LEVEL_LABELS[level]}",
                "",
                "| Attribute | Supporting Libraries |",
                "| --- | --- |",
            ]
        )
        for attr_name in attr_names:
            libraries = _supporting_libraries(entries, type_key, attr_name, by_signal)
            library_refs = _supporting_library_refs(
                libraries,
                signal_kind_key,
                type_key,
                attr_name,
                used_references,
            )
            lines.append(f"| {_table_escape(attr_name)} | {library_refs} |")
        lines.append("")

    ref_lines = _link_reference_block(used_references, output_dir)
    if ref_lines:
        lines.extend(ref_lines)
        lines.append("")

    return lines


def _type_slug(type_key: str) -> str:
    """Convert a type key like 'create_agent' or 'gen_ai.client.inference.operation.details' to a filename slug."""
    return type_key.replace("_", "-").replace(".", "-")


def _report_filename(type_key: str, signal_kind: str) -> str:
    return f"{_type_slug(type_key)}-{signal_kind}.md"


def _get_supporting_entries(
    entries: list[ScenarioDataEntry],
    type_key: str,
    spec: AttributeSpec,
    by_signal: Callable[[ScenarioDataEntry], dict[str, dict[str, str]]],
) -> list[ScenarioDataEntry]:
    """Return libraries that emit at least one required attribute for this signal type."""
    required_attrs = spec.attrs_for_requirement_level(RequirementLevel.REQUIRED)
    if not required_attrs:
        required_attrs = spec.attrs_for_requirement_level(RequirementLevel.CONDITIONALLY_REQUIRED)
    supporting = set()
    for attr_name in required_attrs:
        for entry in entries:
            if by_signal(entry).get(type_key, {}).get(attr_name) == "present":
                supporting.add(entry.library)
    return [e for e in entries if e.library in supporting]


def _generate_detail_page(lines: list[str]) -> str:
    return "\n".join(lines).rstrip() + "\n"


def _library_dir_links(entries: list[ScenarioDataEntry]) -> str:
    if not entries:
        return EMPTY_TABLE_VALUE
    return ", ".join(e.library for e in entries)


def generate_index_markdown(
    test_data_entries: list[ScenarioDataEntry],
) -> str:
    entries = sorted(test_data_entries, key=_entry_sort_key)
    lines = [
        "",
        "### Spans",
        "",
        "| Span | Libraries |",
        "| --- | --- |",
    ]

    for span_type in SPAN_TYPE_ORDER:
        spec = span_specs()[span_type]
        filename = _report_filename(span_type, "span")
        supporting = _get_supporting_entries(entries, span_type, spec, _spans_of)
        lines.append(f"| [{spec.label}](reports/{filename}) | {_library_dir_links(supporting)} |")

    lines.extend(
        [
            "",
            "### Events",
            "",
            "| Event | Libraries |",
            "| --- | --- |",
        ]
    )

    for event_type in EVENT_TYPE_ORDER:
        spec = event_specs()[event_type]
        filename = _report_filename(event_type, "event")
        supporting = _get_supporting_entries(entries, event_type, spec, _events_of)
        lines.append(f"| [{spec.label}](reports/{filename}) | {_library_dir_links(supporting)} |")

    lines.extend(
        [
            "",
            "### Entities",
            "",
            "| Entity | Libraries |",
            "| --- | --- |",
        ]
    )

    for entity_type in ENTITY_TYPE_ORDER:
        spec = entity_specs()[entity_type]
        filename = _report_filename(entity_type, "entity")
        supporting = _get_supporting_entries(entries, entity_type, spec, _entities_of)
        lines.append(f"| [{spec.label}](reports/{filename}) | {_library_dir_links(supporting)} |")

    lines.extend(
        [
            "",
            "### Metrics",
            "",
            "| Metric | Libraries |",
            "| --- | --- |",
        ]
    )

    for metric_type in metric_type_order():
        spec = metric_specs()[metric_type]
        filename = _report_filename(metric_type, "metric")
        # These metrics carry only recommended attributes, so support is keyed
        # on whether the library emits the metric at all (key present in data),
        # not on a required-attribute fallback like spans/events.
        supporting = [e for e in entries if metric_type in _metrics_of(e)]
        lines.append(f"| [{spec.label}](reports/{filename}) | {_library_dir_links(supporting)} |")

    lines.append("")
    return "\n".join(lines)


def write_report_pages(output_dir: Path) -> None:
    entries = sorted(load_scenario_data_files(), key=_entry_sort_key)
    reports_dir = output_dir / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)

    for span_type in SPAN_TYPE_ORDER:
        spec = span_specs()[span_type]
        page_path = reports_dir / _report_filename(span_type, "span")
        page_lines = _render_signal_section(entries, span_type, spec, reports_dir, "Span", _spans_of)
        page_path.write_text(_generate_detail_page(page_lines), encoding="utf-8")

    for event_type in EVENT_TYPE_ORDER:
        spec = event_specs()[event_type]
        page_path = reports_dir / _report_filename(event_type, "event")
        page_lines = _render_signal_section(entries, event_type, spec, reports_dir, "Event", _events_of)
        page_path.write_text(_generate_detail_page(page_lines), encoding="utf-8")

    for entity_type in ENTITY_TYPE_ORDER:
        spec = entity_specs()[entity_type]
        page_path = reports_dir / _report_filename(entity_type, "entity")
        page_lines = _render_signal_section(entries, entity_type, spec, reports_dir, "Entity", _entities_of)
        page_path.write_text(_generate_detail_page(page_lines), encoding="utf-8")

    for metric_type in metric_type_order():
        spec = metric_specs()[metric_type]
        page_path = reports_dir / _report_filename(metric_type, "metric")
        page_lines = _render_signal_section(entries, metric_type, spec, reports_dir, "Metric", _metrics_of)
        page_path.write_text(_generate_detail_page(page_lines), encoding="utf-8")


def write_status_report(output_file: Path) -> None:
    output_dir = output_file.parent

    # Generate detail pages
    write_report_pages(output_dir)

    # Inject index into README.md
    content = output_file.read_text(encoding="utf-8")
    begin_idx = content.find(BEGIN_MARKER)
    end_idx = content.find(END_MARKER)
    if begin_idx == -1 or end_idx == -1:
        raise ValueError(f"{output_file} is missing {BEGIN_MARKER} / {END_MARKER} markers")

    generated = generate_index_markdown(load_scenario_data_files())
    new_content = content[: begin_idx + len(BEGIN_MARKER)] + generated + content[end_idx:]
    output_file.write_text(new_content, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate checked-in markdown status report")
    parser.add_argument(
        "--output",
        default=str(OUTPUT_FILE),
        help="Markdown file to write (default: reference/README.md)",
    )
    args = parser.parse_args()

    output_file = Path(args.output)
    write_status_report(output_file)
    print(f"Status report written to {output_file}")


if __name__ == "__main__":
    main()
