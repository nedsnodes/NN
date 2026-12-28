"""rule_counts: how each rule's findings ended, so that a rule which finds nothing, or is mostly disagreed with, can go."""

from __future__ import annotations

import re
import sys
import time
from collections import Counter
from collections.abc import Collection
from importlib import import_module
from pathlib import Path

from nn.tools.changed_files_check.findings_log import read_lines
from nn.tools.changed_files_check.judging import judge
from nn.tools.changed_files_check.rule_set_types import Change
from nn.tools.changed_files_check.rule_sets import RULE_SETS, RuleSet, read_messages
from nn.tools.changed_files_check.worktree_files import WRONG_PLACE_FOLDER, GitError, GitFiles, WorktreeFiles, get_branch, run_git

ENDINGS = ("false_alarm", "kept", "gone", "put_right_by_the_check", "put_right_by_the_maker", "open")
JUDGE_LIMIT_S = 30


def find_files(worktree: str, branch: str, home: Path, repo: Path) -> WorktreeFiles:
    """The files of the branch as they are now: in its worktree, or as Git has them. Once the branch is gone, main's."""
    folder = home / "NN-worktrees" / worktree
    try:
        checked_out = get_branch(folder)
        if not branch or checked_out == branch:
            return WorktreeFiles(folder)
    except GitError:
        pass  # the worktree is gone
    try:
        if branch:
            run_git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")
            return GitFiles(repo, f"refs/heads/{branch}")
    except GitError:
        pass
    return GitFiles(repo, "origin/main")


def list_file_names(files: WorktreeFiles) -> set[str]:
    listed = (
        files.paths
        if isinstance(files, GitFiles)
        else run_git(files.worktree, "ls-files", "-z", "--cached", "--others", "--exclude-standard").decode("utf-8", "surrogateescape").split("\0")
    )
    return {path.rpartition("/")[2] for path in listed if files.exists(path)}


def find_ending(lines: list[dict], still_wrong: Collection[tuple[str, str]], files: WorktreeFiles, names: Collection[str], held: Path) -> str:
    """How one finding ended: the first row that fits in the table of changed_files_check__HLD, section 9.

    held: the folder of files that are set aside, which only the disk has, whatever branch is checked out now.
    """
    path, rule = lines[0]["path"], lines[0]["rule"]
    actions = {line["action"] for line in lines}
    for action in ("false_alarm", "kept"):
        if action in actions:
            return action
    if files.exists(path):
        return "open" if (path, rule) in still_wrong else "put_right_by_the_maker"
    if (held / path).exists():
        return "open"
    moved_to = [line["to"] for line in lines if line["action"] == "moved"]
    if any(files.exists(place) for place in moved_to):
        return "put_right_by_the_check"
    # A file with the same name, apart from separators and capitals, was moved or renamed by its maker; otherwise nothing is left of it.
    name_letters = _get_name_letters(path)
    return "put_right_by_the_maker" if any(_get_name_letters(name) == name_letters for name in names) else "gone"


def _get_name_letters(path: str) -> str:
    return re.sub(r"[-_ ]+", "", path.rpartition("/")[2].lower())


def count_rules(home: Path, repo: Path, rule_sets: tuple[RuleSet, ...] = RULE_SETS) -> list[dict]:
    findings: dict[str, list[dict]] = {}
    all_lines = [line for line in read_lines(home) if "rule" in line]
    # A file that was made before its branch has findings on "" too, a detached HEAD: the same mistake as the next one on a branch.
    later: dict[tuple[str, str, str], dict] = {}
    group_ids: dict[str, tuple[str, str]] = {}  # of each ID: the ID and the branch that it is counted under
    for line in reversed([line for line in all_lines if line["action"] != "false_alarm"]):
        key = (line["worktree"], line["path"], line["rule"])
        if line["branch"]:
            later[key] = line
        same = later.get(key, line)
        group_ids[line["id"]] = (same["id"], same["branch"])
        findings.setdefault(same["id"], []).insert(0, line | {"branch": same["branch"]})
    for line in all_lines:
        if line["action"] == "false_alarm" and line["id"] in group_ids:
            group_id, branch = group_ids[line["id"]]
            findings[group_id].append(line | {"branch": branch})
    by_branch: dict[tuple[str, str], list[list[dict]]] = {}
    for lines in findings.values():
        by_branch.setdefault((lines[0]["worktree"], lines[0]["branch"]), []).append(lines)
    rules = {
        f"{rule_set.name}.{rule}": {"rule": f"{rule_set.name}.{rule}", "owner": rule_set.owner}
        for rule_set in rule_sets
        for rule in read_messages(Path(import_module(rule_set.module).__file__))
    }
    endings: dict[str, Counter] = {}
    last_found: dict[str, str] = {}
    reasons: dict[str, list[str]] = {}
    for (worktree, branch), branch_findings in by_branch.items():
        files = find_files(worktree, branch, home, repo)
        names = list_file_names(files)
        paths = sorted({lines[0]["path"] for lines in branch_findings if files.exists(lines[0]["path"])})
        work = [(rule_set, [Change(path, "new") for path in paths]) for rule_set in rule_sets]
        entries, failures = judge(work, files, time.monotonic() + JUDGE_LIMIT_S)
        if failures:
            raise RuntimeError(f"the rules {failures[0].rule_set.name} didn't judge: {failures[0].cause}")
        still_wrong = {(entry["path"], finding["rule"]) for entry in entries for finding in entry["findings"]}
        for lines in branch_findings:
            rule = lines[0]["rule"]
            endings.setdefault(rule, Counter())[find_ending(lines, still_wrong, files, names, home / "NN-worktrees" / worktree / WRONG_PLACE_FOLDER)] += 1
            last_found[rule] = max(last_found.get(rule, ""), *(line["time"] for line in lines if line["action"] not in ("kept", "false_alarm")), "")
            reasons.setdefault(rule, []).extend(line["reason"] for line in lines if line.get("reason"))
    return [
        rules.get(rule, {"rule": rule, "owner": None})
        | {ending: endings.get(rule, Counter())[ending] for ending in ENDINGS}
        | {"last_found": last_found.get(rule), "makers_reasons": reasons.get(rule, [])}
        for rule in sorted(rules.keys() | endings.keys())
    ]


if __name__ == "__main__":
    sys.stderr.write("changed_files_check: run the package instead: uv run python -m nn.tools.changed_files_check rule_counts --help\n")
    sys.exit(2)
