"""Count an agent's reads in a row of the same tab of a doc that find problems, in a log with one line for each read.

run_cold_read calls add_cold_read_round after a read that counts, and names the root-cause skill in its output when the round is
ROOT_CAUSE_ROUND. An agent's reads are spread over its sessions, so only a log can count them. prose_review__contract, section 1, Rounds, has the rule.
"""

from __future__ import annotations

import hashlib
import json
import sys
from dataclasses import asdict, dataclass, fields
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROUNDS_LOG_NAME = "cold_read_rounds.jsonl"
ROOT_CAUSE_ROUND = 3
ROOT_CAUSE_POINTER = (
    "This is at least your third read in a row of this doc that found problems. Before you change it or suggest changes, "
    "load the root-cause skill and ask whether one cause lies behind the findings of these reads."
)
LONGEST_PAUSE = timedelta(hours=24)  # a longer time between two reads starts the count again


@dataclass(frozen=True)
class ColdReadRound:
    """One line of the log."""

    at: str
    agent: str
    session_id: str
    doc_id: str
    tab_id: str | None
    title: str
    revision_id: str | None
    text_sha256: str
    round: int
    root_cause_named: bool


def parse_time(at: str) -> datetime:
    time = datetime.fromisoformat(at)
    return time if time.tzinfo else time.replace(tzinfo=UTC)


def parse_round_line(line: str) -> ColdReadRound | None:
    """The line's read, or None if the line isn't a JSON object with the fields of a ColdReadRound."""
    try:
        data = json.loads(line)
        read = ColdReadRound(**{field.name: data[field.name] for field in fields(ColdReadRound)})
        parse_time(read.at)
    except (ValueError, TypeError, KeyError):
        return None
    return read if isinstance(read.round, int) else None


def find_last_round(log_file: Path, *, agent: str, doc_id: str, tab_id: str | None) -> ColdReadRound | None:
    """The agent's last logged read of this tab, or None if there is none."""
    try:
        lines = log_file.read_text(encoding="utf-8", errors="replace").split("\n")
    except FileNotFoundError:
        return None
    reads = (parse_round_line(line) for line in reversed(lines))
    return next((read for read in reads if read and (read.agent, read.doc_id, read.tab_id) == (agent, doc_id, tab_id)), None)


def next_round(last: ColdReadRound | None, *, at: str, text_sha256: str) -> int:
    """The round of a read that found problems, after the agent's last read of the same tab."""
    if last is None or last.round == 0 or parse_time(at) - parse_time(last.at) > LONGEST_PAUSE:
        return 1
    if last.text_sha256 == text_sha256:
        return last.round
    return 1 if last.round == ROOT_CAUSE_ROUND else last.round + 1


def add_cold_read_round(
    log_file: Path, *, agent: str, session_id: str, doc_id: str, tab_id: str | None, title: str, revision_id: str | None, text: str, found_problems: bool
) -> ColdReadRound:
    """Add this read to the log and return its line. OSError if the log can't be read or written."""
    at = datetime.now(UTC).isoformat(timespec="seconds")
    text_sha256 = hashlib.sha256(text.encode("utf-8")).hexdigest()
    round_number = next_round(find_last_round(log_file, agent=agent, doc_id=doc_id, tab_id=tab_id), at=at, text_sha256=text_sha256) if found_problems else 0
    read = ColdReadRound(
        at=at,
        agent=agent,
        session_id=session_id,
        doc_id=doc_id,
        tab_id=tab_id,
        title=title,
        revision_id=revision_id,
        text_sha256=text_sha256,
        round=round_number,
        root_cause_named=round_number == ROOT_CAUSE_ROUND,
    )
    with log_file.open("a", encoding="utf-8") as log:
        log.write(json.dumps(asdict(read)) + "\n")
    return read


if __name__ == "__main__":
    print("cold_read_rounds: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.cold_read.run_cold_read", file=sys.stderr)
    sys.exit(2)
