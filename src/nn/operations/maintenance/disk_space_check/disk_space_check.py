"""Warn maintenance_manager when the main disk of ned-box, which also holds /tmp and /home, is running out of space.

Each run compares how full the disk is with WARNING_LEVELS. The first run that finds it at or over a level sends one
message, which lists the largest folders. ~/.local/state/nn-agents/maintenance_manager/disk-space-warned.json keeps the
highest level sent, until a run finds the disk under the lowest level again. It deletes nothing.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output

_TOOL_NAME = "disk_space_check"
SENDER = "disk-space-check"
RECIPIENT = "maintenance_manager"
DISK = "/"
WARNING_LEVELS = (80, 90)  # percent
LARGEST_FOLDERS_LISTED = 8
FOLDER_DEPTH = 7  # deep enough to name one named agent's temporary folder, /home/USER/.local/state/nn-agents/claude_tmp/NAME
LIST_FOLDERS_TIMEOUT_S = 600

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass
class DiskSpacePaths:
    home: Path = field(default_factory=Path.home)

    @property
    def warned_file(self) -> Path:
        return self.home / ".local" / "state" / "nn-agents" / "maintenance_manager" / "disk-space-warned.json"


def measure_disk(read_usage: Callable[[str], Any]) -> dict[str, Any]:
    usage = read_usage(DISK)
    used = (usage.f_blocks - usage.f_bfree) * usage.f_frsize
    limit = used + usage.f_bavail * usage.f_frsize  # as df counts it: 100% is where an ordinary user's writes start to fail
    return {"used": used, "limit": limit, "percent": round(100 * used / limit, 1)}


def list_largest_folders(run: Runner) -> list[dict[str, Any]]:
    """The largest folders on the disk, without any that is mostly one folder inside it, which is listed instead."""
    command = ["du", "--one-file-system", f"--max-depth={FOLDER_DEPTH}", "--block-size=1", DISK]
    # du exits 1 when it can't read some folder, as it never can on the main disk; what it could read still counts.
    listed = run(command, capture_output=True, text=True, errors="replace", timeout=LIST_FOLDERS_TIMEOUT_S)
    sizes: dict[str, int] = {}
    for line in listed.stdout.splitlines():
        size, _, folder = line.partition("\t")
        if folder and size.isdigit():
            sizes[folder] = int(size)
    if not sizes:
        raise OSError(f"du exit {listed.returncode}: {listed.stderr.strip()[:200]}")
    mostly_one_folder = {str(PurePosixPath(folder).parent) for folder, size in sizes.items() if size > sizes.get(str(PurePosixPath(folder).parent), size) / 2}
    largest = sorted((folder for folder in sizes if folder != DISK and folder not in mostly_one_folder), key=lambda folder: (-sizes[folder], folder))
    return [{"folder": folder, "used": sizes[folder]} for folder in largest[:LARGEST_FOLDERS_LISTED]]


def format_size(size: int) -> str:
    return f"{size / 1e9:,.1f} GB"


def build_warning_message(measured: dict[str, Any], new_warning: dict[str, Any]) -> str:
    lines = [
        f"The main disk of ned-box ({DISK}) is {measured['percent']}% full: {format_size(measured['used'])} of {format_size(measured['limit'])}. When it is full, programs that write there fail."
    ]
    if new_warning["largest_folders"]:
        lines.append("Largest folders (one may be inside another; any that this job may not read, such as root's, are missing or shown too small):")
        lines += [f"- {found['folder']}: {format_size(found['used'])}" for found in new_warning["largest_folders"]]
    else:
        lines.append("Its largest folders couldn't be listed; use du to find them.")
    lines.append("")
    lines.append("Find out whose the large folders are and ask each owner to clear what is no longer needed. Nothing was deleted.")
    lines.append(
        "Deleted files free their space only when no snapshot holds them any more, about 48 hours later. To free it sooner, delete the oldest snapshots first: "
        "sudo ls /.snapshots lists them, and sudo btrfs subvolume delete /.snapshots/NAME deletes one. The space comes back only after a while: before you delete "
        "another, run sudo btrfs subvolume sync /, which waits for that, and look at df -h / (maintenance_manager__runbook, section 6)."
    )
    top_level = WARNING_LEVELS[-1]
    at_top_level = f"at {top_level}%, or " if new_warning["level"] < top_level else ""
    lines.append(f"You'll hear about this disk again only {at_top_level}once it drops below {WARNING_LEVELS[0]}% and fills up again.")
    return "\n".join(lines)


def read_warned_level(path: Path) -> int:
    if not path.exists():
        return 0
    try:
        warned = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise ValueError(f"{path} isn't JSON ({error}); delete it to start fresh (a warning already sent may be sent again)") from error
    if not isinstance(warned, dict) or type(warned.get("level")) is not int:
        raise ValueError(f"{path} isn't a JSON object whose level is a whole number; delete it to start fresh (a warning already sent may be sent again)")
    return warned["level"]


def write_warned_level(path: Path, level: int) -> None:
    write_file_atomically(path, json.dumps({"level": level}), 0o600)


def run_disk_space_check(paths: DiskSpacePaths, run: Runner, read_usage: Callable[[str], Any], dry_run: bool) -> dict[str, Any]:
    warned_before = read_warned_level(paths.warned_file)
    measured = measure_disk(read_usage)
    level = max((level for level in WARNING_LEVELS if measured["percent"] >= level), default=0)
    warned = warned_before if level else 0
    reasons: list[str] = []
    warnings: list[str] = []
    new_warning: dict[str, Any] | None = None
    if level > warned:
        new_warning = {"level": level, "largest_folders": []}
        try:
            new_warning["largest_folders"] = list_largest_folders(run)
        except (OSError, subprocess.TimeoutExpired) as error:
            warnings.append(f"couldn't list the largest folders of {DISK} ({type(error).__name__}: {error})")
        if not dry_run:
            outcome = run_send_named_agent_message(SENDER, RECIPIENT, build_warning_message(measured, new_warning), run)
            if not outcome.reached:
                reasons.append(f"couldn't send the warning to {RECIPIENT} ({outcome.problem}); the next run will retry")
        if not reasons:
            warned = level
    if warned != warned_before and not dry_run:
        write_warned_level(paths.warned_file, warned)
    result: dict[str, Any] = {
        "output_state": "error" if reasons else "nearly_full" if level else "enough_space",
        "dry_run": dry_run,
        "changed": warned != warned_before,
        **measured,
        "new_warning": new_warning,
        "warnings": warnings,
    }
    if reasons:
        result["reasons"] = reasons
    if dry_run:
        result["planned_actions"] = [f"message {RECIPIENT} that {DISK} is {measured['percent']}% full"] if new_warning else []
        if warned != warned_before:
            result["planned_actions"].append(f"update {paths.warned_file}")
    return result


_EXIT_CODES = {"enough_space": 0, "nearly_full": 1}


def run_disk_space_check_cli(
    argv: list[str] | None = None,
    paths: DiskSpacePaths | None = None,
    run: Runner = subprocess.run,
    read_usage: Callable[[str], Any] = os.statvfs,
) -> int:
    parser = ToolArgumentParser(
        tool_name=_TOOL_NAME,
        prog="uv run python -m nn.operations.maintenance.disk_space_check",
        description=(
            f"Check how full the main disk ({DISK}) is, and message {RECIPIENT} when it first reaches {WARNING_LEVELS[0]}% and again at "
            f"{WARNING_LEVELS[1]}%. Exit 0 if it is under {WARNING_LEVELS[0]}%, 1 if it isn't, 2 if it could not check or send."
        ),
    )
    parser.add_argument("--dry-run", action="store_true", help="check and report, but write no files and send nothing")
    args = parser.parse_args(argv)
    try:
        result = run_disk_space_check(paths or DiskSpacePaths(), run, read_usage, args.dry_run)
    except Exception as exc:  # noqa: BLE001
        result = {"output_state": "error", "reasons": [f"{type(exc).__name__}: {exc}"]}
    return print_tool_output(_TOOL_NAME, result, _EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.operations.maintenance.disk_space_check\n")
    sys.exit(2)
