import os
import subprocess
import sys
from pathlib import Path
from textwrap import dedent

import pytest

from semconv_genai import conformance


@pytest.fixture
def registry(tmp_path, monkeypatch):
    registry = tmp_path / "registry"
    registry.mkdir()
    module = tmp_path / "opentelemetry"
    module.mkdir()
    (module / "__init__.py").touch()
    (module / "conformance.py").write_text(
        dedent("""\
            import atexit
            import json

            def coverage_model_for(registry):
                metrics = {path.stem: json.loads(path.read_bytes()) for path in registry.glob("*.yaml")}
                model = registry / "process-model.json"
                atexit.register(model.unlink, missing_ok=True)
                model.write_text(json.dumps({"metrics": metrics}), encoding="utf-8")
                return model
            """),
        encoding="utf-8",
    )

    # Exercise the real child script without provisioning the uv project.
    run = subprocess.run

    def run_in_test_environment(command, **kwargs):
        assert command[-2] == str(registry)
        return run([sys.executable, *command[command.index("-c") :]], **kwargs)

    monkeypatch.setattr(conformance, "MODEL_ROOT", registry)
    monkeypatch.setattr(conformance, "runner_project", lambda: tmp_path)
    monkeypatch.setattr(conformance, "_uv", lambda: "uv")
    monkeypatch.setattr(conformance, "_environment", lambda: {**os.environ, "PYTHONPATH": str(tmp_path)})
    monkeypatch.setattr(conformance.subprocess, "run", run_in_test_environment)
    return registry


def test_coverage_model_drops_deleted_metric(registry, tmp_path, monkeypatch):
    definition = registry / "retired.yaml"
    definition.write_bytes(b"{}")
    monkeypatch.chdir(tmp_path)
    output = Path("custom model.json")
    assert conformance.coverage_model(output).read_bytes() == b'{"metrics": {"retired": {}}}'
    assert not (registry / "process-model.json").exists()

    definition.unlink()
    assert conformance.coverage_model(output) == output
    assert output.read_bytes() == b'{"metrics": {}}'
    assert not (registry / "process-model.json").exists()
    assert not list(tmp_path.glob(".coverage-model-*"))


def test_coverage_model_preserves_output_when_resolution_fails(registry, tmp_path):
    output = tmp_path / "coverage-model.json"
    output.write_bytes(b'{"metrics": {}}')
    (registry / "broken.yaml").write_bytes(b"{")

    with pytest.raises(subprocess.CalledProcessError):
        conformance.coverage_model(output)

    assert output.read_bytes() == b'{"metrics": {}}'
    assert not list(tmp_path.glob(".coverage-model-*"))
