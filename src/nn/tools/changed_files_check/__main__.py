"""Check where files go and how they are named, and answer the check when you disagree.

Usage, from your worktree:
    uv run python -m nn.tools.changed_files_check COMMAND
Commands: check_path, check_changes, keep_file, mark_false_alarm and rule_counts. COMMAND --help says what each asks and its exit codes.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.tools.changed_files_check.check_changes import check_changes
from nn.tools.changed_files_check.findings_log import list_lines, read_lines, read_log, write_lines
from nn.tools.changed_files_check.judging import judge
from nn.tools.changed_files_check.keep_file import keep_file
from nn.tools.changed_files_check.rule_counts import count_rules
from nn.tools.changed_files_check.rule_set_types import Change
from nn.tools.changed_files_check.rule_sets import RULE_SETS
from nn.tools.changed_files_check.worktree_files import WorktreeFiles, get_branch, run_git

TOOL_NAME = "changed_files_check"
TIME_LIMIT_S = 5
EXIT_CODES = {"passed": 0, "findings": 1, "kept": 0, "refused": 1, "marked": 0, "not_found": 1, "counted": 0}


def find_top(folder: Path) -> Path:
    return Path(os.fsdecode(run_git(folder, "rev-parse", "--show-toplevel").removesuffix(b"\n")))  # Git gives it without links


def get_repo_path(path: str, top: Path) -> str:
    """path, given absolute or from the top of the repo, as Git writes it."""
    given = top / path
    inside = os.path.relpath(given.parent.resolve() / given.name, top)  # without ./, .. and links
    if inside == ".." or inside.startswith("../"):
        raise ValueError(f"{path} is outside {top}; run this in the worktree that the file is for")
    return inside


def check_path(path: str, folder: Path) -> dict:
    top = find_top(folder)
    path = get_repo_path(path, top)
    work = [(rule_set, [Change(path, "new")]) for rule_set in RULE_SETS if "check_path" in rule_set.callers]
    entries, failures = judge(work, WorktreeFiles(top), time.monotonic() + TIME_LIMIT_S)
    if failures:
        raise RuntimeError(f"the rules {failures[0].rule_set.name} didn't judge the path: {failures[0].cause}")
    findings = [{name: finding[name] for name in ("rule", "owner", "message", "right_path")} for entry in entries for finding in entry["findings"]]
    return {
        "output_state": "findings" if findings else "passed",
        "path": path,
        "right_path": entries[0]["right_path"] if entries else None,
        "findings": findings,
        "unchecked": [],  # rules that need the file's text; no rule set has one yet
        "reasons": [finding["message"] for finding in findings],
    }


def run_check_changes(is_staged: bool, base: str | None, folder: Path, home: Path) -> dict:
    top = find_top(folder)
    # As a commit's full ID, so that an empty value or an option of Git's isn't taken for one.
    base = run_git(top, "rev-parse", "--verify", "--end-of-options", f"{'HEAD' if is_staged else base}^{{commit}}").decode().strip()
    output, entries = check_changes(top, base, "" if is_staged else "HEAD")
    if entries and is_staged:
        try:
            write_lines(home, list_lines({"caller": "commit", "worktree": top.name, "branch": get_branch(top)}, entries))
        except OSError as error:
            output["warnings"].append(f"The findings could not be logged: {error}")
    return output


def run_keep_file(path: str, reason: str, folder: Path, home: Path, rule: str | None = None) -> dict:
    if Path(path).is_absolute():  # the notes give it so, and the caller may be in another folder
        folder = next(parent for parent in Path(path).parents if parent.is_dir())
    top = find_top(folder)
    return keep_file(get_repo_path(path, top), reason, top, home, rule=rule)


def mark_false_alarm(finding_id: str, home: Path) -> dict:
    line = next((line for line in read_lines(home) if line["id"] == finding_id), None)
    if line is None:
        return {"output_state": "not_found", "id": finding_id, "reasons": ["No finding in the log has this ID."]}
    is_marked = any(other["id"] == finding_id and other["action"] == "false_alarm" for other in read_lines(home))
    if not is_marked:
        write_lines(home, [{name: line[name] for name in ("id", "worktree", "branch", "path", "rule")} | {"action": "false_alarm"}])
    return {
        "output_state": "marked",
        "changed": not is_marked,
        "id": finding_id,
        "path": line["path"],
        "rule": line["rule"],
        "reasons": ["Now correct the rule."],
    }


def write_github_warnings(warnings: list[str]) -> None:
    """GitHub shows each such line on the run's page. The merge gate goes on if the check is broken, and nobody reads the log of a step that passed."""
    for warning in warnings:
        text = warning.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        sys.stderr.write(f"::warning::{TOOL_NAME}: {text}\n")


def read_reason(text: str) -> str:
    if not text.strip():
        raise argparse.ArgumentTypeError("give the reason in one sentence")
    return " ".join(text.split())


def build_parser() -> ToolArgumentParser:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog="python -m nn.tools.changed_files_check",
        description=f"{__doc__.partition(chr(10))[0]} Exit 0 for yes or done, 1 for no, 2 if it could not tell.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name: str, description: str) -> argparse.ArgumentParser:
        return commands.add_parser(name, description=description)

    path_help = "relative to the top of the repo, or absolute"
    command = add(
        "check_path",
        "Is PATH a right place and name for a new file? Exit 0 if no rule is broken, 1 if one is, 2 if it could not tell. "
        "The rules cover src/nn/ only, so any other path passes.",
    )
    command.add_argument("path", metavar="PATH", help=f"{path_help} and in the worktree that you are in")
    command = add(
        "check_changes",
        "Does a commit make no new mistake about where files go? Exit 0 if so, 1 if it makes one, 2 if it could not tell. A mistake that a file had before doesn't count.",
    )
    what = command.add_mutually_exclusive_group(required=True)
    what.add_argument("--staged", action="store_true", help="judge what is staged, before the commit. Its findings are logged")
    what.add_argument("--base", metavar="COMMIT", help="judge what HEAD changes against COMMIT, which stands for main")
    command = add(
        "keep_file",
        "Keep a file at a path that breaks a rule, and bring it back there if the check moved it. "
        "Exit 0 if the file is at PATH and your reason is saved, 1 if it refused and changed nothing, 2 if it could not tell.",
    )
    command.add_argument("path", metavar="PATH", help=f"where the file was made: {path_help}")
    command.add_argument("--reason", required=True, type=read_reason, help="one sentence: why the file belongs there although the rule says otherwise")
    command.add_argument("--rule", help="the one rule that the reason answers, as a note names it (default: all rules about the file's path that it breaks)")
    command = add(
        "mark_false_alarm",
        "For the owner of a rule: count a finding as a false alarm. Exit 0 if it is marked, 1 if no finding has this ID, 2 if it could not tell. "
        "It changes no rule and no file.",
    )
    command.add_argument("id", metavar="ID", help="the finding's id in ~/.local/state/NN_logs/tools/changed_files_check/findings.jsonl")
    add("rule_counts", "How did the findings of each rule end? Exit 0 if they could be counted, 2 if not.")
    return parser


def main(arguments: list[str] | None = None, folder: Path | None = None, home: Path | None = None) -> int:
    given = build_parser().parse_args(arguments)
    try:
        folder, home = folder or Path.cwd(), home or Path.home()
        if given.command == "check_path":
            output = check_path(given.path, folder)
        elif given.command == "check_changes":
            output = run_check_changes(given.staged, given.base, folder, home)
        elif given.command == "keep_file":
            output = run_keep_file(given.path, given.reason, folder, home, given.rule)
        elif given.command == "mark_false_alarm":
            output = mark_false_alarm(given.id, home)
        else:
            output = {"output_state": "counted", "rules": count_rules(home, find_top(folder)), "unreadable_lines": read_log(home)[1]}
    except Exception as error:  # noqa: BLE001 - tool_and_meta_tool_writing__AA, section 3
        output = {"output_state": "error", "reasons": [f"{type(error).__name__}: {error}"]}
    exit_code = print_tool_output(TOOL_NAME, output, EXIT_CODES)
    if given.command == "check_changes" and os.environ.get("GITHUB_ACTIONS") == "true":
        write_github_warnings(output.get("warnings") or (output["reasons"] if output["output_state"] == "error" else []))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
