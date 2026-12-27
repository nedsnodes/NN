"""check_changes: judge what a commit changes, in Git's index before it is made or in Git after it."""

from __future__ import annotations

import shlex
import sys
import time
from pathlib import Path

from nn.tools.changed_files_check.findings_log import add_ids
from nn.tools.changed_files_check.judging import KEPT_FILES_FOLDER, judge
from nn.tools.changed_files_check.notes import write_ending, write_line
from nn.tools.changed_files_check.rule_set_types import Change
from nn.tools.changed_files_check.rule_sets import RULE_SETS, RuleSet
from nn.tools.changed_files_check.worktree_files import GitFiles, is_unfinished, list_changes

TIME_LIMIT_S = 4  # the Git hook waits 5 s


def find_left_reasons(changes: list[Change], files: GitFiles, worktree: Path) -> list[dict]:
    """An entry for each file in kept_files/ whose own file this change took away, or never had."""
    changed = {change.path for change in changes if change.kind != "deleted"}
    gone = {change.old_path if change.kind == "moved" else change.path for change in changes if change.kind in ("moved", "deleted")}
    entries = []
    for reason_file in sorted(path for path in files.paths if path.startswith(f"{KEPT_FILES_FOLDER}/")):
        path = reason_file.removeprefix(f"{KEPT_FILES_FOLDER}/").removesuffix(".json")
        if path not in files.paths and (path in gone or reason_file in changed):
            message = (
                f"It holds the reason to keep {path}, which isn't among the files of this change. If you forgot to stage {path}, stage it. "
                f"Otherwise take the reason out of the commit, and then delete the file: "
                f"git -C {shlex.quote(str(worktree))} --literal-pathspecs rm --cached -- {shlex.quote(reason_file)}. If the file has a new path that breaks a rule too, run keep_file for that path."
            )
            finding = {"rule": "changed_files_check.left_reason", "owner": "tools_manager", "message": message, "right_path": None, "action": "tell"}
            entries.append({"path": reason_file, "findings": [finding], "action": "tell", "right_path": None, "other_paths": []})
    return entries


def check_right_path(entry: dict, files: GitFiles) -> dict:
    """The entry without a right path that leads out of the worktree, and with taken, so that no command is given that can't work."""
    right = entry["right_path"] if entry["right_path"] and files.is_inside(entry["right_path"]) else None
    findings = [finding | {"right_path": finding["right_path"] if right else None} for finding in entry["findings"]]
    return entry | {"findings": findings, "right_path": right, "taken": bool(right) and (files.exists(right) or (files.worktree / right).exists())}


def check_changes(worktree: Path, base: str, commit: str, rule_sets: tuple[RuleSet, ...] = RULE_SETS) -> tuple[dict, list[dict]]:
    """The output, and the entries for the log, which left reasons aren't in: no owner would retire that rule.

    commit "" is Git's index. For a real commit, base stands for main: GitHub's checkout and the combined test's clone have no origin/main.
    """
    changes = None if not commit and is_unfinished(worktree) else list_changes(worktree, base, commit)
    if changes is None:
        return {"output_state": "passed", "findings": [], "warnings": [], "reasons": []}, []
    main = base if commit else GitFiles.main
    files = GitFiles(worktree, commit, main)
    shown = Path() if commit else worktree  # whoever reads the output of the merge gate has the files in another folder
    caller = "merge" if commit else "commit"
    work = [(rule_set, changes) for rule_set in rule_sets if caller in rule_set.callers]
    entries, failures = judge(work, files, time.monotonic() + TIME_LIMIT_S, before=GitFiles(worktree, base, main))
    entries = [check_right_path(entry, files) for entry in entries]
    if entries and not commit:
        add_ids(entries, worktree)
    left_reasons = find_left_reasons(changes, files, shown)
    warnings = [f"The rules {failure.rule_set.name} didn't judge this change ({failure.cause}). Tell {failure.rule_set.owner}." for failure in failures]
    if work and len(failures) == len(work) and not left_reasons:
        return {"output_state": "error", "findings": [], "warnings": warnings, "reasons": ["No rule set could judge this change."]}, []
    findings = [
        {"path": entry["path"], "rule": finding["rule"], "owner": finding["owner"], "right_path": finding["right_path"], "message": finding["message"]}
        for entry in [*entries, *left_reasons]
        for finding in entry["findings"]
    ]
    reasons = [*(write_line(entry, shown) for entry in entries), write_ending(entries)] if entries else []
    reasons += [f"- {entry['path']}: {finding['message']}" for entry in left_reasons for finding in entry["findings"]]
    if reasons and commit:
        reasons.insert(0, "Run each command below at the top of your worktree, on the branch with these files.")
    return {"output_state": "findings" if findings else "passed", "findings": findings, "warnings": warnings, "reasons": reasons}, entries


if __name__ == "__main__":
    sys.stderr.write("changed_files_check: run the package instead: uv run python -m nn.tools.changed_files_check check_changes --help\n")
    sys.exit(2)
