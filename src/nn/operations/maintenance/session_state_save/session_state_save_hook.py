"""Before a call that may change a doc or a pull request, commit or push, save the files that a test needs to reopen the session there.

A PreToolUse hook on Bash and the nn-gdocs tools, and a SessionStart hook in the background, so that no call waits for a session's first save, which
is the largest. Only for named agents on ned-box. Files saved: the agent's temporary files, also those in its worktree's temp/,
but not scratch files that are older than the session, and the uncommitted and untracked files of its worktree,
if they changed since the session's last save. They go to ~/.local/state/nn-agents/agent_temp_files_kept/session_SESSION/TIME.tar.gz, and each
such call gets a line in moments.jsonl beside it. Everything else can be got from the transcript, Git or Google's versions.
agent_temp_files_delete deletes both after 90 days. The hook never stops a call: if it fails, it adds a line to
~/.local/state/nn-agents/maintenance_manager/session_state_save_errors.log.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

# Any run of an NN program, the merge gate or nn-gdocs counts, also one that only reads: a needless save costs less than a list of those that write.
_MOMENT = re.compile(
    r"\bgit\b[^|;&\n]*\s(?:commit|push|merge|cherry-pick|revert)(?![\w-])"
    r"|\bgh\s+pr\s+(?:create|edit|ready|comment|merge|close|reopen|review|update-branch)\b"
    r"|\bgh\s+api\b[^|;&\n]*\s(?:(?:-X|--method)[\s=]*(?:POST|PATCH|PUT|DELETE)|-[fF]|--field|--raw-field|--input)\b"
    r"|\s-m\s+nn\.|\bnn-merge-gate\b|\bnn-gdocs\b"
)
_FILE_MAX_BYTES = 1_000_000
_SCRATCH_FOLDER = re.compile(r"claude-\d+/s/\d+/")  # Claude Code gives each session a scratch folder of its own, inside the agent's temporary folder


def list_uncommitted_files(worktree: Path) -> list[str]:
    """The paths, inside the worktree, of its uncommitted and untracked files, those that were deleted included."""
    command = ["git", "--no-optional-locks", "-C", str(worktree), "status", "--porcelain", "--no-renames", "-uall", "-z"]
    status = subprocess.run(command, capture_output=True, text=True, timeout=3, check=True).stdout
    return list(dict.fromkeys(entry[3:] for entry in status.split("\0") if entry))  # Git lists a file twice if it is staged as deleted but still there


def read_git(worktree: Path, *arguments: str) -> str:
    return subprocess.run(["git", "-C", str(worktree), *arguments], capture_output=True, text=True, timeout=3, check=False).stdout.strip()


def find_session_start(call: dict[str, Any], now: datetime) -> float:
    """When the session's transcript starts, in seconds since 1970, or now if it has no line with a time yet."""
    try:
        with open(call["transcript_path"], encoding="utf-8") as transcript:
            for line in transcript:
                if time := json.loads(line).get("timestamp"):
                    return datetime.fromisoformat(time).timestamp()
    except (FileNotFoundError, KeyError, ValueError):  # ValueError: its first line is still being written
        pass
    return now.timestamp()


def read_moment(line: str) -> dict[str, Any] | None:
    """The saved moment, or None for a line that was cut off, as by a full disk."""
    try:
        return json.loads(line)
    except ValueError as error:
        from nn.common.program_run_log__common import log_unusual_event

        log_unusual_event("9b078f5d085de78e7f4ff7db329b52c3", "data_in_wrong_form", "A damaged line of moments.jsonl was skipped", error)
        return None


def save_moment(call: dict[str, Any], home: Path, worktree: Path, temp: Path, now: datetime) -> None:
    from nn.common.atomic_file_write__common import write_file_atomically
    from nn.operations.maintenance.files_keep__common import KEPT_TAR_NAME, list_files_to_keep, save_kept_files, select_files_to_keep

    folder = home / ".local/state/nn-agents/agent_temp_files_kept" / f"session_{call['session_id']}"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open(os.open(folder / "moments.jsonl", os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600), "r+", encoding="utf-8") as moments:
        fcntl.flock(moments, fcntl.LOCK_EX)  # two calls of one session can start together
        lines = list(moments)
        earlier = [moment for line in lines if (moment := read_moment(line))]
        saves = [moment for moment in earlier if moment["saved_new"]]
        since = datetime.fromisoformat(saves[-1]["time"]).timestamp() if saves else 0.0
        name_time = now
        if saves:  # so that the names have the order of the saves
            name_time = max(now, datetime.strptime(saves[-1]["tar"], KEPT_TAR_NAME).replace(tzinfo=UTC) + timedelta(seconds=1))
        target = folder / name_time.strftime(KEPT_TAR_NAME)

        # The temporary files at the session's last moment: a new path is saved even if its file is old, as in a renamed folder.
        temp_paths_file = folder / "temp_paths.json"
        old_temp_paths = set(json.loads(temp_paths_file.read_text(encoding="utf-8"))) if temp_paths_file.exists() else set()
        temp_paths = {path for place in (temp, worktree / "temp") for path in list_files_to_keep(place, _FILE_MAX_BYTES)[0]}
        # The scratch files of the agent's earlier sessions would be saved again in each new session, and new sessions hardly ever use them.
        scratch = {path for path in temp_paths if _SCRATCH_FOLDER.match(os.path.relpath(path, temp))}
        temp_paths -= scratch - set(select_files_to_keep(sorted(scratch), _FILE_MAX_BYTES, find_session_start(call, now))[0])
        files = sorted(temp_paths - old_temp_paths | set(select_files_to_keep(sorted(temp_paths), _FILE_MAX_BYTES, since)[0]))
        already = earlier[-1]["uncommitted"] if earlier else {}
        uncommitted: dict[str, str] = {}  # where each file is: the name of a tar file, "deleted" or "left_out"
        for path in list_uncommitted_files(worktree):
            file = str(worktree / path)
            if not os.path.lexists(file):
                uncommitted[path] = "deleted"
            elif not select_files_to_keep([file], _FILE_MAX_BYTES, 0.0)[0]:
                uncommitted[path] = "left_out"
            elif already.get(path, "deleted") in ("deleted", "left_out") or select_files_to_keep([file], _FILE_MAX_BYTES, since)[0]:
                files.append(file)
                uncommitted[path] = target.name
            else:
                uncommitted[path] = already[path]
        if files:
            vanished = set(files) - save_kept_files(home, files, target)  # at the start of a session, the agent works while its files are saved
            temp_paths -= vanished
            uncommitted.update({path: "deleted" for path in uncommitted if str(worktree / path) in vanished})
        head, _, branch = read_git(worktree, "rev-parse", "HEAD", "--abbrev-ref", "HEAD").partition("\n")
        moment = {
            "time": now.isoformat(),
            "session_id": call["session_id"],
            "tool_use_id": call.get("tool_use_id"),
            "saved_new": bool(files),
            "tar": target.name if files else saves[-1]["tar"] if saves else None,
            "worktree": str(worktree),
            "head": head,
            "branch": branch,
            "uncommitted": uncommitted,
            "temp_gone": sorted(os.path.relpath(path, home) for path in old_temp_paths - temp_paths),
        }
        was_cut_off = lines and not lines[-1].endswith("\n")
        moments.write(("\n" if was_cut_off else "") + json.dumps(moment) + "\n")
        moments.flush()  # if that fails, as on a full disk, temp_paths.json stays as it is, so the next moment names what is gone by then
        write_file_atomically(temp_paths_file, json.dumps(sorted(temp_paths)), 0o600)


def run_session_state_save_hook(call: dict[str, Any], home: Path, environment: dict[str, str], now: datetime) -> None:
    if call.get("tool_name") == "Bash" and not _MOMENT.search(str(call["tool_input"].get("command") or "").replace("\\\n", " ")):
        return
    temp = Path(environment.get("CLAUDE_CODE_TMPDIR", ""))  # Claude's own process has no TMPDIR, only its shell commands do
    if temp.parent == home / ".local/state/nn-agents/claude_tmp":  # a named agent on ned-box
        try:
            save_moment(call, home, Path(environment["CLAUDE_PROJECT_DIR"]), temp, now.astimezone(UTC))
        except Exception as error:  # noqa: BLE001
            log = home / ".local/state/nn-agents/maintenance_manager/session_state_save_errors.log"
            log.parent.mkdir(parents=True, exist_ok=True)
            with log.open("a", encoding="utf-8") as lines:
                lines.write(f"{now.isoformat()} {call['session_id']} {call.get('tool_use_id')} {type(error).__name__}: {error}\n")


if __name__ == "__main__":
    if sys.platform == "linux":
        run_session_state_save_hook(json.load(sys.stdin), Path.home(), dict(os.environ), datetime.now(UTC))
