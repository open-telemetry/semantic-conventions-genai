"""Verify that every conformance entry point uses the committed dependency lock."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from unittest.mock import patch

from semconv_genai import conformance


def test_runner_project_replaces_cached_lock_atomically(tmp_path: Path):
    project = tmp_path / "checkout" / "tools" / "gen-ai" / "runner"
    project.mkdir(parents=True)
    (project / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    (project / "uv.lock").write_text("uncommitted resolution\n", encoding="utf-8")
    lock = conformance.REFERENCE_ROOT / "conformance" / "uv.lock"

    def copy_with_concurrent_read(source: Path, destination: Path):
        destination.write_bytes(b"partial")
        assert (project / "uv.lock").read_text(encoding="utf-8") == "uncommitted resolution\n"
        destination.write_bytes(source.read_bytes())

    with (
        patch.object(conformance, "checkout", return_value=tmp_path / "checkout"),
        patch.object(conformance.shutil, "copyfile", side_effect=copy_with_concurrent_read),
    ):
        conformance.runner_project()

    assert (project / "uv.lock").read_bytes() == lock.read_bytes()


def test_scenario_runs_with_locked_dependencies(tmp_path: Path):
    with (
        patch.object(conformance, "runner_project", return_value=tmp_path),
        patch.object(conformance, "_uv", return_value="uv"),
        patch.object(conformance, "_environment", return_value={}),
        patch.object(conformance.subprocess, "run") as run,
    ):
        conformance.run(tmp_path / "scenario", report_only=False)

    command = run.call_args.args[0]
    assert command[:5] == ["uv", "run", "--locked", "--project", str(tmp_path)]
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
    assert run.call_args.kwargs["creationflags"] == (subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
