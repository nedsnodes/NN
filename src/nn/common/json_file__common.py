"""How NN programs add a record to a log of JSON lines, read such a log, and read a JSON file that they or a person wrote."""

from __future__ import annotations

import fcntl
import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any


def append_json_line(path: Path, record: Mapping[str, Any]) -> None:
    """Add record to the file as one line of its own, also while other programs add theirs."""
    # json's own ASCII escapes: they can hold any text, also a file name that isn't UTF-8, and no character that splitlines takes for a line's end.
    line = (json.dumps(record) + "\n").encode("ascii")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lines:
        fcntl.flock(lines, fcntl.LOCK_EX)  # else the last line can be one that another program is still writing; closing the file frees it
        if lines.seek(0, os.SEEK_END):
            lines.seek(-1, os.SEEK_END)
            if lines.read(1) != b"\n":  # as after an edit that left out the last newline: keep the record off that line
                line = b"\n" + line
        lines.write(line)


def read_JSON_lines(path: Path) -> list[dict[str, Any]]:
    """The records of a log of JSON lines, none if there is no file. A damaged line raises ValueError, which names it."""
    records = []
    for number, line in enumerate(path.read_text(encoding="utf-8").split("\n") if path.exists() else [], start=1):
        if line:
            try:
                records.append(json.loads(line))
            except ValueError as error:
                raise ValueError(f"{path}, line {number}, isn't JSON ({error}); correct or delete that line") from error
    return records


def read_JSON_file(path: Path, shape: type[list | dict], what_to_do: str) -> Any:
    """What the file holds, which must be a list or a dict, as shape says; what_to_do ends the error message for a file that is broken."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise ValueError(f"{path} is not valid JSON ({error}); {what_to_do}") from error
    if not isinstance(data, shape):
        raise TypeError(f"{path} is not a JSON {'list' if shape is list else 'object'}; {what_to_do}")
    return data
