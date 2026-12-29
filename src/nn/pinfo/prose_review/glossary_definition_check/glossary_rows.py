"""The rows of NN_glossary: read them from the doc's text."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass

from nn.pinfo.docs_system.citation_check.quote_match import show_links_as_text

_DOC_LINK_RE = re.compile(r"\[\[([^\[\]]+)\]\]")  # [[NAME]]
_ROW_RE = re.compile(r"\|(.*?)\|(.*)\|")
_NOT_TERMS = ("Term", "**Term**", "---")  # the export in Git has the first row in bold


@dataclass(frozen=True)
class GlossaryRow:
    names: tuple[str, ...]
    meaning: str


def parse_glossary_rows(text: str) -> list[GlossaryRow]:
    """Every term's row, in the doc's order, with only the words of each link. The text holds no suggestion markers. A row without names is left out."""
    return [row for line in show_link_words(text).split("\n") if (row := parse_glossary_row(line)) and row.names]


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
