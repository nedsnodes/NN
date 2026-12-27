"""Claude Code hook after a tool call, failed or not: ask the rule sets about the agent's new files, move what is surely misplaced, and tell the agent.

Usage (from .claude/settings.json, on Bash, Edit, Write and NotebookEdit, and on a Bash call that failed; stdin is the hook's JSON input):
    ~/NN/.venv/bin/python ~/NN/src/nn/tools/changed_files_check/changed_files_check_hook.py

After each call it looks at the files that are new in the agent's own worktree under ~/NN-worktrees: untracked files that
.gitignore doesn't cover, and files that the branch adds. It leaves other worktrees alone, even one that the session has
changed into, because that one is usually another agent's. A renamed file isn't new, and neither is one whose name a
file had that is gone from another folder: it was moved, even if it was edited too and Git doesn't know of the move yet.

All rule sets judge first; then it moves a file if all of this holds, and otherwise only tells the agent:
  - every finding about the file gives the same right path, and nothing is there yet. It never overwrites or deletes;
  - the file is untracked and a regular file, and wasn't there after the session's last call;
  - it isn't an export of a Google Doc, which the next export would look for at the same path;
  - no command that this session started is still running, because it may be using the file. After a command that starts
    others through tmux or systemd-run, and where running commands can't be listed (a Mac has no /proc), it only tells.
Each rule set judges a path once per session, so an agent can take a move back. Every finding is a line in LOG_FILE. Each
session's own file in STATE_FOLDER holds what was judged, how many calls and new files there were, and how long the hook
took, without Python's start.

If it or a rule set fails, it says so in one line, once per session, and the agent's work goes on. A rule set that failed or
took too long isn't run again in that session. It runs ~/NN's copy, so
a branch can't change its own check. changed_files_check__HLD gives the reasons.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import shlex
import sys
import time
from datetime import UTC, datetime
from functools import cache
from pathlib import Path

from nn.tools.changed_files_check.rule_set_types import Change
from nn.tools.changed_files_check.rule_sets import RULE_SETS, RuleSet, RuleSetError, run_rule_set
from nn.tools.changed_files_check.worktree_files import WorktreeFiles, list_new_files, list_on_main

TIME_LIMIT_S = 5
TIME_FOR_RULES_S = 4  # the rest is for the moves and the note
MAX_FINDINGS_IN_NOTE = 20
MAX_FINDINGS_CHARACTERS = 7_000  # Claude Code cuts a note of more than 10,000, and the last lines matter
STATE_FOLDER = ".local/state/changed_files_check"
LOG_FILE = ".local/state/NN_logs/tools/changed_files_check/findings.jsonl"
EXPORT_MAPS = (  # the paths of the files that are exported from Google Docs
    "src/nn/pinfo/docs_system/docs_export/docs_export_manifest.json",
    "src/nn/pinfo/docs_system/plain_text_masters_export/plain_text_masters_export.py",
)
PROCESSES = Path("/proc")
# What these start doesn't inherit the session's ID, so is_command_running can't see it.
STARTS_ELSEWHERE = re.compile(r"\bsystemd-run\b|\btmux\b(?:\\;|';'|\";\"|[^|;&\n])*\s(?:new|split|respawn|run|send|if)[\w-]*")
OWN_SCRIPTS = {Path(__file__).name, "new_file_check_hook.py"}  # the second is the old name, which some worktrees' settings still run
OWN_LAUNCHER = "could not start. Your call is not affected"  # in the command in .claude/settings.json


def find_worktree(project: str, home: Path) -> Path | None:
    path = Path(project)
    return next((folder for folder in (path, *path.parents) if folder.parent == home / "NN-worktrees"), None)


def is_own_run(command: list[str]) -> bool:
    return any(OWN_LAUNCHER in part for part in command) or (len(command) > 1 and "python" in command[0] and Path(command[1]).name in OWN_SCRIPTS)


def is_command_running(session_id: str) -> bool:
    """Whether a process that this session's calls started is alive. Each has the session's ID in its environment, and so do the runs of this hook."""
    marker = f"CLAUDE_CODE_SESSION_ID={session_id}".encode()
    for environment in PROCESSES.glob("[0-9]*/environ"):
        try:
            if marker not in environment.read_bytes().split(b"\0"):
                continue
            if not is_own_run(environment.with_name("cmdline").read_text(encoding="utf-8", errors="replace").split("\0")):
                return True
        except OSError:  # it has ended, or belongs to another user
            continue
    return False


def is_inside(path: Path, worktree: Path) -> bool:
    """Whether path really is in the worktree. A link, .. or an absolute path could lead out of it."""
    return path.parent.resolve().is_relative_to(worktree.resolve())


def move_file(old: Path, new: Path) -> bool:
    """False, with nothing changed, if new exists. A hard link fails then, where a rename would overwrite."""
    new.parent.mkdir(exist_ok=True)
    try:
        os.link(old, new)
    except FileExistsError:
        return False
    old.unlink()
    return True


def judge(new: set[str], files: WorktreeFiles, session: dict, deadline: float, rule_sets: tuple[RuleSet, ...]) -> tuple[list[dict], list[tuple[RuleSet, str]]]:
    """One entry for each path with a finding, and the rule sets that failed or were skipped, with the cause. Moves nothing."""
    by_path: dict[str, dict] = {}
    failures = []
    for rule_set in rule_sets:
        judged = set(session["judged"].get(rule_set.name, ()))
        paths = sorted(new - judged)
        if "hook" not in rule_set.callers or rule_set.name in session["failed"] or not paths:
            continue
        time_left = deadline - time.monotonic()
        if time_left <= 0:
            failures.append((rule_set, "skipped, because the time was up"))
            continue
        try:
            findings = run_rule_set(rule_set, [Change(path, "new") for path in paths], files, time_left)
        except RuleSetError as error:
            failures.append((rule_set, str(error)))
            session["failed"].append(rule_set.name)  # it isn't run again: one that hangs would cost every call the whole time limit
            continue
        session["judged"][rule_set.name] = sorted(judged | set(paths))
        for finding, message in findings:
            entry = by_path.setdefault(finding.path, {"path": finding.path, "rules": [], "messages": [], "owners": [], "right_paths": []})
            entry["rules"].append(f"{rule_set.name}.{finding.rule}")
            entry["messages"].append(message)
            entry["owners"].append(rule_set.owner)
            entry["right_paths"].append(finding.right_path)
    return list(by_path.values()), failures


def settle(entries: list[dict], files: WorktreeFiles, untracked: set[str], session: dict, may_move, deadline: float) -> None:
    """Moves what it may, and adds to each entry what was done."""
    maps = [name for name in EXPORT_MAPS if files.exists(name)] if entries else []
    for entry in entries:
        path = entry["path"]
        old = files.worktree / path
        proposed = set(entry.pop("right_paths"))
        right = proposed.pop() if len(proposed) == 1 else None
        entry["right_path"] = right
        entry["other_paths"] = sorted(proposed - {None}) if len(proposed - {None}) > 1 else []  # the rules want different places
        entry["untracked"] = path in untracked
        entry["exported"] = next((name for name in maps if f'"{path}"' in (files.worktree / name).read_text(encoding="utf-8")), None)
        movable = right and not entry["exported"] and entry["untracked"] and old.is_file() and not old.is_symlink()
        movable = movable and is_inside(old, files.worktree) and is_inside(files.worktree / right, files.worktree) and time.monotonic() < deadline
        moved = bool(movable and may_move() and move_file(old, files.worktree / right))
        entry["action"] = "moved" if moved else "told"
        entry["taken"] = bool(right) and not moved and files.exists(right)
        if moved:
            session["moved_from"].append(path)
            session["known"].append(right)
            for judged in session["judged"].values():
                judged.append(right)


def write_note(entries: list[dict], failures: list[tuple[RuleSet, str]], worktree: Path, log_file: Path) -> str:
    lines = []
    for number, entry in enumerate(entries):
        if number == MAX_FINDINGS_IN_NOTE or sum(map(len, lines)) > MAX_FINDINGS_CHARACTERS:
            lines.append(f"- {len(entries) - number} more files, some of them perhaps moved: see the last lines of {log_file}.")
            break
        path, right, why = entry["path"], entry["right_path"], " ".join(entry["messages"])
        old, new = (shlex.quote(str(worktree / name)) for name in (path, right or path))
        if entry["action"] == "moved":
            lines.append(
                f"- Moved {path} to {right}. {why} Change whatever names the old path. "
                f"To take it back: mv -n {new} {old} (it won't be moved again in this session)."
            )
        elif entry["exported"]:
            lines.append(
                f"- {path} breaks a rule. {why} It was not moved, because it is the export of a Google Doc: "
                f"leave it here, and ask prose_info_manager with SendMessage to rename the doc and its export together."
            )
        elif entry["taken"]:
            lines.append(
                f"- {path} should be {right}, but that file exists already. {why} Compare the two, keep what is needed of both, and overwrite neither unread."
            )
        elif right:
            move = "mv -n" if entry["untracked"] else f"git -C {shlex.quote(str(worktree))} mv"
            lines.append(
                f"- {path} should be {right}. {why} It was not moved. Once no command is still writing it, move it and change whatever names it: "
                f"mkdir -p {shlex.quote(str((worktree / right).parent))} && {move} {old} {new}"
            )
        elif entry["other_paths"]:
            lines.append(
                f"- {path} breaks rules that want it in different places: {' or '.join(entry['other_paths'])}. {why} It was not moved. Ask the owners."
            )
        else:
            lines.append(f"- {path} breaks a rule. {why} Choose the right path and move it yourself, if it is yours.")
    if entries:
        owners = " and ".join(sorted({owner for entry in entries for owner in entry["owners"]}))
        lines = ["changed_files_check, on files that are new in your worktree:", *lines, f"If any of this is wrong, tell {owners} at once with SendMessage."]
    for rule_set, cause in failures:
        lines.append(
            f"changed_files_check: the rules {rule_set.name} didn't judge your new files ({cause}). Go on with your work, and tell {rule_set.owner} with SendMessage."
        )
    return "\n".join(lines)


def check_call(call: dict, home: Path, project: str, rule_sets: tuple[RuleSet, ...]) -> str | None:
    """The note for the agent, if there is one."""
    started = time.perf_counter()
    now = time.monotonic()
    worktree = find_worktree(project, home)
    if worktree is None:
        return None
    state_folder = home / STATE_FOLDER
    state_folder.mkdir(parents=True, exist_ok=True)
    with (state_folder / f"{call['session_id']}.json").open("a+", encoding="utf-8") as file:
        fcntl.flock(file, fcntl.LOCK_EX)  # subagents and parallel calls share a session
        file.seek(0)
        session = {"worktree": worktree.name, "calls": 0, "new_files": 0, "total_ms": 0, "max_ms": 0, "elsewhere": False}
        session |= {"looked": False, "known": [], "judged": {}, "moved_from": [], "failed": []} | json.loads(file.read() or "{}")
        first_look = not session["looked"]  # an older session may have made the files it finds
        command = (call.get("tool_input") or {}).get("command", "") if call.get("tool_name") == "Bash" else ""
        session["elsewhere"] = session["elsewhere"] or bool(STARTS_ELSEWHERE.search(command.replace("\\\n", " ")))
        is_running = cache(lambda: is_command_running(call["session_id"]))  # it takes about 15 ms, so only when a file would move

        def may_move() -> bool:
            return not first_look and not session["elsewhere"] and PROCESSES.exists() and not is_running()

        files = WorktreeFiles(worktree)
        known = set(session["known"])
        # What the hook itself moved isn't gone: a later file of the same name elsewhere is new. If the agent took the move back, it is as before.
        session["moved_from"] = [path for path in session["moved_from"] if not files.exists(path)]
        listed = list_new_files(worktree, known - set(session["moved_from"]))
        session["looked"] = session["looked"] or listed is not None
        untracked, new = listed or (set(), set())
        session["known"] = sorted(known | new)
        for path in list_on_main(worktree, new - known, untracked):
            for rule_set in rule_sets:
                session["judged"].setdefault(rule_set.name, []).append(path)
        entries, failures = judge(new, files, session, now + TIME_FOR_RULES_S, rule_sets)
        settle(entries, files, untracked, session, may_move, now + TIME_LIMIT_S)
        if entries or failures:
            write_log(entries, failures, home / LOG_FILE, call["session_id"], worktree.name)
        took_ms = round((time.perf_counter() - started) * 1000, 1)
        session["calls"] += 1
        session["new_files"] += len(new - known)
        session["total_ms"] = round(session["total_ms"] + took_ms, 1)
        session["max_ms"] = max(session["max_ms"], took_ms)
        file.seek(0)
        file.truncate()
        file.write(json.dumps(session))
    return write_note(entries, failures, worktree, home / LOG_FILE) or None


def write_log(entries: list[dict], failures: list[tuple[RuleSet, str]], log_file: Path, session_id: str, worktree: str) -> None:
    about = {"time": datetime.now(UTC).isoformat(timespec="seconds"), "caller": "hook", "session": session_id, "worktree": worktree}
    lines = [about | {name: value for name, value in entry.items() if name != "messages"} for entry in entries]
    lines += [about | {"action": "failed", "rule_set": rule_set.name, "cause": cause} for rule_set, cause in failures]
    log_file.parent.mkdir(parents=True, exist_ok=True)
    with log_file.open("a", encoding="utf-8") as log:
        log.writelines(json.dumps(line) + "\n" for line in lines)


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
        f"changed_files_check failed ({cause}). Go on with your work, and tell tools_manager with SendMessage. "
        "If a file that you just made is gone, the check had already moved it: git status --untracked-files=all shows its new path."
    )


def main(stdin=sys.stdin, stdout=sys.stdout, home: Path | None = None, project: str | None = None, rule_sets: tuple[RuleSet, ...] = RULE_SETS) -> int:
    home = home or Path.home()
    call = {}
    try:
        call = dict(json.load(stdin))
        note = check_call(call, home, project or os.environ.get("CLAUDE_PROJECT_DIR") or call["cwd"], rule_sets)
    except Exception as error:  # noqa: BLE001 - a broken check must say so and never stop an agent's work
        note = note_failure(call.get("session_id", "unknown"), error, home)
    if note:
        stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": call.get("hook_event_name", "PostToolUse"), "additionalContext": note}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
