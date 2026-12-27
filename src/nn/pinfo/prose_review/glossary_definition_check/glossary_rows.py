"""The rows of NN_glossary: read them from the doc's text, and find those that a reader of one definition needs."""

from __future__ import annotations

import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache

from nn.pinfo.docs_system.citation_check.quote_match import show_links_as_text
from nn.pinfo.prose_review.suggestions_accept__common import accept_suggestions

_DOC_LINK_RE = re.compile(r"\[\[([^\[\]]+)\]\]")  # [[NAME]]
_ROW_RE = re.compile(r"\|(.*?)\|(.*)\|")
_NOT_TERMS = ("", "Term", "**Term**", "---")  # the export in Git has the first row in bold
_GROUP_WORD = r"(?<!\w)(?:ordered_one_of|one_of|any_of)"
_LISTED_MEMBERS_RE = re.compile(rf"{_GROUP_WORD}:([^.]*)")


@dataclass(frozen=True)
class GlossaryRow:
    names: tuple[str, ...]
    meaning: str


def read_glossary_rows(text: str) -> list[GlossaryRow]:
    """Every term's row once the pending suggestions are accepted."""
    return parse_glossary_rows(accept_suggestions(text))


def parse_glossary_rows(text: str) -> list[GlossaryRow]:
    """Every term's row, in the doc's order, with only the words of each link. The text holds no suggestion markers. A row without names is left out."""
    cells = [(match[1].strip(), match[2].strip()) for line in show_link_words(text).split("\n") if (match := _ROW_RE.fullmatch(line.strip()))]
    return [GlossaryRow(split_names(_drop_code_marks(names).replace(r"\_", "_")), meaning) for names, meaning in cells if names not in _NOT_TERMS]


def show_link_words(text: str) -> str:
    return show_links_as_text(_DOC_LINK_RE.sub(r"\1", text))


def split_names(names: str) -> tuple[str, ...]:
    """The names between commas, or on lines of their own in a cell: nn-gdocs read gives a line break in a cell as \\x0b."""
    return tuple(name for part in re.split(r"[,\x0b]", names) if (name := part.strip()))


def find_needed_rows(tested: GlossaryRow, rows: Sequence[GlossaryRow]) -> list[GlossaryRow]:
    """The tested row, the rows that its wording uses, and, for each group that it is or belongs to, the group's row and its members' rows."""
    # Longer names are looked for first, so that a name inside one doesn't count.
    names = tuple(sorted((name for row in rows for name in row.names), key=len, reverse=True))
    links = {row: _find_group_names(row.meaning, names) for row in rows}  # the groups that a row names as its own

    def is_member(row: GlossaryRow, group: GlossaryRow) -> bool:
        return not links[row].isdisjoint(group.names) or not _list_members(group).isdisjoint(row.names)

    groups = [tested, *(row for row in rows if is_member(tested, row))]
    used = _find_names(tested.meaning, names, before=r"(?<![\w#$])", after="s?")
    return [row for row in rows if row in groups or not used.isdisjoint(row.names) or any(is_member(row, group) for group in groups)]


def _find_group_names(text: str, names: tuple[str, ...]) -> set[str]:
    return _find_names(_drop_code_marks(text), names, before=f"{_GROUP_WORD} ")


def _find_names(text: str, names: tuple[str, ...], *, before: str, after: str = "") -> set[str]:
    """The names in the text that stand between these two patterns."""
    return {names[match.lastindex - 1] for match in _any_name_re(names, before, after).finditer(text)}


@lru_cache(maxsize=2)
def _any_name_re(names: tuple[str, ...], before: str, after: str) -> re.Pattern[str]:
    any_name = "|".join(f"({_name_pattern(name)})" for name in names)
    return re.compile(rf"{before}(?:{any_name}){after}(?!\w)")


def _name_pattern(name: str) -> str:
    """The name, also with spaces or hyphens for its inner underscores."""
    sign = re.match(r"[#$]|__|", name)[0]
    return re.escape(sign) + re.escape(name.removeprefix(sign)).replace("_", "[_ -]")


def _list_members(group: GlossaryRow) -> set[str]:
    return {name for members in _LISTED_MEMBERS_RE.findall(_drop_code_marks(group.meaning)) for name in split_names(members)}


def _drop_code_marks(text: str) -> str:
    """A wording copied from the glossary's export in Git has its terms in backticks."""
    return text.replace("`", "")


if __name__ == "__main__":
    print("glossary_definition_check: run it as: uv run --project ~/NN python -m nn.pinfo.prose_review.glossary_definition_check", file=sys.stderr)
    sys.exit(2)
