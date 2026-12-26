"""Delete named agents' temporary files on ned-box once their session is over and a Timeshift snapshot holds them.

named_agent_start gives each named agent the folder ~/.local/state/nn-agents/claude_tmp/NAME. Each run deletes
the folder of an agent whose tmux session has been closed for 90 minutes, if nothing in it changed in that time and a
finished snapshot started after the last change. The folder of an agent whose session runs is left alone.

With no snapshot from the last 6 hours, it deletes nothing and exits 2. It never follows a link or leaves claude_tmp.
~/.local/state/nn-agents/maintenance_manager/agent-temp-files-closed.json keeps when a run first found each session closed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.operations.maintenance.instructions_export_drift_check.worktree_instructions import TMUX_NO_SESSION_ERRORS

_TOOL_NAME = "agent_temp_files_delete"
CLOSED_FOR = timedelta(minutes=90)
NEWEST_SNAPSHOT_MAX_AGE = timedelta(hours=6)  # one starts every full hour and takes up to 80 minutes
DELETING_PREFIX = ".deleting-"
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

    def stop(error: OSError) -> None:  # os.walk would pass over a folder it can't read, and miss changes in it
        if not isinstance(error, FileNotFoundError):
            raise error

    newest = 0.0
    for parent, _, files in os.walk(folder, onerror=stop):
        for path in (parent, *(os.path.join(parent, file) for file in files)):
            try:
                status = os.lstat(path)
            except FileNotFoundError:
                continue
            newest = max(newest, status.st_mtime, status.st_ctime)
    return datetime.fromtimestamp(newest, UTC)


def delete_folder(folder: Path) -> None:
    if folder.is_symlink():
        raise OSError(f"{folder} is a link")
    folder.chmod(0o700)
    for parent, folders, _ in os.walk(folder):
        for name in folders:
            path = Path(parent, name)
            if not path.is_symlink():
                path.chmod(0o700)  # else what is in a read-only folder can't be deleted
    shutil.rmtree(folder)


def read_closed(path: Path) -> dict[str, datetime]:
    if not path.exists():
        return {}
    try:
        return {name: datetime.fromisoformat(time).astimezone(UTC) for name, time in json.loads(path.read_text(encoding="utf-8")).items()}
    except (ValueError, AttributeError, TypeError) as error:
        raise ValueError(f"{path} is unusable ({error}); delete it, and the 90 minutes start again") from error


def write_closed(path: Path, closed: dict[str, datetime]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as tmp:
        tmp.write(json.dumps({name: time.isoformat() for name, time in sorted(closed.items())}, indent=1))
    os.replace(tmp.name, path)


def run_agent_temp_files_delete(paths: AgentTempFilesPaths, run: Runner, now: datetime, dry_run: bool) -> dict[str, Any]:
    before = read_closed(paths.closed_file)
    closed: dict[str, datetime] = {}
    waiting: dict[str, str] = {}
    due: list[str] = []
    running: list[str] = []
    reasons: list[str] = []
    if paths.claude_tmp.is_symlink():
        raise ValueError(f"{paths.claude_tmp} is a link; nothing was deleted")
    entries = sorted(paths.claude_tmp.iterdir()) if paths.claude_tmp.is_dir() else []
    folders = [entry for entry in entries if entry.is_dir() and not entry.is_symlink()]
    unfinished = [folder for folder in folders if folder.name.startswith(DELETING_PREFIX) and _AGENT_NAME.fullmatch(folder.name.removeprefix(DELETING_PREFIX))]
    agents = [folder for folder in folders if _AGENT_NAME.fullmatch(folder.name)]

    snapshot = find_newest_snapshot_start(paths.timeshift_logs) if folders else None
    backed_up = snapshot is not None and now - snapshot <= NEWEST_SNAPSHOT_MAX_AGE
    if folders and not backed_up:
        newest = f"the newest started at {snapshot.isoformat()}" if snapshot else f"none is recorded in {paths.timeshift_logs}"
        reasons.append(f"Timeshift finished no snapshot in the last {NEWEST_SNAPSHOT_MAX_AGE.seconds // 3600} hours ({newest}), so nothing was deleted")

    for folder in agents:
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

    leftovers = unfinished if backed_up else []
    deleted: list[str] = []
    changed = closed != before or bool(leftovers or due)
    if not dry_run:
        changed = closed != before
        # Saved before anything is deleted: if this fails, nothing is.
        if closed != before:
            write_closed(paths.closed_file, closed)
        for name in due:
            moved = paths.claude_tmp / f"{DELETING_PREFIX}{name}"
            try:
                if moved.exists():
                    delete_folder(moved)
                    changed = True
                    leftovers = [folder for folder in leftovers if folder != moved]
                if session_runs(name, run):  # started since the check above
                    continue
                # Moved first, so that a session that starts during the deletion makes a new folder and loses nothing.
                (paths.claude_tmp / name).rename(moved)
                changed = True
                delete_folder(moved)
                deleted.append(name)
            except (OSError, subprocess.TimeoutExpired) as error:
                reasons.append(f"couldn't delete all of {name}'s files ({type(error).__name__}: {error}); the next run will retry")
        for folder in leftovers:
            try:
                changed = True
                delete_folder(folder)
                deleted.append(folder.name.removeprefix(DELETING_PREFIX))
            except OSError as error:
                reasons.append(f"couldn't delete {folder} ({type(error).__name__}: {error}); the next run will retry")

        remaining = {name: time for name, time in closed.items() if name in waiting or name not in deleted}
        if remaining != closed:  # else a deleted agent's next session would count as closed since then
            try:
                write_closed(paths.closed_file, remaining)
            except OSError as error:
                reasons.append(f"couldn't update {paths.closed_file} ({type(error).__name__}: {error})")
    else:
        deleted = [*due, *(folder.name.removeprefix(DELETING_PREFIX) for folder in leftovers)]

    result: dict[str, Any] = {
        "output_state": "error" if reasons else "deleted" if deleted else "nothing_due",
        "dry_run": dry_run,
        "changed": changed,
        "newest_snapshot_start": snapshot.isoformat() if snapshot else None,
        "deleted": sorted(set(deleted)),
        "waiting": waiting,
        "running": running,
    }
    if reasons:
        result["reasons"] = reasons
    if dry_run:
        result["planned_actions"] = [f"delete everything in {paths.claude_tmp / name}" for name in due]
        result["planned_actions"] += [f"delete {folder}, left by an unfinished run" for folder in leftovers]
    return result


def run_agent_temp_files_delete_cli(
    argv: list[str] | None = None,
    paths: AgentTempFilesPaths | None = None,
    run: Runner = subprocess.run,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    parser = argparse.ArgumentParser(
        prog="uv run python -m nn.operations.maintenance.agent_temp_files_delete",
        description=(
            "Delete the temporary files of named agents whose session has been closed for 90 minutes, once a Timeshift snapshot holds them. "
            "Exit 0 if that worked, 2 if something couldn't be checked or deleted."
        ),
        allow_abbrev=False,
    )
    parser.add_argument("--dry-run", action="store_true", help="say what would be deleted, but delete and write nothing")
    args = parser.parse_args(argv)
    try:
        result = run_agent_temp_files_delete(paths or AgentTempFilesPaths(), run, now(), args.dry_run)
    except Exception as exc:  # noqa: BLE001
        result = {"output_state": "error", "reasons": [f"{type(exc).__name__}: {exc}"]}
    if result["output_state"] == "error":
        sys.stderr.write(f"{_TOOL_NAME}: {' '.join('; '.join(result['reasons']).split())}\n")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 2 if result["output_state"] == "error" else 0


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.operations.maintenance.agent_temp_files_delete\n")
    sys.exit(2)
