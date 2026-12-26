"""Read ned-box's processes from /proc, and send one of them a normal stop signal."""

from __future__ import annotations

import os
import signal
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path


@dataclass(frozen=True)
class Process:
    pid: int
    parent: int
    start: str  # field 22 of /proc/PID/stat: a PID that is used again gets another start
    uid: int
    argv: tuple[str, ...]
    mb: float  # in use, plus moved to swap
    age: timedelta
    unit: str  # the last part of its cgroup's path, such as fleet-tmux.service


def _read_stat(pid: int) -> list[str]:
    """The fields after the program's name, which may itself hold spaces and brackets: the parent is [1], the start [19]."""
    return Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace").rpartition(")")[2].split()


def _read_process(pid: int, uptime_s: float) -> Process | None:
    """None for a kernel thread, which has no command line."""
    argv = Path(f"/proc/{pid}/cmdline").read_bytes().decode("utf-8", "replace").rstrip("\0").split("\0")
    if not argv[0]:
        return None
    stat = _read_stat(pid)
    status = dict(line.split(":", 1) for line in Path(f"/proc/{pid}/status").read_text(encoding="utf-8", errors="replace").splitlines() if ":" in line)
    kilobytes = sum(int(status.get(name, "0").split()[0]) for name in ("VmRSS", "VmSwap"))
    age = timedelta(seconds=max(0.0, uptime_s - int(stat[19]) / os.sysconf("SC_CLK_TCK")))
    unit = Path(f"/proc/{pid}/cgroup").read_text(encoding="utf-8", errors="replace").strip().rpartition("/")[2]
    return Process(pid, int(stat[1]), stat[19], int(status["Uid"].split()[0]), tuple(argv), kilobytes / 1000, age, unit)


class NedBoxProcesses:
    own_uid = os.getuid()
    own_pid = os.getpid()

    def list(self) -> list[Process]:
        uptime_s = float(Path("/proc/uptime").read_text(encoding="utf-8").split()[0])
        found = []
        for folder in Path("/proc").iterdir():
            if folder.name.isdigit():
                try:
                    found.append(_read_process(int(folder.name), uptime_s))
                except (FileNotFoundError, ProcessLookupError) as _:  # it ended meanwhile
                    continue
        return [process for process in found if process]

    def swap_percent(self) -> float:
        lines = Path("/proc/meminfo").read_text(encoding="utf-8").splitlines()
        sizes = {name: int(value.split()[0]) for name, _, value in (line.partition(":") for line in lines)}
        return 100 * (sizes["SwapTotal"] - sizes["SwapFree"]) / sizes["SwapTotal"] if sizes["SwapTotal"] else 0.0


def send_stop_signal(process: Process) -> None:
    """SIGTERM through a pidfd, which stays with this one process even if its PID is used again."""
    handle = os.pidfd_open(process.pid)
    try:
        try:
            start = _read_stat(process.pid)[19]
        except FileNotFoundError as error:
            raise ProcessLookupError(process.pid) from error
        if start != process.start:
            raise ProcessLookupError(process.pid)
        signal.pidfd_send_signal(handle, signal.SIGTERM)
    finally:
        os.close(handle)
