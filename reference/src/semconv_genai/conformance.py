"""The conformance runner this repository's scenarios run under.

The runner, the GenAI advice policies and the mock LLM server live in
`open-telemetry/semantic-conventions-conformance
<https://github.com/open-telemetry/semantic-conventions-conformance>`_. Nothing
of them is vendored here: the checkout is fetched at the ``CONFORMANCE_REF``
pinned in the repository-root ``versions.env`` and its ``genai-conformance``
project is synced into a uv environment beside it.

That package pins a *released* GenAI registry, which is not what a change to
this repository should be checked against, so every run passes ``--registry
model/``. An overriding registry replaces the pin outright: it is what weaver
validates against, what the coverage in ``data.json`` is reduced against, and
where the content schemas are read from, and the pin is never fetched.
"""

from __future__ import annotations

import http.client
import json
import logging
import os
import shutil
import socket
import ssl
import subprocess
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from semconv_genai import MODEL_ROOT, REFERENCE_ROOT, SEMCONV_ROOT
from semconv_genai.versions import require_pin
from semconv_genai.weaver import ensure_weaver, path_from_env

logger = logging.getLogger(__name__)

FETCH_TIMEOUT_SECONDS = 120
FETCH_ATTEMPTS = 3


def cache_root() -> Path:
    return path_from_env("CONFORMANCE_CACHE", Path.home() / ".cache" / "semconv-genai" / "conformance")


def _repo_slug(url: str) -> str:
    return url.removeprefix("https://github.com/").removesuffix(".git")


def _is_retryable_fetch_error(exc: OSError | http.client.HTTPException) -> bool:
    if isinstance(exc, urllib.error.HTTPError):
        return 500 <= exc.code < 600
    cause = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    if isinstance(cause, socket.gaierror):
        return cause.errno == socket.EAI_AGAIN
    return isinstance(cause, (TimeoutError, ConnectionError, ssl.SSLEOFError, http.client.HTTPException))


def _download_runner(url: str, archive: Path) -> None:
    """Restart the transfer on transient network failures and HTTP 5xx responses."""
    for attempt in range(1, FETCH_ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(url, timeout=FETCH_TIMEOUT_SECONDS) as response, archive.open("wb") as out:
                shutil.copyfileobj(response, out)
                # HTTPResponse.read(size) can hit EOF with bytes still outstanding from Content-Length.
                if isinstance(response, http.client.HTTPResponse) and response.length:
                    raise http.client.HTTPException(f"Incomplete response ({response.length} bytes missing)")
            return
        except (OSError, http.client.HTTPException) as exc:
            if isinstance(exc, urllib.error.HTTPError):
                exc.close()
            if attempt == FETCH_ATTEMPTS or not _is_retryable_fetch_error(exc):
                raise RuntimeError(f"Failed to fetch the conformance runner from {url}: {exc}") from exc
            logger.warning(
                "Conformance runner download failed (attempt %d/%d), retrying: %s", attempt, FETCH_ATTEMPTS, exc
            )
            time.sleep(attempt)


def checkout() -> Path:
    """Fetch the pinned conformance checkout into the cache and return it."""
    ref = require_pin("CONFORMANCE_REF")
    target = cache_root() / ref
    stamp = target / ".provisioned"
    if stamp.is_file():
        return target

    url = f"https://github.com/{_repo_slug(require_pin('CONFORMANCE_REPO_URL'))}/archive/{ref}.tar.gz"
    logger.info("Fetching the conformance runner from %s", url)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(target.parent), prefix="fetch-") as tmp:
        archive = Path(tmp) / "src.tar.gz"
        extracted = Path(tmp) / "extract"
        extracted.mkdir()
        _download_runner(url, archive)
        with tarfile.open(archive, "r:gz") as tar:
            tar.extractall(extracted, filter="data")
        roots = [entry for entry in extracted.iterdir() if entry.is_dir()]
        if len(roots) != 1:
            raise RuntimeError(f"Unexpected layout in the conformance archive: {[r.name for r in roots]}")
        if target.exists():
            shutil.rmtree(target)
        shutil.move(str(roots[0]), str(target))
    stamp.touch()
    return target


def runner_project() -> Path:
    """The uv project providing ``genai-conformance`` and the mock server."""
    project = checkout() / "tools" / "gen-ai" / "runner"
    if not (project / "pyproject.toml").is_file():
        raise RuntimeError(f"The pinned conformance checkout has no runner project at {project}")
    return project


def _uv() -> str:
    uv = shutil.which("uv")
    if uv is None:
        raise RuntimeError(
            "uv is required to run the conformance scenarios. "
            "Install it and retry: https://docs.astral.sh/uv/getting-started/installation/"
        )
    return uv


def _environment() -> dict[str, str]:
    """A clean environment with the pinned weaver ahead of anything on PATH."""
    env = {k: v for k, v in os.environ.items() if k not in ("VIRTUAL_ENV", "PYTHONHOME", "PYTHONPATH")}
    env["PATH"] = os.pathsep.join([str(ensure_weaver().parent), env.get("PATH", "")])
    return env


def coverage_model() -> dict[str, dict]:
    """Read the runner's resolved model for the reference reports.

    The runner removes its process-local file at exit, so the child
    reads it and sends the JSON to the parent on stdout.
    """
    command = [
        _uv(),
        "run",
        "--project",
        str(runner_project()),
        "--locked",
        "python",
        "-c",
        "import sys; from pathlib import Path; "
        "from opentelemetry.conformance import coverage_model_for; "
        "sys.stdout.buffer.write(coverage_model_for(Path(sys.argv[1])).read_bytes())",
        str(MODEL_ROOT),
    ]
    completed = subprocess.run(command, cwd=SEMCONV_ROOT, env=_environment(), check=True, stdout=subprocess.PIPE)
    return json.loads(completed.stdout)


def run(directory: Path, *, extra_args: list[str] | None = None) -> int:
    """Run one conformance directory's scenarios; return the runner's exit code."""
    command = [
        _uv(),
        "run",
        "--project",
        str(runner_project()),
        "--locked",
        "genai-conformance",
        str(directory),
        "--registry",
        str(MODEL_ROOT),
        "--weaver-config",
        str(REFERENCE_ROOT / "weaver.toml"),
    ]
    command.extend(extra_args or [])
    return subprocess.run(command, cwd=SEMCONV_ROOT, env=_environment(), check=False).returncode
