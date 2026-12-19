import http.client
import os
import socket
import ssl
import subprocess
import sys
import tarfile
import urllib.error
from io import BytesIO
from textwrap import dedent
from unittest.mock import MagicMock, call, patch

import pytest

from semconv_genai import conformance


def _http_error(status: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("url", status, http.client.responses[status], http.client.HTTPMessage(), None)


@pytest.mark.parametrize(
    ("read_error", "open_error"),
    [
        (TimeoutError("read timed out"), urllib.error.URLError(TimeoutError("connect timed out"))),
        (ConnectionResetError("connection reset"), _http_error(502)),
        (http.client.IncompleteRead(b"partial"), urllib.error.URLError(ConnectionResetError("connection reset"))),
        (ssl.SSLEOFError("unexpected EOF"), urllib.error.URLError(socket.gaierror(socket.EAI_AGAIN, "try again"))),
    ],
)
def test_checkout_retries_with_a_fresh_archive(tmp_path, monkeypatch, caplog, read_error, open_error):
    monkeypatch.setenv("CONFORMANCE_CACHE", str(tmp_path))
    partial = MagicMock()
    partial.__enter__.return_value.read.side_effect = [b"partial transfer", read_error]
    archive = BytesIO()
    with tarfile.open(fileobj=archive, mode="w:gz") as tar:
        tar.addfile(tarfile.TarInfo("runner/file"))
    archive.seek(0)

    with (
        patch("urllib.request.urlopen", side_effect=[partial, open_error, archive]) as fetch,
        patch("time.sleep") as sleep,
    ):
        checkout = conformance.checkout()
        assert (checkout / "file").is_file()
        assert conformance.checkout() == checkout
    assert fetch.call_count == 3
    assert sleep.call_args_list == [call(1), call(2)]
    assert str(read_error) in caplog.text
    assert str(open_error) in caplog.text


def _http_response(payload: bytes) -> http.client.HTTPResponse:
    sock = MagicMock()
    sock.makefile.return_value = BytesIO(b"HTTP/1.1 200 OK\r\n" + payload)
    response = http.client.HTTPResponse(sock)
    response.begin()
    return response


@pytest.mark.parametrize(
    "truncated",
    [b"Content-Length: 99\r\n\r\npartial", b"Transfer-Encoding: chunked\r\n\r\n10\r\npartial"],
    ids=["content-length", "chunked"],
)
def test_download_retries_truncated_http_responses(tmp_path, truncated):
    responses = [_http_response(truncated), _http_response(b"Content-Length: 2\r\n\r\nok")]
    archive = tmp_path / "src.tar.gz"
    with patch("urllib.request.urlopen", side_effect=responses), patch("time.sleep") as sleep:
        conformance._download_runner("url", archive)
    sleep.assert_called_once_with(1)
    assert all(response.closed for response in responses)
    assert archive.read_bytes() == b"ok"


@pytest.mark.parametrize(
    ("error", "attempts"),
    [
        (TimeoutError("read timed out"), 3),
        (ConnectionResetError("connection reset"), 3),
        (http.client.IncompleteRead(b"partial"), 3),
        (socket.gaierror(socket.EAI_AGAIN, "try again"), 3),
        (urllib.error.URLError(ssl.SSLEOFError("unexpected EOF")), 3),
        (_http_error(503), 3),
        (_http_error(404), 1),
        (urllib.error.URLError(socket.gaierror(socket.EAI_NONAME, "unknown host")), 1),
        (urllib.error.URLError(ssl.SSLCertVerificationError("invalid certificate")), 1),
        (ssl.SSLError("unsupported protocol"), 1),
        (PermissionError("permission denied"), 1),
    ],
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
