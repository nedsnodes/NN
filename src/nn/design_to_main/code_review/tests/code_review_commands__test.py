"""What the contract promises of all five commands, checked by starting them as real programs."""

from __future__ import annotations

import importlib.util
import subprocess
import sys

import pytest

COMMANDS = [
    "pull_request_mini_agent_review",
    "pull_request_codex_review",
    "pull_request_agy_review",
    "pull_request_review",
    "pull_request_review_rounds_report",
]


@pytest.mark.parametrize("command", COMMANDS)
def test_running_the_py_file_itself_says_how_to_run_it_and_exits_2(command):
    spec = importlib.util.find_spec(f"nn.design_to_main.code_review.{command}.{command}")
    assert spec and spec.origin
    done = subprocess.run([sys.executable, spec.origin], check=False, capture_output=True, text=True, timeout=60)
    assert done.returncode == 2 and command in done.stdout + done.stderr
    assert "Traceback" not in done.stderr


@pytest.mark.parametrize("command", COMMANDS)
def test_a_bad_argument_exits_2_with_usage_on_stderr_and_nothing_on_stdout(command):
    argv = [sys.executable, "-m", f"nn.design_to_main.code_review.{command}", "--no-such-option"]
    done = subprocess.run(argv, check=False, capture_output=True, text=True, timeout=60)
    assert (done.returncode, done.stdout) == (2, "") and "usage" in done.stderr.lower()
