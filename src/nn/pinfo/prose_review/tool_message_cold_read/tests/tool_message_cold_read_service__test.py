"""Tests of the daily service of tool_message_cold_read, read from its systemd unit file: that it keeps to the wait, which exits
count as a failure, and that a failure raises the alert (prose_review__contract, section 3).

systemd takes the exits in SuccessExitStatus as success for the commands in ExecStartPre too. Python gives exit 1 when an import fails, so a check in
ExecStartPre has to turn that into another exit."""

import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

UNIT_FILE = Path(__file__).resolve().parents[1] / "nn-tool-message-cold-read.service"  # its name lets affected_tests_run find these tests
SRC = next(parent for parent in UNIT_FILE.parents if parent.name == "src")
MODULE = "nn/pinfo/prose_review/tool_message_cold_read/tool_message_cold_read.py"
FAKE_UV = f"""#!/bin/bash
while [ $# -gt 0 ] && [ "$1" != python ]; do shift; done
shift
exec {shlex.quote(sys.executable)} "$@"
"""


def read_setting(name):
    lines = UNIT_FILE.read_text(encoding="utf-8").replace("\\\n", " ").splitlines()
    return [line.partition("=")[2].strip() for line in lines if line.startswith(f"{name}=")]


SUCCESSFUL_EXITS = {"0", *" ".join(read_setting("SuccessExitStatus")).split()}


@pytest.fixture
def run_checks(repo_copy, tmp_path):
    """Runs the commands that the service runs before the tool, on the copy of the repo, and gives their exits. A fake uv starts Python."""
    uv = tmp_path / ".local/bin/uv"
    uv.parent.mkdir(parents=True)
    uv.write_text(FAKE_UV)
    uv.chmod(0o755)
    environment = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin", "PYTHONPATH": str(repo_copy / "src"), "PYTHONDONTWRITEBYTECODE": "1"}

    def run_checks():
        commands = [shlex.split(command.replace("%h", str(tmp_path))) for command in read_setting("ExecStartPre")]
        return [str(subprocess.run(command, check=False, cwd=tmp_path, env=environment, capture_output=True, timeout=60).returncode) for command in commands]

    return run_checks


def test_exit_1_is_a_success_and_exit_2_a_failure():
    assert "1" in SUCCESSFUL_EXITS and "2" not in SUCCESSFUL_EXITS


def test_the_service_takes_batches_only_after_the_wait():
    """Without the option, each of its six starts a day would."""
    [command] = read_setting("ExecStart")
    assert "run --if_due" in " ".join(shlex.split(command))


def test_a_failure_starts_a_unit_that_the_repo_has():
    [alert] = read_setting("OnFailure")
    assert "alert" in alert and list(SRC.rglob(re.sub(r"@.*\.service$", "@.service", alert)))


def test_a_command_that_cannot_be_imported_is_a_failure(run_checks, repo_copy):
    assert set(run_checks()) == {"0"}
    module = repo_copy / "src" / MODULE
    code = module.read_bytes()
    module.write_text("import a_module_that_does_not_exist\n")
    try:
        exits = run_checks()
    finally:
        module.write_bytes(code)
    assert set(exits) - SUCCESSFUL_EXITS
