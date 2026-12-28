from unittest.mock import patch

import pytest

from semconv_genai import REFERENCE_ROOT, conformance, run_scenario


def test_keep_going_requires_all(capsys):
    with pytest.raises(SystemExit) as exc:
        run_scenario.main(["openai", "--keep-going"])

    assert exc.value.code == 2
    assert "--keep-going requires --all" in capsys.readouterr().err


@pytest.mark.parametrize("library", ["openai", "--all"])
@pytest.mark.parametrize("flags", [[], ["--report-only"], ["--report-dir=--report-only", "--quiet"]])
def test_run_scenario_passes_through_runner_policy(library, flags, tmp_path):
    with (
        patch.object(run_scenario, "list_reference_libraries", return_value=["openai"]),
        patch.object(conformance, "runner_project", return_value=tmp_path),
        patch.object(conformance, "_uv", return_value="uv"),
        patch.object(conformance, "_environment", return_value={}),
        patch.object(conformance.subprocess, "run") as runner,
    ):
        runner.return_value.returncode = 0 if "--report-only" in flags else 1
        assert run_scenario.main([library, *flags]) == runner.return_value.returncode

    runner.assert_called_once()
    command = runner.call_args.args[0]
    assert command[command.index("--registry") + 2 :] == [
        "--weaver-config",
        str(REFERENCE_ROOT / "weaver.toml"),
        *flags,
    ]
