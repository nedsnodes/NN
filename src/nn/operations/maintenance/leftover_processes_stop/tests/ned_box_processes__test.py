"""What leftover_processes_stop reads and signals: a made-up /proc folder, and one child process that the test itself starts."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from nn.operations.maintenance.leftover_processes_stop.leftover_processes_stop import LeftoverPaths, run_leftover_processes_stop_cli
from nn.operations.maintenance.leftover_processes_stop.ned_box_processes import NedBoxProcesses, Process, send_stop_signal

TICKS = os.sysconf("SC_CLK_TCK")
UPTIME = 1_000_000  # seconds
FILES = ("stat", "status", "cmdline", "cgroup")

# Python tells an audit hook of each file just before it is opened. A hook can't be removed, so one hook serves every test.
_at_open: list[Callable[[Path], None]] = []
_hooks_added: list[bool] = []


def _audit(event: str, arguments: tuple[Any, ...]) -> None:
    if _at_open and event == "open" and isinstance(arguments[0], (str, bytes)):
        _at_open[0](Path(os.fsdecode(arguments[0])))


@pytest.fixture
def at_open() -> Iterator[list[Callable[[Path], None]]]:
    if not _hooks_added:
        sys.addaudithook(_audit)
        _hooks_added.append(True)
    yield _at_open
    _at_open.clear()


def _write_process(
    proc: Path,
    pid: int,
    cmdline: bytes = b"/usr/bin/a\0-b\0",
    *,
    name: str = "a",
    start: int = 5000,
    unit: str = "one.service",
    uid: int = 1234,
    kb: tuple[int, int] = (200 * 1024, 150 * 1024),  # in memory and in swap, as /proc shows them
) -> None:
    folder = proc / str(pid)
    folder.mkdir(exist_ok=True)
    after_name = ["S", "77", *["1"] * 17, str(start), "999", "888", *["2"] * 28]  # fields 3 to 52: the parent is 4, and the start is 22
    (folder / "stat").write_text(f"{pid} ({name}) {' '.join(after_name)}\n")
    (folder / "status").write_text(
        f"Name:\ta\nPPid:\t77\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\nVmPeak:\t 9999999 kB\nVmRSS:\t  {kb[0]} kB\nVmSwap:\t  {kb[1]} kB\n"
    )
    (folder / "cmdline").write_bytes(cmdline)
    (folder / "cgroup").write_text(f"0::/user.slice/user-1000.slice/{unit}\n")


@pytest.fixture
def proc(tmp_path: Path) -> Path:
    folder = tmp_path / "proc"
    folder.mkdir()
    (folder / "uptime").write_text(f"{UPTIME}.00 5000000.00\n")
    (folder / "meminfo").write_text("MemTotal: 100 kB\nSwapCached: 7 kB\nSwapTotal:      4000 kB\nSwapFree:       1000 kB\n")
    (folder / "sys").mkdir()
    return folder


def test_each_field_of_a_process(proc: Path) -> None:
    start = (UPTIME - 3600) * TICKS
    _write_process(proc, 42, b"/usr/bin/a\0\0two words\0", start=start, unit="fleet-tmux.service")
    (process,) = NedBoxProcesses(proc=proc).list()
    assert (process.pid, process.parent, process.start, process.uid) == (42, 77, str(start), 1234)
    assert (tuple(process.argv), process.unit) == (("/usr/bin/a", "", "two words"), "fleet-tmux.service")
    assert process.mb == pytest.approx(367, abs=1)  # 350 * 1,024 kB of 1,024 bytes
    assert abs(process.age - timedelta(hours=1)) < timedelta(seconds=2)


@pytest.mark.parametrize(("gvfsd_kb", "large_kb", "over"), [(292_000, 488_000, False), (296_000, 494_000, True)])
def test_the_limits_in_mb_count_a_kb_of_proc_as_1024_bytes(
    proc: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], gvfsd_kb: int, large_kb: int, over: bool
) -> None:
    """300 MB is 292,969 of /proc's kB, and 500 MB is 488,282."""
    _write_process(proc, 42, b"/usr/libexec/gvfsd-http\0", uid=os.getuid(), kb=(gvfsd_kb - 100_000, 100_000))
    _write_process(proc, 43, b"/usr/bin/bigd\0", kb=(large_kb - 100_000, 100_000))
    code = run_leftover_processes_stop_cli(
        [],
        paths=LeftoverPaths(home=tmp_path),
        processes=NedBoxProcesses(proc=proc),
        signaler=lambda process: pytest.fail(f"signal to process {process.pid}"),
        run=lambda *arguments, **options: pytest.fail("a message was sent"),
        now=lambda: datetime(2026, 12, 20, tzinfo=UTC),
        sleep=lambda seconds: None,
    )
    output = json.loads(capsys.readouterr().out)
    large = [pid for report in output["reports"] if report["kind"] == "large_old" for pid in report["pids"]]
    assert (code, [row["pid"] for row in output["stopped"]], large) == (0, [42] * over, [43] * over)


@pytest.mark.parametrize("name", ["two words", "a) S 1 (b", "x)", "(", ") R 1 1 1"])
def test_a_program_name_with_brackets_or_spaces(proc: Path, name: str) -> None:
    _write_process(proc, 42, name=name)
    (process,) = NedBoxProcesses(proc=proc).list()
    assert (process.parent, process.start) == (77, "5000")


def test_odd_processes_do_not_hide_the_others(proc: Path) -> None:
    _write_process(proc, 41, b"")  # a kernel thread or a zombie
    _write_process(proc, 42, b"\0x\0")
    _write_process(proc, 43, b"/usr/bin/\xff\0")
    (proc / "44").mkdir()  # it ended before its files were read
    _write_process(proc, 45)
    processes = {process.pid: tuple(process.argv) for process in NedBoxProcesses(proc=proc).list()}
    assert set(processes) == {42, 43, 45} and processes[42] == ("", "x") and processes[45] == ("/usr/bin/a", "-b")


def test_a_process_that_ends_while_it_is_read_is_left_out(proc: Path, at_open: list[Callable[[Path], None]]) -> None:
    _write_process(proc, 42)
    _write_process(proc, 43)
    opened: list[str] = []

    def end_at_the_second_file(path: Path) -> None:
        if path.parent == proc / "42" and path.name in FILES:
            opened.append(path.name)
            if len(set(opened)) == 2:
                shutil.rmtree(proc / "42", ignore_errors=True)

    at_open.append(end_at_the_second_file)
    listed = [process.pid for process in NedBoxProcesses(proc=proc).list()]
    assert len(set(opened)) >= 2 and listed == [43]


@pytest.mark.parametrize(("total", "free", "percent"), [(4000, 1000, 75), (10_000, 4996, 50.04), (4000, 4000, 0), (0, 0, 0)])
def test_swap_percent(proc: Path, total: int, free: int, percent: int) -> None:
    (proc / "meminfo").write_text(f"MemTotal: 100 kB\nSwapCached: 7 kB\nSwapTotal: {total} kB\nSwapFree: {free} kB\n")
    assert NedBoxProcesses(proc=proc).swap_percent() == pytest.approx(percent)


def test_own_process_and_user(proc: Path) -> None:
    processes = NedBoxProcesses(proc=proc)
    assert (processes.own_pid, processes.own_uid) == (os.getpid(), os.getuid())


def _wait_for_command_line(pid: int, expected: bytes) -> None:
    """Popen can return a moment before Linux fills in the new program's command line, and until then it reads as empty."""
    deadline = time.monotonic() + 10
    while (cmdline := Path(f"/proc/{pid}/cmdline").read_bytes()) != expected:
        if time.monotonic() > deadline:
            pytest.fail(f"after 10 s, the command line of the test's child is {cmdline!r}")
        time.sleep(0.001)


@pytest.fixture
def child(monkeypatch: pytest.MonkeyPatch) -> Iterator[subprocess.Popen[bytes]]:
    """A real child process, and the only one that may get a signal."""
    if sys.platform != "linux":
        pytest.skip("the real /proc and pidfd exist only on Linux")
    child = subprocess.Popen(["sleep", "60"])
    try:
        _wait_for_command_line(child.pid, b"sleep\x0060\0")
    except BaseException:
        child.kill()
        child.wait()
        raise
    for name in ("kill", "killpg", "pidfd_open"):
        original = getattr(os, name)

        def only_the_child(pid: int, *arguments: Any, original: Callable[..., Any] = original) -> Any:
            if pid != child.pid:
                pytest.fail(f"signal to process {pid}, which isn't the test's child")
            return original(pid, *arguments)

        monkeypatch.setattr(os, name, only_the_child)
    yield child
    monkeypatch.undo()
    child.kill()
    child.wait()


def _read_child(proc: Path, child: subprocess.Popen[bytes]) -> Process:
    """Read the child from a copy of its real files."""
    shutil.copyfile("/proc/uptime", proc / "uptime")
    (proc / str(child.pid)).mkdir()
    for name in FILES:
        shutil.copyfile(f"/proc/{child.pid}/{name}", proc / str(child.pid) / name)
    (process,) = NedBoxProcesses(proc=proc).list()
    return process


def test_the_stop_signal_reaches_a_real_process_as_read(proc: Path, child: subprocess.Popen[bytes]) -> None:
    process = _read_child(proc, child)
    assert (process.pid, process.parent, process.uid, tuple(process.argv)) == (child.pid, os.getpid(), os.getuid(), ("sleep", "60"))
    assert timedelta(0) <= process.age + timedelta(seconds=1) < timedelta(minutes=1) and 0 < process.mb < 100
    send_stop_signal(process)
    assert child.wait(timeout=10) == -signal.SIGTERM


def test_a_process_with_another_start_gets_no_signal(proc: Path, child: subprocess.Popen[bytes]) -> None:
    process = _read_child(proc, child)
    with pytest.raises(ProcessLookupError):
        send_stop_signal(replace(process, start=str(int(process.start) - 1)))
    with pytest.raises(subprocess.TimeoutExpired):
        child.wait(timeout=0.3)


def test_a_process_that_has_ended_gets_no_signal(proc: Path, child: subprocess.Popen[bytes]) -> None:
    process = _read_child(proc, child)
    child.terminate()
    child.wait(timeout=10)
    with pytest.raises(ProcessLookupError):
        send_stop_signal(process)
