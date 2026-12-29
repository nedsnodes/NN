"""The log of unusual events (log_unusual_event in program_run_log__common), read for unusual_events_read and unusual_events_report."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import cache
from pathlib import Path, PurePosixPath
from typing import Any

from nn.common.page_owner_find__common import find_owner
from nn.common.program_run_log__common import EVENTS_FOLDER

DEFAULT_OWNER = "maintenance_manager"
CODE_FOLDER = "src/nn"
CHECKED_FIELDS = ("time", "id", "file", "kind", "owner")


@dataclass(frozen=True)
class UnusualEventPaths:
    home: Path = field(default_factory=Path.home)
    merge_gate_folder: Path = Path("/var/lib/nn-merge-gate/unusual_events")  # the programs of the merge gate run as another user

    @property
    def home_folder(self) -> Path:
        return self.home / EVENTS_FOLDER

    @property
    def checkout(self) -> Path:
        return self.home / "NN"


@dataclass(frozen=True)
class UnusualEvent:
    when: datetime
    fields: dict[str, Any]


def _parse_event(line: bytes) -> UnusualEvent | None:
    try:
        fields = json.loads(line)
        if not isinstance(fields, dict) or not all(isinstance(fields.get(name), str) for name in CHECKED_FIELDS):
            return None
        when = datetime.fromisoformat(fields["time"])
    except ValueError:
        return None
    return UnusualEvent(when, fields) if when.tzinfo else None


def read_events(folder: Path, start: datetime, end: datetime) -> tuple[list[UnusualEvent], int]:
    """The events from start to end, oldest first, and how many lines of the files that it read aren't events. A missing folder has none."""
    try:
        names = sorted(os.listdir(folder))
    except FileNotFoundError:
        return [], 0
    first_day = start.astimezone(UTC).date().isoformat()  # each file is named for its UTC day
    events: list[UnusualEvent] = []
    unreadable = 0
    for name in names:
        if not name.endswith(".jsonl") or name < first_day:
            continue
        for line in (folder / name).read_bytes().splitlines():
            if (event := _parse_event(line)) is None:
                unreadable += 1
            elif start <= event.when <= end:
                events.append(event)
    return sorted(events, key=lambda event: event.when), unreadable


def make_owner_finder(checkout: Path) -> Callable[[UnusualEvent], str]:
    """A function that gives an event's owner. It reads the pages of each file only once."""

    @cache
    def find_file_owner(file: str) -> str:
        folders = [folder for folder in PurePosixPath(file).parents if folder.is_relative_to(CODE_FOLDER)]
        pages = [str(page.relative_to(checkout)) for folder in folders for page in (checkout / folder).glob("*__AA.md")]
        return find_owner(file, pages, lambda page: (checkout / page).read_text(encoding="utf-8")) or DEFAULT_OWNER

    return lambda event: event.fields["owner"] or find_file_owner(event.fields["file"])
