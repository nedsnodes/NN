"""Claude Code hook after a tool call, failed or not: move a new file that has a wrong place or name to its right path, and tell the agent.

Usage (from .claude/settings.json, on Bash, Edit, Write and NotebookEdit, and on a Bash call that failed; stdin is the hook's JSON input):
    ~/NN/.venv/bin/python ~/NN/src/nn/PIA/directory_structure/new_file_check/new_file_check_hook.py

After each call it looks at the files that are new in the agent's own worktree under ~/NN-worktrees: untracked files that
.gitignore doesn't cover, and files that the branch adds. It leaves other worktrees alone, even one that the session has
changed into, because that one is usually another agent's. new_file_check judges each new path. A renamed
file isn't new, and neither is one whose name a file had that is gone from another folder: it was moved, even if it was
edited too and Git doesn't know of the move yet.

It moves a file only if all of this holds; otherwise it only tells the agent:
  - one path alone is right, and nothing is there yet. It never overwrites or deletes;
  - the file is untracked and a regular file, and wasn't there after the session's last call;
  - it isn't an export of a Google Doc, which the next export would look for at the same path;
  - no command of this session could be using it: none that started since the last call is still running, and if an
    older one is, this call names the file. Where running commands can't be listed (a Mac has no /proc), it only tells.
It speaks about each path once per session, so an agent can take a move back. Every move and note is a line in
LOG_FILE. Each session's own file in STATE_FOLDER holds the paths seen, how many calls and new files there were, and how
long the hook took, without Python's start.

If it fails, it says so in one line, once per session, and the agent's work goes on. It runs ~/NN's copy, so a branch
can't change its own check.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import shlex
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from functools import cache
from pathlib import Path

from nn.PIA.directory_structure.new_file_check.new_file_check import check_new_path, read_agent_names, read_subtypes

GIT_TIME_LIMIT_S = 3
CLOCK_STEP_S = 1.0  # /proc/stat gives the boot time in whole seconds
NN_FOLDER = Path(__file__).parents[5]
GLOSSARY = "src/nn/PIA/glossaries/docs/NN_glossary.md"
ROSTER = "src/nn/agent_systems/named_agents/agents_roster.md"
STATE_FOLDER = ".local/state/new_file_check"
LOG_FILE = ".local/state/NN_logs/PIA/directory_structure/new_file_check/findings.jsonl"
EXPORT_MAPS = (  # the paths of the files that are exported from Google Docs
    "src/nn/PIA/prose_info/docs_export/docs_export_manifest.json",
    "src/nn/PIA/prose_info/plain_text_masters_export/plain_text_masters_export.py",
)
PROCESSES = Path("/proc")
# A process that these start doesn't inherit the session's ID, so list_running can't see it.
STARTS_ELSEWHERE = re.compile(r"\bsystemd-run\b|\btmux\b.*\b(?:new|new-session|new-window|neww|split-window|splitw|respawn-\w+|send-keys|send)\b")
IF_WRONG = "If this is wrong, tell directory_structure_manager at once with SendMessage."


def run_git_list(worktree: Path, *arguments: str) -> list[str]:
    listed = subprocess.run(
        ["git", "--no-optional-locks", "-C", str(worktree), *arguments, "-z"], capture_output=True, text=True, timeout=GIT_TIME_LIMIT_S, check=True
    )
    return [field for field in listed.stdout.split("\0") if field]


def list_new_files(worktree: Path, seen: set[str]) -> tuple[set[str], set[str]]:
    """The new untracked files, and all new files: those and the files that the branch adds. Moved files are in neither."""
    untracked = set(run_git_list(worktree, "ls-files", "--others", "--exclude-standard"))
    added = set()
    gone_names = {path.rpartition("/")[2] for path in run_git_list(worktree, "ls-files", "--deleted")}
    gone_names |= {path.rpartition("/")[2] for path in seen if not (worktree / path).exists()}
    fields = iter(run_git_list(worktree, "diff", "--name-status", "--find-renames", "--diff-filter=ADR", "--merge-base", "origin/main"))
    for status in fields:
        path = next(fields)
        if status == "A":
            added.add(path)
        elif status == "D":
            gone_names.add(path.rpartition("/")[2])
        else:
            next(fields)  # a rename's new path
    new = {path for path in untracked | added if path.rpartition("/")[2] not in gone_names}
    return new & untracked, new


def is_on_main(worktree: Path, path: str) -> bool:
    return (
        subprocess.run(
            ["git", "-C", str(worktree), "cat-file", "-e", f"origin/main:{path}"], capture_output=True, timeout=GIT_TIME_LIMIT_S, check=False
        ).returncode
        == 0
    )


def find_worktree(project: str, home: Path) -> Path | None:
    path = Path(project)
    return next((folder for folder in (path, *path.parents) if folder.parent == home / "NN-worktrees"), None)


def list_running(session_id: str) -> dict[int, float]:
    """The start times of the live processes that this session's calls started, without this hook's own. Each has the session's ID in its environment."""
    marker = f"CLAUDE_CODE_SESSION_ID={session_id}".encode()
    boot_time = next(int(line.split()[1]) for line in (PROCESSES / "stat").read_text().splitlines() if line.startswith("btime"))
    running, parents = {}, {}
    for folder in PROCESSES.iterdir():
        if not folder.name.isdigit():
            continue
        try:
            fields = (folder / "stat").read_text(encoding="utf-8", errors="replace").rpartition(")")[2].split()
            parents[int(folder.name)] = int(fields[1])
            if marker in (folder / "environ").read_bytes().split(b"\0"):
                running[int(folder.name)] = boot_time + int(fields[19]) / os.sysconf("SC_CLK_TCK")
        except OSError:  # it has ended, or belongs to another user
            continue
    process = os.getpid()
    while process:
        running.pop(process, None)
        process = parents.get(process, 0)
    return running


def move_file(old: Path, new: Path) -> bool:
    """False, with nothing changed, if new exists. A hard link fails then, where a rename would overwrite."""
    new.parent.mkdir(exist_ok=True)
    try:
        os.link(old, new)
    except FileExistsError:
        return False
    old.unlink()
    return True


def judge_new_paths(worktree: Path, nn_folder: Path, seen: set[str], may_move: Callable[[str], bool]) -> tuple[set[str], list[dict]]:
    """Moves what it may, and returns the paths that this session hadn't seen and what was wrong with them."""
    untracked, new = list_new_files(worktree, seen)
    new -= seen
    if not new:
        return set(), []
    subtypes = read_subtypes((nn_folder / GLOSSARY).read_text(encoding="utf-8"))
    agents = read_agent_names((nn_folder / ROSTER).read_text(encoding="utf-8"))
    maps = {name: (worktree / name).read_text(encoding="utf-8") for name in EXPORT_MAPS if (worktree / name).exists()}
    findings = []
    now_seen = set(new)
    for path in sorted(new):
        folder, _, name = path.rpartition("/")
        problem = check_new_path(folder, name, subtypes, agents)
        old = worktree / path
        if problem is None or not old.exists():
            continue
        if path not in untracked and is_on_main(worktree, path):  # in the middle of a merge of main, its files look added
            continue
        right = problem.right_path
        exported = next((name for name, text in maps.items() if f'"{path}"' in text), None)  # the next export looks for the file at this path
        moved = bool(
            right and not exported and may_move(name) and path in untracked and old.is_file() and not old.is_symlink() and move_file(old, worktree / right)
        )
        if moved:
            now_seen.add(right)
        taken = bool(right) and not moved and (worktree / right).exists()
        findings.append(
            {
                "action": "moved" if moved else "told",
                "path": path,
                "taken": taken,
                "exported": exported,
                "untracked": path in untracked,
                "right_path": right,
                "reasons": problem.reasons,
            }
        )
    return now_seen, findings


def write_note(findings: list[dict], worktree: Path) -> str:
    lines = []
    for finding in findings:
        path, right, rule = finding["path"], finding["right_path"], "; ".join(finding["reasons"])
        old, new = (shlex.quote(str(worktree / name)) for name in (path, right or path))
        if finding["action"] == "moved":
            lines.append(
                f"- Moved {path} to {right}. Rule: {rule}. Change whatever names the old path. "
                f"To take it back: mv -n {new} {old} (it won't be moved again in this session)."
            )
        elif finding["exported"]:
            lines.append(
                f"- {path} breaks a rule: {rule}. It was not moved, because it is the export of a Google Doc: "
                f"leave it here, and ask prose_info_manager with SendMessage to rename the doc and its export together."
            )
        elif finding["taken"]:
            lines.append(
                f"- {path} should be {right}, but that file exists already. Rule: {rule}. Compare the two, keep what is needed of both, and overwrite neither unread."
            )
        elif right:
            move = "mv -n" if finding["untracked"] else f"git -C {shlex.quote(str(worktree))} mv"
            lines.append(
                f"- {path} should be {right}. Rule: {rule}. It was not moved. Once no command is still writing it, move it and change whatever names it: "
                f"mkdir -p {shlex.quote(str((worktree / right).parent))} && {move} {old} {new}"
            )
        else:
            lines.append(f"- {path} breaks a rule: {rule}. Choose the right path and move it yourself, if it is yours.")
    pages = "The rules are in directory_structure__AA and naming__AA."
    return "\n".join(["new_file_check, on files that are new in your worktree:", *lines, f"{pages} {IF_WRONG}"])


def check_call(call: dict, home: Path, project: str, nn_folder: Path) -> str | None:
    """The note for the agent, if there is one."""
    started = time.perf_counter()
    worktree = find_worktree(project, home)
    if worktree is None:
        return None
    state_folder = home / STATE_FOLDER
    state_folder.mkdir(parents=True, exist_ok=True)
    with (state_folder / f"{call['session_id']}.json").open("a+", encoding="utf-8") as file:
        fcntl.flock(file, fcntl.LOCK_EX)  # subagents and parallel calls share a session
        file.seek(0)
        text = file.read()
        session = (
            json.loads(text) if text else {"worktree": worktree.name, "elsewhere": False, "calls": 0, "new_files": 0, "total_ms": 0, "max_ms": 0, "seen": []}
        )
        last_call = os.fstat(file.fileno()).st_mtime
        first_call = not session["calls"]  # an older session may have made the files it finds
        arguments = json.dumps(call.get("tool_input") or {})
        starts_elsewhere = bool(STARTS_ELSEWHERE.search(arguments))
        starts = cache(lambda: list_running(call["session_id"]).values())  # it takes about 15 ms, so only when a file would move

        def may_move(name: str) -> bool:
            if first_call or starts_elsewhere or not PROCESSES.exists() or any(start > last_call - CLOCK_STEP_S for start in starts()):
                return False
            return name in arguments or not (session.get("elsewhere") or starts())

        new, findings = judge_new_paths(worktree, nn_folder, set(session["seen"]), may_move)
        session["elsewhere"] = session.get("elsewhere", False) or starts_elsewhere
        if findings:
            now = datetime.now(UTC).isoformat(timespec="seconds")
            log_file = home / LOG_FILE
            log_file.parent.mkdir(parents=True, exist_ok=True)
            with log_file.open("a", encoding="utf-8") as log:
                log.writelines(json.dumps({"time": now, "session": call["session_id"], "worktree": worktree.name, **finding}) + "\n" for finding in findings)
        took_ms = round((time.perf_counter() - started) * 1000, 1)
        session["calls"] += 1
        session["new_files"] += len(new) - sum(finding["action"] == "moved" for finding in findings)  # a move adds its new path to new
        session["total_ms"] = round(session["total_ms"] + took_ms, 1)
        session["max_ms"] = max(session["max_ms"], took_ms)
        session["seen"] = sorted({*session["seen"], *new})
        file.seek(0)
        file.truncate()
        file.write(json.dumps(session))
    return write_note(findings, worktree) if findings else None


def note_failure(session_id: str, error: Exception, home: Path) -> str | None:
    """The line about a failure, the first time in a session."""
    try:
        marker = home / STATE_FOLDER / f"{session_id}.failed"
        marker.parent.mkdir(parents=True, exist_ok=True)
        with marker.open("x", encoding="utf-8") as file:
            file.write(repr(error))
    except FileExistsError:
        return None
    except OSError:
        pass  # say it anyway
    cause = " ".join(f"{type(error).__name__}: {error}".split())[:300]
    return (
        f"new_file_check failed ({cause}). Go on with your work, and tell directory_structure_manager with SendMessage. "
        "If a file that you just made is gone, the check had already moved it: git status shows its new path."
    )


def main(stdin=sys.stdin, stdout=sys.stdout, home: Path | None = None, project: str | None = None, nn_folder: Path = NN_FOLDER) -> int:
    home = home or Path.home()
    call = {}
    try:
        call = json.load(stdin)
        note = check_call(call, home, project or os.environ.get("CLAUDE_PROJECT_DIR") or call["cwd"], nn_folder)
    except Exception as error:  # noqa: BLE001 - a broken check must say so and never stop an agent's work
        note = note_failure(call.get("session_id", "unknown"), error, home)
    if note:
        stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": call.get("hook_event_name", "PostToolUse"), "additionalContext": note}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
