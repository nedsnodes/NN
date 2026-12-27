"""The log of changed_files_check, one JSON object on each line: its findings, the reasons of makers, and owners' false alarms.

A finding's ID comes from its worktree, branch, path and rule. So the same mistake, found by the hook and again by each
try to commit it, is one finding.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

from nn.tools.changed_files_check.worktree_files import get_branch

LOG_FILE = ".local/state/NN_logs/tools/changed_files_check/findings.jsonl"  # below the home folder


def get_finding_id(worktree: str, branch: str, path: str, rule: str) -> str:
    from hashlib import sha256  # only here: the hook has 60 ms, and most calls find nothing

    return sha256(json.dumps((worktree, branch, path, rule)).encode()).hexdigest()[:8]


def write_lines(home: Path, lines: Iterable[dict]) -> None:
    log_file = home / LOG_FILE
    log_file.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC).isoformat(timespec="seconds")
    with log_file.open("ab+") as log:
        is_cut_off = log.tell() > 0 and log.seek(-1, 2) >= 0 and log.read(1) != b"\n"  # by a full disk, for example
        log.write(
            ("\n" * is_cut_off + "".join(json.dumps({"time": now} | line) + "\n" for line in lines)).encode()
        )  # in one write, so that parallel ones don't mix


def add_ids(entries: Iterable[dict], worktree: Path) -> str:
    """Gives each finding its ID, and returns the branch, which is a part of it."""
    branch = get_branch(worktree)
    for entry in entries:
        for finding in entry["findings"]:
            finding["id"] = get_finding_id(worktree.name, branch, entry["path"], finding["rule"])
    return branch


def list_lines(about: dict, entries: Iterable[dict]) -> list[dict]:
    """A line for each finding, which has an ID already."""
    return [
        about
        | {"id": finding["id"], "path": entry["path"], "rule": finding["rule"]}
        | {"owner": finding["owner"], "right_path": finding["right_path"], "action": entry.get("done", "told"), "to": entry.get("to")}
        for entry in entries
        for finding in entry["findings"]
    ]


def read_log(home: Path) -> tuple[list[dict], int]:
    """The lines with an ID, and how many can't be read, such as one that a full disk cut off.

    Those from before 2026-12-27 have no ID, and one line for all rules that a file broke.
    """
    log_file = home / LOG_FILE
    lines, unreadable = [], 0
    for text in log_file.read_text(encoding="utf-8", errors="replace").splitlines() if log_file.exists() else []:
        try:
            line = json.loads(text)
        except ValueError:
            line = None
        if not isinstance(line, dict):
            unreadable += 1
        elif "id" in line:
            lines.append(line)
    return lines, unreadable


def read_lines(home: Path) -> list[dict]:
    return read_log(home)[0]


if __name__ == "__main__":
    sys.stderr.write("changed_files_check: run the package instead: uv run python -m nn.tools.changed_files_check --help\n")
    sys.exit(2)
