"""Delete named agents' temporary files on ned-box once their session is over and a Timeshift snapshot holds them.

named_agent_start gives each named agent the folder ~/.local/state/nn-agents/claude_tmp/NAME. Each run deletes
the folder of an agent whose tmux session has been closed for 90 minutes, if nothing in it changed in that time and a
finished snapshot started after the last change. The folder of an agent whose session runs is left alone.

Before it deletes a folder, it saves the folder's files in ~/.local/state/nn-agents/agent_temp_files_kept/NAME, as one compressed
tar file, except what can be made again, sign-in files and files over 10 MB. Tests that reopen old sessions need the files that those
sessions had made. A run packs the tar files that are over a week old together (kept_tars_pack__common), and deletes each pack and tar file after 90 days, and each day's folder of mini-agents' requests and answers in
agent_temp_files_kept/mini_agent_requests.

With no finished snapshot that started in the last 12 hours, it deletes no agent's folder and exits 2.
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
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, run_and_print_tool_output
from nn.common.file_lock__common import hold_lock
from nn.operations.maintenance.files_keep__common import KEPT_TAR_NAME, list_files_to_keep, save_kept_files
from nn.operations.maintenance.kept_tars_pack__common import find_tars_to_pack, pack_old_tars, read_pack_end, read_tar_time

_TOOL_NAME = "agent_temp_files_delete"
# The last one is what tmux says when no server has run since the last boot, so its socket doesn't exist.
TMUX_NO_SESSION_ERRORS = ("can't find session", "no server running", "(No such file or directory)")
CLOSED_FOR = timedelta(minutes=90)
NEWEST_SNAPSHOT_MAX_AGE = timedelta(hours=12)  # enough for one every 8 hours that takes over 3
KEPT_FOR = timedelta(days=90)
PACK_SECONDS = 600  # no pack is started later in a run than this
ONLY_IN_SNAPSHOT = "only a Timeshift snapshot holds them (to get one back: file_restore__runbook, section 3)"
KEPT_FILE_MAX_BYTES = 10_000_000
MINI_AGENT_REQUESTS = "mini_agent_requests"  # has one folder for each UTC day, such as 2026-12-30
_DAY_NAME = re.compile(r"\d{4}-\d\d-\d\d")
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

    @property
    def lock_file(self) -> Path:
        return self.closed_file.with_suffix(".lock")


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


def open_closed_folders(folder: Path, dry_run: bool) -> list[str]:
    """Let this program read and empty every folder in it, and return those that weren't open. With dry_run, change nothing.

    Tests leave folders without the permissions for that. Links aren't followed."""
    opened: list[str] = []
    for parent, names, _ in os.walk(folder):
        for name in list(names):
            path = os.path.join(parent, name)
            mode = stat.S_IMODE(os.lstat(path).st_mode)
            if os.path.islink(path) or mode & stat.S_IRWXU == stat.S_IRWXU:
                continue
            opened.append(path)
            if dry_run:
                names.remove(name)  # what is in it can't be looked at yet
            else:
                os.chmod(path, mode | stat.S_IRWXU)
    return opened


def read_closed(path: Path) -> dict[str, datetime]:
    if not path.exists():
        return {}
    return {name: datetime.fromisoformat(time).astimezone(UTC) for name, time in json.loads(path.read_text(encoding="utf-8")).items()}


def write_closed(path: Path, closed: dict[str, datetime]) -> None:
    write_file_atomically(path, json.dumps({name: time.isoformat() for name, time in sorted(closed.items())}, indent=1), 0o600)


def describe_not_kept(name: str, error: OSError) -> str:
    """The folder is deleted all the same, because a snapshot holds it, and a full disk must not stop the clean-up."""
    return f"couldn't keep {name}'s files for {KEPT_FOR.days} days ({type(error).__name__}: {error}), so {ONLY_IN_SNAPSHOT}"


def find_expired_kept_files(kept: Path, now: datetime) -> list[Path]:
    """The tar files over 90 days old, the packs whose newest tar file is, and folders that go as a whole.

    These are the folders of session_state_save_hook, because their later moments need their first tar files, and the days of mini-agents' requests.
    """
    expired: list[Path] = []
    for folder in sorted(kept.glob("*/")):
        moments = folder / "moments.jsonl"
        if not moments.exists():
            expired += [file for file in sorted(folder.glob("*.tar.gz")) if now - read_tar_time(file) > KEPT_FOR]
            expired += [pack for pack in sorted(folder.glob("*.tar.zst")) if now - read_pack_end(pack) > KEPT_FOR]
        elif now - datetime.fromtimestamp(moments.stat().st_mtime, UTC) > KEPT_FOR:
            expired.append(folder)
    for folder in sorted((kept / MINI_AGENT_REQUESTS).glob("*/")):
        if _DAY_NAME.fullmatch(folder.name):
            day_end = datetime.strptime(folder.name, "%Y-%m-%d").replace(tzinfo=UTC) + timedelta(days=1)
            if now - day_end > KEPT_FOR:
                expired.append(folder)
    return expired


def run_agent_temp_files_delete(paths: AgentTempFilesPaths, run: Runner, now: datetime, dry_run: bool) -> dict[str, Any]:
    before = read_closed(paths.closed_file)
    closed: dict[str, datetime] = {}
    waiting: dict[str, str] = {}
    due: list[str] = []
    last_changes: dict[str, datetime] = {}
    running: list[str] = []
    opened: list[str] = []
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
            newly_opened = open_closed_folders(folder, dry_run)
            opened += newly_opened
            if dry_run and newly_opened:
                closed[name] = before.get(name, now)
                waiting[name] = "a real run would first open closed folders in it, which counts as a change"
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
            last_changes[name] = last_change

    files_to_keep: dict[str, list[str]] = {}
    for name in due:
        files_to_keep[name], unreadable = list_files_to_keep(paths.claude_tmp / name, KEPT_FILE_MAX_BYTES)
        if unreadable:
            reasons.append(f"couldn't read these files of {name}, so {ONLY_IN_SNAPSHOT}: {', '.join(unreadable)}")
    expired = [str(file) for file in find_expired_kept_files(paths.kept, now)]

    deleted = due
    kept: list[str] = []
    if not dry_run:
        for file in expired:
            if os.path.isdir(file):
                shutil.rmtree(file)
            else:
                os.unlink(file)
        deleted = []
        for name in due:
            if files_to_keep[name]:
                target = paths.kept / name / now.astimezone(UTC).strftime(KEPT_TAR_NAME)
                try:
                    save_kept_files(paths.claude_tmp / name, files_to_keep[name], target)
                    kept.append(str(target))
                except OSError as error:
                    reasons.append(describe_not_kept(name, error))
            try:
                # Its agent may have started again while its files were being saved.
                if session_runs(name, run):
                    running.append(name)
                    del closed[name]
                    continue
                if find_last_change(paths.claude_tmp / name) != last_changes[name]:
                    waiting[name] = "changed since this run began"
                    continue
                shutil.rmtree(paths.claude_tmp / name)
            except (OSError, subprocess.TimeoutExpired) as error:
                reasons.append(f"couldn't delete all of {name}'s files ({type(error).__name__}: {error}); a later run will retry")
                continue
            deleted.append(name)
            del closed[name]  # else the agent's next session would count as closed since then
        if closed != before:
            write_closed(paths.closed_file, closed)
        start = time.monotonic()
        packs, problems = pack_old_tars(paths.kept, now, lambda: time.monotonic() - start < PACK_SECONDS)
        reasons += problems
    else:
        packs = [f"{len(tars)} tar files from {tars[0]} on" for tars in find_tars_to_pack(paths.kept, now)]
    changed = bool(due or expired or opened or packs) or closed != before

    result: dict[str, Any] = {
        "output_state": "error" if reasons else "deleted" if deleted or expired else "packed" if packs else "nothing_due",
        "dry_run": dry_run,
        "changed": changed,
        "newest_snapshot_start": snapshot.isoformat() if snapshot else None,
        "deleted": deleted,
        "kept": kept,
        "expired": expired,
        "packs": packs,
        "waiting": waiting,
        "running": running,
    }
    if reasons:
        result["reasons"] = reasons
    if dry_run:
        result["planned_actions"] = [f"give the owner all permissions on {path}" for path in opened]
        result["planned_actions"] += [f"delete {file}" for file in expired]
        result["planned_actions"] += [f"pack {tars}" for tars in packs]
        for name in due:
            if files_to_keep[name]:
                result["planned_actions"].append(f"keep {len(files_to_keep[name])} files of {paths.claude_tmp / name} in {paths.kept / name}")
            result["planned_actions"].append(f"delete everything in {paths.claude_tmp / name}")
    return result


_EXIT_CODES = {"deleted": 0, "packed": 0, "nothing_due": 0}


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
            "Those that can't be made again are first kept for 90 days, in ~/.local/state/nn-agents/agent_temp_files_kept, "
            "where tar files over a week old are packed together. "
            "Exit 0 if that worked, 2 if something couldn't be checked, kept or deleted."
        ),
    )
    parser.add_argument("--dry-run", action="store_true", help="say what would be deleted, but delete and write nothing")
    args = parser.parse_args(argv)
    paths = paths or AgentTempFilesPaths()

    def delete_alone() -> dict[str, Any]:
        if args.dry_run:
            return run_agent_temp_files_delete(paths, run, now(), dry_run=True)
        with hold_lock(paths.lock_file) as is_mine:
            if not is_mine:  # the other could delete a folder's files while this run saves them
                raise BlockingIOError("another run is still at work. Nothing was done")
            return run_agent_temp_files_delete(paths, run, now(), dry_run=False)

    return run_and_print_tool_output(_TOOL_NAME, delete_alone, _EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.operations.maintenance.agent_temp_files_delete\n")
    sys.exit(2)
