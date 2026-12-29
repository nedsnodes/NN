"""The entries of one or more glossaries, each with the glossary and the section that it stands in."""

from __future__ import annotations

import sys
from collections.abc import Iterable
from dataclasses import dataclass

from nn.pinfo.prose_review.glossary_definition_check.glossary_rows import list_section_rows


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
    """glossaries: the name and the text of each, without suggestion markers."""
    rows = ((glossary, section, row) for glossary, text in glossaries for section, row in list_section_rows(text))
    return [GlossaryEntry(number, glossary, section, row.names, row.meaning.replace("\x0b", " ")) for number, (glossary, section, row) in enumerate(rows, 1)]


if __name__ == "__main__":
    print("glossary_conflict_check: run it as: uv run --project ~/NN python -m nn.pinfo.glossaries.glossary_conflict_check", file=sys.stderr)
    sys.exit(2)
