"""The record that makes a rename undoable: what each step replaces is written down before the step is made.

One JSON object a line: a step with its number and kind, then {"done": NUMBER} once it is made, and {"undone": NUMBER} once it is taken back.
A step can be done more than once: what a later line says about it replaces what an earlier one said.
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
        self._path = path
        self._lock = threading.Lock()
        self.steps: dict[int, dict[str, Any]] = {}
        self.entries = 0  # it grows with whatever is written
        for line in path.read_text(encoding="utf-8").removesuffix("\n").split("\n") if path.exists() and path.stat().st_size else ():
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
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with os.fdopen(os.open(self._path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a", encoding="utf-8") as file:
            os.fchmod(file.fileno(), 0o600)  # the file may be there already, and it holds whole docs and settings
            file.write(json.dumps(entry, ensure_ascii=False) + "\n")
            file.flush()
            os.fsync(file.fileno())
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
