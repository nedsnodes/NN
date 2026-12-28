"""What the contract promises of all commands, checked by starting them as real programs."""

from __future__ import annotations

import importlib.util
import subprocess
import sys

import pytest

COMMANDS = [
    "pull_request_mini_agent_review",
    "pull_request_review_replay",
    "pull_request_codex_review",
    "pull_request_agy_review",
    "pull_request_review_rounds_report",
    "pull_request_needed_reviews",
    "late_agy_finding_alert",
    "claude_limit_alert",
]
LAUNCHER_COMMANDS = {  # run by the merge gate's launcher
    "pull_request_codex_review": "codex-review",
    "pull_request_agy_review": "agy-review",
    "pull_request_needed_reviews": "needed-reviews",
}
NAMED_IN_ERRORS = [
    "pull_request_mini_agent_review",
    "pull_request_needed_reviews",
    "late_agy_finding_alert",
    "claude_limit_alert",
    "pull_request_review_replay",
]  # the error line of a bad argument starts with their name


@pytest.mark.parametrize("command", COMMANDS)
def test_running_the_py_file_itself_prints_the_command_to_run_on_stderr_and_exits_2(command):
    spec = importlib.util.find_spec(f"nn.design_to_main.code_review.{command}.{command}")
    assert spec and spec.origin
    argv = [sys.executable, spec.origin, *(["--dry-run"] if command.endswith("_alert") else [])]  # so that a broken promise sends nothing
    done = subprocess.run(argv, check=False, capture_output=True, text=True, timeout=60)
    to_run = f"-m nn.design_to_main.code_review.{command}"
    if command in LAUNCHER_COMMANDS:
        to_run = f"sudo -n -u nn-merge-gate /usr/local/bin/nn-merge-gate {LAUNCHER_COMMANDS[command]} NUMBER"
    assert (done.returncode, done.stdout) == (2, "") and to_run in done.stderr and "Traceback" not in done.stderr


@pytest.mark.parametrize("command", COMMANDS)
def test_a_bad_argument_exits_2_with_usage_on_stderr_and_nothing_on_stdout(command):
    argv = [sys.executable, "-m", f"nn.design_to_main.code_review.{command}", "--no-such-option"]
    done = subprocess.run(argv, check=False, capture_output=True, text=True, timeout=60)
    assert (done.returncode, done.stdout) == (2, "") and "usage" in done.stderr.lower()
    if command in NAMED_IN_ERRORS:
        assert done.stderr.splitlines()[-1].startswith(f"{command}: ")
