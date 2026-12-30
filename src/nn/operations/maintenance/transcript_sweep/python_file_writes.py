"""Find Python code in a shell command that writes a certain file, even when one line names the file and a later one writes it."""

from __future__ import annotations

import re
import sys

_ARGUMENT = r"(?:[^(),\n]|\((?:[^()\n]|\((?:[^()\n]|\([^()\n]*\))*\))*\))*"  # with calls inside it, up to three deep
_WRITE_MODE = r"(?:mode\s*=\s*)?[\"'][wa][bt+]*[\"']"
# Each has one group: the text that names the file written. (?<!...) lets a match begin only where such a text does, or after a bracket, for a second write in the same statement: tried at every letter, a long line takes seconds.
_WRITES = (
    re.compile(rf"\bopen\(({_ARGUMENT}),\s*{_WRITE_MODE}"),
    re.compile(rf"(?<![^;=\n)])([^;=\n]*)\.open\(\s*{_WRITE_MODE}"),
    re.compile(r"(?<![^;=\n)])([^;=\n]*)\.write_text\("),
    re.compile(rf"\bjson\.dump\({_ARGUMENT},({_ARGUMENT})"),
)
# NAME = VALUE, in Python or the shell, for NAME in VALUE, and open(VALUE) as NAME.
_NAMED = re.compile(r"(?:^|[;\s(])(\w+)\s*(?:=(?!=)|\sin\s)([^;\n]*)")
_PYTHON_RUN = re.compile(r"\bpython[\d.]*\s")


def writes_file_in_python(code: str, file: re.Pattern[str]) -> bool:
    """Whether a line of the code has a Python write and names the file, or writes to a name that an earlier line gave it."""
    names: set[str] = set()

    def names_file(text: str) -> bool:
        return bool(file.search(text)) or any(word in names for word in re.findall(r"\w+", text))

    for line in code.splitlines():
        targets = [match.group(1) for pattern in _WRITES for match in pattern.finditer(line)]
        if targets and (file.search(line) or any(names_file(target) for target in targets)):
            return True
        if _PYTHON_RUN.search(line) and names_file(line):
            names.add("argv")
        for match in _NAMED.finditer(line):
            (names.add if names_file(match.group(2)) else names.discard)(match.group(1))
    return False


if __name__ == "__main__":
    sys.stderr.write("transcript_sweep: Run the package instead: uv run python -m nn.operations.maintenance.transcript_sweep\n")
    sys.exit(2)
