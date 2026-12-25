from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from pathlib import Path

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
exit "$FAKE_EXIT"
"""


def _time_zone(local_hour: int) -> str:
    """A TZ in which it is now local_hour o'clock. Hours of 24 or more are on the day after the smaller ones."""
    utc_hour = datetime.now(UTC).hour
    offset = local_hour - utc_hour - (24 if utc_hour < 4 else 0)
    return f"TST{-offset:+d}"


class Alert:
    """Runs the script in a temporary home folder with a fake uv."""

    def __init__(self, folder: Path) -> None:
        self.home = folder / "home"
        self.log_file = self.home / ".local/state/nn-agents/maintenance_manager/job-failures.log"
        self.calls_folder = folder / "calls"
        self.programs = folder / "bin"
        for new_folder in (self.home, self.calls_folder, self.programs):
            new_folder.mkdir()
        uv = self.programs / "uv"
        uv.write_text(FAKE_UV)
        uv.chmod(0o755)

    def fail(self, job: str = JOB, *, send_exit: int = 0, local_hour: int = 12) -> int:
        environment = {
            "HOME": str(self.home),
            "PATH": f"{self.programs}:/usr/bin:/bin",
            "TZ": _time_zone(local_hour),
            "FAKE_CALLS": str(self.calls_folder),
            "FAKE_EXIT": str(send_exit),
        }
        command = ["sh", str(SCRIPT), job]
        return subprocess.run(command, check=False, env=environment, cwd=self.home, stdin=subprocess.DEVNULL, capture_output=True, timeout=30).returncode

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
    assert alert.fail() == 0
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
    assert JOB in _message(call)


def test_failure_is_logged_before_the_send(alert: Alert) -> None:
    alert.fail()
    (line,) = (alert.calls[0] / "log").read_text().splitlines()
    assert _is_log_line(line, JOB, "failed")


def test_later_failures_on_the_same_day_are_logged_but_not_sent(alert: Alert) -> None:
    assert [alert.fail(local_hour=hour) for hour in (5, 12, 20)] == [0, 0, 0]
    assert len(alert.calls) == 1
    assert sum(_is_log_line(line, JOB, "failed") for line in alert.log) == 3
    assert sum(_is_log_line(line, JOB, "told") for line in alert.log) == 1


def test_failure_on_the_next_local_day_is_sent_again(alert: Alert) -> None:
    assert alert.fail(local_hour=20) == 0
    assert alert.fail(local_hour=28) == 0
    assert len(alert.calls) == 2


@pytest.mark.parametrize("send_exit", [1, 2, 127])
def test_failed_send_is_logged_and_tried_again(alert: Alert, send_exit: int) -> None:
    assert alert.fail(send_exit=send_exit) == send_exit
    failed, not_told = alert.log
    assert _is_log_line(failed, JOB, "failed")
    assert JOB in not_told and "not told" in not_told
    assert alert.fail(send_exit=send_exit) == send_exit
    assert alert.fail() == 0
    assert len(alert.calls) == 3
    assert alert.fail() == 0
    assert len(alert.calls) == 3


@pytest.mark.parametrize(
    ("told_job", "other_job"),
    [
        ("nn-transcript-sweep", "nn-transcript"),
        ("nn-transcript", "nn-transcript-sweep"),
        ("nn-transcript-sweep", "transcript-sweep"),
        ("nn-sweep.service", "nn-sweep"),
        ("nn-sweep-service", "nn-sweep.service"),
    ],
)
def test_each_job_counts_on_its_own(alert: Alert, told_job: str, other_job: str) -> None:
    assert alert.fail(told_job) == 0
    assert alert.fail(other_job) == 0
    assert len(alert.calls) == 2
    assert other_job in _message(alert.calls[1])
    assert _is_log_line(alert.log[-1], other_job, "told")
