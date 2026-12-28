"""Delete named agents' temporary files on ned-box once their session is over and a Timeshift snapshot holds them.

named_agent_start gives each named agent the folder ~/.local/state/nn-agents/claude_tmp/NAME. Each run deletes
the folder of an agent whose tmux session has been closed for 90 minutes, if nothing in it changed in that time and a
finished snapshot started after the last change. The folder of an agent whose session runs is left alone.

Before it deletes a folder, it saves the folder's files in ~/.local/state/nn-agents/agent_temp_files_kept/NAME, as one compressed
tar file, except what can be made again, sign-in files and files over 10 MB. Tests that reopen old sessions need the files that those
sessions had made. It deletes each tar file after 90 days.

With no snapshot from the last 6 hours, it deletes no agent's folder and exits 2.
~/.local/state/nn-agents/maintenance_manager/agent-temp-files-closed.json keeps when a run first found each session closed.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output

_TOOL_NAME = "agent_temp_files_delete"
# The last one is what tmux says when no server has run since the last boot, so its socket doesn't exist.
TMUX_NO_SESSION_ERRORS = ("can't find session", "no server running", "(No such file or directory)")
CLOSED_FOR = timedelta(minutes=90)
NEWEST_SNAPSHOT_MAX_AGE = timedelta(hours=6)  # one starts every full hour and takes up to 80 minutes
KEPT_FOR = timedelta(days=90)
KEPT_FILE_MAX_BYTES = 10_000_000
FOLDERS_NOT_KEPT = {".git", "node_modules", "__pycache__", ".cache", ".pytest_cache", ".ruff_cache"}
_SIGN_IN_FILE = re.compile(r"\.credentials\.json|auth\.json|\.?claude\.json.*|.*\.(pem|key)")
_KEPT_FILE_NAME = "%Y-%m-%dT%H%M%SZ.tar.gz"
_AGENT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
# Timeshift writes these two lines when a snapshot is complete. A snapshot is named for its start, in local time.
_SNAPSHOT_NAME = re.compile(r"Created control file: \S*/snapshots/(\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d)/info\.json")
_SNAPSHOT_SAVED = "RSYNC Snapshot saved successfully"

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass
class AgentTempFilesPaths:
    home: Path = field(default_factory=Path.home)
    timeshift_logs: Path = Path("/var/log/timeshift")

    @property
    def state(self) -> Path:
        return self.home / ".local" / "state" / "nn-agents"

    @property
    def claude_tmp(self) -> Path:
        return self.state / "claude_tmp"

    @property
    def kept(self) -> Path:
        return self.state / "agent_temp_files_kept"

    @property
    def closed_file(self) -> Path:
        return self.state / "maintenance_manager" / "agent-temp-files-closed.json"


def find_newest_snapshot_start(logs: Path) -> datetime | None:
    """When the newest finished snapshot started: it holds every file last changed before then."""
    for log in sorted(logs.glob("*_backup.log"), reverse=True):
        text = log.read_text(encoding="utf-8", errors="replace")
        name = _SNAPSHOT_NAME.search(text)
        if name and _SNAPSHOT_SAVED in text:
            return datetime.strptime(name[1], "%Y-%m-%d_%H-%M-%S").astimezone(UTC)
    return None


def session_runs(name: str, run: Runner) -> bool:
    done = run(["tmux", "has-session", "-t", f"={name}"], capture_output=True, text=True, timeout=15)
    if done.returncode == 0:
        return True
    if done.returncode == 1 and any(error in done.stderr for error in TMUX_NO_SESSION_ERRORS):
        return False
    raise OSError(f"tmux exit {done.returncode}: {done.stderr.strip()[:200]}")


def find_last_change(folder: Path) -> datetime:
    """The newest change in the folder. The change time counts too, because a copied file keeps its old modification time."""
    newest = 0.0
    for parent, _, files in os.walk(folder):
        for path in (parent, *(os.path.join(parent, file) for file in files)):
            status = os.lstat(path)
            newest = max(newest, status.st_mtime, status.st_ctime)
    return datetime.fromtimestamp(newest, UTC)


def read_closed(path: Path) -> dict[str, datetime]:
    if not path.exists():
        return {}
    return {name: datetime.fromisoformat(time).astimezone(UTC) for name, time in json.loads(path.read_text(encoding="utf-8")).items()}


def write_closed(path: Path, closed: dict[str, datetime]) -> None:
    write_file_atomically(path, json.dumps({name: time.isoformat() for name, time in sorted(closed.items())}, indent=1), 0o600)


def is_not_kept(folder: str, names: set[str]) -> bool:
    """Whether the folder, which holds these names, can be made again: a cache, a virtual environment, Git's own files or a copy of the repo."""
    name = os.path.basename(folder)
    return (
        name in FOLDERS_NOT_KEPT
        or name.startswith("pytest-of-")
        or "pyvenv.cfg" in names
        or {"HEAD", "objects", "refs"} <= names
        or ("pyproject.toml" in names and os.path.isdir(os.path.join(folder, "src", "nn")))
    )


def list_files_to_keep(folder: Path) -> tuple[list[str], list[str]]:
    """The folder's files that can't be made again, and those of them that can't be read."""
    to_keep: list[str] = []
    unreadable: list[str] = []
    for parent, folders, files in os.walk(folder):
        if is_not_kept(parent, {*folders, *files}):
            folders.clear()
            continue
        for file in files:
            path = os.path.join(parent, file)
            status = os.lstat(path)
            if not stat.S_ISREG(status.st_mode) or status.st_size > KEPT_FILE_MAX_BYTES or _SIGN_IN_FILE.fullmatch(file):
                continue
            (to_keep if os.access(path, os.R_OK) else unreadable).append(path)
    return sorted(to_keep), sorted(unreadable)


def save_kept_files(folder: Path, files: list[str], target: Path) -> None:
    """Save the files, with their paths inside the folder, as the tar file target."""
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    unfinished = target.parent / "unfinished"
    try:
        with open(os.open(unfinished, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as file, tarfile.open(fileobj=file, mode="w:gz") as tar:
            for path in files:
                tar.add(path, arcname=os.path.relpath(path, folder), recursive=False)
        unfinished.rename(target)
    finally:
        unfinished.unlink(missing_ok=True)


def describe_not_kept(name: str, error: OSError) -> str:
    """The folder is deleted all the same, because a snapshot holds it, and a full disk must not stop the clean-up."""
    return f"couldn't keep {name}'s files for {KEPT_FOR.days} days ({type(error).__name__}: {error}); only a Timeshift snapshot holds them"


def find_expired_kept_files(kept: Path, now: datetime) -> list[Path]:
    return [file for file in sorted(kept.glob("*/*.tar.gz")) if now - datetime.strptime(file.name, _KEPT_FILE_NAME).replace(tzinfo=UTC) > KEPT_FOR]


def run_agent_temp_files_delete(paths: AgentTempFilesPaths, run: Runner, now: datetime, dry_run: bool) -> dict[str, Any]:
    before = read_closed(paths.closed_file)
    closed: dict[str, datetime] = {}
    waiting: dict[str, str] = {}
    due: list[str] = []
    running: list[str] = []
    reasons: list[str] = []
    entries = sorted(paths.claude_tmp.iterdir()) if paths.claude_tmp.is_dir() else []
    folders = [entry for entry in entries if entry.is_dir() and _AGENT_NAME.fullmatch(entry.name)]

    snapshot = find_newest_snapshot_start(paths.timeshift_logs) if folders else None
    backed_up = snapshot is not None and now - snapshot <= NEWEST_SNAPSHOT_MAX_AGE
    if folders and not backed_up:
        newest = f"the newest started at {snapshot.isoformat()}" if snapshot else f"none is recorded in {paths.timeshift_logs}"
        reasons.append(
            f"Timeshift finished no snapshot in the last {NEWEST_SNAPSHOT_MAX_AGE.seconds // 3600} hours ({newest}), so no agent's folder was deleted"
        )

    for folder in folders:
        name = folder.name
        try:
            if session_runs(name, run):
                running.append(name)
                continue
            last_change = find_last_change(folder)
        except (OSError, subprocess.TimeoutExpired) as error:
            reasons.append(f"couldn't check {name} ({type(error).__name__}: {error}); its folder was left alone")
            if name in before:
                closed[name] = before[name]
            continue
        if not any(folder.iterdir()):
            continue
        closed[name] = before.get(name, now)
        if now - max(closed[name], last_change) < CLOSED_FOR:
            waiting[name] = "closed, or last changed, less than 90 minutes ago"
        elif not backed_up or last_change >= snapshot:
            waiting[name] = "no finished snapshot is newer than its last change"
        else:
            due.append(name)

    files_to_keep: dict[str, list[str]] = {}
    for name in due:
        try:
            files_to_keep[name], unreadable = list_files_to_keep(paths.claude_tmp / name)
        except OSError as error:
            files_to_keep[name] = []
            reasons.append(describe_not_kept(name, error))
        else:
            if unreadable:
                reasons.append(f"couldn't read these files of {name}, so only a Timeshift snapshot holds them: {', '.join(unreadable)}")
    expired = [str(file) for file in find_expired_kept_files(paths.kept, now)]

    deleted = due
    kept: list[str] = []
    changed = bool(due or expired) or closed != before
    if not dry_run:
        for file in expired:
            os.unlink(file)
        deleted = []
        for name in due:
            if files_to_keep[name]:
                target = paths.kept / name / now.astimezone(UTC).strftime(_KEPT_FILE_NAME)
                try:
                    save_kept_files(paths.claude_tmp / name, files_to_keep[name], target)
                    kept.append(str(target))
                except OSError as error:
                    reasons.append(describe_not_kept(name, error))
            try:
                shutil.rmtree(paths.claude_tmp / name)
            except OSError as error:
                reasons.append(f"couldn't delete all of {name}'s files ({type(error).__name__}: {error}); a later run will retry")
                continue
            deleted.append(name)
            del closed[name]  # else the agent's next session would count as closed since then
        if closed != before:
            write_closed(paths.closed_file, closed)

    result: dict[str, Any] = {
        "output_state": "error" if reasons else "deleted" if deleted or expired else "nothing_due",
        "dry_run": dry_run,
        "changed": changed,
        "newest_snapshot_start": snapshot.isoformat() if snapshot else None,
        "deleted": deleted,
        "kept": kept,
        "expired": expired,
        "waiting": waiting,
        "running": running,
    }
    if reasons:
        result["reasons"] = reasons
    if dry_run:
        result["planned_actions"] = [f"delete {file}" for file in expired]
        for name in due:
            if files_to_keep[name]:
                result["planned_actions"].append(f"keep {len(files_to_keep[name])} files of {paths.claude_tmp / name} in {paths.kept / name}")
            result["planned_actions"].append(f"delete everything in {paths.claude_tmp / name}")
    return result


_EXIT_CODES = {"deleted": 0, "nothing_due": 0}


def run_agent_temp_files_delete_cli(
    argv: list[str] | None = None,
    paths: AgentTempFilesPaths | None = None,
    run: Runner = subprocess.run,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    parser = ToolArgumentParser(
        tool_name=_TOOL_NAME,
        prog="uv run python -m nn.operations.maintenance.agent_temp_files_delete",
        description=(
            "Delete the temporary files of named agents whose session has been closed for 90 minutes, once a Timeshift snapshot holds them. "
            "Those that can't be made again are first kept for 90 days, in ~/.local/state/nn-agents/agent_temp_files_kept. "
            "Exit 0 if that worked, 2 if something couldn't be checked, kept or deleted."
        ),
    )
    parser.add_argument("--dry-run", action="store_true", help="say what would be deleted, but delete and write nothing")
    args = parser.parse_args(argv)
    try:
        result = run_agent_temp_files_delete(paths or AgentTempFilesPaths(), run, now(), args.dry_run)
    except Exception as exc:  # noqa: BLE001
        result = {"output_state": "error", "reasons": [f"{type(exc).__name__}: {exc}"]}
    return print_tool_output(_TOOL_NAME, result, _EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.operations.maintenance.agent_temp_files_delete\n")
    sys.exit(2)
