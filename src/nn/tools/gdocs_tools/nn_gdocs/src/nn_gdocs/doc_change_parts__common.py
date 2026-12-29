"""What the planning of doc changes shares: a change with its place in the doc, and whether two places overlap."""

from __future__ import annotations

import sys
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from typing import Any

from nn_gdocs.build_insertion__common import build_insertion
from nn_gdocs.doc_body_elements__common import TextRange
from nn_gdocs.doc_chips__common import CHIP_WORDS
from nn_gdocs.doc_name_links import CodeFontVerdict
from nn_gdocs.doc_paragraph_place__common import ParagraphPlace
from nn_gdocs.numbered_lines import ListItem, SettledText

INLINE_CONTENT = ("textRun", "inlineObjectElement", *CHIP_WORDS)
PARAGRAPH_REQUESTS = ("updateParagraphStyle", "createParagraphBullets", "deleteParagraphBullets")


@dataclass
class _Located:
    """One planned write: its doc index span (for ordering and overlap) and its edit in visible-text space."""

    indices: list[int]  # caller's change indices this write carries (several for merged appends)
    start: int
    end: int
    requests: list[dict[str, Any]]
    text_pos: int | None = None  # where the edit sits in the visible text; None for comments
    old_len: int = 0
    new_text: str = ""
    row_insert: bool = False  # a table_row_insert; several below the same row may share a point
    row_start: int | None = None  # of the row that a table_row_insert goes below or a table_row_delete deletes
    # Only for a table_row_insert below a header row, which goes in above the ordinary row that starts at start: the requests that fill it, below so many empty new rows.
    fill_above_row: Callable[[int], list[dict[str, Any]]] | None = None
    cells: list[str] | None = None  # the texts of the row that a table_row_delete deletes
    kind: str = ""  # what a paragraph_kind_set makes of its paragraph, whose first character is at start
    starts_line: bool = False  # a replace of text from the start of a paragraph on, or an insertion there
    next_char: str = ""  # what follows the text that a replace replaces
    sets_kind_at: int | None = None  # the start of the paragraph in the doc that this change makes a heading, a bullet or normal text
    becomes: str = ""  # the kind that it gives that paragraph
    makes_heading: bool = False
    sets_last_kind_at: int | None = None  # for a replacement over line breaks: the same for the last paragraph that it reaches
    paragraph_end: int = -1  # of a paragraph_kind_set's paragraph, just behind its line break
    found_end: int = -1  # just behind the words that a paragraph_kind_set finds, without the line break
    build_at: Callable[[ParagraphPlace], list[dict[str, Any]]] | None = (
        None  # the requests of an insertion at a paragraph's start, or of a replacement up to there, for another kind of paragraph
    )
    build_in_kind: Callable[[str], list[dict[str, Any]]] | None = None  # the requests of a change of words, if their paragraph gets this kind
    build_off_list: Callable[[], list[dict[str, Any]]] | None = (
        None  # for new lines that would be items of the list they go into: the requests that make them normal text instead
    )
    font: CodeFontVerdict | None = None  # what became of the code font of the lines that a replace replaces
    settled: SettledText | None = None  # its numbered lines
    settle_again: Callable[[frozenset[int]], _Located] | None = (
        None  # the same change, with numbered lines that don't join a list at the items that start there
    )
    items_gone: Callable[[Collection[ListItem]], list[ListItem]] = lambda items: []  # those that it takes off their list in a direct edit
    is_append: bool = False
    links_off: list[dict[str, Any]] = field(default_factory=list)  # requests that take the links off lines beside it; they are written before all changes
    found_pos: int = 0  # for a replacement: where the text to find starts in the visible text, also if text_pos is only the part that changes
    side: float = 0  # for a replacement that only adds lines: -0.25 at the end of a line that stays, 0.25 in front of one

    @property
    def span_in_order(self) -> tuple[float, float]:
        """The place among the other changes. A replacement that only adds lines still counts as one of the line beside them, so another
        change can insert text at the same index: behind the lines that it adds at a line's end, and in front of those above a line."""
        return self.start + min(self.side, 0), self.end + max(self.side, 0)

    leaves_list: bool = False  # a paragraph_kind_set that takes a list item off its list, also to make a numbered one a bullet
    heading_end: ParagraphPlace | None = None  # for new lines that a suggestion puts below a heading: where the heading ends
    build_below_heading: Callable[[ParagraphPlace], list[dict[str, Any]]] | None = None  # their requests, for another paragraph below them, or for none


def _overlaps(a: tuple[int, int], b: tuple[int, int]) -> bool:
    """True if two [start, end) spans share a character, or a point insert falls strictly inside a span."""
    (s1, e1), (s2, e2) = a, b
    if s1 == e1 and s2 == e2:
        return s1 == s2
    if s1 == e1:
        return s2 < s1 < e2
    if s2 == e2:
        return s1 < s2 < e1
    return s1 < e2 and s2 < e1


def _refuse(index: int, op: str, status: str, reason: str, **extra: Any) -> dict[str, Any]:
    return {"index": index, "op": op, "status": status, "reason": reason, **extra}


def _insert_requests(raw: dict[str, Any], settled: SettledText, target: TextRange, place: ParagraphPlace, **options: Any) -> list[dict[str, Any]]:
    return build_insertion(raw, settled, target, place=place, **options)


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs doc_change_list_apply --help\n")
    sys.exit(2)
