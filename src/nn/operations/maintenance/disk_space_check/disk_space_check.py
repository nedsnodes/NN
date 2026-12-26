"""Warn maintenance_manager when /tmp or the main disk of ned-box is running out of space or files.

Each run compares how full each disk is with WARNING_LEVELS. The first run that finds it at or over a level sends one
message, which lists the largest folders. ~/.local/state/nn-agents/maintenance_manager/disk-space-warned.json keeps the
highest level sent for each measure, until a run finds that measure under the lowest level again. It deletes nothing.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message

_TOOL_NAME = "disk_space_check"
SENDER = "disk-space-check"
RECIPIENT = "maintenance_manager"
DISKS = ("/tmp", "/")
WARNING_LEVELS = (80, 90)  # percent
# systemd lets each user fill only 80% of a tmpfs /tmp, and statvfs doesn't show that limit. Nearly all of /tmp is one user's.
TMP_SPACE_PER_USER_PERCENT = 80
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


def measure_disk(disk: str, read_usage: Callable[[str], Any]) -> list[dict[str, Any]]:
    """How full the disk is, in space and, if it has a fixed number of files (btrfs, the main disk's, has none), in files."""
    usage = read_usage(disk)
    amounts = [("space", (usage.f_blocks - usage.f_bfree) * usage.f_frsize, usage.f_bavail * usage.f_frsize)]
    if usage.f_files:
        amounts.append(("files", usage.f_files - usage.f_ffree, usage.f_favail))
    measures = []
    for measure, used, free in amounts:
        limit = used + free  # as df counts it: 100% is where an ordinary user's writes start to fail
        if (disk, measure) == ("/tmp", "space"):
            limit = min(limit, usage.f_blocks * usage.f_frsize * TMP_SPACE_PER_USER_PERCENT // 100)
        measures.append({"disk": disk, "measure": measure, "used": used, "limit": limit, "percent": round(100 * used / limit, 1)})
    return measures


def list_largest_folders(disk: str, measure: str, run: Runner) -> list[dict[str, Any]]:
    """The largest folders on the disk, without any that is mostly one folder inside it, which is listed instead."""
    unit = "--inodes" if measure == "files" else "--block-size=1"
    command = ["du", "--one-file-system", f"--max-depth={FOLDER_DEPTH}", unit, disk]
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
    largest = sorted((folder for folder in sizes if folder != disk and folder not in mostly_one_folder), key=lambda folder: (-sizes[folder], folder))
    return [{"folder": folder, "used": sizes[folder]} for folder in largest[:LARGEST_FOLDERS_LISTED]]


def format_amount(measure: str, amount: int) -> str:
    return f"{amount:,} files" if measure == "files" else f"{amount / 1e9:,.1f} GB"


def build_warning_message(warnings_due: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for due in warnings_due:
        measure = due["measure"]
        lines.append(
            f"{due['disk']} on ned-box is {due['percent']}% full, counting {measure}: {format_amount(measure, due['used'])} of {format_amount(measure, due['limit'])}. When it is full, programs that write there fail."
        )
        if due["largest_folders"]:
            lines.append("Largest folders (one may be inside another; any that this job may not read, such as root's, are missing or shown too small):")
            lines += [f"- {found['folder']}: {format_amount(measure, found['used'])}" for found in due["largest_folders"]]
        else:
            lines.append("Its largest folders couldn't be listed; use du to find them.")
        lines.append("")
    lines.append("Find out whose the large folders are and ask each owner to clear what is no longer needed. Nothing was deleted.")
    top_level = WARNING_LEVELS[-1]
    at_top_level = f"at {top_level}%, if it isn't there yet, or " if any(due["level"] < top_level for due in warnings_due) else ""
    lines.append(f"You'll hear again about the same disk and measure only {at_top_level}once it drops below {WARNING_LEVELS[0]}% and fills up again.")
    return "\n".join(lines)


def read_warned(path: Path) -> dict[str, int]:
    if not path.exists():
        return {}
    try:
        warned = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise ValueError(f"{path} isn't JSON ({error}); delete it to start fresh (a warning already sent may be sent again)") from error
    if not isinstance(warned, dict) or not all(type(level) is int for level in warned.values()):
        raise ValueError(f"{path} isn't a JSON object of whole numbers; delete it to start fresh (a warning already sent may be sent again)")
    return warned


def write_warned(path: Path, warned: dict[str, int]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as tmp:
        tmp.write(json.dumps(warned, indent=1))
    os.replace(tmp.name, path)


def run_disk_space_check(paths: DiskSpacePaths, run: Runner, read_usage: Callable[[str], Any], dry_run: bool) -> dict[str, Any]:
    before = read_warned(paths.warned_file)
    warned = dict(before)
    measures: list[dict[str, Any]] = []
    reasons: list[str] = []
    warnings: list[str] = []
    for disk in DISKS:
        try:
            measures += measure_disk(disk, read_usage)
        except OSError as error:
            reasons.append(f"couldn't read how full {disk} is ({type(error).__name__}: {error})")
    due: list[dict[str, Any]] = []
    for found in measures:
        key = f"{found['disk']} {found['measure']}"
        level = max((level for level in WARNING_LEVELS if found["percent"] >= level), default=0)
        if not level:
            warned.pop(key, None)
        elif level > warned.get(key, 0):
            due.append({**found, "level": level, "key": key})
    for item in due:
        try:
            item["largest_folders"] = list_largest_folders(item["disk"], item["measure"], run)
        except (OSError, subprocess.TimeoutExpired) as error:
            item["largest_folders"] = []
            warnings.append(f"couldn't list the largest folders of {item['disk']} ({type(error).__name__}: {error})")
    sent = False
    if due and not dry_run:
        outcome = run_send_named_agent_message(SENDER, RECIPIENT, build_warning_message(due), run)
        sent = outcome.reached
        if not sent:
            reasons.append(f"couldn't send the warning to {RECIPIENT} ({outcome.problem}); the next run will retry")
    if sent or dry_run:
        warned.update({item["key"]: item["level"] for item in due})
    if warned != before and not dry_run:
        write_warned(paths.warned_file, warned)
    nearly_full = any(found["percent"] >= WARNING_LEVELS[0] for found in measures)
    result: dict[str, Any] = {
        "output_state": "error" if reasons else "nearly_full" if nearly_full else "enough_space",
        "dry_run": dry_run,
        "changed": sent or warned != before,
        "measures": measures,
        "new_warnings": [{k: v for k, v in item.items() if k != "key"} for item in due],
        "warnings": warnings,
    }
    if reasons:
        result["reasons"] = reasons
    if dry_run:
        result["planned_actions"] = [f"message {RECIPIENT} that {item['disk']} is {item['percent']}% full, counting {item['measure']}" for item in due]
        if warned != before:
            result["planned_actions"].append(f"update {paths.warned_file}")
    return result


_EXIT_CODES = {"enough_space": 0, "nearly_full": 1, "error": 2}


def run_disk_space_check_cli(
    argv: list[str] | None = None,
    paths: DiskSpacePaths | None = None,
    run: Runner = subprocess.run,
    read_usage: Callable[[str], Any] = os.statvfs,
) -> int:
    parser = argparse.ArgumentParser(
        prog="uv run python -m nn.operations.maintenance.disk_space_check",
        description=(
            f"Check how full {' and '.join(DISKS)} are, and message {RECIPIENT} when one first reaches {WARNING_LEVELS[0]}% and again at "
            f"{WARNING_LEVELS[1]}%. Exit 0 if all are under {WARNING_LEVELS[0]}%, 1 if any isn't, 2 if it could not check or send."
        ),
        allow_abbrev=False,
    )
    parser.add_argument("--dry-run", action="store_true", help="check and report, but write no files and send nothing")
    args = parser.parse_args(argv)
    try:
        result = run_disk_space_check(paths or DiskSpacePaths(), run, read_usage, args.dry_run)
    except Exception as exc:  # noqa: BLE001
        result = {"output_state": "error", "reasons": [f"{type(exc).__name__}: {exc}"]}
    if result["output_state"] == "error":
        sys.stderr.write(f"{_TOOL_NAME}: {' '.join('; '.join(result['reasons']).split())}\n")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return _EXIT_CODES[result["output_state"]]


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.operations.maintenance.disk_space_check\n")
    sys.exit(2)
