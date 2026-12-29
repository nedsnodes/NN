"""What reader_report shares with the programs that ask agents for reports: the week of the trial, and which half a session is in.

A hook and a program that starts agents import this file, so it needs only Python's standard library.
"""

from __future__ import annotations

import hashlib
import json
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path


@dataclass(frozen=True)
class Window:
    """The week of the trial."""

    start: datetime
    end: datetime

    def holds(self, time: datetime) -> bool:
        return self.start <= time < self.end


def read_window(settings_file: Path | str) -> Window | None:
    """The week that the settings file gives, or None if the file is missing or can't be used: then the trial isn't running."""
    try:
        settings = json.loads(Path(settings_file).read_text(encoding="utf-8"))
        window = Window(datetime.fromisoformat(settings["start"]), datetime.fromisoformat(settings["end"]))
    except (OSError, ValueError, TypeError, LookupError, RecursionError):
        return None
    return window if window.start.tzinfo and window.end.tzinfo else None


def half_of_session(session_id: str) -> str:
    return "B" if hashlib.sha256(f"reader_report_trial:{session_id}".encode()).digest()[0] % 2 else "A"


def asks_at_park(session_id: str, settings_file: Path | str) -> bool:
    """Whether the trial is running and this session is asked for reports when it parks. It never raises, whatever the file holds."""
    window = read_window(settings_file)
    return window is not None and window.holds(datetime.now(UTC)) and half_of_session(session_id) == "B"


if __name__ == "__main__":
    print("reader_report: Run the package instead: uv run --project ~/NN python -m nn.pinfo.prose_review.reader_report", file=sys.stderr)
    sys.exit(2)
