"""Read cut_names.json, the list of what was cut from NN's programs, so that recurrence_patterns notices when somebody still calls it.

Whoever cuts something adds an object for each name:
  kind      option, command (of a program with several), module (a whole program or a Python file) or MCP_tool
  name      as a caller writes it: --min-col, edit-insert, nn.SUBSYSTEM.TOOL or gdocs_comment
  program   for an option or a command, the program as its own error messages name it: nn-gdocs, or python -m nn.SUBSYSTEM.TOOL.
            For an MCP tool, its server. "" for a module
  cut       when the pull request was merged, or, in that same pull request, when the object is added (ISO 8601, UTC)
  report    the pull request
  owner     the agent who decides whether it comes back

A cut shows only as an error about an unknown name. Behavior that is lost without an error needs a test.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, fields
from datetime import UTC, datetime, timedelta
from pathlib import Path

from nn.common.json_file__common import read_JSON_file

CUT_NAMES_FILE = Path(__file__).with_name("cut_names.json")
WATCH_TIME = timedelta(days=60)
# What a caller is told, in recurrence_patterns' form of a text, in which a line break is a backslash and an n between two spaces.
# An option stands on the same line as its error, and before the next error, because a log can hold the errors of several programs on one line.
ERROR_PATTERNS = {
    "option": r"(?<![\w-]){program}: error: unrecognized arguments: (?:(?:(?! \\n |: error: ).)* )?{name}(?![\w-])",
    "command": r"(?<![\w-]){program}: error: argument [^\\:]+: invalid choice: '{name}'",
    "module": r"No module named ['\"]?{name}(?!\w)|cannot import name '{last_part}' from '{parent}'",
    "MCP_tool": r"No such tool available: mcp__\w[\w-]*__{name}(?![\w-])",
}


@dataclass(frozen=True)
class CutName:
    kind: str
    name: str
    program: str
    cut: datetime
    report: str
    owner: str

    @property
    def id(self) -> str:
        """One word, for the command line: cut:nn-gdocs:--min-col."""
        return ":".join(["cut", *self.program.split()[-1:], self.name])

    def build_error_pattern(self) -> re.Pattern[str]:
        parent, _, last_part = self.name.rpartition(".")
        parts = {"program": self.program, "name": self.name, "parent": parent, "last_part": last_part}
        return re.compile(ERROR_PATTERNS[self.kind].format(**{key: re.escape(part) for key, part in parts.items()}))


def read_cut_names(path: Path) -> list[CutName]:
    cuts = []
    for number, item in enumerate(read_JSON_file(path, list, "correct it"), start=1):
        try:
            values = {field.name: item[field.name] for field in fields(CutName)}
            if not all(isinstance(value, str) for value in values.values()):
                raise TypeError("every value must be text")
            if values["kind"] not in ERROR_PATTERNS:
                raise ValueError(f"kind must be one of {sorted(ERROR_PATTERNS)}, got {values['kind']}")
            if not values["name"] or (values["kind"] != "module" and not values["program"]):
                raise ValueError("name must not be empty, and program only for a module")
            when = datetime.fromisoformat(values["cut"])
            cuts.append(CutName(**{**values, "cut": when if when.tzinfo else when.replace(tzinfo=UTC)}))
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"{path}, object {number}: {type(error).__name__}: {error}") from error
    if len({cut.id for cut in cuts}) != len(cuts):
        raise ValueError(f"{path}: the same name was cut twice; keep the newer one")
    return cuts


if __name__ == "__main__":
    print("cut_names: Run the package instead: uv run python -m nn.operations.maintenance.recurrence_patterns", file=sys.stderr)
    sys.exit(2)
