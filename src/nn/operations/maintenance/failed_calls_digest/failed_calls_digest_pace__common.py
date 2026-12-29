"""When failed_calls_digest searches next: once the wait since its last round is over.

A round is a run that asked the model. The rounds are in a record of their own (reviewed_items__common).
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from nn.common.reviewed_items__common import ReviewedItems
from nn.operations.maintenance.recurrence_patterns.recurrence_patterns import SIGNS_FILE
from nn.tools.unusual_events.unusual_events__common import UnusualEventPaths

SHORTEST_WAIT = timedelta(hours=1)  # as often as the timer starts it
FIRST_WAIT = timedelta(hours=1)
EARLY_START = timedelta(minutes=5)  # the timer's starts aren't exactly an hour apart, and one that comes a little early shouldn't lose the hour
SIGNS_WAIT = timedelta(days=1)  # the search for signs has a pace of its own, because it asks no model


@dataclass
class DigestPaths:
    home: Path = field(default_factory=Path.home)
    signs_file: Path = SIGNS_FILE
    merge_gate_events_folder: Path = UnusualEventPaths.merge_gate_folder

    @property
    def state_folder(self) -> Path:
        return self.home / ".local" / "state" / "nn-agents" / "maintenance_manager"

    @property
    def runs_log(self) -> Path:
        return self.state_folder / "failed-calls-digest.jsonl"

    @property
    def rounds_file(self) -> Path:
        return self.state_folder / "failed-calls-digest-rounds.jsonl"

    @property
    def known_file(self) -> Path:
        return self.state_folder / "failed-calls-known.json"

    @property
    def unsent_file(self) -> Path:
        """The message that maintenance_manager didn't get, for the next run to send: that run won't find its repeats again."""
        return self.state_folder / "failed-calls-digest-unsent.md"

    @property
    def pack_dir(self) -> Path:
        return self.home / ".local" / "state" / "nn-agents" / "mini-agent-packs"


def read_runs_log(path: Path) -> list[dict[str, Any]]:
    runs = []
    for number, line in enumerate(path.read_text(encoding="utf-8").split("\n") if path.exists() else [], start=1):
        if line:
            try:
                runs.append(json.loads(line))
            except ValueError as error:
                raise ValueError(f"{path}, line {number}, isn't JSON ({error}); correct or delete that line") from error
    return runs


class DigestPace:
    """What the log of runs and the record of rounds say, as they were when this object was made."""

    def __init__(self, paths: DigestPaths) -> None:
        self.runs = read_runs_log(paths.runs_log)
        self.rounds = ReviewedItems(paths.rounds_file)

    def find_last_search(self) -> datetime | None:
        """The last run that read the failed calls. One that only searched for signs has no window."""
        return self._find_last_time("window")

    def find_last_signs_search(self) -> datetime | None:
        return self._find_last_time("sign_hits")

    def _find_last_time(self, field_name: str) -> datetime | None:
        return next((datetime.fromisoformat(run["time"]) for run in reversed(self.runs) if run.get(field_name) is not None), None)

    def find_last_round(self) -> datetime | None:
        return max((past.ended_at for past in self.rounds.rounds.values()), default=None)

    def find_wait_end(self) -> datetime | None:
        """None before the first round, which means now."""
        return self.rounds.find_next_round_time(shortest_wait=SHORTEST_WAIT, first_wait=FIRST_WAIT)


def is_over(end: datetime | None, now: datetime) -> bool:
    """Whether a wait is over, or so nearly that the next start would come too late."""
    return end is None or now >= end - EARLY_START


if __name__ == "__main__":
    print("failed_calls_digest: Run the package instead: uv run python -m nn.operations.maintenance.failed_calls_digest", file=sys.stderr)
    sys.exit(2)
