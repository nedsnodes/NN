"""Wait until ned-box is quiet, run a command, and say how busy other programs kept ned-box meanwhile.

maintenance__contract, section 24, has the promises; maintenance__HLD, section 3, has the reasons.
"""

from __future__ import annotations

import json
import os
import resource
import shutil
import subprocess
import sys
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from nn.common.command_frame__common import COULD_NOT_ANSWER_EXIT_CODE, ToolArgumentParser, print_tool_output

TOOL_NAME = "run_when_ned_box_is_quiet"
LOG_FILE = Path(".local/state/NN_logs/operations/maintenance") / TOOL_NAME / "runs.jsonl"
LOOK_EVERY_S = 15
QUIET_FOR_S = 5 * 60
NEEDED_MEMORY_BYTES = 4_000_000_000
DEFAULT_BUSY_LIMIT = 35.0
DEFAULT_START_ANYWAY_AFTER_MINUTES = 120.0
CTRL_C_EXIT_CODE = 130


@dataclass(frozen=True)
class ProcessorTime:
    """Seconds since ned-box started, summed over all processors."""

    busy_s: float
    total_s: float


@dataclass(frozen=True)
class Wait:
    waited_s: float
    is_quiet: bool
    busy_percent: float | None


def read_processor_time(proc: Path) -> ProcessorTime:
    # The first line: cpu user nice system idle iowait irq softirq steal guest guest_nice. user and nice hold the guest times already.
    ticks = [int(value) for value in (proc / "stat").read_text(encoding="utf-8").splitlines()[0].split()[1:9]]
    idle, waiting_for_disk = ticks[3:5]
    ticks_per_s = os.sysconf("SC_CLK_TCK")
    return ProcessorTime((sum(ticks) - idle - waiting_for_disk) / ticks_per_s, sum(ticks) / ticks_per_s)


def read_available_memory_bytes(proc: Path) -> int:
    lines = (proc / "meminfo").read_text(encoding="utf-8").splitlines()
    return next(int(line.split()[1]) * 1024 for line in lines if line.startswith("MemAvailable:"))


def read_ended_children_s() -> float:
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


def busy_percent(before: ProcessorTime, after: ProcessorTime, command_s: float = 0.0) -> float | None:
    """The busy share between two readings, without what the command used; None if no time passed."""
    total_s = after.total_s - before.total_s
    if total_s <= 0:
        return None
    return max(0.0, 100 * (after.busy_s - before.busy_s - command_s) / total_s)


def run_command(command: list[str]) -> subprocess.CompletedProcess[Any]:
    """Run it to its end. subprocess.run would kill it a quarter of a second after Ctrl-C, before it has cleaned up."""
    process = subprocess.Popen(command)
    try:
        return subprocess.CompletedProcess(command, process.wait())
    except KeyboardInterrupt:
        process.wait()  # Ctrl-C reached the command too; a second one ends this wait
        raise


def wait_until_quiet(proc: Path, busy_limit: float, start_anyway_after_s: float, clock: Callable[[], float], sleep: Callable[[float], None]) -> Wait:
    start = clock()
    readings: deque[tuple[float, ProcessorTime]] = deque()
    while True:
        now, reading = clock(), read_processor_time(proc)
        last_reading = readings[-1][1] if readings else reading
        readings.append((now, reading))
        while len(readings) > 1 and now - readings[1][0] >= QUIET_FOR_S:  # the first one left is the newest that is 5 minutes old
            readings.popleft()
        first_time, first_reading = readings[0]
        busy, busy_now = busy_percent(first_reading, reading), busy_percent(last_reading, reading)
        # busy_now sees a program that has just started, which the average over 5 minutes would show only minutes later.
        is_calm = now - first_time >= QUIET_FOR_S and all(percent is not None and percent < busy_limit for percent in (busy, busy_now))
        if is_calm and read_available_memory_bytes(proc) >= NEEDED_MEMORY_BYTES:
            return Wait(now - start, True, busy)
        left_s = start_anyway_after_s - (now - start)
        if left_s <= 0:
            return Wait(now - start, False, busy)
        sleep(min(LOOK_EVERY_S, left_s))


def _say(text: str) -> None:
    print(f"{TOOL_NAME}: {text}", file=sys.stderr, flush=True)


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 1)


def _write_log(home: Path, entry: dict[str, Any]) -> None:
    try:
        path = home / LOG_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as log:
            log.write(json.dumps(entry) + "\n")
    except OSError as error:
        _say(f"the log of runs couldn't be written, and nothing else is affected: {error}")


def _build_parser() -> ToolArgumentParser:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=TOOL_NAME,
        usage=f"{TOOL_NAME} [--busy_limit PERCENT] [--start_anyway_after MINUTES] -- COMMAND [ARGUMENT ...]",
        description=(
            "Wait until ned-box is quiet, run COMMAND, and say how busy other programs kept ned-box meanwhile. For a measurement that a "
            "busy computer would spoil, and for a big batch that would slow down others. It waits at least 5 minutes, and up to "
            "--start_anyway_after, so run it in the background. The last line on stderr is the report, as JSON after the name: if "
            "others_too_busy is true, other programs may have spoiled a measurement, so measure again. If busy_percent, which counts "
            "COMMAND too, is near 100, others took time from COMMAND even if others_too_busy is false: go by others_busy_percent then. "
            "The exit code and stdout are COMMAND's. If COMMAND couldn't be started, the exit code is 2, and a line on stderr says that it "
            "wasn't run. To cancel, stop the whole process group: COMMAND goes on if only this program is killed."
        ),
    )
    parser.add_argument(
        "--busy_limit",
        metavar="PERCENT",
        type=float,
        default=DEFAULT_BUSY_LIMIT,
        help=f"quiet means that all processors together were less busy than this over the last 5 minutes and the last 15 seconds (default {DEFAULT_BUSY_LIMIT:g})",
    )
    parser.add_argument(
        "--start_anyway_after",
        metavar="MINUTES",
        type=float,
        default=DEFAULT_START_ANYWAY_AFTER_MINUTES,
        help=f"start COMMAND after this time even if ned-box is busy; 0: at once (default {DEFAULT_START_ANYWAY_AFTER_MINUTES:g})",
    )
    return parser


def run_when_ned_box_is_quiet_cli(
    argv: list[str] | None = None,
    *,
    home: Path | None = None,
    proc: Path = Path("/proc"),
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    run: Callable[[list[str]], subprocess.CompletedProcess[Any]] = run_command,
    read_command_time: Callable[[], float] = read_ended_children_s,
) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    options, separator, command = arguments, "", []
    if "--" in arguments:
        at = arguments.index("--")
        options, separator, command = arguments[:at], "--", arguments[at + 1 :]
    parser = _build_parser()
    args = parser.parse_args(options)
    if not separator or not command:
        parser.error("give the command to run after --, as in: -- uv run python -m MODULE")
    if not 0 < args.busy_limit <= 100:
        parser.error("--busy_limit must be above 0 and at most 100")
    if not 0 <= args.start_anyway_after < float("inf"):
        parser.error("--start_anyway_after must be a number of minutes, 0 or more")
    try:
        if shutil.which(command[0]) is None:
            raise FileNotFoundError(f"there is no program {command[0]} that can be run, so nothing was started")
        _say(
            f"waiting until ned-box was under {args.busy_limit:g}% busy for 5 minutes and has 4 GB of memory available; "
            f"starts anyway after {args.start_anyway_after:g} minutes"
        )
        wait = wait_until_quiet(proc, args.busy_limit, args.start_anyway_after * 60, clock, sleep)
        _say(f"{'ned-box is quiet' if wait.is_quiet else 'the latest time has come'}, so {command[0]} starts now")
        started_at = datetime.now().astimezone().isoformat(timespec="seconds")
        started, before, children_before_s = clock(), read_processor_time(proc), read_command_time()
        returncode = run(command).returncode
    except KeyboardInterrupt:
        return CTRL_C_EXIT_CODE
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        reasons = [f"{command[0]} wasn't run: {type(error).__name__}: {error}"]
        return print_tool_output(TOOL_NAME, {"output_state": "error", "reasons": reasons}, {"error": COULD_NOT_ANSWER_EXIT_CODE})
    exit_code = returncode if returncode >= 0 else 128 - returncode
    try:
        after = read_processor_time(proc)
        others = busy_percent(before, after, read_command_time() - children_before_s)
        report = {
            "exit_code": exit_code,
            "waited_s": _round(wait.waited_s),
            "ran_s": _round(clock() - started),
            "started_anyway": not wait.is_quiet,
            "busy_before_percent": _round(wait.busy_percent),
            "busy_percent": _round(busy_percent(before, after)),
            "others_busy_percent": _round(others),
            "busy_limit_percent": args.busy_limit,
            "others_too_busy": None if others is None else others >= args.busy_limit,
        }
        _write_log(home or Path.home(), {"started_at": started_at, "program": command[0], **report})
        _say(json.dumps(report))
    except Exception as error:  # noqa: BLE001 - the command has ended, so its exit code still counts
        _say(f"no report, because how busy ned-box was couldn't be read: {type(error).__name__}: {error}")
    return exit_code


if __name__ == "__main__":
    sys.stderr.write(f"{TOOL_NAME}: Run the package instead: uv run --project ~/NN python -m nn.operations.maintenance.{TOOL_NAME}\n")
    sys.exit(2)
