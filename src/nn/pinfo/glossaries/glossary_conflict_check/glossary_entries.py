"""The entries of one or more glossaries, each with the glossary and the section that it stands in."""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass

from nn.pinfo.prose_review.glossary_definition_check.glossary_rows import parse_glossary_row, show_link_words

_TABLE_RULE = re.compile(r"\|[ \t]*:?-{3}")
_TERM_HEADER = re.compile(r"\|[ \t*]*Term[ \t*]*\|")


@dataclass(frozen=True)
class GlossaryEntry:
    number: int  # its place among all entries, from 1
    glossary: str
    section: str
    names: tuple[str, ...]
    meaning: str

    @property
    def place(self) -> str:
        return f"{self.glossary}, {self.section}" if self.section else self.glossary


def read_entries(glossaries: Iterable[tuple[str, str]]) -> list[GlossaryEntry]:
    """glossaries: the name and the text of each, without suggestion markers. A row without names is left out, and so is a table whose first column isn't Term."""
    entries: list[GlossaryEntry] = []
    for glossary, text in glossaries:
        section, is_term_table = "", True
        lines = show_link_words(text).split("\n")
        for line, next_line in zip(lines, [*lines[1:], ""], strict=True):
            if _TABLE_RULE.match(next_line):  # so this line is the table's header
                is_term_table = _TERM_HEADER.match(line) is not None
                continue
            if line.startswith("#") and (heading := line.lstrip("#")).startswith(" "):
                section = heading.strip().replace(r"\_", "_")  # as in the export in Git
            elif is_term_table and (row := parse_glossary_row(line)) and row.names:
                entries.append(GlossaryEntry(len(entries) + 1, glossary, section, row.names, row.meaning.replace("\x0b", " ")))
    return entries


if __name__ == "__main__":
    print("glossary_conflict_check: run it as: uv run --project ~/NN python -m nn.pinfo.glossaries.glossary_conflict_check", file=sys.stderr)
    sys.exit(2)
