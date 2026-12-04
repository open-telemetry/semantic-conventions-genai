"""Verify that every conformance entry point uses the committed dependency lock."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from unittest.mock import patch

from semconv_genai import conformance


def test_runner_project_replaces_cached_lock(tmp_path: Path):
    project = tmp_path / "checkout" / "tools" / "gen-ai" / "runner"
    project.mkdir(parents=True)
    (project / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    (project / "uv.lock").write_text("uncommitted resolution\n", encoding="utf-8")
    reference = tmp_path / "reference"
    (reference / "conformance").mkdir(parents=True)
    lock = reference / "conformance" / "uv.lock"
    lock.write_text("committed resolution\n", encoding="utf-8")

    with (
        patch.object(conformance, "checkout", return_value=tmp_path / "checkout"),
        patch.object(conformance, "REFERENCE_ROOT", reference),
    ):
        assert conformance.runner_project() == project
        assert (project / "uv.lock").read_bytes() == lock.read_bytes()
        lock.write_text("updated committed resolution\n", encoding="utf-8")
        conformance.runner_project()
        assert (project / "uv.lock").read_bytes() == lock.read_bytes()


def test_scenario_runs_with_locked_dependencies(tmp_path: Path):
    with (
        patch.object(conformance, "runner_project", return_value=tmp_path),
        patch.object(conformance, "_uv", return_value="uv"),
        patch.object(conformance, "_environment", return_value={}),
        patch.object(conformance.subprocess, "run") as run,
    ):
        run.return_value.returncode = 7
        assert conformance.run(tmp_path / "scenario", report_only=True, extra_args=["--strict"]) == 7

    command = run.call_args.args[0]
    assert command[:5] == ["uv", "run", "--locked", "--project", str(tmp_path)]
    assert command[-2:] == ["--report-only", "--strict"]
    assert run.call_args.kwargs["check"] is False
    assert run.call_args.kwargs["creationflags"] == (subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)


def test_coverage_resolution_runs_with_locked_dependencies(tmp_path: Path):
    with (
        patch.object(conformance, "runner_project", return_value=tmp_path),
        patch.object(conformance, "_uv", return_value="uv"),
        patch.object(conformance, "_environment", return_value={}),
        patch.object(conformance.subprocess, "run") as run,
    ):
        conformance.coverage_model(tmp_path / "coverage.json")

    command = run.call_args.args[0]
    assert command[:5] == ["uv", "run", "--locked", "--project", str(tmp_path)]
    assert run.call_args.kwargs["check"] is True
    assert run.call_args.kwargs["creationflags"] == (subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
