from __future__ import annotations

import json
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).parents[1] / "job_failure_alert.sh"
SENDER_MODULE = "nn.agent_systems.named_agents.send_named_agent_message"
JOB = "nn-transcript-sweep"

# Records each call in a numbered folder: its arguments, its stdin, and the log as it was when uv was called.
FAKE_UV = """#!/bin/sh
call="$FAKE_CALLS/$(ls "$FAKE_CALLS" | wc -l)"
mkdir "$call"
printf '%s\\n' "$@" > "$call/arguments"
cat > "$call/text"
cat "$HOME/.local/state/nn-agents/maintenance_manager/job-failures.log" > "$call/log"
echo "said by the sender"
exit "$FAKE_EXIT"
"""


class Alert:
    """Runs the script in a temporary home folder with a fake uv."""

    def __init__(self, folder: Path) -> None:
        self.stderr = ""  # of the last run
        self.start_hour = datetime.now(UTC).hour  # read once, so that a test's local dates stay the same if the hour changes
        self.home = folder / "home"
        self.log_file = self.home / ".local/state/nn-agents/maintenance_manager/job-failures.log"
        self.calls_folder = folder / "calls"
        self.programs = folder / "bin"
        for new_folder in (self.home, self.calls_folder, self.programs):
            new_folder.mkdir()
        uv = self.programs / "uv"
        uv.write_text(FAKE_UV)
        uv.chmod(0o755)

    def _time_zone(self, local_hour: int) -> str:
        """A TZ in which the test started at local_hour o'clock. Hours of 24 or more are on the day after the smaller ones."""
        offset = local_hour - self.start_hour - (24 if self.start_hour < 4 else 0)
        return f"TST{-offset:+d}"

    def run(self, *arguments: str, send_exit: int = 0, local_hour: int = 12) -> subprocess.CompletedProcess[str]:
        environment = {
            "HOME": str(self.home),
            "PATH": f"{self.programs}:/usr/bin:/bin",
            "TZ": self._time_zone(local_hour),
            "FAKE_CALLS": str(self.calls_folder),
            "FAKE_EXIT": str(send_exit),
        }
        command = ["sh", str(SCRIPT), *arguments]
        return subprocess.run(command, check=False, env=environment, cwd=self.home, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)

    def fail(self, job: str = JOB, *options: str, **settings: int) -> tuple[int, dict[str, Any]]:
        """Run the script for a failed job, and return its exit code and its JSON."""
        done = self.run(*options, job, **settings)
        self.stderr = done.stderr
        return done.returncode, json.loads(done.stdout)

    def alert_state(self, job: str = JOB, *options: str, **settings: int) -> tuple[int, str]:
        code, output = self.fail(job, *options, **settings)
        return code, output["output_state"]

    def files(self) -> dict[str, str | None]:
        """Every path in the home folder, with each file's text."""
        return {str(path): path.read_text() if path.is_file() else None for path in self.home.rglob("*")}

    @property
    def log(self) -> list[str]:
        return self.log_file.read_text().splitlines()

    @property
    def calls(self) -> list[Path]:
        return sorted(self.calls_folder.iterdir(), key=lambda call: int(call.name))


def _message(call: Path) -> str:
    """The text given to the sender, which takes it as its last argument or on stdin."""
    return (call / "text").read_text() or (call / "arguments").read_text().splitlines()[-1]


@pytest.fixture
def alert(tmp_path: Path) -> Alert:
    return Alert(tmp_path)


def _is_log_line(line: str, job: str, result: str) -> bool:
    """Whether the line is DATE TIME JOB RESULT."""
    return line.split()[2:] == [job, *result.split()]


def test_first_failure_is_logged_and_sent(alert: Alert) -> None:
    assert not alert.log_file.parent.exists()
    code, output = alert.fail()
    assert (code, output["output_state"], output["dry_run"], output["changed"]) == (0, "told", False, True)
    failed, told = alert.log
    assert _is_log_line(failed, JOB, "failed")
    assert _is_log_line(told, JOB, "told")
    (call,) = alert.calls
    arguments = (call / "arguments").read_text().splitlines()
    assert arguments[0] == "run"
    assert SENDER_MODULE in arguments
    assert arguments[arguments.index("--from") + 1] == "job-failure-alert"
    assert arguments[arguments.index("--to") + 1] == "maintenance_manager"
    assert "--dry-run" not in arguments
    message = _message(call)
    assert f"journalctl --user -u {JOB}" in message and "tell its owner" in message and str(alert.log_file) in message


def test_failure_is_logged_before_the_send(alert: Alert) -> None:
    alert.fail()
    (line,) = (alert.calls[0] / "log").read_text().splitlines()
    assert _is_log_line(line, JOB, "failed")


@pytest.mark.parametrize("send_exit", [0, 1])
def test_what_the_send_prints_goes_to_stderr(alert: Alert, send_exit: int) -> None:
    done = alert.run(JOB, send_exit=send_exit)
    assert "said by the sender" in done.stderr
    assert "said by the sender" not in done.stdout


def test_later_failures_on_the_same_day_are_logged_but_not_sent(alert: Alert) -> None:
    assert alert.alert_state(local_hour=5) == (0, "told")
    for hour in (12, 20):
        code, output = alert.fail(local_hour=hour)
        assert (code, output["output_state"], output["dry_run"], output["changed"]) == (0, "already_told", False, True)
    assert len(alert.calls) == 1
    assert sum(_is_log_line(line, JOB, "failed") for line in alert.log) == 3
    assert sum(_is_log_line(line, JOB, "told") for line in alert.log) == 1


def test_failure_on_the_next_local_day_is_sent_again(alert: Alert) -> None:
    assert alert.alert_state(local_hour=20) == (0, "told")
    assert alert.alert_state(local_hour=28) == (0, "told")
    assert len(alert.calls) == 2


@pytest.mark.parametrize(("send_exit", "exit_code"), [(1, 1), (2, 2), (3, 2), (127, 2)])
def test_failed_send_is_logged_and_tried_again(alert: Alert, send_exit: int, exit_code: int) -> None:
    code, output = alert.fail(send_exit=send_exit)
    assert (code, output["output_state"], output["dry_run"], output["changed"]) == (exit_code, "not_told", False, True)
    reasons = " ".join(output["reasons"])
    assert str(alert.log_file) in reasons and re.search(rf"\b{send_exit}\b", reasons.replace(str(alert.home), ""))
    assert all(f"job_failure_alert: {reason}" in alert.stderr.splitlines() for reason in output["reasons"])
    failed, not_told = alert.log
    assert _is_log_line(failed, JOB, "failed")
    after_the_time = " ".join(not_told.split()[2:])
    assert JOB in after_the_time and "not told" in after_the_time and str(send_exit) in after_the_time
    assert alert.alert_state(send_exit=send_exit) == (exit_code, "not_told")
    assert alert.alert_state() == (0, "told")
    assert len(alert.calls) == 3
    assert alert.alert_state() == (0, "already_told")
    assert len(alert.calls) == 3


@pytest.mark.parametrize(
    ("told_job", "other_job"),
    [
        ("nn-transcript-sweep", "nn-transcript"),
        ("nn-transcript", "nn-transcript-sweep"),
        ("nn-transcript-sweep", "transcript-sweep"),
    ],
)
def test_each_job_counts_on_its_own(alert: Alert, told_job: str, other_job: str) -> None:
    assert alert.alert_state(told_job) == (0, "told")
    assert alert.alert_state(other_job) == (0, "told")
    assert len(alert.calls) == 2
    assert other_job in _message(alert.calls[1])
    assert _is_log_line(alert.log[-1], other_job, "told")


@pytest.mark.parametrize("blocked", ["folder", "file"])
def test_log_that_cannot_be_written(alert: Alert, blocked: str) -> None:
    if blocked == "folder":
        alert.log_file.parent.parent.mkdir(parents=True)
        alert.log_file.parent.write_text("a file where the folder should be")
    else:
        alert.log_file.mkdir(parents=True)
    code, output = alert.fail()
    assert (code, output["output_state"], output["dry_run"], output["changed"]) == (2, "error", False, False)
    assert str(alert.log_file) in " ".join(output["reasons"])
    assert all(f"job_failure_alert: {reason}" in alert.stderr.splitlines() for reason in output["reasons"])
    assert alert.calls == []


def test_dry_run_writes_and_sends_nothing(alert: Alert) -> None:
    code, output = alert.fail(JOB, "--dry-run")
    assert (code, output["output_state"], output["dry_run"], output["changed"]) == (0, "told", True, True)
    assert output["planned_actions"]
    assert (alert.files(), alert.calls) == ({}, [])


def test_dry_run_after_the_job_was_told(alert: Alert) -> None:
    alert.fail()
    before = alert.files()
    code, output = alert.fail(JOB, "--dry-run")
    assert (code, output["output_state"], output["dry_run"], output["changed"]) == (0, "already_told", True, True)
    assert "planned_actions" in output
    assert (alert.files(), len(alert.calls)) == (before, 1)
    assert alert.alert_state("another-job", "--dry-run") == (0, "told")


def test_help(alert: Alert) -> None:
    done = alert.run("--help")
    assert done.returncode == 0 and "--dry-run" in done.stdout
    assert (alert.files(), alert.calls) == ({}, [])


@pytest.mark.parametrize("arguments", [[], [JOB, "b"], ["--unknown"], ["--unknown", JOB], ["--dry-run"], ["--dry-run", JOB, "b"]], ids=" ".join)
def test_usage_error(alert: Alert, arguments: list[str]) -> None:
    done = alert.run(*arguments)
    assert (done.returncode, done.stdout) == (2, "")
    assert "usage" in done.stderr.lower()
    assert (alert.files(), alert.calls) == ({}, [])
