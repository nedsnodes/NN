"""What section 1 of maintenance__contract promises of every command. The commands that aren't here have these cases in their own test files."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, NoReturn

import pytest

from nn.operations.maintenance.agent_file_versions_keep.agent_file_versions_keep import run_agent_file_versions_keep_cli
from nn.operations.maintenance.agent_task_user_questions_check.agent_task_user_questions_check import run_agent_task_user_questions_check_cli
from nn.operations.maintenance.failed_calls_digest.failed_calls_digest import DigestPaths, run_failed_calls_digest_cli
from nn.operations.maintenance.instructions_export_drift_check.instructions_export_drift_check import DriftPaths, run_instructions_export_drift_check_cli
from nn.operations.maintenance.ned_box_records_fetch.ned_box_records_fetch import run_ned_box_records_fetch_cli
from nn.operations.maintenance.records_cloud_copy.records_cloud_copy import run_records_cloud_copy_cli
from nn.operations.maintenance.transcript_part_read.transcript_part_read import run_transcript_part_read_cli
from nn.operations.maintenance.transcript_search.transcript_search import run_transcript_search_cli
from nn.operations.maintenance.transcript_sweep.transcript_sweep import run_transcript_sweep_cli
from nn.operations.maintenance.transcript_sweep_timer_run.transcript_sweep_timer_run import TimerPaths, run_transcript_sweep_timer_cli
from nn.operations.maintenance.user_dialog_search.user_dialog_search import run_user_dialog_search_cli


def _refuse(*args: Any, **kwargs: Any) -> NoReturn:
    raise AssertionError(f"help and usage errors run nothing: {args}")


COMMANDS: dict[str, tuple[Callable[[list[str], Path], int], str]] = {
    "sweep": (lambda argv, home: run_transcript_sweep_cli(argv, home=home), "--minute=5"),
    "search": (lambda argv, home: run_transcript_search_cli(["boom", *argv], home=home), "--limi=5"),
    "part read": (lambda argv, home: run_transcript_part_read_cli(["0a1b2c3d", *argv], home=home), "--besid=5"),
    "timer": (lambda argv, home: run_transcript_sweep_timer_cli(argv, paths=TimerPaths(home=home), run=_refuse), "--dry"),
    "digest": (
        lambda argv, home: run_failed_calls_digest_cli(
            argv, paths=DigestPaths(home=home, merge_gate_events_folder=home / "gate"), run=_refuse, job_runner=_refuse
        ),
        "--dry",
    ),
    "drift": (lambda argv, home: run_instructions_export_drift_check_cli(argv, paths=DriftPaths(home=home), run=_refuse, masters_check=_refuse), "--appl"),
    "fetch": (lambda argv, home: run_ned_box_records_fetch_cli(argv, home=home, run=_refuse, platform=lambda: "darwin"), "--appl"),
    "dialog": (lambda argv, home: run_user_dialog_search_cli(["alpha_manager", "boom", *argv], home=home), "--limi=5"),
    "cloud copy": (lambda argv, home: run_records_cloud_copy_cli(["upload", *argv], home=home, run=_refuse, platform=lambda: "darwin"), "--dry"),
    "versions": (lambda argv, home: run_agent_file_versions_keep_cli(argv, home=home, now=_refuse), "--dry"),
    "questions": (lambda argv, home: run_agent_task_user_questions_check_cli(argv, home=home, run=_refuse), "--dry"),
}


@pytest.mark.parametrize("command", COMMANDS)
def test_help_is_plain_text(tmp_path: Path, capsys: pytest.CaptureFixture[str], command: str) -> None:
    run, _ = COMMANDS[command]
    with pytest.raises(SystemExit) as stopped:
        run(["--help"], tmp_path)
    printed = capsys.readouterr().out
    assert stopped.value.code == 0 and "usage" in printed
    with pytest.raises(json.JSONDecodeError):
        json.loads(printed)


@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize("wrong", ["unknown", "shortened"])
def test_a_usage_error_prints_only_on_stderr(tmp_path: Path, capsys: pytest.CaptureFixture[str], command: str, wrong: str) -> None:
    run, shortened = COMMANDS[command]
    with pytest.raises(SystemExit) as stopped:
        run(["--nope" if wrong == "unknown" else shortened], tmp_path)
    printed = capsys.readouterr()
    assert stopped.value.code == 2 and printed.out == "" and "usage" in printed.err
