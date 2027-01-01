"""Change a page whose home is its file in ~/NN-pages or ~/NN-closed-pages, and commit the change with the agent's name.

    uv run --project ~/NN python -m nn.pinfo.docs_system.page_change TITLE --changes FILE [--dry_run]
    uv run --project ~/NN python -m nn.pinfo.docs_system.page_change TITLE --undo COMMIT [--dry_run]

docs_system__contract, section 14, has the rules, and docs_system__HLD, section 4b, the reasons.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any

from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, run_and_print_tool_output
from nn.pinfo.docs_system.moved_pages_update.moved_pages_list__common import MOVING, MovedPagesListError, find_moved_pages_list, read_moved_pages
from nn.pinfo.docs_system.pages_folder_update.home_files__common import (
    LOCK_WAIT_S,
    PAGES_WITH_FILE_AS_HOME,
    PagesFolderBusy,
    RunGit,
    describe_put_back,
    hold_folder_lock,
    list_changed_files,
    put_back,
    read_pages_with_file_as_home,
)
from nn.pinfo.docs_system.pages_folder_update.page_text import is_home_file
from nn.pinfo.docs_system.pages_folder_update.pages_folder_update import find_page_path
from nn.pinfo.docs_system.pages_folder_update.pages_folder_update__cli import run_git as run_real_git
from nn.pinfo.docs_system.pages_folder_update.pages_folder_update__cli import send_to_named_agent

TOOL_NAME = "page_change"
MACHINE = "ned-box"
TOLD_OF_PUT_BACK = "docs_manager"
EXIT_CODES = {"changed": 0, "blocked": 1}
_FIELDS = {"replace": {"op", "find", "text"}, "insert_after": {"op", "find", "text"}, "insert_before": {"op", "find", "text"}, "append": {"op", "text"}}

DOC_UPDATE_WAIT_S = 60.0  # one changed page takes about 5 seconds, and a run of the timer may have to end first
# What the timer's runs have too. Nothing of the agent's session: nn-gdocs would count the program's reads as the agent's own.
DOC_UPDATE_ENVIRONMENT = ("HOME", "PATH", "LANG", "USER", "LOGNAME", "SHELL", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")
UpdateGoogleDocs = Callable[[str], str]  # the title; returns why its Google Doc may not have the file's text yet, or nothing
SendMessage = Callable[[str, str, bool], None]  # to, text, whether it can wait; raises RuntimeError


def send_as_page_change(recipient: str, text: str, can_wait: bool) -> None:
    send_to_named_agent(recipient, text, can_wait, TOOL_NAME)


def update_google_docs(title: str, command: Sequence[str] | None = None, wait_s: float = DOC_UPDATE_WAIT_S) -> str:
    """Have google_docs_from_files_update write the change into the Google Doc now, and not at its timer's next run, so that whoever reads the doc next sees it."""
    home = Path.home()
    # From ~/NN, as the timer does: the caller's worktree can have an older program.
    command = command or [
        str(home / ".local/bin/uv"),
        "run",
        "--project",
        str(home / "NN"),
        "python",
        "-m",
        "nn.pinfo.docs_system.google_docs_from_files_update",
    ]
    environment = {name: os.environ[name] for name in DOC_UPDATE_ENVIRONMENT if name in os.environ}
    try:  # the page is committed by now, so no error may get out: the caller would take the page for unchanged, and change it once more
        with tempfile.TemporaryFile("w+", encoding="utf-8") as stdout:
            # A session of its own, and never killed: stopped during a write, it couldn't tell its own text from typed text.
            program = subprocess.Popen(
                command, cwd=home, env=environment, stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.DEVNULL, start_new_session=True
            )
            exit_code = program.wait(wait_s)
            stdout.seek(0)
            output = stdout.read()
    except subprocess.TimeoutExpired:
        return f"google_docs_from_files_update still ran after {wait_s:g} seconds, and goes on"
    except (OSError, UnicodeDecodeError) as error:
        return f"google_docs_from_files_update couldn't be run, or its answer couldn't be read: {error}"
    try:
        result = json.loads(output)
    except ValueError:
        return f"google_docs_from_files_update gave no result (exit {exit_code})"
    if exit_code == 0 or (exit_code == 1 and title not in result.get("not_up_to_date", [title])):
        return ""  # with exit 1, only other pages have trouble
    return "; ".join(result.get("reasons", [])) or f"google_docs_from_files_update ended with exit {exit_code}"


class ChangeRefused(Exception):
    """Nothing is wrong with the command, but this page can't be changed so."""


def read_changes(text: str) -> list[dict[str, str]]:
    """Raises ValueError if it isn't a list of changes."""
    changes = json.loads(text)
    if not isinstance(changes, list) or not changes:
        raise ValueError("the changes aren't a JSON list with at least one change")
    for number, change in enumerate(changes, 1):
        if not isinstance(change, dict) or change.get("op") not in _FIELDS:
            raise ValueError(f"change {number} has no op out of {', '.join(_FIELDS)}")
        fields = _FIELDS[change["op"]]
        if set(change) != fields or not all(isinstance(value, str) for value in change.values()):
            raise ValueError(f"change {number} ({change['op']}) must have exactly these fields, each a text: {', '.join(sorted(fields))}")
        if change.get("find") == "":
            raise ValueError(f"change {number} has an empty find")
    return changes


def apply_changes(page: str, changes: Sequence[Mapping[str, str]]) -> str:
    for number, change in enumerate(changes, 1):
        text = change["text"]
        if change["op"] == "append":
            page += text if not page or page.endswith("\n") else f"\n{text}"
            continue
        find = change["find"]
        # Not str.count, which misses places that overlap.
        places = len(re.findall(f"(?={re.escape(find)})", page))
        if places != 1:
            what_to_do = "read the file again" if places == 0 else "give more of the text around it"
            raise ChangeRefused(f"change {number}: its find is in the page {places} times, not once, so {what_to_do}. Nothing was changed")
        new = {"replace": text, "insert_after": find + text, "insert_before": text + find}[change["op"]]
        page = page.replace(find, new)
    return page


def undo_commit(commit: str, name: str, folder: Path, run_git: RunGit) -> str:
    """The page's text of HEAD without what commit changed in it."""
    try:
        full_id = run_git(["rev-parse", "--verify", "--quiet", "--end-of-options", f"{commit}^{{commit}}"], folder).strip()
        before = f"{full_id}^:{name}"
        for version in (before, f"{full_id}:{name}"):
            run_git(["cat-file", "-e", version], folder)
    except subprocess.CalledProcessError:
        raise ChangeRefused(f"{folder} has no commit {commit} that changed this page: git -C {folder} log --oneline -- '{name}' lists them") from None
    if not run_git(["diff", "--name-only", f"{full_id}^", full_id, "--", name], folder).strip():
        raise ChangeRefused(f"the commit {commit} didn't change this page: git -C {folder} log --oneline -- '{name}' lists those that did")
    try:
        return run_git(["merge-file", "-p", "--object-id", f"HEAD:{name}", f"{full_id}:{name}", before], folder)
    except subprocess.CalledProcessError as error:
        if 0 < error.returncode < 128:  # the number of places in conflict
            raise ChangeRefused(f"a later change touched the same lines as {commit} or the ones next to them, so change the page with --changes") from None
        raise


def find_agent(environment: Mapping[str, str], current_folder: Path, home: Path) -> str:
    """The name in NN_AGENT_NAME or that of the worktree. Raises ValueError if there is neither."""
    if name := environment.get("NN_AGENT_NAME", ""):
        return name
    worktrees = home / "NN-worktrees"
    if current_folder.is_relative_to(worktrees) and current_folder != worktrees:
        folder = current_folder.relative_to(worktrees).parts[0]
        # A worktree for one task is named AGENT-TASK, and no agent but nn-leader has a hyphen in its name.
        return "nn-leader" if folder == "nn-leader" or folder.startswith("nn-leader-") else folder.partition("-")[0]
    raise ValueError("no agent's name: run it in your worktree, or set NN_AGENT_NAME to your name")


def save(path: Path, folder: Path, title: str, new: str, agent: str, run_git: RunGit, more: str = "") -> str:
    """Write and commit the page's new text; returns the commit. more: what the commit's first line says after the title. The caller holds the lock."""
    name = str(path.relative_to(folder))
    old = path.read_text(encoding="utf-8")
    identity = ["-c", f"user.name={agent}", "-c", f"user.email={agent}@localhost"]
    try:
        write_file_atomically(path, new, 0o444)
        run_git(["read-tree", "HEAD"], folder)  # pages_folder_update can have been stopped with other files in the index
        run_git(["add", "--", name], folder)
        tree, head = run_git(["write-tree"], folder).strip(), run_git(["rev-parse", "HEAD"], folder).strip()
        commit = run_git([*identity, "commit-tree", tree, "-p", head, "-m", f"{agent}: {title}{more}"], folder).strip()
        run_git(["update-ref", "HEAD", commit, head], folder)  # the last step: before it nothing has changed, and after it nothing can fail
    except Exception:
        write_file_atomically(path, old, 0o444)
        with suppress(subprocess.CalledProcessError):  # else the next run finds the index changed, and puts that back
            run_git(["read-tree", "HEAD"], folder)
        raise
    return commit


def build_page_change_parser() -> argparse.ArgumentParser:
    parser = ToolArgumentParser(
        prog=TOOL_NAME,
        tool_name=TOOL_NAME,
        description="Change a page whose home is its file in ~/NN-pages or ~/NN-closed-pages, and commit that with your name. All changes of a list are made, or none. "
        "Exit 0 if the page now has the new text, 1 if the change was refused, 2 if the command couldn't do its work. After 1 or 2 the page is as it was. "
        f"After a change, it runs google_docs_from_files_update, which writes the change into the page's Google Doc, and waits for it. If that takes over {DOC_UPDATE_WAIT_S:g} seconds, "
        "it stops waiting, leaves that program running, and says so in warnings.",
    )
    parser.add_argument("title", help="The page's exact title, such as docs_system__contract.")
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument(
        "--changes",
        metavar="FILE",
        help='A JSON list of changes, or - to read it from stdin: {"op": "replace", "find": OLD, "text": NEW}, {"op": "insert_after" or "insert_before", "find": '
        'PLACE, "text": NEW} and {"op": "append", "text": NEW}. find must be in the file exactly once, and can span lines. NEW goes in as it stands, as Markdown.',
    )
    what.add_argument("--undo", metavar="COMMIT", help="Take back what this commit changed in the page, and leave later changes alone.")
    parser.add_argument("--dry_run", action="store_true", help="Say what would happen, and write nothing.")
    return parser


def main(
    arguments: Sequence[str],
    pages_folder: Path | None = None,
    closed_folder: Path | None = None,
    pages_with_file_as_home: Path | None = None,
    environment: Mapping[str, str] = os.environ,
    current_folder: Path | None = None,
    machine: str | None = None,
    run_git: RunGit | None = None,
    stdin: Callable[[], str] = sys.stdin.read,
    lock_wait_s: float = LOCK_WAIT_S,
    send_message: SendMessage = send_as_page_change,
    update_docs: UpdateGoogleDocs | None = None,
    moved_pages_list: Path | None = None,
) -> int:
    args = build_page_change_parser().parse_args(arguments)
    git = run_git or run_real_git
    home = Path.home()
    title = args.title
    if update_docs is None and pages_folder is closed_folder is pages_with_file_as_home is None:
        update_docs = update_google_docs  # it knows only the real folders and the real list
    if moved_pages_list is None and pages_with_file_as_home is None:
        moved_pages_list = find_moved_pages_list()
    output: dict[str, Any] = {
        "output_state": "error",
        "changed": False,
        "title": title,
        "path": None,
        "commit": None,
        "reasons": [],
        "warnings": [],
        "dry_run": args.dry_run,
    }

    def refuse_if_moved() -> None:
        moved = read_moved_pages(moved_pages_list) if moved_pages_list else None
        if moved and title in moved.pages:
            if moved.pages[title].state == MOVING:
                raise ChangeRefused(f"{title} is just moving to another home. Try again in a minute, and tell docs_manager if it is still so after ten")
            raise ChangeRefused(f"the home of {title} is the page server. Change it with {moved.describe_change(title)}")

    def change() -> dict[str, Any]:
        if (machine or socket.gethostname().partition(".")[0]) != MACHINE:
            raise ValueError(f"the copy here is overwritten from {MACHINE}, so change the page there: ssh {MACHINE}, with the same command")
        agent = find_agent(environment, current_folder or Path.cwd(), home)
        changes = None
        if args.changes:
            changes = read_changes(stdin() if args.changes == "-" else Path(args.changes).read_text(encoding="utf-8"))
        refuse_if_moved()
        if title not in read_pages_with_file_as_home(pages_with_file_as_home or PAGES_WITH_FILE_AS_HOME):
            raise ChangeRefused(f"the home of {title} isn't a file. If it is a Google Doc, change it with nn-gdocs doc_change_list_apply")
        open_folder, closed = pages_folder or home / "NN-pages", closed_folder or home / "NN-closed-pages"
        path = find_page_path(title, open_folder, closed)
        folder = open_folder if path.is_relative_to(open_folder) else closed
        name = str(path.relative_to(folder))
        output["path"] = str(path)

        def build_new_text() -> str | None:
            """None: the page has that text already."""
            old = git(["show", f"HEAD:{name}"], folder)
            if not is_home_file(old):  # google_docs_from_files_update compares the file with the Google Doc first, and then writes its first line
                raise ChangeRefused(f"{title} is just moving to its file. Try again in 5 minutes, and tell docs_manager if it is still so")
            new = apply_changes(old, changes) if changes else undo_commit(args.undo, name, folder, git)
            return new if new != old else None

        if args.dry_run:
            would_change = build_new_text() is not None
            planned = [f"write {path} and commit it as {agent}"] if would_change else []
            return {**output, "output_state": "changed", "changed": would_change, "planned_actions": planned}
        undone = ""
        try:
            with hold_folder_lock(folder, lock_wait_s):
                refuse_if_moved()  # once more: page_home_move takes the page's text under this lock
                if list_changed_files(folder, git, name):
                    undone = put_back(folder, [name], git)
                if (new := build_new_text()) is not None:
                    output["commit"] = save(path, folder, title, new, agent, git)
        finally:
            if undone:
                text = describe_put_back(folder, [name], undone)
                output["warnings"].append(text)
                try:
                    send_message(TOLD_OF_PUT_BACK, f"{TOOL_NAME}: {text}", True)
                except RuntimeError as error:
                    output["warnings"].append(f"{TOLD_OF_PUT_BACK} couldn't be told of that: {error}")
        # Without the lock, which google_docs_from_files_update takes too.
        if output["commit"] and update_docs and (problem := update_docs(title)):
            output["warnings"].append(
                f"the page is changed, but its Google Doc may not have the change yet. Look at the doc before you or a cold read rely on its text; a timer goes on trying every 2 minutes: {problem}"
            )
        return {**output, "output_state": "changed", "changed": output["commit"] is not None}

    def change_or_refuse() -> dict[str, Any]:
        try:
            return change()
        except ChangeRefused as error:
            return {**output, "output_state": "blocked", "reasons": [str(error)]}
        except subprocess.CalledProcessError as error:
            return {**output, "reasons": [f"git failed: {' '.join((error.stderr or str(error)).split())}"]}
        except (MovedPagesListError, ValueError, OSError, PagesFolderBusy) as error:
            return {**output, "reasons": [str(error)]}

    return run_and_print_tool_output(TOOL_NAME, change_or_refuse, EXIT_CODES, error_fields={"changed": False})


if __name__ == "__main__":
    sys.stderr.write(f"{TOOL_NAME}: Run the package instead: uv run python -m nn.pinfo.docs_system.page_change --help\n")
    sys.exit(2)
