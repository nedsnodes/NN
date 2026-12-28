"""Give the text of a Google doc as the lines of a draft."""

from __future__ import annotations

import itertools
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from nn_gdocs.doc_body_elements__common import CODE_BLOCK_EDGE, _has_insertion_marker, select_tab, utf16_len
from nn_gdocs.doc_chips__common import chip_mark
from nn_gdocs.doc_paragraph_marks__common import LIST_MARKER, shown_list_marks
from nn_gdocs.render_doc_read__common import IsShortLink

_HEADING_MARKS = {"TITLE": "# ", **{f"HEADING_{n}": "#" * n + " " for n in range(1, 7)}}
_NUMBER = "\ue9f1. "  # stands for the number of a real list item while lines are compared: only Google counts, so another number is no change
_MARK_RE = re.compile(rf"^(?:#{{1,6}} |- |{_NUMBER})")
_RULE_LINE = "---"  # as nn-gdocs read shows a horizontal line
_HIDDEN_LINE = "<!-- something that the draft can't show -->"  # a line with only a picture or a suggested insertion
_MERGED_CELL = "A cell of the row above reaches over several rows, so a new row can't be put here. Ask tools_manager to add it, and leave it out of the draft."
_PINNED_ROW = (
    "The row above is a pinned header, and doc_draft_apply adds no row right below one. Leave the row out of the draft, and add it with "
    'doc_change_list_apply: {"op": "table_row_insert", "find": TEXT_IN_THE_HEADER_ROW, "cells": [CELL, ...]}. It goes below the last header row.'
)
_NO_MARK = -1


@dataclass(frozen=True)
class DraftLine:
    """One line of a doc's Markdown, with the doc index of each of its characters: _NO_MARK for Markdown's own, and one index for a whole <chip: WORDS>."""

    text: str
    at: tuple[int, ...] = ()
    newline_at: int | None = None  # the doc index of the paragraph's line break; None for a table's lines
    cells: tuple[DraftLine, ...] = ()
    kind: str = ""  # the paragraph's style and list
    number: str = ""  # the mark of a numbered item as FILE shows it, such as "3. "; text has _NUMBER for it
    hidden_mark: str = ""  # the mark of a heading or list item that the text can't show: it is empty, or its words start with "- " themselves
    holds_more: bool = False  # something that the text doesn't show: a horizontal line, a picture or a suggested insertion
    no_row_below: str = ""  # for a table's row: why a new one can't be put right below it

    @property
    def mark(self) -> str:
        """The heading's or list item's mark, unless it is typed text."""
        found = _MARK_RE.match(self.text)
        return found[0] if found and self.at and self.at[0] == _NO_MARK and not self.cells else ""

    @property
    def shown(self) -> str:
        """The line as FILE has it."""
        return self.number + self.text.removeprefix(_NUMBER) if self.number else self.text

    @property
    def is_nested(self) -> bool:
        """Whether it is a list item under another one."""
        return self.is_item and not self.kind.endswith(" 0")

    @property
    def is_item(self) -> bool:
        return bool(self.kind) and " None " not in self.kind

    @property
    def chips(self) -> frozenset[int]:
        """The doc indexes of its smart chips."""
        return frozenset(at for at, following in itertools.pairwise(self.at) if at == following != _NO_MARK)

    @property
    def words(self) -> str:
        """The characters that are in the doc itself."""
        return "".join(char for char, at in zip(self.text, self.at, strict=True) if at != _NO_MARK)

    @property
    def start(self) -> int:
        """The doc index of the first of them, or of the line break if there are none."""
        return next((at for at in self.at if at != _NO_MARK), _NO_MARK if self.newline_at is None else self.newline_at)


def _runs_as_line(runs: list[dict[str, Any]], is_short_link: IsShortLink) -> tuple[str, list[int]]:
    """The Markdown of text runs and smart chips without the last line break, and each character's doc index."""
    text, at = "", []
    n = 0
    while n < len(runs):
        if chip := chip_mark(runs[n]):
            text += chip
            at += [int(runs[n]["startIndex"])] * len(chip)
            n += 1
            continue
        url = ((runs[n]["textRun"].get("textStyle") or {}).get("link") or {}).get("url")
        can_be_written = bool(url and re.match("https?://", url))  # nn-gdocs makes no other link, such as mailto:, out of brackets
        words, places = "", []
        while n < len(runs) and "textRun" in runs[n] and ((runs[n]["textRun"].get("textStyle") or {}).get("link") or {}).get("url") == url:
            index = int(runs[n]["startIndex"])
            for char in runs[n]["textRun"].get("content", ""):
                if char not in (CODE_BLOCK_EDGE, "\n"):
                    words += char
                    places.append(index)
                index += utf16_len(char)
            n += 1
        before, after = ("", "") if not can_be_written or not words.strip() else ("[[", "]]") if is_short_link(words, url) else ("[", f"]({url})")
        text += before + words + after
        at += [_NO_MARK] * len(before) + places + [_NO_MARK] * len(after)
    return text, at


def _paragraph_lines(content: list[dict[str, Any]], marks: Mapping[int, str], is_short_link: IsShortLink, *, in_cell: bool = False) -> list[DraftLine]:
    """The lines of paragraphs as they read with every pending suggestion rejected."""
    lines: list[DraftLine] = []
    runs: list[dict[str, Any]] = []
    holds_more = False
    for element in content:
        if "table" in element:
            lines += _table_lines(element["table"], marks, is_short_link)
        paragraph = element.get("paragraph")
        if not isinstance(paragraph, dict):
            continue
        kept = [e for e in paragraph.get("elements", []) if not any(isinstance(v, dict) and v.get("suggestedInsertionIds") for v in e.values())]
        shown = [e for e in kept if e.get("textRun") or chip_mark(e)]
        if not runs and not kept:
            continue  # all of it is only suggested
        runs += shown
        holds_more |= len(shown) < len(paragraph.get("elements", [])) or bool(paragraph.get("positionedObjectIds"))
        if not runs or not runs[-1].get("textRun", {}).get("content", "").endswith("\n"):
            continue  # its line break is only suggested, so it goes on in the next paragraph
        text, at = _runs_as_line(runs, is_short_link)
        newline_at = int(runs[-1]["endIndex"]) - 1
        bullet = paragraph.get("bullet") or {}
        kind = f"{(paragraph.get('paragraphStyle') or {}).get('namedStyleType')} {bullet.get('listId')} {bullet.get('nestingLevel', 0)}"
        runs = []
        mark = "" if in_cell else _HEADING_MARKS.get(paragraph.get("paragraphStyle", {}).get("namedStyleType", ""), "")
        number = ""
        if not mark and not in_cell and (shown := marks.get(element.get("startIndex", -1), "")):
            mark = shown if shown == LIST_MARKER else _NUMBER
            number = shown if mark == _NUMBER and text else ""
        hidden_mark = mark if not text or mark == LIST_MARKER and text.startswith(LIST_MARKER) else ""
        if hidden_mark:
            mark = ""
        if not text and holds_more and not in_cell:
            has_rule = any("horizontalRule" in e and not e["horizontalRule"].get("suggestedInsertionIds") for e in paragraph.get("elements", []))
            mark = _RULE_LINE if has_rule else _HIDDEN_LINE
        lines.append(
            DraftLine(mark + text, (*[_NO_MARK] * len(mark), *at), newline_at, kind=kind, number=number, hidden_mark=hidden_mark, holds_more=holds_more)
        )
        holds_more = False
    return lines


def _table_lines(table: dict[str, Any], marks: Mapping[int, str], is_short_link: IsShortLink) -> list[DraftLine]:
    if _has_insertion_marker(table):
        return []
    lines: list[DraftLine] = []
    merged_to = -1  # the last row that a cell of several rows reaches
    for row_number, row in enumerate(table.get("tableRows", [])):
        merged_to = max(merged_to, *(row_number + (c.get("tableCellStyle") or {}).get("rowSpan", 1) - 1 for c in row.get("tableCells", [])))
        if _has_insertion_marker(row):
            continue
        no_row_below = _MERGED_CELL if merged_to > row_number else _PINNED_ROW if (row.get("tableRowStyle") or {}).get("tableHeader") else ""
        cells = []
        for cell in row.get("tableCells", []):
            if _has_insertion_marker(cell):
                continue
            text, at, end, holds_more = "", [], None, False
            for line in _paragraph_lines(cell.get("content", []), marks, is_short_link, in_cell=True):
                if line.text:
                    # A line break in a cell shows as a space.
                    text, at = (text + " ", [*at, _NO_MARK if end is None else end]) if text else (text, at)
                    text, at = text + line.text, [*at, *(line.at or [_NO_MARK] * len(line.text))]
                end = line.newline_at
                holds_more |= line.holds_more
            cells.append(DraftLine(text, tuple(at), end, holds_more=holds_more))
        lines.append(DraftLine("| " + " | ".join(c.text.replace("|", r"\|") for c in cells) + " |", cells=tuple(cells), no_row_below=no_row_below))
        if len(lines) == 1:
            lines.append(DraftLine("| " + " | ".join("---" for _ in cells) + " |"))
    return lines


def draft_lines(raw: dict[str, Any], *, tab_id: str | None = None, tab_id_only: bool = False, is_short_link: IsShortLink) -> list[DraftLine]:
    doc_tab, _ = select_tab(raw, tab_id=tab_id, id_only=tab_id_only)
    body = doc_tab.get("body", {}).get("content", [])
    return _paragraph_lines(body, shown_list_marks(body, doc_tab.get("lists") or {}), is_short_link)


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
