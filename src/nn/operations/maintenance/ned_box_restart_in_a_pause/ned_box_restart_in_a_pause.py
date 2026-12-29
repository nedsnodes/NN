"""Look whether ned-box could be restarted now without interrupting anybody, and log what would be in the way.

It can't restart ned-box yet. The log shows how often a pause comes and what blocks most, which decides how the restart is built.
"""

from __future__ import annotations

import pwd
import subprocess
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.json_file__common import append_json_line
from nn.operations.maintenance.leftover_processes_stop.ned_box_processes import NedBoxProcesses, Process
from nn.operations.maintenance.maintenance_jobs_check.system_updates import read_kernel_needs_restart
from nn.operations.maintenance.ned_box_restart_in_a_pause.pause_blockers import PauseLook, PausePaths

TOOL_NAME = "ned_box_restart_in_a_pause"
PROGRAM = f"uv run --project ~/NN python -m nn.operations.maintenance.{TOOL_NAME}"
MERGE_GATE_USER = "nn-merge-gate"
RESTART_MARK = Path("/run/reboot-required")
LOG_FILE = Path(".local/state/NN_logs/operations/maintenance") / TOOL_NAME / "looks.jsonl"
EXIT_CODES = {"pause": 0, "no_pause": 0}

Runner = Callable[..., subprocess.CompletedProcess]


def find_merge_gate_uid() -> int:
    return pwd.getpwnam(MERGE_GATE_USER).pw_uid


def find_restart_reasons(mark: Path, run: Runner) -> list[str]:
    reasons = [str(mark)] if mark.exists() else []
    try:
        return [*reasons, *(["Livepatch"] if read_kernel_needs_restart(run) else [])]
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        return [*reasons, f"unknown: {type(error).__name__}: {error}"]


def run_ned_box_restart_in_a_pause(look: PauseLook, mark: Path, dry_run: bool) -> dict[str, Any]:
    blockers = look.find_blockers()
    record = {
        "time": look.now.isoformat(timespec="seconds"),
        "blockers": [{"kind": blocker.kind, "what": blocker.what} for blocker in blockers],
        "restart_reasons": find_restart_reasons(mark, look.run),
    }
    if not dry_run:
        append_json_line(look.paths.home / LOG_FILE, record)
    output = {"output_state": "no_pause" if blockers else "pause", "dry_run": dry_run, "changed": True, **record}
    return output | ({"planned_actions": [f"add this look to ~/{LOG_FILE}"]} if dry_run else {})


def run_ned_box_restart_in_a_pause_cli(
    argv: Sequence[str] | None = None,
    *,
    paths: PausePaths | None = None,
    now: datetime | None = None,
    run: Runner = subprocess.run,
    list_processes: Callable[[], list[Process]] | None = None,
    gate_uid: int | None = None,
    mark: Path = RESTART_MARK,
) -> int:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=PROGRAM,
        description=(
            "Look on ned-box for everything that a restart would interrupt now, and add one line about it to ~/"
            f"{LOG_FILE}. It never restarts ned-box. To keep a restart away from work that it can't see, start that work with: "
            'sudo systemd-inhibit --what=shutdown --who=NAME --why="REASON" COMMAND. Exit 0 if it could look, whether or not there is a pause '
            "(output_state pause or no_pause), 2 if it couldn't."
        ),
    )
    parser.add_argument("--dry-run", action="store_true", help="only print what it finds: write nothing to the log")
    args = parser.parse_args(argv)
    try:
        processes = (list_processes or NedBoxProcesses().list)()
        uid = find_merge_gate_uid() if gate_uid is None else gate_uid
        output = run_ned_box_restart_in_a_pause(PauseLook(paths or PausePaths(), run, now or datetime.now(UTC), processes, uid), mark, args.dry_run)
    except Exception as error:  # noqa: BLE001
        output = {"output_state": "error", "reasons": [f"{type(error).__name__}: {error}"]}
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


if __name__ == "__main__":
    print(f"{TOOL_NAME}: Run the package instead: {PROGRAM}", file=sys.stderr)
    sys.exit(2)
