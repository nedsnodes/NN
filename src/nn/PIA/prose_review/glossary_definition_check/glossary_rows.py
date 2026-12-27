"""The rows of NN_glossary: read them from the doc's text, and find those that a reader of one definition needs."""

from __future__ import annotations

import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass

# What a marker or a link holds: anything, with brackets only in pairs. In it, a link [[NAME]] nests two deep.
_IN_BRACKETS = r"(?:[^\[\]]|\[(?:[^\[\]]|\[[^\[\]]*\])*\])*"
_DELETION_RE = re.compile(rf"\[-SUGGESTED_DEL:{_IN_BRACKETS}\]")
_INSERTION_OR_LINK_RE = re.compile(rf"\[(?:\+SUGGESTED_INS|[+-]SUGGESTED_LINK):({_IN_BRACKETS})\]")
_DOC_LINK_RE = re.compile(r"\[\[([^\[\]]+)\]\]")
_ROW_RE = re.compile(r"\|(.*?)\|(.*)\|")
_NOT_TERMS = ("", "Term", "---")
_GROUP_WORD = r"(?<!\w)(?:ordered_one_of|one_of|any_of)"
_LISTED_MEMBERS_RE = re.compile(rf"{_GROUP_WORD}:([^.]*)")


@dataclass(frozen=True)
class GlossaryRow:
    names: tuple[str, ...]
    meaning: str


def accept_suggestions(text: str) -> str:
    """The text that nn-gdocs read gives, as it will be once every pending suggestion is accepted, with each [[NAME]] as NAME."""
    return _DOC_LINK_RE.sub(r"\1", _INSERTION_OR_LINK_RE.sub(r"\1", _DELETION_RE.sub("", text)))


def read_glossary_rows(text: str) -> list[GlossaryRow]:
    """Every term's row, in the doc's order. A row whose names are deleted by a suggestion has none, and is left out."""
    cells = [(match[1].strip(), match[2].strip()) for line in accept_suggestions(text).split("\n") if (match := _ROW_RE.fullmatch(line.strip()))]
    return [GlossaryRow(split_names(names), meaning) for names, meaning in cells if names not in _NOT_TERMS]


def split_names(names: str) -> tuple[str, ...]:
    return tuple(name for part in names.split(",") if (name := part.strip()))


def find_needed_rows(tested: GlossaryRow, rows: Sequence[GlossaryRow]) -> list[GlossaryRow]:
    """The tested row, the rows that its wording uses, and, for each group that it names or is, the group's row and its members' rows."""
    groups = [tested, *(row for row in rows if _names_as_group(tested.meaning, row))]
    return [row for row in rows if row in groups or _uses(tested.meaning, row) or any(_is_member(row, group) for group in groups)]


def _uses(text: str, row: GlossaryRow) -> bool:
    return any(_name_re(name).search(text) for name in row.names)


def _name_re(name: str) -> re.Pattern[str]:
    """The name with spaces for its inner underscores too, or with an s at its end, but never as a part of a longer name."""
    sign = re.match(r"[#$]|__|", name)[0]
    words = re.escape(name.removeprefix(sign)).replace("_", "[_ ]")
    return re.compile(rf"(?<![\w#$]){re.escape(sign)}{words}s?(?!\w)")


def _names_as_group(text: str, row: GlossaryRow) -> bool:
    names = "|".join(re.escape(name) for name in row.names)
    return re.search(rf"{_GROUP_WORD} (?:{names})(?!\w)", _drop_code_marks(text)) is not None


def _is_member(row: GlossaryRow, group: GlossaryRow) -> bool:
    listed = {name for members in _LISTED_MEMBERS_RE.findall(_drop_code_marks(group.meaning)) for name in split_names(members)}
    return not listed.isdisjoint(row.names) or _names_as_group(row.meaning, group)


def _drop_code_marks(text: str) -> str:
    """A wording copied from the glossary's export in Git has its terms in backticks."""
    return text.replace("`", "")


if __name__ == "__main__":
    print("run this tool as: uv run python -m nn.PIA.prose_review.glossary_definition_check", file=sys.stderr)
    sys.exit(2)
