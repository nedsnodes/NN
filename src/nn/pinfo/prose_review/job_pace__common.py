"""When a job that a timer starts every few hours makes its next round of cold reads, and how often it reports a failure that lasts.

tool_message_cold_read and changed_docs_cold_read use it. A round is a run that read something. After a round that found nothing worth
fixing, the job waits twice as long before the next one, and after a find half as long (maintenance__AA, section 6). ReviewedItems keeps
the rounds with their results in rounds.jsonl and works out the wait. pace.json, beside it, holds what ReviewedItems has no place for:
whether a round left something unread, which lets the next one start after SHORTEST_WAIT, and when a failure was last reported.

A round's result can change when an owner decides. So the job works out the results of all rounds again each time, from its own records,
while it holds the lock on them, with a JobPace made under that lock.
"""

from __future__ import annotations

import json
import sys
import uuid
from collections.abc import Collection
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.json_file__common import read_JSON_file
from nn.common.reviewed_items__common import ReviewedItems

SHORTEST_WAIT = timedelta(hours=20)  # also the first wait
REPORT_AGAIN_AFTER = timedelta(hours=24)


@dataclass
class RunningRound:
    """What a run notes for its round while it goes."""

    id: str
    was_early: bool  # it began before the wait was over, as a run by hand can
    has_read: bool = False  # whether a model answered, also if that read failed: only then the run is a round
    left_rest: bool = True  # a read failed, or a limit left something out. True until the run knows better, so also if an error ends it


@dataclass(frozen=True)
class EndedRound:
    ended_at: str
    was_early: bool
    left_rest: bool


def start_round(now: datetime, *, was_early: bool) -> RunningRound:
    return RunningRound(f"{now.astimezone(UTC):%Y-%m-%dT%H%M%SZ}_{uuid.uuid4().hex[:6]}", was_early)


class JobPace:
    """What the two files in the job's folder say, as they were when this object was made, with what this object changed since."""

    def __init__(self, folder: Path) -> None:
        self.record = ReviewedItems(folder / "rounds.jsonl")
        self.file = folder / "pace.json"
        what_to_do = "correct it, or delete it: then the results of earlier rounds stay as they are, and a failure that lasts is reported once more"
        saved = read_JSON_file(self.file, dict, what_to_do) if self.file.exists() else {"rounds": {}, "reported_at": {}}
        self.rounds = {round_id: EndedRound(**ended) for round_id, ended in saved["rounds"].items()}
        self.reported_at: dict[str, str] = saved["reported_at"]  # by failure, such as a doc's ID

    def find_next_round_time(self) -> datetime | None:
        """When the wait since the last round is over, or None before the first round. After a round that left something unread, that is after SHORTEST_WAIT."""
        end = self.record.find_next_round_time(shortest_wait=SHORTEST_WAIT, first_wait=SHORTEST_WAIT)
        if end is None:
            return None
        last_id, last = max(reversed(self.record.rounds.items()), key=lambda item: item[1].ended_at)
        if last_id in self.rounds and self.rounds[last_id].left_rest:
            end = min(end, last.ended_at + SHORTEST_WAIT)
        return end.astimezone(UTC)

    def is_wait_over(self, now: datetime) -> bool:
        end = self.find_next_round_time()
        return end is None or now >= end

    def show_next_round_time(self) -> str | None:
        end = self.find_next_round_time()
        return end.isoformat() if end else None

    def end_round(self, running: RunningRound, now: datetime) -> None:
        """Keep what write_results needs to know of this round. Only write_results makes it count."""
        self.rounds[running.id] = EndedRound(now.isoformat(), running.was_early, running.left_rest)
        self._save()

    def write_results(self, *, found: Collection[str | None], undecided: Collection[str | None], now: datetime) -> None:
        """Write down each round's result where it is new. found: the rounds in which an owner found something worth fixing. undecided: those of
        which an owner has yet to say so."""
        for round_id, ended in self.rounds.items():
            result = "found" if round_id in found else "open" if round_id in undecided else "cut_off" if ended.left_rest or ended.was_early else "empty"
            written = self.record.rounds.get(round_id)
            if written is None or written.result != result:
                self.record.set_round_result(round_id, result, now if written else datetime.fromisoformat(ended.ended_at))

    def choose_failures_to_report(self, failing: Collection[str], now: datetime, *, once_a_day: bool, save: bool) -> set[str]:
        """Those of the failures that a run must report as an error now. The others are only warnings. Any that isn't there any more starts anew.
        once_a_day: whether the timer started the run. Only then a failure that was reported in the last REPORT_AGAIN_AFTER is left out, and only
        such reports are kept."""
        before = self.reported_at
        due = {failure for failure in failing if failure not in before or now - datetime.fromisoformat(before[failure]) >= REPORT_AGAIN_AFTER}
        self.reported_at = {failure: at for failure, at in before.items() if failure in failing} | (dict.fromkeys(due, now.isoformat()) if once_a_day else {})
        if save and self.reported_at != before:
            self._save()
        return due if once_a_day else set(failing)

    def _save(self) -> None:
        saved = {"rounds": {round_id: asdict(ended) for round_id, ended in self.rounds.items()}, "reported_at": self.reported_at}
        write_file_atomically(self.file, json.dumps(saved, indent=1) + "\n", 0o600)


if __name__ == "__main__":
    print("job_pace__common isn't a command: the prose review jobs import it", file=sys.stderr)
    sys.exit(2)
