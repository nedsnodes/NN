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
_DOC_LINK_RE = re.compile(r"\[\[([^\[\]]+)\]\]")  # [[NAME]]
_LINK_RE = re.compile(r"\[([^\[\]]+)\]\(https?://[^()\s]+\)")  # [WORDS](URL)
_ROW_RE = re.compile(r"\|(.*?)\|(.*)\|")
_NOT_TERMS = ("", "Term", "---")
_GROUP_WORD = r"(?<!\w)(?:ordered_one_of|one_of|any_of)"
_LISTED_MEMBERS_RE = re.compile(rf"{_GROUP_WORD}:([^.]*)")


@dataclass(frozen=True)
class GlossaryRow:
    names: tuple[str, ...]
    meaning: str


def accept_suggestions(text: str) -> str:
    """The text that nn-gdocs read gives, as it will be once every pending suggestion is accepted, with only the words of each link."""
    accepted = _INSERTION_OR_LINK_RE.sub(r"\1", _DELETION_RE.sub("", text))
    return _LINK_RE.sub(r"\1", _DOC_LINK_RE.sub(r"\1", accepted))


def read_glossary_rows(text: str) -> list[GlossaryRow]:
    """Every term's row, in the doc's order. A row whose names are deleted by a suggestion has none, and is left out."""
    cells = [(match[1].strip(), match[2].strip()) for line in accept_suggestions(text).split("\n") if (match := _ROW_RE.fullmatch(line.strip()))]
    return [GlossaryRow(split_names(names), meaning) for names, meaning in cells if names not in _NOT_TERMS]


def split_names(names: str) -> tuple[str, ...]:
    return tuple(name for part in names.split(",") if (name := part.strip()))


def find_needed_rows(tested: GlossaryRow, rows: Sequence[GlossaryRow]) -> list[GlossaryRow]:
    """The tested row, the rows that its wording uses, and, for each group that it is or belongs to, the group's row and its members' rows."""
    groups = [tested, *(row for row in rows if _is_member(tested, row))]
    used = _find_used_names(tested.meaning, [name for row in rows for name in row.names])
    return [row for row in rows if row in groups or not used.isdisjoint(row.names) or any(_is_member(row, group) for group in groups)]


def _find_used_names(text: str, names: Sequence[str]) -> set[str]:
    """The names that the text uses, also with an s at the end. Longer names are looked for first, so that a name inside one doesn't count."""
    longest_first = sorted(names, key=len, reverse=True)
    any_name = "|".join(f"({_name_pattern(name)})" for name in longest_first)
    return {longest_first[match.lastindex - 1] for match in re.finditer(rf"(?<![\w#$])(?:{any_name})s?(?!\w)", text)}


def _name_pattern(name: str) -> str:
    """The name, with spaces for its inner underscores too."""
    sign = re.match(r"[#$]|__|", name)[0]
    return re.escape(sign) + re.escape(name.removeprefix(sign)).replace("_", "[_ ]")


def _names_as_group(text: str, row: GlossaryRow) -> bool:
    names = "|".join(_name_pattern(name) for name in row.names)
    return re.search(rf"{_GROUP_WORD} (?:{names})(?!\w)", _drop_code_marks(text)) is not None


def _is_member(row: GlossaryRow, group: GlossaryRow) -> bool:
    listed = {name for members in _LISTED_MEMBERS_RE.findall(_drop_code_marks(group.meaning)) for name in split_names(members)}
    return not listed.isdisjoint(row.names) or _names_as_group(row.meaning, group)


def _drop_code_marks(text: str) -> str:
    """A wording copied from the glossary's export in Git has its terms in backticks."""
    return text.replace("`", "")


if __name__ == "__main__":
    print("glossary_definition_check: run it as: uv run --project ~/NN python -m nn.PIA.prose_review.glossary_definition_check", file=sys.stderr)
    sys.exit(2)
