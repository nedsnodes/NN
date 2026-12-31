"""The record that makes a rename undoable: what each step replaces is written down before the step is made.

One JSON object a line: a step with its number and kind, then {"done": NUMBER} once it is made, and {"undone": NUMBER} once it is taken back.
A step can be done more than once: what a later line says about it replaces what an earlier one said.
A last line without its line break was cut off while it was written, as by a full disk. It counts as not written, and the next line takes its place.
Nothing stops two runs at once with one journal, because no such runs are known: their steps would get the same numbers.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path
from typing import Any


class Journal:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self.steps: dict[int, dict[str, Any]] = {}
        self.entries = 0  # it grows with whatever is written
        whole_lines, line_break, _ = (path.read_bytes() if path.exists() else b"").rpartition(b"\n")
        self._size = len(whole_lines + line_break)  # in bytes, without a line that was cut off
        for line in whole_lines.split(b"\n") if line_break else ():
            self._take_in(json.loads(line))

    def _take_in(self, entry: dict[str, Any]) -> None:
        self.entries += 1
        if "step" in entry:
            self.steps[entry["step"]] = {**entry, "state": "started"}
        elif "done" in entry:
            self.steps[entry["done"]].update(entry.get("result") or {}, state="done")
        else:
            self.steps[entry["undone"]]["state"] = "undone"

    def _write(self, entry: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(entry).encode("ascii") + b"\n"  # as escapes, because a path can hold bytes that aren't UTF-8
        with os.fdopen(os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "ab") as file:
            os.fchmod(file.fileno(), 0o600)  # the file may be there already, and it holds whole docs and settings
            os.ftruncate(file.fileno(), self._size)
            file.write(line)
            file.flush()
            os.fsync(file.fileno())
        self._size += len(line)
        self._take_in(entry)

    def start(self, kind: str, **what: Any) -> int:
        """Write down a step before it is made; return its number."""
        with self._lock:
            number = len(self.steps) + 1
            self._write({"step": number, "kind": kind, **what})
            return number

    def done(self, number: int, **result: Any) -> None:
        with self._lock:
            self._write({"done": number, "result": result})

    def undone(self, number: int) -> None:
        with self._lock:
            self._write({"undone": number})

    def to_undo(self) -> list[dict[str, Any]]:
        """The steps that may stand, the last one first. A step that was only started may stand too."""
        return [step for _, step in sorted(self.steps.items(), reverse=True) if step["state"] != "undone"]


if __name__ == "__main__":
    sys.stderr.write("Run the tool instead: uv run python -m nn.tools.meta_tools.rename_or_move_everywhere --help\n")
    sys.exit(2)
