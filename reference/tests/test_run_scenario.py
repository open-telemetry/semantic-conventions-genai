from unittest.mock import patch

import pytest

from semconv_genai import run_scenario


@pytest.mark.parametrize(
    "argv",
    [
        ["openai", "--strict", "--report-only"],
        ["--report-only", "--strict", "openai"],
        ["--all", "--strict", "--report-only"],
        ["--strict", "--", "openai", "--report-only"],
        ["openai", "--strict", "--report-o"],
        ["openai", "--strict", "--report-on"],
        ["openai", "--strict", "--report-onl"],
    ],
)
def test_strict_rejects_report_only_before_running(argv, capsys):
    with (
        patch.object(run_scenario, "list_reference_libraries", return_value=["openai"]),
        patch.object(run_scenario.conformance, "run", return_value=0) as runner,
        pytest.raises(SystemExit) as error,
    ):
        run_scenario.main(argv)

    assert error.value.code == 2
    assert "--strict cannot be combined with --report-only" in capsys.readouterr().err
    runner.assert_not_called()


@pytest.mark.parametrize(
    ("flags", "extra_args", "report_only", "exit_code"),
    [
        (["--strict"], [], False, 1),
        (["--report-only"], ["--report-only"], True, 0),
        (["--strict", "--", "--report-only"], ["--", "--report-only"], False, 1),
        (
            ["--strict", "--scenario", "chat", "--report-dir=--report-only", "--quiet"],
            ["--scenario", "chat", "--report-dir=--report-only", "--quiet"],
            False,
            1,
        ),
    ],
)
def test_run_scenario_forwards_runner_args(flags, extra_args, report_only, exit_code):
    with (
        patch.object(run_scenario, "list_reference_libraries", return_value=["openai"]),
        patch.object(run_scenario.conformance, "run", return_value=exit_code) as runner,
    ):
        assert run_scenario.main(["openai", *flags]) == exit_code

    runner.assert_called_once_with(
        run_scenario.reference_project_dir("openai"),
        report_only=report_only,
        extra_args=extra_args,
    )
