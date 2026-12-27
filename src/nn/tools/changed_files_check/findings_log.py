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

LOG_FILE = ".local/state/NN_logs/tools/changed_files_check/findings.jsonl"  # below the home folder


def get_finding_id(worktree: str, branch: str, path: str, rule: str) -> str:
    from hashlib import sha256  # only here: the hook has 60 ms, and most calls find nothing

    return sha256(json.dumps((worktree, branch, path, rule)).encode()).hexdigest()[:8]


def write_lines(home: Path, lines: Iterable[dict]) -> None:
    log_file = home / LOG_FILE
    log_file.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC).isoformat(timespec="seconds")
    with log_file.open("a", encoding="utf-8") as log:
        log.write("".join(json.dumps({"time": now} | line) + "\n" for line in lines))  # in one write, so that parallel ones don't mix


def list_lines(about: dict, entries: Iterable[dict]) -> list[dict]:
    """A line for each finding. about has at least the worktree and the branch."""
    return [
        about
        | {"id": get_finding_id(about["worktree"], about["branch"], entry["path"], finding["rule"]), "path": entry["path"], "rule": finding["rule"]}
        | {"owner": finding["owner"], "right_path": finding["right_path"], "action": entry.get("done", "told"), "to": entry.get("to")}
        for entry in entries
        for finding in entry["findings"]
    ]


def read_lines(home: Path) -> list[dict]:
    """The lines with an ID. Those from before 2026-12-27 have none, and one line for all rules that a file broke."""
    log_file = home / LOG_FILE
    lines = log_file.read_text(encoding="utf-8").splitlines() if log_file.exists() else []
    return [line for line in map(json.loads, lines) if "id" in line]


if __name__ == "__main__":
    sys.stderr.write("changed_files_check: run the package instead: uv run python -m nn.tools.changed_files_check --help\n")
    sys.exit(2)
