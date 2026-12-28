"""Tests run_when_ned_box_is_quiet from section 24 of maintenance__contract."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import datetime
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from nn.operations.maintenance.run_when_ned_box_is_quiet.run_when_ned_box_is_quiet import run_when_ned_box_is_quiet_cli
from nn.operations.maintenance.tests.command_output__common import read_command_output

NAME = "run_when_ned_box_is_quiet"
LOG = Path(".local/state/NN_logs/operations/maintenance") / NAME / "runs.jsonl"
PROGRAM = sys.executable  # must exist, also with a fake RUN
PRIVATE = "private-words"
PROCESSORS = 8  # not ned-box's 16, so that a number taken from the real computer shows
ENOUGH_KB = 3_906_250  # 4,000,000,000 bytes
# How busy time and other time are spread over the fields of /proc/stat. user and nice hold guest and guest_nice already.
BUSY_TENTHS = {"user": 4, "nice": 1, "system": 2, "irq": 1, "softirq": 1, "steal": 1}
FREE_TENTHS = {"idle": 5, "iowait": 5}
STAT_FIELDS = ("user", "nice", "system", "idle", "iowait", "irq", "softirq", "steal", "guest", "guest_nice")

Level = Callable[[float], float]


class FakeNedBox:
    """A computer whose time passes only while the command sleeps or COMMAND runs."""

    def __init__(self, folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.home, self.proc, self.capsys = folder / "home", folder / "proc", capsys
        self.home.mkdir()
        self.proc.mkdir()
        self.now = 0.0
        self.level: Level = lambda _: 0  # how busy others keep it, in percent, at a number of seconds after the start
        self.available_kb: Level = lambda _: 50_000_000
        # Ned-box was fully busy for a long time before the command started.
        self.ticks = {name: Fraction(BUSY_TENTHS.get(name, 0) * 10**7) for name in STAT_FIELDS}
        self.command_time = 7.5  # of child processes that ended earlier
        self.command_s, self.command_percent, self.returncode = 100.0, 0.0, 0
        self.calls: list[list[str]] = []
        self.sleeps = 0
        self.write_proc()

    def write_proc(self) -> None:
        total = {name: int(ticks) for name, ticks in self.ticks.items()}
        rows = [["cpu ", *total.values()]]
        for number in range(PROCESSORS):
            rows.append([f"cpu{number}", *(ticks // PROCESSORS + (number < ticks % PROCESSORS) for ticks in total.values())])
        text = "".join(" ".join(map(str, row)) + "\n" for row in rows)
        (self.proc / "stat").write_text(f"{text}intr 12345 6 7\nctxt 99999\nbtime 1700000000\nprocesses 4242\nprocs_running 2\n")
        available = int(self.available_kb(self.now))
        (self.proc / "meminfo").write_text(f"MemTotal: 62000000 kB\nMemFree: 1000 kB\nMemAvailable: {available} kB\nCached: 29000000 kB\n")

    def pass_time(self, seconds: float, command_percent: float = 0) -> None:
        end = self.now + seconds
        while self.now < end:
            step = min(1.0, end - self.now)
            ticks = Fraction(step) * PROCESSORS * 100
            busy = ticks * Fraction(str(self.level(self.now) + command_percent)) / 100
            for tenths, share in ((BUSY_TENTHS, busy), (FREE_TENTHS, ticks - busy)):
                for name, count in tenths.items():
                    self.ticks[name] += share * count / 10
            self.ticks["guest"] += busy * 3 / 10
            self.ticks["guest_nice"] += busy / 10
            self.now += step
        self.write_proc()

    def sleep(self, seconds: float) -> None:
        assert seconds > 0
        self.sleeps += 1
        self.pass_time(seconds)

    def run_command(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        assert not options.get("shell")
        self.calls.append(command)
        self.pass_time(self.command_s, self.command_percent)
        self.command_time += self.command_s * PROCESSORS * self.command_percent / 100
        return subprocess.CompletedProcess(command, self.returncode)

    def call(self, *argv: str, **fakes: Any) -> tuple[int, str, str]:
        given = {"sleep": self.sleep, "run": self.run_command, **fakes}
        code = run_when_ned_box_is_quiet_cli(
            list(argv), home=self.home, proc=self.proc, clock=lambda: self.now, read_command_time=lambda: self.command_time, **given
        )
        return code, *self.capsys.readouterr()

    def report(self, *options: str) -> dict[str, Any]:
        """Run a COMMAND, and return the report. The log must have the same."""
        code, out, err = self.call(*options, "--", PROGRAM, PRIVATE)
        lines = err.splitlines()
        assert out == "" and all(line.startswith(f"{NAME}: ") for line in lines)
        report: dict[str, Any] = json.loads(lines[-1].removeprefix(f"{NAME}: "))
        (logged,) = (self.home / LOG).read_text().splitlines()
        assert PRIVATE not in logged
        fields = json.loads(logged)
        assert datetime.fromisoformat(fields.pop("started_at")).tzinfo and fields.pop("program") == PROGRAM
        assert fields == report and report["exit_code"] == code
        return report


@pytest.fixture
def box(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> FakeNedBox:
    return FakeNedBox(tmp_path, capsys)


def test_it_waits_until_ned_box_is_quiet_and_reports_how_busy_others_kept_it(box: FakeNedBox) -> None:
    box.level = lambda second: 100 if second < 600 else 0 if second < 810 else 10
    box.command_percent = 60
    assert box.report() == {
        "exit_code": 0,
        "waited_s": 810.0,  # 195 seconds after the busy time, the last 5 minutes were exactly 35% busy
        "ran_s": 100.0,
        "started_anyway": False,
        "busy_before_percent": 30.0,
        "busy_percent": 70.0,
        "others_busy_percent": 10.0,
        "busy_limit_percent": 35,
        "others_too_busy": False,
    }


@pytest.mark.parametrize(
    ("options", "level", "waited_s", "started_anyway", "busy_before"),
    [
        ([], 0, 300, False, 0),
        ([], 34.9, 300, False, 34.9),
        ([], 35, 7200, True, 35),
        (["--busy_limit", "80"], 79, 300, False, 79),
        (["--busy_limit", "12.5", "--start_anyway_after", "10"], 13, 600, True, 13),
        # Somebody's 90-second test run starts after 4 quiet minutes. The average stays below 35% all the time.
        ([], lambda second: 90 if 240 <= second < 330 else 10, 345, False, 34),
        (["--start_anyway_after", "2.5"], 0, 150, True, 0),
        (["--start_anyway_after", "5.1"], 50, 306, True, 50),
        (["--start_anyway_after", "5"], 0, 300, False, 0),
        (["--start_anyway_after", "0"], 0, 0, True, None),
    ],
)
def test_when_it_starts_the_command(
    box: FakeNedBox, options: list[str], level: float | Level, waited_s: float, started_anyway: bool, busy_before: float | None
) -> None:
    box.level = level if callable(level) else lambda _: level
    report = box.report(*options)
    assert (report["waited_s"], report["started_anyway"], report["busy_before_percent"]) == (waited_s, started_anyway, busy_before)


def test_it_waits_for_available_memory(box: FakeNedBox) -> None:
    box.available_kb = lambda second: ENOUGH_KB - (second < 1000)
    report = box.report()
    assert (report["waited_s"], report["started_anyway"]) == (1005, False)


@pytest.mark.parametrize(
    ("limit", "others", "command", "seconds", "expected", "too_busy"),
    [
        (35, 34.9, 60, 100, 34.9, False),
        (35, 35, 60, 100, 35, True),
        (35, 90, 0, 100, 90, True),
        (35, 0, 0, 0, None, None),
        (12.5, 20, 60, 100, 20, True),
    ],
)
def test_only_what_others_did_makes_others_too_busy(
    box: FakeNedBox, limit: float, others: float, command: float, seconds: float, expected: float | None, too_busy: bool | None
) -> None:
    box.level = lambda second: 0 if second < 300 else others
    box.command_percent, box.command_s = command, seconds
    report = box.report(*([] if limit == 35 else ["--busy_limit", str(limit)]))
    assert (report["busy_limit_percent"], report["others_busy_percent"], report["others_too_busy"]) == (limit, expected, too_busy)
    assert report["busy_percent"] == (None if expected is None else others + command)


def test_others_are_never_below_zero(box: FakeNedBox) -> None:
    def run(command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        box.command_time += 1  # Linux counts it a little differently than /proc/stat
        return FakeNedBox.run_command(box, command, **options)

    box.run_command = run  # type: ignore[method-assign]
    report = box.report()
    assert (report["others_busy_percent"], report["others_too_busy"]) == (0, False)


@pytest.mark.parametrize(("returncode", "expected"), [(1, 1), (2, 2), (-signal.SIGTERM, 143), (-signal.SIGKILL, 137)])
def test_the_exit_code_is_the_commands(box: FakeNedBox, returncode: int, expected: int) -> None:
    box.returncode = returncode
    assert box.report()["exit_code"] == expected


def test_the_command_gets_its_arguments_unchanged(box: FakeNedBox) -> None:
    command = [PROGRAM, "--help", "--busy_limit", "0", "--", "", "two words", "$HOME *"]
    assert box.call("--start_anyway_after", "0", "--", *command)[0] == 0
    assert box.calls == [command]


@pytest.mark.parametrize(
    "argv",
    [
        ["--busy_limit", "0", "--", PROGRAM],
        ["--busy_limit", "100.1", "--", PROGRAM],
        ["--busy_limit", "nan", "--", PROGRAM],
        ["--start_anyway_after", "-1", "--", PROGRAM],
        [PROGRAM],
        ["--"],
    ],
    ids=str,
)
def test_a_usage_error_runs_nothing(box: FakeNedBox, argv: list[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        box.call(*argv)
    out, err = box.capsys.readouterr()
    assert stopped.value.code == 2 and out == "" and err
    assert not box.calls and not box.sleeps


@pytest.mark.parametrize("missing", ["program", "stat", "meminfo"])
def test_what_keeps_the_command_from_starting_is_an_error(box: FakeNedBox, missing: str) -> None:
    program = "no-such-program" if missing == "program" else PROGRAM

    def write_all_but_the_missing_file() -> None:
        FakeNedBox.write_proc(box)
        (box.proc / missing).unlink(missing_ok=True)

    box.write_proc = write_all_but_the_missing_file  # type: ignore[method-assign]
    box.write_proc()
    code, out, err = box.call("--", program)
    output = read_command_output(NAME, code, out, err)
    assert (code, output["output_state"]) == (2, "error")
    assert (program if missing == "program" else missing) in " ".join(output["reasons"])
    assert not box.calls and (missing != "program" or not box.sleeps)


def test_a_command_that_the_system_refuses_to_start_is_an_error(box: FakeNedBox) -> None:
    def refuse(command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        raise OSError(8, "Exec format error", command[0])

    code, out, err = box.call("--start_anyway_after", "0", "--", PROGRAM, run=refuse)
    output = read_command_output(NAME, code, out, err)
    assert (code, output["output_state"]) == (2, "error") and PROGRAM in " ".join(output["reasons"])


def test_a_report_or_log_that_fails_leaves_the_exit_code_alone(box: FakeNedBox) -> None:
    box.returncode = 3
    (box.home / ".local").write_text("a file, so the log's folder can't be made")
    code, out, err = box.call("--start_anyway_after", "0", "--", PROGRAM)
    *_, warning, last = err.splitlines()
    assert (code, out) == (3, "") and json.loads(last.removeprefix(f"{NAME}: "))["exit_code"] == 3
    assert warning.startswith(f"{NAME}: ") and str(LOG.parent) in warning

    def run(command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        done = box.run_command(command, **options)
        (box.proc / "stat").unlink()
        return done

    code, out, err = box.call("--start_anyway_after", "0", "--", PROGRAM, run=run)
    assert (code, out) == (3, "") and "Traceback" not in err
    assert "stat" in err.splitlines()[-1] and '"exit_code"' not in err


# The real command, with bash as COMMAND


def start_really(home: Path, *argv: str) -> subprocess.Popen[str]:
    """Start the command in a process group of its own, as a shell does."""
    pipe = subprocess.PIPE
    command = [sys.executable, "-m", f"nn.operations.maintenance.{NAME}", *argv]
    environment = {**os.environ, "HOME": str(home), "MARK": "marked"}
    return subprocess.Popen(command, stdin=pipe, stdout=pipe, stderr=pipe, text=True, cwd=home, env=environment, start_new_session=True)


def test_the_real_command_shares_its_streams_folder_and_environment(tmp_path: Path) -> None:
    script = 'cat; pwd; echo "$MARK"; echo a warning >&2; kill -TERM $$'
    process = start_really(tmp_path, "--start_anyway_after", "0", "--", "bash", "-c", script)
    out, err = process.communicate("typed\n", timeout=30)
    assert (process.returncode, out) == (143, f"typed\n{tmp_path}\nmarked\n")
    assert "a warning" in err.splitlines() and json.loads(err.splitlines()[-1].removeprefix(f"{NAME}: "))["exit_code"] == 143


@pytest.mark.parametrize("command_runs", [False, True])
def test_ctrl_c_stops_both(tmp_path: Path, command_runs: bool) -> None:
    script = "trap 'sleep 1; echo cleaned up; exit 3' INT; touch started; echo ready; for _ in {1..150}; do sleep 0.1; done; touch finished"
    options = ["--start_anyway_after", "0"] if command_runs else []
    process = start_really(tmp_path, *options, "--", "bash", "-c", script)
    assert process.stdout and process.stderr
    first_line = (process.stdout if command_runs else process.stderr).readline()
    assert first_line
    os.killpg(process.pid, signal.SIGINT)
    out, err = process.communicate(timeout=20)
    assert (process.returncode, out) == (130, "cleaned up\n" if command_runs else "") and "Traceback" not in err and '"exit_code"' not in err
    assert {path.name for path in tmp_path.iterdir() if path.is_file()} == ({"started"} if command_runs else set())
    assert not (tmp_path / LOG).exists()


def test_a_second_ctrl_c_ends_the_wait_but_not_the_command(tmp_path: Path) -> None:
    script = "trap '' INT; echo ready; read -r line; touch finished"
    process = start_really(tmp_path, "--start_anyway_after", "0", "--", "bash", "-c", script)
    assert process.stdout and process.stdin and process.stdout.readline() == "ready\n"
    os.killpg(process.pid, signal.SIGINT)
    with pytest.raises(subprocess.TimeoutExpired):
        process.wait(timeout=1)
    os.killpg(process.pid, signal.SIGINT)
    assert process.wait(timeout=10) == 130
    process.stdin.write("go on\n")
    process.stdin.flush()
    out, err = process.communicate(timeout=20)
    assert out == "" and "Traceback" not in err and '"exit_code"' not in err
    assert (tmp_path / "finished").exists() and not (tmp_path / LOG).exists()


def test_a_stop_signal_to_the_program_alone_leaves_the_command_running(tmp_path: Path) -> None:
    process = start_really(tmp_path, "--start_anyway_after", "0", "--", "bash", "-c", "echo ready; read -r line; touch finished")
    assert process.stdout and process.stdin and process.stdout.readline() == "ready\n"
    process.terminate()
    time.sleep(0.5)  # a signal that is passed on would arrive by now
    process.stdin.write("go on\n")
    process.stdin.flush()
    process.communicate(timeout=20)
    assert (tmp_path / "finished").exists()
