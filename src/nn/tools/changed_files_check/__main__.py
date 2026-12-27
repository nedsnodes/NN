"""Ask changed_files_check's rules where a file goes, before it is made.

Usage, from your worktree:
    uv run python -m nn.tools.changed_files_check check_path PATH

Exit 0 if no rule is broken, 1 if one is, 2 if it could not tell. It writes nothing.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.tools.changed_files_check.rule_set_types import Change
from nn.tools.changed_files_check.rule_sets import RULE_SETS, run_rule_set
from nn.tools.changed_files_check.worktree_files import WorktreeFiles, run_git

TOOL_NAME = "changed_files_check"
TIME_LIMIT_S = 5


def check_path(path: str, folder: Path) -> dict:
    top = Path(run_git(folder, "rev-parse", "--show-toplevel").decode().strip())
    given = Path(path).resolve() if Path(path).is_absolute() else top / path  # Git gives top without links
    path = os.path.relpath(given, top)  # also without ./ and the like
    if path.startswith(".."):
        raise ValueError(f"{path} is outside {top}; run this in the worktree that the file is for")
    findings = []
    for rule_set in RULE_SETS:
        if "check_path" in rule_set.callers:
            for finding, message in run_rule_set(rule_set, [Change(path, "new")], WorktreeFiles(top), TIME_LIMIT_S):
                rule = {"rule": f"{rule_set.name}.{finding.rule}", "owner": rule_set.owner, "message": message}
                findings.append(rule | {"right_path": finding.right_path})
    right_paths = {finding["right_path"] for finding in findings}
    return {
        "output_state": "findings" if findings else "passed",
        "path": path,
        "right_path": right_paths.pop() if len(right_paths) == 1 else None,
        "findings": findings,
        "unchecked": [],  # rules that need the file's text; no rule set has one yet
        "reasons": [finding["message"] for finding in findings],
    }


def main(arguments: list[str] | None = None, folder: Path | None = None) -> int:
    parser = ToolArgumentParser(tool_name=TOOL_NAME, prog="python -m nn.tools.changed_files_check", description=__doc__.partition("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser(
        "check_path",
        description="Is PATH a right place and name for a new file? Exit 0 if no rule is broken, 1 if one is, 2 if it could not tell. "
        "The rules cover src/nn/ only, so any other path passes.",
    )
    command.add_argument("path", metavar="PATH", help="relative to the top of the repo, or absolute and in the worktree that you are in")
    path = parser.parse_args(arguments).path
    try:
        output = check_path(path, folder or Path.cwd())
    except Exception as error:  # noqa: BLE001 - tool_and_meta_tool_writing__AA, section 3
        output = {"output_state": "error", "path": path, "reasons": [f"{type(error).__name__}: {error}"]}
    return print_tool_output(TOOL_NAME, output, {"passed": 0, "findings": 1})


if __name__ == "__main__":
    sys.exit(main())
