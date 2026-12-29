"""Claude Code hook after a tool call, failed or not: ask the rule sets about the agent's new files, move what is surely wrong, and tell the agent.

Usage (from .claude/settings.json, on Bash, Edit, Write and NotebookEdit, and on a Bash call that failed; stdin is the hook's JSON input):
    ~/NN/.venv/bin/python ~/NN/src/nn/tools/changed_files_check/changed_files_check_hook.py

After each call it looks at the files that are new in the agent's own worktree under ~/NN-worktrees: untracked files that
.gitignore doesn't cover, and files that the branch adds. A rule set with judges_changed_files also gets the files whose text
the branch changes, committed or not. It leaves other worktrees alone, even one that the session has
changed into, because that one is usually another agent's. A renamed file isn't new, and neither is one whose name a
file had that is gone from another folder: it was moved, even if it was edited too and Git doesn't know of the move yet.

All rule sets judge first; then it moves a file to its right path, or, if the file is surely wrong and only its maker knows
the right path, sets it aside in temp/wrong_place/. It does so if all of this holds, and otherwise only tells the agent:
  - the findings about the file agree, and nothing is at the new path yet. It never overwrites or deletes;
  - the file is untracked and a regular file, and wasn't there at the session's first call, because an older session may have made it;
  - it isn't an export of a Google Doc, which the next export would look for at the same path;
  - no command that this session started is still running, because it may be using the file. After a command that starts
    others through tmux or systemd-run, and where running commands can't be listed (a Mac has no /proc), it only tells.
Each rule set judges a path once per session; one with judges_changed_files judges it at each call until it finds something,
because a file can grow, and waits while another rule set finds something about the file's path. An agent that disagrees runs keep_file with a reason (notes.py), and no
caller finds that mistake again. A session's first call names the files that are still set aside. findings_log.py keeps the log. Each
session's own file in STATE_FOLDER holds what was judged, how many calls and new files there were, and how long the hook
took, without Python's start.

If it or a rule set fails, it says so in one line, once per session, and the agent's work goes on. If Git is too slow to list the files,
it only logs that and remembers a command that started others elsewhere, and the next call looks again. A rule set that failed or
took too long isn't run again in that session. It runs ~/NN's copy, so
a branch can't change its own check. changed_files_check__HLD gives the reasons.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import sys
import time
from functools import cache
from pathlib import Path
from subprocess import TimeoutExpired

from nn.tools.changed_files_check.findings_log import LOG_FILE, add_ids, list_lines, write_lines
from nn.tools.changed_files_check.judging import Failure, judge
from nn.tools.changed_files_check.notes import write_ending, write_line
from nn.tools.changed_files_check.rule_set_types import Change
from nn.tools.changed_files_check.rule_sets import RULE_SETS, RuleSet
from nn.tools.changed_files_check.worktree_files import WRONG_PLACE_FOLDER, WorktreeFiles, list_new_files, list_on_main, move_file

TIME_LIMIT_S = 5
TIME_FOR_RULES_S = 4  # the rest is for the moves and the note
MAX_FINDINGS_IN_NOTE = 20
MAX_FINDINGS_CHARACTERS = 7_000  # Claude Code cuts a note of more than 10,000, and the last lines matter
STATE_FOLDER = ".local/state/changed_files_check"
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


def settle(entries: list[dict], files: WorktreeFiles, untracked: set[str], older: set[str], may_move, deadline: float) -> None:
    """Moves or sets aside what it may, and adds to each entry what was done."""
    for entry in entries:
        path = entry["path"]
        old = files.worktree / path
        if entry["right_path"] and not files.is_inside(entry["right_path"]):  # through a link, .. or an absolute path
            entry |= {"right_path": None, "action": "tell"}
        entry["done"] = "told"
        entry["untracked"] = path in untracked
        new = {"move": entry["right_path"], "set_aside": f"{WRONG_PLACE_FOLDER}/{path}"}.get(entry["action"])
        movable = new and not entry["exported"] and entry["untracked"] and path not in older and old.is_file() and not old.is_symlink()
        movable = movable and files.is_inside(path) and files.is_inside(new) and time.monotonic() < deadline
        if movable and may_move() and move_file(old, files.worktree / new):
            entry |= {"done": "moved" if entry["action"] == "move" else "set_aside", "to": new}
        entry["taken"] = bool(entry["right_path"]) and entry["done"] == "told" and files.exists(entry["right_path"])


def write_note(entries: list[dict], failures: list[Failure], worktree: Path, log_file: Path) -> str:
    lines = []
    for number, entry in enumerate(entries):
        if number == MAX_FINDINGS_IN_NOTE or sum(map(len, lines)) > MAX_FINDINGS_CHARACTERS:
            lines.append(f"- {len(entries) - number} more files, some of them perhaps moved: see the last lines of {log_file}.")
            break
        lines.append(write_line(entry, worktree))
    if entries:
        lines = ["changed_files_check, on files that are new or changed in your worktree:", *lines, write_ending(entries)]
    for failure in failures:
        if failure.skipped:  # it judges the same files at the next call
            continue
        which = "new or changed" if failure.rule_set.judges_changed_files else "new"
        lines.append(
            f"changed_files_check: the rules {failure.rule_set.name} didn't judge your {which} files ({failure.cause}). "
            f"Go on with your work, and tell {failure.rule_set.owner} with SendMessage."
        )
    return "\n".join(lines)


def write_reminder(worktree: Path) -> str:
    """Names the files that an earlier session left set aside, because temp/ goes when the worktree does."""
    folder = worktree / WRONG_PLACE_FOLDER
    left = sorted(str(file.relative_to(worktree)) for file in folder.rglob("*") if file.is_file()) if folder.is_dir() else []
    if not left:
        return ""
    more = f" and {len(left) - MAX_FINDINGS_IN_NOTE} more" if len(left) > MAX_FINDINGS_IN_NOTE else ""
    return (
        f"changed_files_check: these files were set aside earlier, because each broke a rule at the path that it has below {WRONG_PLACE_FOLDER}/: "
        f"{', '.join(left[:MAX_FINDINGS_IN_NOTE])}{more}. Git ignores them there. Move each to its right path, or delete it if nobody needs it. "
        f"To see the rule that a path breaks: uv run --project ~/NN python -m nn.tools.changed_files_check check_path PATH"
    )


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
        session |= {"looked": False, "known": [], "older": [], "judged": {}, "moved_from": [], "failed": []} | (saved := json.loads(file.read() or "{}"))
        unlogged = ""
        reminder = "" if session["calls"] else write_reminder(worktree)
        command = (call.get("tool_input") or {}).get("command", "") if call.get("tool_name") == "Bash" else ""
        session["elsewhere"] = session["elsewhere"] or bool(STARTS_ELSEWHERE.search(command.replace("\\\n", " ")))
        is_running = cache(lambda: is_command_running(call["session_id"]))  # it takes about 15 ms, so only when a file would move

        def may_move() -> bool:
            return not session["elsewhere"] and PROCESSES.exists() and not is_running()

        files = WorktreeFiles(worktree)
        known = set(session["known"])
        # What the hook itself moved isn't gone: a later file of the same name elsewhere is new. If the agent took the move back, it is as before.
        session["moved_from"] = [path for path in session["moved_from"] if not files.exists(path)]
        try:
            listed = list_new_files(worktree, known - set(session["moved_from"]))
            untracked, new, changed = listed or (set(), set(), set())
            on_main = list_on_main(worktree, new - known, untracked)
        except TimeoutExpired as error:  # the machine is busy; nothing is moved or judged yet, so the next call does all of this again
            if session["elsewhere"]:  # but it doesn't see this call's command
                file.seek(0)
                file.truncate()
                file.write(json.dumps(saved | {"elsewhere": True}))
            about = {"caller": "hook", "session": call["session_id"], "worktree": worktree.name}
            write_lines(home, [about | {"action": "git_too_slow", "cause": str(error)}])
            return None
        if listed is not None and not session["looked"]:
            session |= {"looked": True, "older": sorted(untracked | new)}
        session["known"] = sorted(known | new)
        for path in on_main:
            for rule_set in rule_sets:
                if not rule_set.judges_changed_files:
                    session["judged"].setdefault(rule_set.name, []).append(path)
        active = [rule_set for rule_set in rule_sets if "hook" in rule_set.callers and rule_set.name not in session["failed"]]

        def list_unjudged(rule_set: RuleSet, paths: set[str], kind: str) -> list[Change]:
            return [Change(path, kind) for path in sorted(paths - set(session["judged"].get(rule_set.name, ())))]

        work = [(rule_set, list_unjudged(rule_set, new, "new")) for rule_set in active if not rule_set.judges_changed_files]
        entries, failures = judge(work, files, now + TIME_FOR_RULES_S)
        failed = {failure.rule_set.name for failure in failures}
        for rule_set, changes in work:
            if rule_set.name not in failed:
                session["judged"].setdefault(rule_set.name, []).extend(change.path for change in changes)
        unsettled = {entry["path"] for entry in entries}  # these may move, so they wait for the next call
        for rule_set in active:
            if rule_set.judges_changed_files:
                # All as changed, so that the rule set compares them with main: a file that looks new may be there since a squash merge.
                changes = list_unjudged(rule_set, (new | changed) - unsettled, "changed")
                found, more_failures = judge([(rule_set, changes)], files, now + TIME_FOR_RULES_S)
                session["judged"].setdefault(rule_set.name, []).extend(entry["path"] for entry in found)
                unsettled |= {entry["path"] for entry in found}
                entries += found
                failures += more_failures
        # It isn't run again: one that hangs would cost every call the whole time limit.
        session["failed"] += [failure.rule_set.name for failure in failures if not failure.skipped]
        try:
            settle(entries, files, untracked, set(session["older"]), may_move, now + TIME_LIMIT_S)
        finally:  # what was moved before an error must be remembered and logged
            for entry in entries:
                if entry.get("to"):
                    session["moved_from"].append(entry["path"])
                if entry.get("done") == "moved":
                    session["known"].append(entry["to"])
                    for judged in session["judged"].values():
                        if entry["path"] in judged:
                            judged.append(entry["to"])
            took_ms = round((time.perf_counter() - started) * 1000, 1)
            session["calls"] += 1
            session["new_files"] += len(new - known - on_main)
            session["total_ms"] = round(session["total_ms"] + took_ms, 1)
            session["max_ms"] = max(session["max_ms"], took_ms)
            file.seek(0)
            file.truncate()
            file.write(json.dumps(session))
            if entries or failures:
                about = {"caller": "hook", "session": call["session_id"], "worktree": worktree.name, "branch": add_ids(entries, worktree)}
                failed_lines = [about | {"action": "failed", "rule_set": f.rule_set.name, "cause": f.cause} for f in failures]
                try:
                    write_lines(home, [*list_lines(about, entries), *failed_lines])
                except OSError as error:  # the agent must hear of a move all the same
                    unlogged = f"changed_files_check could not write to {home / LOG_FILE} ({error}), so keep this note: only it says what was moved. Tell tools_manager, as the call-agent skill says."
    return "\n".join(filter(None, (reminder, write_note(entries, failures, worktree, home / LOG_FILE), unlogged))) or None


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
        f"If a file that you just made is gone, the check had already moved it: look in {WRONG_PLACE_FOLDER}/, and git status --untracked-files=all shows any other new path."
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
