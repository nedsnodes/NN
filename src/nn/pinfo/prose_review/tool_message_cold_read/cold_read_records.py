"""What tool_message_cold_read remembers between runs: which pieces it has read, its findings with the owners' decisions, and a line for each run.

Pieces and findings are in one file, so that a run that is killed never leaves a batch read without its findings. Whoever changes
the file reads it again under a lock, so that a run and record_decision never lose what the other wrote.
"""

from __future__ import annotations

import fcntl
import json
import sys
import tempfile
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, TypeVar

from nn.pinfo.docs_system.documentation_expert.documentation_expert_shared import append_json_line, write_file_atomically

FAILURES_BEFORE_SET_ASIDE = 3
RECORDS_FOLDER = Path(".local/state/NN_logs/pinfo/prose_review/tool_message_cold_read")  # in the home folder

Changed = TypeVar("Changed")


@dataclass
class Finding:
    """A message that misled its reader or left it guessing. It waits while sent_at is null."""

    id: str
    found_at: str
    pieces: list[str]  # their texts, in the message's order
    batch_programs: list[str]
    message: str
    shown_when: str
    right_step: str
    reader_step: str
    reader_guesses: str | None
    verdict: str
    reason: str
    better_wording: str
    notice_failed: bool = False  # it was to be sent, so the next run sends it, whatever its count is then
    sent_at: str | None = None
    decision: str | None = None
    decision_reason: str | None = None


@dataclass
class Records:
    old_pieces: list[str] | None = None  # what was on main at the first real run; None before that
    read_pieces: list[str] = field(default_factory=list)
    failures: dict[str, int] = field(default_factory=dict)  # by unread piece
    first_seen: dict[str, str] = field(default_factory=dict)  # by unread new piece, the time of the run that first saw it on main
    findings: list[Finding] = field(default_factory=list)

    @property
    def set_aside(self) -> set[str]:
        return {piece for piece, failures in self.failures.items() if failures >= FAILURES_BEFORE_SET_ASIDE}


class RecordsFolder:
    def __init__(self, home: Path) -> None:
        self.folder = home / RECORDS_FOLDER
        self.records_file = self.folder / "records.json"
        self.runs_file = self.folder / "runs.jsonl"
        self.run_lock_file = self.folder / "run.lock"

    def check_writable(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=self.folder):
            pass

    def read(self) -> Records:
        if not self.records_file.exists():
            return Records()
        try:
            data = json.loads(self.records_file.read_text(encoding="utf-8"))
            if data.keys() != {f.name for f in fields(Records)}:
                raise ValueError(f"its fields are {sorted(data)}")
            return Records(**{**data, "findings": [Finding(**finding) for finding in data["findings"]]})
        except (ValueError, TypeError, AttributeError) as error:
            raise ValueError(
                f"{self.records_file} doesn't hold what this tool wrote ({error}). Tell prose_review_system_manager, who restores it. Don't delete it: "
                "it holds the owners' decisions"
            ) from error

    def change(self, change: Callable[[Records], Changed]) -> Changed:
        """Apply a change to the newest records and save them, or save nothing if it raises."""
        self.folder.mkdir(parents=True, exist_ok=True)
        with (self.folder / "records.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            records = self.read()
            result = change(records)
            write_file_atomically(self.records_file, json.dumps(asdict(records), indent=1, ensure_ascii=False) + "\n")
        return result

    def add_run(self, run: dict[str, Any]) -> None:
        append_json_line(self.runs_file, run)

    def sum_cost(self, since: datetime) -> float:
        if not self.runs_file.exists():
            return 0.0
        runs = [json.loads(line) for line in self.runs_file.read_text(encoding="utf-8").splitlines()]
        return round(sum(run["cost_usd"] for run in runs if datetime.fromisoformat(run["at"]) >= since), 4)


def record_decision(folder: RecordsFolder, ids: list[str], decision: str, reason: str | None, now: datetime) -> list[str]:
    """Save the owner's decision on each finding, in place of an earlier one; if an ID is unknown, save nothing and return the unknown ones."""
    unknown = [finding_id for finding_id in dict.fromkeys(ids) if finding_id not in {finding.id for finding in folder.read().findings}]
    if unknown:
        return unknown

    def save(records: Records) -> None:
        for finding in records.findings:
            if finding.id in ids:
                finding.decision, finding.decision_reason = decision, reason
                # Whoever decides has the notice, even if its sender couldn't tell.
                finding.sent_at = finding.sent_at or now.isoformat()

    folder.change(save)
    return []


def count_decisions(folder: RecordsFolder, decisions: tuple[str, ...], days: int, now: datetime) -> dict[str, Any]:
    since = now - timedelta(days=days)
    sent = [finding.decision for finding in folder.read().findings if finding.sent_at and datetime.fromisoformat(finding.sent_at) >= since]
    return {**{decision: sent.count(decision) for decision in decisions}, "undecided": sent.count(None), "cost_usd": folder.sum_cost(since)}


if __name__ == "__main__":
    print("tool_message_cold_read: run it as: uv run python -m nn.pinfo.prose_review.tool_message_cold_read", file=sys.stderr)
    sys.exit(2)
