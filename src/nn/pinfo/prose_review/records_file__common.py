"""How a prose review command keeps its records in one JSON file that several programs change at the same time."""

from __future__ import annotations

import fcntl
import json
import os
import sys
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any

from nn.common.atomic_file_write__common import write_file_atomically


class RecordsFile[Records: Any]:
    def __init__(self, file: Path, lock_file: Path, read: Callable[[], Records]) -> None:
        """read gives what the file holds, a dataclass, or empty records if the file is missing."""
        self.file = file
        self.lock_file = lock_file
        self.read = read
        self.was_changed = False  # whether change has saved anything new

    def change[Changed](self, change: Callable[[Records], Changed]) -> Changed:
        """Apply a change to the newest records and save them, or save nothing if it raises or changes nothing."""
        self.lock_file.parent.mkdir(parents=True, exist_ok=True)
        with os.fdopen(os.open(self.lock_file, os.O_WRONLY | os.O_CREAT, 0o600), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            records = self.read()
            before = asdict(records)
            result = change(records)
            if asdict(records) != before:
                write_file_atomically(self.file, json.dumps(asdict(records), indent=1, ensure_ascii=False) + "\n", mode=0o600)
                self.was_changed = True
        return result


if __name__ == "__main__":
    print("records_file__common isn't a command: the prose review commands import it", file=sys.stderr)
    sys.exit(2)
