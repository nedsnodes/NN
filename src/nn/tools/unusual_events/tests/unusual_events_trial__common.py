"""A trial home folder with unusual events and __AA pages, for the tests of unusual_events_read and of the report."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.tools.unusual_events.unusual_events__common import UnusualEventPaths

Json = dict[str, Any]

NOW = datetime(2027, 3, 10, 12, tzinfo=UTC)


class EventTrial:
    """The home folder and the folder of the merge gate. An event has the owner red_manager unless a test gives another one, or an empty one."""

    def __init__(self, folder: Path) -> None:
        self.home, self.gate_log = folder / "home", folder / "merge_gate/unusual_events"
        self.log = self.home / ".local/state/NN_logs/tools/unusual_events"
        self.checkout = self.home / "NN"
        self.paths = UnusualEventPaths(home=self.home, merge_gate_folder=self.gate_log)

    def write(self, *lines: str, ago: timedelta = timedelta(), gate: bool = False) -> Path:
        """Add the lines to the file of the day that was so long before NOW."""
        file = (self.gate_log if gate else self.log) / f"{NOW - ago:%Y-%m-%d}.jsonl"
        file.parent.mkdir(parents=True, exist_ok=True)
        with file.open("a") as log:
            log.writelines(f"{line}\n" for line in lines)
        return file

    def event(self, ago: timedelta, **fields: Any) -> Json:
        """An event with all the fields of its line, in their order."""
        ordinary = {
            "time": f"{NOW - ago:%Y-%m-%dT%H:%M:%SZ}",
            "agent": "",
            "session": "",
            "run": "",
            "program": "",
            "kind": "warning",
            "owner": "red_manager",
            "id": "0a" * 16,
            "message": "The car is late",
            "values": {},
            "texts": {},
            "error": "",
            "error_at": "",
            "checkout": str(self.checkout),
            "file": "src/nn/red/car.py",
            "function": "start",
            "line": 10,
        }
        assert fields.keys() <= ordinary.keys()
        return ordinary | fields

    def add(self, ago: timedelta, *, gate: bool = False, **fields: Any) -> Json:
        event = self.event(ago, **fields)
        self.write(json.dumps(event), ago=ago, gate=gate)
        return event

    def damaged_lines(self) -> list[str]:
        """Five lines of today that are no events. The last one is cut off."""
        event = self.event(timedelta())
        return ["no JSON", '["a list"]', json.dumps(event | {"time": "soon"}), json.dumps(event | {"id": 10}), json.dumps(event)[:100]]

    def add_page(self, path: str, first_line: str) -> None:
        page = self.checkout / "src/nn" / path
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(f"{first_line}\n\nParent: [NN\\_\\_AA](../NN__AA.md) · #live\n\n---\n\nWhat this is.\n")
