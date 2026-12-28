"""Ask the rule sets about changes, and join their findings into one entry for each path. It changes no file."""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Collection, Iterable
from dataclasses import dataclass

from nn.tools.changed_files_check.rule_set_types import Change, FileLookup, Finding
from nn.tools.changed_files_check.rule_sets import RuleSet, RuleSetError, run_rule_set

EXPORT_MAPS = (  # the paths of the files that are exported from Google Docs
    "src/nn/pinfo/docs_system/docs_export/docs_export_manifest.json",
    "src/nn/pinfo/docs_system/plain_text_masters_export/plain_text_masters_export_manifest.json",
)
KEPT_FILES_FOLDER = "src/nn/tools/changed_files_check/kept_files"


@dataclass(frozen=True)
class Failure:
    rule_set: RuleSet
    cause: str
    skipped: bool = False  # the time was up before its turn


def get_kept_file(path: str) -> str:
    """The file that holds a maker's reason to keep path although it breaks a rule."""
    return f"{KEPT_FILES_FOLDER}/{path}.json"


def read_kept(files: FileLookup, path: str) -> dict | None:
    """What keep_file saved for path, or None if there is nothing that can be read."""
    text = files.read(get_kept_file(path))
    try:
        kept = json.loads(text) if text else None
    except ValueError:
        return None
    return kept if isinstance(kept, dict) and isinstance(kept.get("rules"), list) and isinstance(kept.get("reason"), str) else None


def read_kept_rules(files: FileLookup, path: str) -> list[str]:
    kept = read_kept(files, path)
    return kept["rules"] if kept else []


def judge(
    work: Iterable[tuple[RuleSet, Collection[Change]]], files: FileLookup, deadline: float, before: FileLookup | None = None, use_reasons: bool = True
) -> tuple[list[dict], list[Failure]]:
    """An entry for each path with a finding, and the rule sets that failed or were skipped.

    before: the files before the change. A changed or moved file that broke the same rule there gets no finding.
    use_reasons: leave out what a reason in kept_files/ answers.
    """
    found: dict[str, list[dict]] = {}
    failures = []
    for rule_set, all_changes in work:
        changes = [change for change in all_changes if not change.path.startswith(f"{KEPT_FILES_FOLDER}/")]
        if not changes:
            continue
        try:
            findings = _run(rule_set, changes, files, deadline)
            old = _find_old_mistakes(rule_set, changes, findings, before, deadline) if before else set()
        except _Skipped:
            failures.append(Failure(rule_set, "skipped, because the time was up", skipped=True))
            continue
        except RuleSetError as error:
            failures.append(Failure(rule_set, str(error)))
            continue
        for finding, message in findings:
            rule = f"{rule_set.name}.{finding.rule}"
            if (finding.path, finding.rule) not in old and not (use_reasons and rule in read_kept_rules(files, finding.path)):
                entry = {"rule": rule, "owner": rule_set.owner, "message": message, "right_path": finding.right_path, "action": finding.action}
                found.setdefault(finding.path, []).append(entry)
    maps = [files.read(name) or "" for name in EXPORT_MAPS] if found else []
    return [
        {"path": path, "findings": findings, "exported": any(f'"{path}"' in text for text in maps)} | _agree(findings) for path, findings in found.items()
    ], failures


class _Skipped(Exception):
    pass


def _run(rule_set: RuleSet, changes: Collection[Change], files: FileLookup, deadline: float) -> list[tuple[Finding, str]]:
    time_left = deadline - time.monotonic()
    if time_left <= 0:
        raise _Skipped
    return run_rule_set(rule_set, changes, files, time_left)


def _find_old_mistakes(
    rule_set: RuleSet, changes: Collection[Change], findings: list[tuple[Finding, str]], before: FileLookup, deadline: float
) -> set[tuple[str, str]]:
    """The findings, as (path, rule), that the file would have had before the change too, had it been new then."""
    wrong = {finding.path for finding, _ in findings}
    now = {change.old_path or change.path: change.path for change in changes if change.kind in ("changed", "moved") and change.path in wrong}
    earlier = _run(rule_set, [Change(path, "new") for path in now], before, deadline) if now else []
    return {(now[finding.path], finding.rule) for finding, _ in earlier if finding.path in now}


def _agree(findings: list[dict]) -> dict:
    """What all findings about one file come to: action, right_path, and other_paths if they want different places."""
    right_paths = {finding["right_path"] for finding in findings}
    actions = {finding["action"] for finding in findings}
    places = sorted(right_paths - {None})
    if len(places) > 1:
        return {"action": "tell", "right_path": None, "other_paths": places}
    if actions in ({"set_aside"}, {"remind"}):
        return {"action": actions.pop(), "right_path": None, "other_paths": []}
    return {"action": "move" if actions == {"move"} else "tell", "right_path": places[0] if places and None not in right_paths else None, "other_paths": []}


if __name__ == "__main__":
    sys.stderr.write("changed_files_check: run the package instead: uv run python -m nn.tools.changed_files_check --help\n")
    sys.exit(2)
