"""When failed_calls_digest last counted the failed calls and last searched for signs, by its run log."""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from nn.common.json_file__common import read_JSON_lines
from nn.operations.maintenance.recurrence_patterns.cut_names import CUT_NAMES_FILE
from nn.operations.maintenance.recurrence_patterns.recurrence_patterns import SIGNS_FILE
from nn.tools.unusual_events.unusual_events__common import UnusualEventPaths

EARLY_START = timedelta(minutes=5)  # the timer's starts aren't exactly an hour apart, and one that comes a little early shouldn't lose the hour
COUNT_WAIT = timedelta(days=7)
SIGNS_WAIT = timedelta(days=1)


@dataclass
class DigestPaths:
    home: Path = field(default_factory=Path.home)
    signs_file: Path = SIGNS_FILE
    cut_names_file: Path = CUT_NAMES_FILE
    merge_gate_events_folder: Path = UnusualEventPaths.merge_gate_folder

    @property
    def state_folder(self) -> Path:
        return self.home / ".local" / "state" / "nn-agents" / "maintenance_manager"

    @property
    def runs_log(self) -> Path:
        return self.state_folder / "failed-calls-digest.jsonl"

    @property
    def known_file(self) -> Path:
        return self.state_folder / "failed-calls-known.json"

    @property
    def unsent_file(self) -> Path:
        """The message that maintenance_manager didn't get, for the next run to send: that run won't find the same again."""
        return self.state_folder / "failed-calls-digest-unsent.md"


class DigestPace:
    """What the log of runs says, as it was when this object was made."""

    def __init__(self, paths: DigestPaths) -> None:
        self.runs = read_JSON_lines(paths.runs_log)

    def find_last_count(self) -> datetime | None:
        """The last run that read the failed calls. One that only searched for signs has no window."""
        return self._find_last_time("window")

    def find_last_signs_search(self) -> datetime | None:
        return self._find_last_time("sign_hits")

    def find_last_mistakes(self) -> dict[str, Any] | None:
        """The last run that counted each mistake, or None before the first one."""
        return next((run for run in reversed(self.runs) if run.get("mistakes") is not None), None)

    def _find_last_time(self, field_name: str) -> datetime | None:
        return next((datetime.fromisoformat(run["time"]) for run in reversed(self.runs) if run.get(field_name) is not None), None)


def is_over(end: datetime, now: datetime) -> bool:
    """Whether a wait is over, or so nearly that the next start would come too late."""
    return now >= end - EARLY_START


if __name__ == "__main__":
    print("failed_calls_digest: Run the package instead: uv run python -m nn.operations.maintenance.failed_calls_digest", file=sys.stderr)
    sys.exit(2)
