"""The rows of a glossary: read them from the doc's text."""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass

from nn.pinfo.docs_system.citation_check.quote_match import show_links_as_text

_DOC_LINK_RE = re.compile(r"\[\[([^\[\]]+)\]\]")  # [[NAME]]
_ROW_RE = re.compile(r"\|(.*?)\|(.*)\|")
_TABLE_RULE_RE = re.compile(r"\|[ \t]*:?-{3}")
_TERM_HEADER_RE = re.compile(r"\|[ \t*]*Term[ \t*]*\|")
_NOT_TERMS = ("Term", "**Term**", "---")  # the export in Git has the first row in bold


@dataclass(frozen=True)
class GlossaryRow:
    names: tuple[str, ...]
    meaning: str


def parse_glossary_rows(text: str) -> list[GlossaryRow]:
    """Every term's row, as list_section_rows gives them, without the sections."""
    return [row for _, row in list_section_rows(text)]


def list_section_rows(text: str) -> Iterator[tuple[str, GlossaryRow]]:
    """Every term's row with the heading above it, in the doc's order and with only the words of each link. The text holds no suggestion markers.

    A row without names is left out, and so is a table whose first column isn't Term.
    """
    section, is_term_table = "", True
    lines = show_link_words(text).split("\n")
    for line, next_line in zip(lines, [*lines[1:], ""], strict=True):
        if _TABLE_RULE_RE.match(next_line):  # so this line is the table's header
            is_term_table = _TERM_HEADER_RE.match(line) is not None
        elif line.startswith("#") and (heading := line.lstrip("#")).startswith(" "):
            section = heading.strip().replace(r"\_", "_")  # as in the export in Git
        elif is_term_table and (row := parse_glossary_row(line)) and row.names:
            yield section, row


def parse_glossary_row(line: str) -> GlossaryRow | None:
    """The row in this line, without names if its first cell is empty; None if the line is no term's row."""
    match = _ROW_RE.fullmatch(line.strip())
    if match is None or (names := match[1].strip()) in _NOT_TERMS:
        return None
    return GlossaryRow(split_names(names.replace("`", "").replace(r"\_", "_")), match[2].strip())  # the export in Git has names in backticks


def show_link_words(text: str) -> str:
    return show_links_as_text(_DOC_LINK_RE.sub(r"\1", text))


def split_names(names: str) -> tuple[str, ...]:
    """The names between commas, or on lines of their own in a cell: nn-gdocs read gives a line break in a cell as \\x0b."""
    return tuple(name for part in re.split(r"[,\x0b]", names) if (name := part.strip()))


if __name__ == "__main__":
    print("glossary_definition_check: run it as: uv run --project ~/NN python -m nn.pinfo.prose_review.glossary_definition_check", file=sys.stderr)
    sys.exit(2)
