"""keep_file: keep a file at a path that breaks a rule, with its maker's reason.

If the hook moved the file or set it aside, this brings it back first. The reason goes into a small file of its own in
kept_files/, which is committed with the file, so every caller and the reviewers see it. Nobody judges the reason: the
maker had to read the rule to give one, and that is what helps.
"""

from __future__ import annotations

import json
import os
import shlex
import sys
import time
from pathlib import Path

from nn.tools.changed_files_check.findings_log import get_finding_id, read_lines, write_lines
from nn.tools.changed_files_check.judging import get_kept_file, judge, read_kept
from nn.tools.changed_files_check.rule_set_types import Change
from nn.tools.changed_files_check.rule_sets import RULE_SETS, RuleSet
from nn.tools.changed_files_check.worktree_files import WRONG_PLACE_FOLDER, WorktreeFiles, get_branch, move_file, run_git

TIME_LIMIT_S = 5


def refuse(path: str, reason: str) -> dict:
    return {"output_state": "refused", "path": path, "changed": False, "reasons": [reason]}


def find_moved_file(path: str, files: WorktreeFiles, branch: str, home: Path) -> str | None:
    """Where the hook put the file that was at path, if it is still there.

    If something is at path again, only a move on this branch, or one on no branch, counts. One on no branch is settled once main has the file.
    """
    moves = [line for line in read_lines(home) if line.get("to") and (line["worktree"], line["path"]) == (files.worktree.name, path)]
    if files.exists(path):
        moves = [line for line in moves if (line["branch"] == branch if line["branch"] else files.read_on_main(line["to"]) is None)]
    places = [f"{WRONG_PLACE_FOLDER}/{path}", *(line["to"] for line in reversed(moves))]
    return next((place for place in places if files.is_inside(place) and (files.worktree / place).is_file()), None)


def choose_rules(findings: list[dict], asked: str | None) -> set[str]:
    """The rules that the maker's reason answers: the one asked for, or those about the file's path, or, if none is, the reminders."""
    broken = {finding["rule"] for finding in findings}
    return broken & {asked} if asked else {finding["rule"] for finding in findings if finding["action"] != "remind"} or broken


def keep_file(path: str, reason: str, worktree: Path, home: Path, rule_sets: tuple[RuleSet, ...] = RULE_SETS, rule: str | None = None) -> dict:
    files = WorktreeFiles(worktree)
    target = worktree / path
    branch = get_branch(worktree)
    kept_file = worktree / get_kept_file(path)
    if kept_file.is_symlink() or not files.is_inside(get_kept_file(path)):
        return refuse(path, f"{get_kept_file(path)} is a link, or leads out of the worktree, so the reason can't be saved there.")
    earlier = read_kept(files, path)
    if earlier is None and kept_file.exists():
        return refuse(path, f"{get_kept_file(path)} can't be read, so it was not overwritten. Correct or delete it.")
    moved_to = find_moved_file(path, files, branch, home)
    if moved_to and files.exists(path):
        return refuse(path, f"The file that the check took from {path} is at {moved_to}, and something else is at {path} now. Compare the two and move one.")
    if moved_to is None and not target.is_file():
        return refuse(path, f"No file is at {path}, and no file that the check took from there is left. Give the path that the file had.")
    if moved_to and run_git(worktree, "ls-files", "--", moved_to):
        back = f"git -C {shlex.quote(str(worktree))} mv {shlex.quote(moved_to)} {shlex.quote(path)}"
        return refuse(path, f"The file is at {moved_to} now, and it is staged or committed there. Move it back, then run this again: {back}")
    if moved_to and not move_file(worktree / moved_to, target):
        raise OSError(f"{moved_to} could not be moved back to {path}")
    is_kept = False
    given_reason = reason
    try:
        entries, failures = judge([(rule_set, [Change(path, "new")]) for rule_set in rule_sets], files, time.monotonic() + TIME_LIMIT_S, use_reasons=False)
        if failures:
            raise RuntimeError(f"the rules {failures[0].rule_set.name} didn't judge the file: {failures[0].cause}")
        if not entries:
            return refuse(path, f"No rule forbids {path}, so it needs no reason. {f'The file is at {moved_to}. Move it with mv.' if moved_to else ''}".strip())
        answered = choose_rules(entries[0]["findings"], rule)
        if not answered:
            return refuse(path, f"{path} doesn't break {rule}, so it needs no reason for it.")
        # An earlier reason for another rule that the file still breaks stays.
        others = {finding["rule"] for finding in entries[0]["findings"]}.intersection(earlier["rules"] if earlier else ()) - answered
        if others and not earlier["reason"].endswith(reason):
            reason = f"{earlier['reason']} {reason}"
        elif others:
            reason = earlier["reason"]
        rules = sorted(answered | others)
        kept = {"path": path, "maker": os.environ.get("NN_AGENT_NAME") or worktree.name, "rules": rules, "reason": reason}
        if earlier and (earlier["rules"], earlier["reason"]) == (rules, reason):
            is_kept = True
            told = f"{get_kept_file(path)} says this already. Commit it together with {path}."
            return {"output_state": "kept", "path": path, "changed": bool(moved_to), "kept_file": get_kept_file(path), "rules": rules, "reasons": [told]}
        kept_file.parent.mkdir(parents=True, exist_ok=True)
        kept_file.write_text(json.dumps(kept, indent=2) + "\n", encoding="utf-8")
        is_kept = True
    finally:
        if moved_to and not is_kept:
            move_file(target, worktree / moved_to)
    about = {"caller": "keep_file", "worktree": worktree.name, "branch": branch, "path": path, "action": "kept", "reason": given_reason}
    lines = [about | {"id": get_finding_id(worktree.name, branch, path, name), "rule": name} for name in sorted(answered)]
    warnings = []
    try:
        write_lines(home, lines)
    except OSError as error:  # the reason counts without the log
        warnings.append(f"The reason is saved, but it could not be logged for rule_counts: {error}")
    next_step = f"Commit {get_kept_file(path)} together with {path}. Whoever moves or deletes the file deletes the reason too."
    replaced = [f"Your reason took the place of an earlier one: {earlier['reason']}"] if earlier and not others and earlier["reason"] != reason else []
    return {
        "output_state": "kept",
        "path": path,
        "changed": True,
        "kept_file": get_kept_file(path),
        "rules": rules,
        "reasons": [next_step, *replaced],
        "warnings": warnings,
    }


if __name__ == "__main__":
    sys.stderr.write("changed_files_check: run the package instead: uv run python -m nn.tools.changed_files_check keep_file --help\n")
    sys.exit(2)
