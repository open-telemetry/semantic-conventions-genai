import os
import subprocess
import sys
import tarfile
import urllib.error
from io import BytesIO
from textwrap import dedent
from unittest.mock import MagicMock, patch

import pytest

from semconv_genai import conformance


def test_checkout_retries_timeouts_with_a_fresh_archive(tmp_path, monkeypatch):
    monkeypatch.setenv("CONFORMANCE_CACHE", str(tmp_path))
    partial = MagicMock()
    partial.__enter__.return_value.read.side_effect = [b"partial transfer", TimeoutError("read timed out")]
    archive = BytesIO()
    with tarfile.open(fileobj=archive, mode="w:gz") as tar:
        tar.addfile(tarfile.TarInfo("runner/file"))
    archive.seek(0)

    with (
        patch("urllib.request.urlopen", side_effect=[partial, urllib.error.URLError(TimeoutError()), archive]) as fetch,
        patch("time.sleep") as sleep,
    ):
        checkout = conformance.checkout()
        assert (checkout / "file").is_file()
        assert conformance.checkout() == checkout
    assert fetch.call_count == 3
    assert sleep.call_count == 2


@pytest.mark.parametrize(
    ("error", "attempts"),
    [(TimeoutError("read timed out"), 3), (urllib.error.HTTPError("url", 404, "Not Found", {}, None), 1)],
)
def test_checkout_does_not_cache_failed_downloads(tmp_path, monkeypatch, error, attempts):
    monkeypatch.setenv("CONFORMANCE_CACHE", str(tmp_path))
    with (
        patch("urllib.request.urlopen", side_effect=error) as fetch,
        patch("time.sleep") as sleep,
        pytest.raises(RuntimeError, match="Failed to fetch the conformance runner") as failure,
    ):
        conformance.checkout()
    assert failure.value.__cause__ is error
    assert fetch.call_count == attempts
    assert sleep.call_count == attempts - 1
    assert not list(tmp_path.iterdir())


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
        assert command[-1] == str(registry)
        return run([sys.executable, *command[command.index("-c") :]], **kwargs)

    monkeypatch.setattr(conformance, "MODEL_ROOT", registry)
    monkeypatch.setattr(conformance, "runner_project", lambda: tmp_path)
    monkeypatch.setattr(conformance, "_uv", lambda: "uv")
    monkeypatch.setattr(conformance, "_environment", lambda: {**os.environ, "PYTHONPATH": str(tmp_path)})
    monkeypatch.setattr(conformance.subprocess, "run", run_in_test_environment)
    return registry


def test_coverage_model_drops_deleted_metric(registry):
    definition = registry / "retired.yaml"
    definition.write_bytes(b"{}")
    assert conformance.coverage_model() == {"metrics": {"retired": {}}}
    assert not (registry / "process-model.json").exists()

    definition.unlink()
    assert conformance.coverage_model() == {"metrics": {}}
    assert not (registry / "process-model.json").exists()
