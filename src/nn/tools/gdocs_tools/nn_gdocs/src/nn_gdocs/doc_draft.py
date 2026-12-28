"""Change a Google Doc by editing a draft: save its text as a Markdown file, then find what was changed in the file and make those changes.

``save_draft`` writes the text without pending suggestions, and beside it a copy to compare with. ``apply_draft`` compares the edited file
with that copy, merges in what others have changed in the doc since, and turns the rest into a doc_change_list (``doc_change_list_apply``).
A draft is written whole or not at all: if a part of it can't be made, or others changed the same line, nothing is written and the result says why.
"""

from __future__ import annotations

import bisect
import difflib
import functools
import html
import itertools
import json
import re
import shlex
import sys
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Self

from nn_gdocs.cold_read_check import cold_read_line
from nn_gdocs.doc_and_folder_ids__common import doc_url
from nn_gdocs.doc_body_elements__common import CODE_BLOCK_EDGE, TextRange, _has_insertion_marker, select_tab, utf16_len
from nn_gdocs.doc_change_list_apply import apply_doc_change_list
from nn_gdocs.doc_chips__common import chip_mark
from nn_gdocs.doc_header_edit import is_header_only
from nn_gdocs.doc_header_lines__common import ChangeMode, resolve_write_mode
from nn_gdocs.doc_name_links import CodeFontVerdict, DocNameLinker
from nn_gdocs.doc_paragraph_marks__common import LIST_MARKER, fence_after, shown_list_marks
from nn_gdocs.doc_paragraph_place__common import _keeps_marks_as_typed, paragraph_at, text_around
from nn_gdocs.doc_text_index import _build_char_index_map_with_links, find_needle_positions, short_links_as_words
from nn_gdocs.doc_text_styles__common import has_code_font
from nn_gdocs.google_docs_client import GoogleDocsClient, doc_name_linker
from nn_gdocs.nn_gdocs_errors import ExportTargetExistsError, RevisionConflictError, WriteUnconfirmedError
from nn_gdocs.numbered_lines import ITEM_LINE_RE, NUMBERED_LINE_RE, SettledText, settle_insertion, split_number_marks
from nn_gdocs.render_doc_read__common import IsShortLink
from nn_gdocs.write_mode__common import how_to_change

_HEADING_MARKS = {"TITLE": "# ", **{f"HEADING_{n}": "#" * n + " " for n in range(1, 7)}}
_ADDRESS = r"\(https?://(?:[^()\s]|\([^()\s]*\))+\)"
_BRACKETS_IN_LINK = r"\[[^\[\]\n]*\[[^\[\]\n]*\][^\[\]\n]*\]" + _ADDRESS  # such as [[1]](https://example.com)
_CHIP_RE = re.compile(r"<chip: [^>\n]*>")
_TOKEN_RE = re.compile(rf"{_CHIP_RE.pattern}|{_BRACKETS_IN_LINK}|\[\[[^\[\]\n]+\]\]|\[[^\]\n]+\]{_ADDRESS}|\w+|\s+|[^\w\s]")
_BRACKETS_IN_LINK_RE = re.compile(_BRACKETS_IN_LINK)
_LINK_TOKEN_RE = re.compile(r"\[\[.+\]\]|\[.+\]\(.+\)")
_NUMBER = "\ue9f1. "  # stands for the number of a real list item while lines are compared: only Google counts, so another number is no change
_MARK_RE = re.compile(rf"^(?:#{{1,6}} |- |{_NUMBER})")
_TYPED_NUMBER_RE = re.compile(r"^\d+\. ")
_LIST_MARKS = (LIST_MARKER, _NUMBER)
_INDENTED_ITEM_RE = re.compile(r"\s+- ")
_WIDE_ITEM_RE = re.compile(r"^- +(?=\S)")  # nn-gdocs makes a list item only with one space
_ROW_RE = re.compile(r"\|.*\|\s*")
_RULE_ROW_RE = re.compile(r"\|(\s*:?-{2,}:?\s*\|)+\s*")
_RULE_LINE = "---"  # as nn-gdocs read shows a horizontal line
_HIDDEN_LINE = "<!-- something that the draft can't show -->"  # a line with only a picture or a suggested insertion
_PENDING = "A pending suggestion, a picture or a chip is among these words. Leave them as they were, and comment on nearby text instead."
_HOLDS_MORE = "This line holds something that the draft doesn't show, such as a horizontal line, a picture or a suggested insertion, or a smart chip. Put it back in the draft."
_OTHER_FENCE = (
    "This line starts with a mark, and the draft adds or removes the code fence around it. First add or remove only the fence, and leave this line out. "
    "Then save a new draft and change the line in that."
)
_NESTED = (
    "A list item under another one shows without a mark in the draft, and `- ` in front of it can't change its level. "
    "Leave the mark out, or use doc_change_list_apply."
)
_INDENTED = (
    "A list item under another one can't be made from an indented `- ` line, which would stay as typed. "
    "Write the line without spaces in front to make it an item of the top level, or use doc_change_list_apply."
)
_SECOND_MARK = "The words after the mark start with another mark, which the doc or the next draft would show wrongly. Word them differently."
_MERGED_CELL = "A cell of the row above reaches over several rows, so a new row can't be put here. Ask tools_manager to add it, and leave it out of the draft."
_PINNED_ROW = "The row above is a pinned header, and a new row right below it would become one too. Put it below another row."
_NO_SUCH_LINE = "A horizontal line, a picture and the like can't be added or moved this way. Leave it where it was, or out of the draft."
_CODE_BLOCK_GONE = (
    "This is the whole of one of Google's code blocks, whose frame would stay behind. Put its first line back. Only Google Docs itself can delete the block."
)
_RESTYLED = "A pending suggestion changes the format, link or kind of this text, and it would be lost. Leave the text as it was."
_NO_SUCH_CHIP = (
    "A smart chip can't be made, moved or changed this way, so <chip: ...> can stand only where the doc has that chip. "
    "Put it back there, and write a new one as words. To type the mark itself, use doc_change_list_apply."
)
_BEFORE_CHIP = "New words can't be put in front of a smart chip that has no text before it. Put them behind the chip."
_CELL_HOLDS_MORE = (
    "A cell of this row holds a picture or suggested words, which the draft doesn't show. Leave the cell as it was, or change only a part of its words."
)
_ANCHOR_LENGTH = 60
_LONG_LINE = 120
_LEAST_LIKENESS = 0.3  # below this, two lines are a removed one and a new one
_ATTEMPTS = 3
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


class _ComparedLine(str):
    """A line with _NUMBER for the number that Google counts. original has the number itself: two lines can differ only in it, and then they are equal."""

    original: str

    def __new__(cls, text: str, original: str) -> Self:
        line = super().__new__(cls, text)
        line.original = original
        return line


def _numbers_as_marks(lines: Sequence[str], items: Collection[int], after: Sequence[str]) -> tuple[list[_ComparedLine], list[_ComparedLine]]:
    """The saved lines, of which items are real numbered items, and those of the edited draft, with _NUMBER for each number that Google counts.

    A line of the draft is one of those items if it has the same words, but no more lines than there are such items. Those that stayed in their place
    go first, and of the rest those with the item's number.
    """
    saved = [_ComparedLine(_TYPED_NUMBER_RE.sub(_NUMBER, line) if n in items else line, line) for n, line in enumerate(lines)]
    if not items:
        return saved, [_ComparedLine(line, line) for line in after]
    marked = ["" if is_fenced else _TYPED_NUMBER_RE.sub(_NUMBER, line) for line, is_fenced in zip(after, _fenced_lines(after), strict=True)]
    place_of = _unmoved_lines(saved, items, after, marked)
    found = {place_of[n] for n in items if n in place_of}
    rest = [n for n in range(len(after)) if n not in place_of.values()]
    left = [n for n in sorted(items) if n not in place_of]
    for is_exact in (True, False):
        for item in list(left):
            if (n := next((n for n in rest if marked[n] == saved[item] and (after[n] == lines[item] or not is_exact)), None)) is not None:
                found.add(n)
                rest.remove(n)
                left.remove(item)
    return saved, [_ComparedLine(marked[n] if n in found else line, line) for n, line in enumerate(after)]


def _unmoved_lines(saved: Sequence[_ComparedLine], items: Collection[int], after: Sequence[str], marked: Sequence[str]) -> dict[int, int]:
    """Where each saved line stands in the draft, for as many as can be in the order of both, and then with as many equal numbers as can be."""
    whole = len(saved) + 1

    def worth(a: int, b: int) -> int:
        if not saved[a].strip() or (marked[b] != saved[a] if a in items else after[b] != saved[a]):
            return 0
        return whole + (after[b] == saved[a].original)

    top, end, new_end = 0, len(saved), len(after)
    while top < min(end, new_end) and worth(top, top) > whole:
        top += 1
    while top < min(end, new_end) and worth(end - 1, new_end - 1) > whole:
        end, new_end = end - 1, new_end - 1
    best = [[0] * (new_end - top + 1) for _ in range(end - top + 1)]  # best[i][j] is for the lines from old top + i and new top + j on
    for i in reversed(range(end - top)):
        row, below = best[i], best[i + 1]
        for j in reversed(range(new_end - top)):
            here = worth(top + i, top + j)
            row[j] = max(below[j], row[j + 1], here and here + below[j + 1])
    place_of = {n: n for n in range(top)} | {end + n: new_end + n for n in range(len(saved) - end)}
    i = j = 0
    while i < end - top and j < new_end - top:
        here = worth(top + i, top + j)
        if here and best[i][j] == here + best[i + 1][j + 1]:
            place_of[top + i] = top + j
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            i += 1
        else:
            j += 1
    return place_of


def _changed_parts(old: Sequence[str], new: Sequence[str]) -> list[tuple[int, int, int, int]]:
    return [op[1:] for op in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes() if op[0] != "equal"]


def _row_cells(line: str) -> list[str]:
    return [c.strip().replace(r"\|", "|") for c in re.split(r"(?<!\\)\|", line.strip()[1:-1])]


def _is_row(line: str) -> bool:
    return bool(_ROW_RE.fullmatch(line))


def _is_rule_row(line: str) -> bool:
    return bool(_RULE_ROW_RE.fullmatch(line))


def _words(line: str) -> str:
    """A line without its mark."""
    return _MARK_RE.sub("", line, count=1)


def _likeness(old: str, new: str) -> float:
    if not old.strip() or not new.strip() or _is_row(old) != _is_row(new) or _is_rule_row(old) != _is_rule_row(new):
        return 0.0
    if _words(old) == _words(new):
        return 1.0
    is_long = min(len(old), len(new)) > _LONG_LINE  # letter by letter, a hundred reworded paragraphs would take a minute
    match = difflib.SequenceMatcher(None, *((re.findall(r"\w+", line) for line in (old, new)) if is_long else (old, new)), autojunk=False)
    ratio = match.ratio() if match.real_quick_ratio() >= _LEAST_LIKENESS and match.quick_ratio() >= _LEAST_LIKENESS else 0.0
    if ratio < _LEAST_LIKENESS and _is_row(old):
        (key, *cells), (new_key, *new_cells) = _row_cells(old), _row_cells(new)
        return _LEAST_LIKENESS if key == new_key != "" and len(cells) == len(new_cells) else 0.0
    return ratio


def _is_rewritten(old: str, new: str) -> bool:
    """Whether all the words of a line are replaced at once, because too few stay."""
    ratio = difflib.SequenceMatcher(None, _TOKEN_RE.findall(old), _TOKEN_RE.findall(new), autojunk=False).ratio
    return bool(old.strip() and new.strip()) and ratio() < _LEAST_LIKENESS


def _pair_lines(old: Sequence[str], new: Sequence[str]) -> dict[int, int]:
    """Say which old line became which new one: the pairs, in the order of both, that are the most alike taken together.

    This decides only which comments and links stay on their words. The text comes out the same whichever lines are paired.
    """
    # Squared, so that one strong pair counts more than two weak ones.
    scores = [[score**2 if (score := _likeness(before, after)) >= _LEAST_LIKENESS else 0.0 for after in new] for before in old]
    best = [[0.0] * (len(new) + 1) for _ in range(len(old) + 1)]  # best[i][j] is for the lines from old i and new j on
    for i in reversed(range(len(old))):
        for j in reversed(range(len(new))):
            best[i][j] = max(scores[i][j] + best[i + 1][j + 1] if scores[i][j] else 0.0, best[i + 1][j], best[i][j + 1])
    pairs: dict[int, int] = {}
    i = j = 0
    while i < len(old) and j < len(new):
        if scores[i][j] and best[i][j] == scores[i][j] + best[i + 1][j + 1]:
            pairs[i] = j
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            i += 1
        else:
            j += 1
    return pairs


@dataclass
class LineChanges:
    """What became of each old line that isn't as it was, by its number: its new text, or None if it is gone. Added lines have the number of the line below."""

    now: dict[int, _ComparedLine | None] = field(default_factory=dict)
    added: dict[int, list[_ComparedLine]] = field(default_factory=dict)


def _pair_the_rest(old: Sequence[str], new: Sequence[str], pairs: dict[int, int]) -> dict[int, int]:
    """Pair the lines between two pairs too, in their order, however unlike: then a rewritten line keeps its place and its kind."""
    ends = [(-1, -1), *sorted(pairs.items()), (len(old), len(new))]
    for (a1, b1), (a2, b2) in itertools.pairwise(ends):
        before, after = ([n for n in between if lines[n].strip()] for lines, between in ((old, range(a1 + 1, a2)), (new, range(b1 + 1, b2))))
        pairs |= {a: b for a, b in zip(before, after, strict=False) if _is_row(old[a]) == _is_row(new[b]) and _is_rule_row(old[a]) == _is_rule_row(new[b])}
    return pairs


def line_changes(old: Sequence[str], new: Sequence[_ComparedLine]) -> LineChanges:
    found = LineChanges()
    for a1, a2, b1, b2 in _changed_parts(old, new):
        pairs = _pair_the_rest(old[a1:a2], new[b1:b2], _pair_lines(old[a1:a2], new[b1:b2]))
        taken = b1
        for n in range(a1, a2):
            to = pairs.get(n - a1)
            found.now[n] = None if to is None else new[b1 + to]
            if to is not None:
                if b1 + to > taken:
                    found.added[n] = list(new[taken : b1 + to])
                taken = b1 + to + 1
        if taken < b2:
            found.added[a2] = list(new[taken:b2])
    return found


def merge_lines(
    base: Sequence[_ComparedLine], theirs: Sequence[_ComparedLine], ours: Sequence[_ComparedLine]
) -> tuple[list[_ComparedLine], LineChanges, list[tuple[str, str, str]]]:
    """Merge two changed copies of base, line by line. The second result has what this changes in theirs. The third has the lines that both changed, in their
    three versions: they don't fit together.

    They fit if theirs is only the words of a smart chip, or if both made the same change to the line and all that one of
    them did alone is to remove lines. Otherwise words that both took out of the line may stand in another line of one copy.
    """
    their, our = line_changes(base, theirs), line_changes(base, ours)
    only_removed = not any(
        any(lines != other.added.get(n) for n, lines in found.added.items())
        or any(line not in (None, other.now.get(n)) and not _is_same_but_for_chips(line, base[n]) for n, line in found.now.items())
        for found, other in ((their, our), (our, their))
    )
    merged: list[_ComparedLine] = []
    to = LineChanges()
    conflicts: list[tuple[str, str, str]] = []
    at = 0  # the number of the line of theirs
    for n in range(len(base) + 1):
        added = their.added.get(n, [])
        merged += added
        at += len(added)
        if n in our.added and our.added[n] != added:
            merged += our.added[n]
            to.added.setdefault(at, []).extend(our.added[n])
        if n == len(base):
            break
        now: _ComparedLine | None = base[n]
        if n in their.now and n in our.now:
            now, yours = their.now[n], our.now[n]
            if now is not None and yours is not None and _is_same_but_for_chips(now, base[n]):
                now = _with_chips_of(now, base[n], yours)
            elif now != yours or base[n].strip() and not only_removed:
                conflicts.append((base[n], now or "", yours or ""))
        elif n in their.now or n in our.now:
            now = {**their.now, **our.now}[n]
        merged += [] if now is None else [now]
        if their.now.get(n, base[n]) is not None:
            if now != theirs[at]:
                to.now[at] = now
            at += 1
    return merged, to, conflicts


def _is_same_but_for_chips(now: str, was: str) -> bool:
    """Whether only the words of smart chips differ, as after the renaming of a file that a chip names.

    A chip whose words changed counts as another one if a second chip with its old words didn't change alike.
    """
    old, new = _CHIP_RE.findall(was), _CHIP_RE.findall(now)
    is_clear = len(old) == len(new) and len(set(old)) == len(set(zip(old, new, strict=True)))
    return is_clear and _CHIP_RE.sub("", now) == _CHIP_RE.sub("", was)


def _with_chips_of(now: str, was: str, yours: _ComparedLine) -> _ComparedLine:
    chips = dict(zip(_CHIP_RE.findall(was), _CHIP_RE.findall(now), strict=True))

    def updated(line: str) -> str:
        return _CHIP_RE.sub(lambda chip: chips.get(chip[0], chip[0]), line)

    return _ComparedLine(updated(yours), updated(yours.original))


@dataclass
class DraftChanges:
    changes: list[dict[str, Any]] = field(default_factory=list)
    not_made: list[dict[str, str]] = field(default_factory=list)
    typed_numbers: list[str] = field(default_factory=list)  # the old lines that get a number which stays typed text

    def refuse(self, line: str, reason: str) -> None:
        line = line.replace(_NUMBER, "")
        refused = {"line": line if len(line) <= 200 else line[:200] + "…", "reason": reason}
        if refused not in self.not_made:
            self.not_made.append(refused)


def _runs_with_style_suggestion(node: Any) -> list[tuple[int, int]]:
    """The start and end index of each run of text whose format or link a pending suggestion changes, and of each line break whose paragraph's kind one changes."""
    if isinstance(node, dict) and "textRun" in node:
        return [(int(node["startIndex"]), int(node["endIndex"]))] if node["textRun"].get("suggestedTextStyleChanges") else []
    found = [
        run for value in (node.values() if isinstance(node, dict) else node if isinstance(node, list) else ()) for run in _runs_with_style_suggestion(value)
    ]
    paragraph = node.get("paragraph") if isinstance(node, dict) else None
    if isinstance(paragraph, dict) and (paragraph.get("suggestedParagraphStyleChanges") or paragraph.get("suggestedBulletChanges")):
        found.append((int(node["endIndex"]) - 1, int(node["endIndex"])))
    return found


def _open_comments(raw: dict[str, Any], doc_tab: dict[str, Any]) -> list[tuple[str, set[int]]]:
    """The words of each open comment in the tab's body, and the doc indexes that they stand at."""
    anchors = doc_tab.get("commentAnchors") or {}
    found = []
    for comment in raw.get("comments") or []:
        ranges = (anchors.get(comment.get("anchorId")) or {}).get("ranges") or [] if comment.get("status") == "OPEN" else []
        places = {n for r in ranges if not r.get("segmentId") for n in range(r.get("startIndex", 0), r.get("endIndex", 0))}
        if places:
            found.append((html.unescape(str(comment.get("plainTextQuote") or "")), places))
    return found


@dataclass(frozen=True)
class _NewLine:
    text: str
    mark: str  # what makes it a list item or a heading, or "" if there is none or it is only typed there
    is_fenced: bool
    has_old_line: bool = False  # it is matched with a line of the doc

    @property
    def is_code(self) -> bool:
        return self.is_fenced or fence_after(self.text, None) is not None  # the line that opens the fence too


@dataclass
class _ChangedRun:
    """Lines of the doc whose words change or go, and what comes in their place, with no other line between them but ones that only get another mark.

    An ordinary line that is matched with a new one says nothing about the code beside it, so it ends a run and is in none.
    """

    numbers: list[int] = field(default_factory=list)  # of these lines
    added_above: list[int] = field(default_factory=list)  # the numbers of the lines that new ones come above
    old: list[DraftLine] = field(default_factory=list)
    old_code: list[DraftLine] = field(default_factory=list)  # those of old that are code outside a code fence
    new: list[_NewLine] = field(default_factory=list)

    @property
    def verdict(self) -> CodeFontVerdict | None:
        old, new = [line for line in self.old if line.text.strip()], [line for line in self.new if line.text.strip()]
        if not self.old_code or not new:
            return None
        text = "\n".join(_words(line.text) for line in new)
        for line in (line for line in new if line.mark):
            before = self.old_code if line.has_old_line else old
            if line.mark.startswith("#"):
                is_new_kind = not any((was.mark or was.hidden_mark).startswith("#") for was in before)
            else:
                is_new_kind = not any(was.is_item for was in before)
            if is_new_kind:
                return CodeFontVerdict("dropped", text)
        is_in_doubt = len(new) != len(old) and not all(line.is_code for line in new)
        return CodeFontVerdict("kept", text, in_doubt=is_in_doubt)


def _has_other_words(line: DraftLine, now: str) -> bool:
    """Whether the new line differs in more than its mark, and the number of spaces behind that."""
    old, now = (_WIDE_ITEM_RE.sub(LIST_MARKER, text) for text in (line.text, now))
    return _words(old) not in (_words(now), _TYPED_NUMBER_RE.sub("", now))


class _ChangeFinder:
    """Finds the changes that turn a doc's lines into the new ones, as a doc_change_list, and the lines that can't be made this way, with the reason.

    New text is collected by its doc index first, because several changes can add some at one place.
    """

    def __init__(
        self,
        raw: dict[str, Any],
        lines: list[DraftLine],
        *,
        names: DocNameLinker,
        is_edit: bool,
        edits_header: bool,
        tab_id: str | None,
        tab_id_only: bool,
    ) -> None:
        doc_tab, _ = select_tab(raw, tab_id=tab_id, id_only=tab_id_only)
        body = doc_tab.get("body", {}).get("content", [])
        self.text, self.starts, *_, self.links = _build_char_index_map_with_links(body, skip_suggested_insertions=is_edit)
        self.position_of = {index: pos for pos, index in enumerate(self.starts)}  # without what is pending deletion, which the draft shows
        self.body = body
        self.list_marks = shown_list_marks(body, doc_tab.get("lists") or {})
        self.place_at = functools.cache(lambda index: paragraph_at(raw, index, tab_id=tab_id, tab_id_only=tab_id_only))  # it walks the whole doc
        self.settle_at = functools.partial(settle_insertion, raw, tab_id=tab_id, tab_id_only=tab_id_only)
        self.names = names
        self.is_edit = is_edit
        self.chips = {at for line in lines for part in (line, *line.cells) for at in part.chips}
        self.types_indented = _keeps_marks_as_typed(raw)  # the lines of a file's exact text
        self.edits_header = edits_header  # directly, also where the rest is suggested
        self.restyled_runs = _runs_with_style_suggestion(body)
        self.comments = _open_comments(raw, doc_tab)
        self.removed: set[int] = set()  # the doc indexes of the characters that go or are typed again
        blocks = [el for el in body if "sectionBreak" not in el or el.get("startIndex")]
        self.above_block = {el["endIndex"] - 1 for el, below in itertools.pairwise(blocks) if "paragraph" in el and "paragraph" not in below}
        self.lines = lines
        self.fences: list[str | None] = [None]  # the typed code fence that is open above each line of the doc
        for line in lines:
            self.fences.append(fence_after(line.text, self.fences[-1]))
        self.added: dict[int, list[str]] = {}
        self.reworded_code: set[int] = set()  # the numbers of the lines of code that get other words
        self.new_fences: list[str | None] = [None]  # the code fence that is open above each new line
        self.verdicts: dict[int, CodeFontVerdict] = {}  # by the number of the old line whose words change
        self.verdicts_above: dict[int, CodeFontVerdict] = {}  # on the lines that are added above an old line, by its number
        self.inserts: dict[int, dict[str, Any]] = {}  # doc index -> the text to add there, and the options of its change
        self.restyled: set[int] = set()  # the numbers of the lines that get another kind
        self.found = DraftChanges()
        self._verdict: dict[str, CodeFontVerdict] = {}  # the field for the changes that write the new line in hand

    def find(self, new: Sequence[_ComparedLine], to: LineChanges) -> DraftChanges:
        """The changes that make new of the doc's lines. to says which lines change."""
        originals = [line.original for line in new]
        self.added = to.added
        gone = {n for n, now in to.now.items() if now is None}
        fenced = _fenced_lines(new)
        for line in new:
            self.new_fences.append(fence_after(line, self.new_fences[-1]))
        self._judge_code_font(originals, fenced, to)
        at = 0  # the number of the new line
        for n in range(len(self.lines) + 1):
            is_kept = n < len(self.lines) and n not in gone  # added lines can take the place of one that goes, which isn't in gone then
            if added := originals[at : at + len(to.added.get(n, []))]:
                self._add_lines(n, added, fenced[at : at + len(added)], gone, at)
                at += len(added)
            if is_kept:
                if fenced[at] and self.fences[n] is None and self.lines[n].mark:
                    self.found.refuse(
                        self.lines[n].text, "In the doc this is a real heading or list item, so it can't be code. Leave it out of the code fence."
                    )
                elif n in to.now:
                    self._change_line(n, originals[at], at, is_fenced=fenced[at])
                at += 1
        self._verdict = {}
        for n in sorted(gone):
            if self._ends_code_block(n, gone):
                self.found.refuse(self.lines[n].text, _CODE_BLOCK_GONE)
            else:
                self._remove_line(n, gone)
        for index, insert in self.inserts.items():
            self._make_insert(index, insert)
        return self.found

    def _judge_code_font(self, new: Sequence[str], fenced: Sequence[bool], to: LineChanges) -> None:
        """Find what new lines do with the code font of whole lines that they replace.

        Lines that change, go or come right after each other are judged as if one change replaced them all: see Replacement.code_font. Those in
        one of Google's code blocks stay code, and separate what is above them from what is below.
        """
        self.reworded_code = {n for n, now in to.now.items() if now is not None and self._was_code(n) and _has_other_words(self.lines[n], now)}
        new = [line if is_fenced else _WIDE_ITEM_RE.sub(LIST_MARKER, line) for line, is_fenced in zip(new, fenced, strict=True)]
        runs = [_ChangedRun()]
        gone = {n for n, now in to.now.items() if now is None}
        is_item = lambda line: line.number or line.hidden_mark == _NUMBER
        off_list = {self.lines[n].start for n, now in to.now.items() if is_item(self.lines[n]) and (now is None or not _TYPED_NUMBER_RE.match(now.original))}
        settle_at = functools.partial(self.settle_at, without_items=off_list)
        at = 0  # the number of the new line
        for n in range(len(self.lines) + 1):
            added = len(to.added.get(n, []))
            here = slice(at, at + added)
            at += added
            if added and n in self.reworded_code and self._go_on_with_list(new[here], fenced[here], self._line_above(n, gone)):
                self.reworded_code.discard(n)  # they come right behind the item, not at the start of line n, and take no font from it
            elif added:
                runs[-1].added_above.append(n)
                below = new[at] if to.now.get(n) is not None and not fenced[at] else ""
                runs[-1].new += map(_NewLine, new[here], self._marks_of_added(n, new[here], fenced[here], gone, settle_at, below=below), fenced[here])
                if self._go_into_block(n, gone):
                    runs.append(_ChangedRun())
            line = self.lines[n] if n < len(self.lines) else None
            now = None if line is None or (n in to.now and to.now[n] is None) else new[at]
            is_judged = line is not None and n in to.now and not line.cells and line.newline_at is not None and not self._is_code(line.newline_at)
            if not is_judged or now is not None and self._is_ordinary(n):
                runs.append(_ChangedRun())
            elif now is None or _has_other_words(line, now):
                was_code = self._was_code(n)
                runs[-1].numbers.append(n)
                runs[-1].old.append(line)
                if was_code:
                    runs[-1].old_code.append(line)
                if now is not None:
                    mark = self._mark_of(now, line, is_fenced=fenced[at]) if was_code else ""
                    runs[-1].new.append(_NewLine(now, mark, fenced[at], has_old_line=True))
            at += now is not None
        judged = [(run, verdict) for run in runs if (verdict := run.verdict)]
        self.verdicts = {n: verdict for run, verdict in judged for n in run.numbers if verdict.in_doubt}
        self.verdicts_above = {n: verdict for run, verdict in judged for n in run.added_above}

    def _go_on_with_list(self, new: Sequence[str], fenced: Sequence[bool], above: int) -> bool:
        """Whether new lines without a mark come below a list item that FILE shows without one, a nested or lettered one: they join its list."""
        item = self.lines[above] if above >= 0 else None
        has_marks = any(_MARK_RE.match(line) or NUMBERED_LINE_RE.match(line) or fence_after(line, None) for line in new) or any(fenced)
        return item is not None and item.is_item and not {item.mark, item.hidden_mark} & {*_LIST_MARKS} and not has_marks

    def _was_code(self, n: int) -> bool:
        """Whether line n of the doc is a line of code, and neither in a code fence nor in one of Google's code blocks."""
        return self._is_outside_code(n) and self._has_code_font(self.lines[n])

    def _is_ordinary(self, n: int) -> bool:
        return self._is_outside_code(n) and not self._has_code_font(self.lines[n])

    def _is_outside_code(self, n: int) -> bool:
        newline_at = self.lines[n].newline_at
        return self.fences[n] is None and newline_at is not None and not self._is_code(newline_at)

    def _has_code_font(self, line: DraftLine) -> bool:
        """Whether it is code. A green glossary term has the same font."""
        if line.newline_at is None or not has_code_font(self.body, TextRange(line.start, line.newline_at)):
            return False
        return not self.names.takes_green(text_around(self.body, line.start, line.newline_at))

    def _take_verdict(self, verdict: CodeFontVerdict | None, at: int) -> None:
        """Give this verdict to the changes that follow, whose text starts with new line at."""
        self._verdict = {"code_font_verdict": replace(verdict, fence=self.new_fences[at])} if verdict else {}

    def _starts_with_reworded_code(self, n: int) -> bool:
        """Whether new lines above line n go in at its start, not behind the line above, because they replace code together with its new words.

        There they have the font of code, which a dropped verdict takes off those outside a code fence.
        """
        return n in self.reworded_code and self.lines[n].start in self.position_of and self._starts_with_text(self.lines[n])

    def _go_into_block(self, n: int, gone: Collection[int]) -> bool:
        """Whether new lines above line n go in at the end of a line in one of Google's code blocks: see _add_lines."""
        above = self._line_above(n, gone)
        newline_at = self.lines[above].newline_at if above >= 0 else None
        return newline_at is not None and self._is_code(newline_at) and not (n < len(self.lines) and self._starts_with_reworded_code(n))

    def _line_above(self, n: int, gone: Collection[int]) -> int:
        """The number of the line that new lines above line n come right below, or -1."""
        above = n - 1
        while above in gone and not self._follows_block(above):  # the line that ends one of Google's code blocks stays, or they would land in the block
            above -= 1
        return above

    # One line

    def _change_line(self, n: int, new: str, at: int, *, is_fenced: bool) -> None:
        """Make new, which is new line at, of the doc's line n."""
        old = self.lines[n]
        self._take_verdict(self.verdicts.get(n), at)
        if is_fenced or fence_after(new, None) is not None:
            self._verdict = {}  # it stays code
        if old.cells:
            self._change_row(old, new)
            return
        if old.newline_at is None:
            return  # the row of dashes below a table's first row
        new = re.sub(r"^\d+\.(?: |$)", _NUMBER, new) if old.number else new
        if old.holds_more and not old.words:
            self.found.refuse(new, _HOLDS_MORE)
            return
        if new.strip() in (_RULE_LINE, _HIDDEN_LINE) and not is_fenced and not self._is_code(old.newline_at):
            self.found.refuse(new, _NO_SUCH_LINE)
            return
        if not is_fenced and not self._is_code(old.newline_at):
            new = _WIDE_ITEM_RE.sub(LIST_MARKER, new)
        if old.hidden_mark and not _MARK_RE.match(new):
            what = "a heading" if old.hidden_mark != LIST_MARKER else "a list item"
            why = f"In the doc this line is {what}, which the draft can't show. Start it with {old.hidden_mark!r}, or put the words in a new line below it."
            self.found.refuse(new, why)
            return
        is_indented = _INDENTED_ITEM_RE.match(new) and not _INDENTED_ITEM_RE.match(old.text) and not self.types_indented
        if is_indented and not is_fenced and not self._is_code(old.newline_at):
            self.found.refuse(new, _INDENTED)
            return
        typed_mark = _MARK_RE.match(new) or (None if NUMBERED_LINE_RE.match(old.text) else NUMBERED_LINE_RE.match(new))
        if typed_mark and not old.text.startswith(typed_mark[0]) and is_fenced != (self.fences[n] is not None) and not self._is_code(old.newline_at):
            self.found.refuse(new, _OTHER_FENCE)
            return
        if not old.text:
            self._insert_lines(old.newline_at, new, new)
            return
        mark = self._mark_of(new, old, is_fenced=is_fenced)
        if mark == LIST_MARKER != old.mark and old.is_nested:
            self.found.refuse(new, _NESTED)
            return
        cut = len(old.mark)
        second = _MARK_RE.match(new[len(mark) :])
        if mark and second and not old.text[cut:].startswith(second[0]):
            self.found.refuse(new, _SECOND_MARK)
            return
        if mark != old.mark:
            self.restyled.add(n)
            kind = {"": "normal_text", LIST_MARKER: "bullet"}.get(mark, f"h{len(mark) - 1}")
            self._set_kind(old, kind, new)
        # A plain line whose words get a number would become an item, and only some of several such lines, because each line is a change of its own. An
        # item's or a bullet's words would lose the number. So the number is a change apart, which stays typed.
        cut_new, words = len(mark), old.text[cut:]
        number = (ITEM_LINE_RE if mark == _NUMBER else NUMBERED_LINE_RE).match(new[cut_new:])
        lines_above = len(self.inserts.get(old.start, {"text": ""})["text"])  # new lines that go in at the same place
        if number and not is_fenced and not self._is_code(old.newline_at):
            if words.startswith(number[0]):
                cut, cut_new = cut + number.end(), cut_new + number.end()
            elif not NUMBERED_LINE_RE.match(words):
                self._insert_lines(old.start, number[0], new)
                cut_new += number.end()
                if not mark:
                    self.found.typed_numbers.append(new)
        self._change_words(DraftLine(old.text[cut:], old.at[cut:], old.newline_at), new[cut_new:], new, in_front=old.at[:cut])
        insert = self.inserts.get(old.start)
        if mark == _NUMBER and insert and ITEM_LINE_RE.match(insert["text"][lines_above:]):
            insert["text"] = (
                insert["text"][:lines_above] + old.number + insert["text"][lines_above:]
            )  # the planner takes one number off text in front of an item's words

    def _set_kind(self, paragraph: DraftLine, kind: str, line: str) -> None:
        pos = next((self.position_of[at] for at in paragraph.at if at in self.position_of), None)
        if pos is None:
            self.found.refuse(line, _PENDING)
        else:
            end = self._unbroken_end(pos, pos + _ANCHOR_LENGTH)
            end = next((n for n in range(pos + 1, end) if self.starts[n] not in paragraph.at), end)  # not into a suggested insertion
            self._change("paragraph_kind_set", pos, end, line, kind=kind)

    def _is_code(self, index: int) -> bool:
        """Whether it is in one of Google's own code blocks, where every mark stays as typed."""
        return self.place_at(index).in_code_block

    def _mark_of(self, new: str, old: DraftLine, *, is_fenced: bool) -> str:
        """The mark that makes the new line a heading or bullet, or "" if there is none or it is only typed there."""
        found = _MARK_RE.match(new)
        mark = found[0] if found else ""
        if not mark or mark == old.mark:
            return mark
        place = self.place_at(old.start)
        is_typed = is_fenced or place.in_code_block or not old.mark and old.text.startswith(mark) or mark != LIST_MARKER and not place.takes_headings
        return "" if is_typed else mark

    def _marks_of_added(
        self, n: int, new: Sequence[str], fenced: Sequence[bool], gone: Collection[int], settle_at: Callable[[int, str], SettledText], *, below: str
    ) -> list[str]:
        """The same for lines that are added above line n of the doc, which becomes below. A number there can also join the list beside it."""
        above = self._line_above(n, gone)
        newline_at = self.lines[above].newline_at if above >= 0 else None
        text = "\n".join(new)
        if newline_at is not None and not (n < len(self.lines) and self._starts_with_reworded_code(n)):  # see _add_lines
            settled, first = settle_at(newline_at, "\n" + text), 1
        elif n < len(self.lines):
            settled, first = settle_at(self.lines[n].start, f"{text}\n{self._typed_with_number(self.lines[n], below)}"), 0
        else:
            return ["" for _ in new]
        numbers = split_number_marks(settled.text)[1]
        marks = []
        for k, (line, is_fenced) in enumerate(zip(new, fenced, strict=True)):
            found = _MARK_RE.match(line)
            mark = "1. " if first + k in numbers.items | numbers.new_lists else found[0] if found and line[found.end() :].strip() else ""
            marks.append("" if is_fenced or mark.startswith("#") and self.types_indented else mark)
        return marks

    def _typed_with_number(self, old: DraftLine, new: str) -> str:
        """The number that _change_line types in front of a plain line's words, with the new words that go in there too. Or ""."""
        number = NUMBERED_LINE_RE.match(new)
        if not number or NUMBERED_LINE_RE.match(old.text):
            return ""
        words = new[number.end() :]
        parts, _ = self._parts_to_change(old, words)
        return number[0] + ("".join(_TOKEN_RE.findall(words)[: parts[0][3]]) if parts and parts[0][:3] == [0, 0, 0] else "")

    def _change_row(self, old: DraftLine, new: str) -> None:
        cells = _row_cells(new)
        if len(cells) != len(old.cells):
            self.found.refuse(new, f"The table has {len(old.cells)} columns, and this line {len(cells)}. Write | inside a cell as \\|.")
            return
        for cell, text in zip(old.cells, cells, strict=True):
            if cell.text.strip() == text:
                continue
            if cell.holds_more and not (cell.text.strip() and text):  # the words would stand beside what the draft doesn't show, or leave it alone there
                self.found.refuse(new, _CELL_HOLDS_MORE)
            else:
                self._change_words(cell, text, new)

    def _parts_to_change(self, old: DraftLine, new: str) -> tuple[list[list[int]], bool]:
        """The parts that differ, each as the numbers of its first token and the one behind it, in old and in new. And whether all words are written anew."""
        tokens, new_tokens = _TOKEN_RE.findall(old.text), _TOKEN_RE.findall(new)
        offsets = [0, *itertools.accumulate(map(len, tokens))]
        parts: list[list[int]] = []
        found = _changed_parts(tokens, new_tokens)
        is_rewritten = not old.chips and _is_rewritten(old.text, new)
        if is_rewritten and any(a1 < a2 for a1, a2, _, _ in found):  # all of it at once, but for a mark that is typed in both
            typed = 2 if (mark := _MARK_RE.match(old.text)) and new.startswith(mark[0]) and tokens[:2] == new_tokens[:2] else 0
            found = [(typed, len(tokens), typed, len(new_tokens))]
        for part in found:
            between = slice(offsets[parts[-1][1]], offsets[part[0]]) if parts else slice(0)
            # Only spaces or punctuation are between them, and not the break between two paragraphs of a table cell.
            breaks = [at for at in old.at[between] if at != _NO_MARK and (at not in self.position_of or self.text[self.position_of[at]] == "\n")]
            if parts and not breaks and not any(char.isalnum() for char in old.text[between]):
                parts[-1][1], parts[-1][3] = part[1], part[3]
            else:
                parts.append(list(part))
        return parts, is_rewritten

    def _change_words(self, old: DraftLine, new: str, line: str, in_front: Sequence[int] = ()) -> None:
        """Change only the words that differ, so that links, formatting and comments on the others stay.

        ``in_front`` has the doc indexes of what stays in front of old in the same line.
        """
        tokens, new_tokens = _TOKEN_RE.findall(old.text), _TOKEN_RE.findall(new)
        offsets = [0, *itertools.accumulate(map(len, tokens))]
        parts, is_rewritten = self._parts_to_change(old, new)
        verdict = self._verdict.get("code_font_verdict")
        given = {}  # to warn of the font, also when only some words change
        if verdict and verdict.code_font == "kept":
            given = self._verdict
        elif verdict and self._has_code_font(old):
            ends = [0, *(offsets[a2] for _, a2, _, _ in parts)]
            starts = [*(offsets[a1] for a1, *_ in parts), len(old.at)]
            kept = [in_front, *(old.at[start:end] for start, end in zip(ends, starts, strict=True))]  # apart, because new words may go in between
            line_start = min((index for index in (*in_front, *old.at) if index != _NO_MARK), default=old.start)
            given = {"code_font_verdict": replace(verdict, line_start=line_start, staying=tuple(words for part in kept for words in self._words_by_link(part)))}
            if not parts and line_start in self.inserts:  # only a typed number is new
                self._insert(line_start, "", line, **given)
        for a1, a2, b1, b2 in parts:
            text = "".join(new_tokens[b1:b2])
            if a1 == a2:  # right behind the character before it, or in front of the first one
                before = next((n for n in reversed(range(offsets[a1])) if old.at[n] != _NO_MARK), None)
                self._insert(old.start if before is None else old.at[before] + utf16_len(old.text[before]), text, line, **given)
                continue
            had_link = any(_LINK_TOKEN_RE.fullmatch(t) for t in tokens[a1:a2])
            more = {**({"preserve_link": False} if had_link else {}), **(given or (self._verdict if is_rewritten else {}))}
            self._replace(old.at[offsets[a1] : offsets[a2]], text, line, **more)

    def _words_by_link(self, at: Sequence[int]) -> list[tuple[int, int, bool]]:
        """The doc ranges of these characters of one line, and whether each has a link. A range ends where a link starts or ends, or something hidden stands."""
        ranges: list[tuple[int, int, bool]] = []
        for pos in (self.position_of[index] for index in at if index in self.position_of):
            start, end, is_link = self.starts[pos], self._end_before(pos + 1), bool(self.links[pos])
            if ranges and ranges[-1][1:] == (start, is_link):
                start = ranges.pop()[0]
            ranges.append((start, end, is_link))
        return ranges

    # Whole lines

    def _add_lines(self, n: int, new: list[str], fenced: list[bool], gone: set[int], at: int) -> None:
        """Add lines above line n of the doc. The first is new line at."""
        self._take_verdict(self.verdicts_above.get(n), at)
        above = self._line_above(n, gone)
        gone.discard(above)
        is_with_code = n < len(self.lines) and self._starts_with_reworded_code(n)
        place = n if is_with_code else above + 1
        table = above - 1 if above > 0 and self.lines[above].newline_at is None and not self.lines[above].cells else above  # over the row of dashes
        rows = 0
        if above >= 0 and self.lines[table].cells:
            while rows < len(new) and _is_row(new[rows]) and not (rows + 1 < len(new) and _is_rule_row(new[rows + 1])):
                rows += 1
            self._add_rows(self.lines[table], new[:rows])
        new, fenced = new[rows:], fenced[rows:]
        if not new:
            return
        newline_at = self.lines[above].newline_at if above >= 0 else None
        below = self.lines[place] if place < len(self.lines) else None
        lands_at = newline_at if newline_at is not None else below.start if below else 0
        is_code = self._is_code(lands_at)
        if not is_code:
            new = [line if is_fenced else _WIDE_ITEM_RE.sub(LIST_MARKER, line) for line, is_fenced in zip(new, fenced, strict=True)]
        is_typed_table = is_code or above >= 0 and self.lines[above].newline_at is not None and _is_row(self.lines[above].text)
        if not is_typed_table and (table_line := next((line for line, is_fenced in zip(new, fenced, strict=True) if _is_row(line) and not is_fenced), None)):
            self.found.refuse(table_line, "A new table can't be added this way. Ask tools_manager to add it, and leave it out of the draft.")
            return
        text = "\n".join(new)
        for line, is_fenced, is_written_fenced in zip(new, fenced, _fenced_lines(new, self.fences[place]), strict=True):
            if line.strip() in (_RULE_LINE, _HIDDEN_LINE) and not is_fenced and not is_code:
                self.found.refuse(line, _NO_SUCH_LINE)
                return
            if _INDENTED_ITEM_RE.match(line) and not is_fenced and not is_code and not self.types_indented:
                self.found.refuse(line, _INDENTED)
                return
            if (mark := _MARK_RE.match(line)) and _MARK_RE.match(line[mark.end() :]) and not is_fenced and not is_code:
                self.found.refuse(line, _SECOND_MARK)
                return
            if is_fenced != is_written_fenced and (_MARK_RE.match(line) or NUMBERED_LINE_RE.match(line)) and not is_code:
                self.found.refuse(line, _OTHER_FENCE)
                return
        if newline_at is not None and newline_at not in self.position_of:
            if not self._is_wholly_pending(above):
                self.found.refuse(new[0], _PENDING)
                return
            newline_at = None  # below a paragraph that is pending deletion as a whole, they go in front of the next one
        adds_items = any(line.startswith(LIST_MARKER) and not is_fenced for line, is_fenced in zip(new, fenced, strict=True)) and not is_code
        ends_list = {"ends_list": True} if below and ({below.mark, below.hidden_mark} & {*_LIST_MARKS} or adds_items and below.is_item) else {}
        is_typed_item = above >= 0 and self.lines[above].is_item and any(map(_INDENTED_ITEM_RE.match, new))
        is_off_list = is_typed_item or above >= 0 and bool({self.lines[above].mark, self.lines[above].hidden_mark} & {*_LIST_MARKS})
        if newline_at is not None and self._follows_block(above) and above == len(self.lines) - 1:
            if self.lines[above].hidden_mark:  # it would make a heading or list item of the text
                self._insert_lines(newline_at, text + "\n", new[0], **({"ends_list": True} if self.lines[above].hidden_mark in _LIST_MARKS else {}))
                return
            # The empty line that Google keeps at the end takes the new text, below any that was added above it.
            self._insert_lines(newline_at, "\n" + text if newline_at in self.inserts else text, new[0])
            return
        if below and is_with_code:
            self._insert_lines(below.start, text + "\n", new[0], **({"ends_list": True} if is_off_list else ends_list))
            return
        if newline_at is not None and not self._follows_block(above):
            self._insert_lines(newline_at, "\n" + text, new[0], **({"ends_list": True} if is_off_list else {}))
            return
        if below is None or below.newline_at is None or not self._starts_with_text(below):
            if newline_at is not None and not self.lines[above].hidden_mark:  # the empty line between two tables takes the new text
                self._insert_lines(newline_at, "\n" + text if newline_at in self.inserts else text, new[0])
                return
            self.found.refuse(new[0], "There is no text just above or below this place to put the new lines beside. Add them to a line that has text.")
        elif (
            place in gone and not (below.holds_more or below.chips) and (below.text or not below.hidden_mark)
        ):  # its paragraph takes the last of the new lines, so that no empty one is left
            gone.discard(place)
            if len(new) > 1:
                self._insert_lines(below.start, "\n".join(new[:-1]) + "\n", new[0], **ends_list)
            self._change_line(place, new[-1], at + rows + len(new) - 1, is_fenced=fenced[-1])
        elif not below.text and not below.hidden_mark and place == len(self.lines) - 1:  # the empty line that ends a doc below a table
            self._insert_lines(below.start, text + "\n" if self.added.get(place + 1) else text, new[0])
        else:
            self._insert_lines(below.start, text + "\n", new[0], **ends_list)

    def _insert_lines(self, index: int, text: str, line: str, **more: Any) -> None:
        self._insert(index, text, line, **more, **self._verdict)

    def _add_rows(self, above: DraftLine, rows: list[str]) -> None:
        cell = next((c for c in above.cells if c.words), None)
        pos = next((self.position_of[at] for c in above.cells for at in c.at if at in self.position_of), None)
        for row in rows:
            cells = _row_cells(row)
            if _is_rule_row(row):
                continue
            if above.no_row_below:
                self.found.refuse(row, above.no_row_below)
            elif cell is None:
                self.found.refuse(row, "The row above is empty, so the new one can't be placed. Fill the row above first.")
            elif len(cells) != len(above.cells):
                self.found.refuse(row, f"The table has {len(above.cells)} columns, and this row {len(cells)}. Write | inside a cell as \\|.")
            elif pos is None:
                self.found.refuse(
                    row, "The row above is pending deletion or holds only smart chips, so the new one can't be placed. Put it below a row that has text."
                )
            else:
                self._change("table_row_insert", pos, self._unbroken_end(pos, pos + _ANCHOR_LENGTH), row, cells=cells)

    def _ends_code_block(self, n: int, gone: set[int]) -> bool:
        """Whether line n is the last one of a code block of Google's that goes as a whole."""

        def is_code(line: DraftLine) -> bool:
            return line.newline_at is not None and self._is_code(line.newline_at)

        if not is_code(self.lines[n]) or n + 1 < len(self.lines) and is_code(self.lines[n + 1]):
            return False
        while n >= 0 and is_code(self.lines[n]):
            if n not in gone:
                return False
            n -= 1
        return True

    def _remove_line(self, n: int, gone: set[int]) -> None:
        line = self.lines[n]
        if line.cells:
            self.found.refuse(line.text, "A table row can't be deleted this way. gdocs_tools__runbook, under Gotchas, says how. Put it back in the draft.")
        elif line.holds_more or line.chips:
            self.found.refuse(line.text, _HOLDS_MORE)
        elif any(start <= (line.newline_at or 0) < end for start, end in self.restyled_runs):
            self.found.refuse(line.text, _RESTYLED)
        elif line.newline_at is not None:
            if n + 1 < len(self.lines) and line.newline_at not in self.above_block:
                self._replace((*line.at, line.newline_at), "", line.text)
            elif self._can_end_line_above(n, gone):
                self._replace((self.lines[n - 1].newline_at or 0, *line.at), "", line.text)
            elif line.words:  # an empty line stays, as above a table, where Google needs one
                self._replace(line.at, "", line.text)
                if self.place_at(line.newline_at).kind != "normal_text":
                    self._set_kind(line, "normal_text", line.text)

    def _can_end_line_above(self, n: int, gone: set[int]) -> bool:
        """Whether the doc's last line break, which can't be deleted, can end the last line that stays.

        That line then takes on the last line's kind, so it must have the same. New text must not stand between them.
        """
        kept = self.lines[n - 1] if n and n + 1 == len(self.lines) and n - 1 not in gone else None
        if (
            kept is None
            or kept.newline_at not in self.position_of
            or kept.newline_at + 1 != self.lines[n].start
            or kept.kind != self.lines[n].kind
            or n - 1 in self.restyled
        ):
            return False
        return not any(kept.newline_at <= index <= (self.lines[n].newline_at or 0) for index in self.inserts)

    def _is_wholly_pending(self, n: int) -> bool:
        """Whether the line goes as a whole, with its line break, when what is pending is accepted, and leaves no piece of one above behind."""
        while n >= 0 and (newline_at := self.lines[n].newline_at) is not None and newline_at not in self.position_of:
            if self.lines[n].holds_more or self.lines[n].chips or any(at in self.position_of for at in self.lines[n].at):
                return False
            n -= 1
        return True

    def _follows_block(self, n: int) -> bool:
        """Whether an empty line comes right after a table, or holds the edge of one of Google's code blocks, a character that the text leaves out."""
        index = self.lines[n].newline_at or 0
        pos = self.position_of.get(index, 0)
        return not self.lines[n].text and not self.lines[n].holds_more and pos > 0 and self._end_before(pos) != index

    def _starts_with_text(self, line: DraftLine) -> bool:
        return line.start not in line.chips and (not line.holds_more or self.place_at(line.start).at_start)

    # Places in the doc

    def places_of(self, words: str) -> list[int]:
        """The doc index of each match that doc_change_list_apply counts."""
        return [self.starts[pos] for pos, _ in find_needle_positions(self.text, self.starts, words, self.list_marks)]

    def _end_before(self, pos: int) -> int:
        """The doc index just behind the character before this one."""
        return self.starts[pos - 1] + utf16_len(self.text[pos - 1])

    def _is_unbroken(self, pos: int, end: int) -> bool:
        """Whether nothing that the text leaves out stands between these characters."""
        return all(self._end_before(n) == self.starts[n] for n in range(pos + 1, end))

    def _unbroken_end(self, pos: int, most: int) -> int:
        """The end of the text from pos on, up to a line break, a picture or the like."""
        end = pos + 1
        while end < min(most, len(self.text)) and self.text[end] != "\n" and self._is_unbroken(end - 1, end + 1):
            end += 1
        return end

    def _insert(self, index: int, text: str, line: str, **more: Any) -> None:
        insert = self.inserts.setdefault(index, {"text": "", "line": line})
        verdicts = [v for v in (insert.get("code_font_verdict"), more.get("code_font_verdict")) if v]
        if verdicts:  # the code fence is the one above all of the text
            words = max(verdicts, key=lambda v: len(v.staying))
            more["code_font_verdict"] = replace(verdicts[0], line_start=words.line_start, staying=words.staying)
        insert |= {"text": insert["text"] + text, **more}

    def _make_insert(self, index: int, insert: dict[str, Any]) -> None:
        line, more = insert["line"], {k: v for k, v in insert.items() if k != "line"}
        start = pos = bisect.bisect_left(self.starts, index)
        while (
            start > max(0, pos - _ANCHOR_LENGTH) and self.text[start - 1] != "\n" and self._end_before(start) == (index if start == pos else self.starts[start])
        ):
            start -= 1
        if start < pos:
            self._change("insert_after", start, pos, line, **more)
        elif self.starts[pos] != index:  # it is inside what is pending deletion, or in front of a picture that starts a paragraph
            self.found.refuse(line, _BEFORE_CHIP if index in self.chips else _PENDING)
        else:
            self._change("insert_before", pos, self._unbroken_end(pos, pos + _ANCHOR_LENGTH) if self.text[pos] != "\n" else pos + 1, line, **more)

    def _replace(self, at: Sequence[int], text: str, line: str, **more: Any) -> None:
        """Replace the characters with these doc indexes, if they stand side by side in the doc and none is pending deletion."""
        at = [index for index in at if index != _NO_MARK]
        pos = self.position_of.get(at[0]) if at else None
        if pos is None or self.starts[pos : pos + len(at)] != at:
            self.found.refuse(line, _PENDING if self.chips.isdisjoint(at) else _NO_SUCH_CHIP)
        elif any(start <= index < end for index in at for start, end in self.restyled_runs):
            self.found.refuse(line, _RESTYLED)
        else:
            if self.is_edit or self.edits_header and is_header_only(self.body, at[0], at[-1] + 1, text):
                self.removed.update(at)
            self._change("replace", pos, pos + len(at), line, text=text, **more)

    def comments_without_words(self) -> list[str]:
        """The words of each open comment that the changes take off all of them."""
        return [quote for quote, places in self.comments if places <= self.removed]

    def _change(self, op: str, pos: int, end: int, line: str, **more: Any) -> None:
        """Add a change that finds the text from pos to end, with nothing hidden inside."""
        found = self.text[pos:end]
        if not self._is_unbroken(pos, end):
            self.found.refuse(line, _PENDING)
            return
        if any(_BRACKETS_IN_LINK_RE.search(text) for text in (more.get("text", ""), *more.get("cells", ()))):
            self.found.refuse(line, "A link can't be written this way when its words hold brackets. Leave it as it was, or give it words without brackets.")
            return
        if any(set(_CHIP_RE.findall(text)) - set(_CHIP_RE.findall(found)) for text in (more.get("text", ""), *more.get("cells", ()))):
            self.found.refuse(line, _NO_SUCH_CHIP)
            return
        # "- x" is found only as a real bullet when there is one. Then other text around the same place has to do.
        while pos not in (hits := [at for at, _ in find_needle_positions(self.text, self.starts, found, self.list_marks)]):
            if op == "insert_after" and end - pos > 1:
                pos += 1
            elif op in ("insert_before", "paragraph_kind_set", "table_row_insert") and end - pos > 1:
                end -= 1
            elif op == "replace" and pos and self.text[pos - 1] != "\n" and self._is_unbroken(pos - 1, pos + 1):
                pos -= 1
                more["text"] = self.text[pos] + more["text"]
            else:
                why = "These words can't be told from a list item elsewhere in the doc. Leave them as they were, and use doc_change_list_apply with more text."
                self.found.refuse(line, why)
                return
            found = self.text[pos:end]
        if op == "replace" and len(hits) > 1 and not self.is_edit and is_header_only(self.body, self.starts[pos], self.starts[end], ""):
            # With an occurrence, a change to the header would only be suggested, so more of the line in front goes with it.
            def is_only_match(first: int) -> bool:
                return find_needle_positions(self.text, self.starts, self.text[first:end], self.list_marks) == [(first, end - first)]

            first = pos
            while not is_only_match(first) and first and self.text[first - 1] != "\n" and not self.links[first - 1] and self._is_unbroken(first - 1, first + 1):
                first -= 1
            if is_only_match(first):
                more["text"], hits, pos = self.text[first:pos] + more["text"], [first], first
            found = self.text[pos:end]
        self.found.changes.append({"op": op, "find": found, **more, **({"occurrence": hits.index(pos) + 1} if len(hits) > 1 else {})})


def _fenced_lines(lines: Sequence[str], fence: str | None = None) -> list[bool]:
    """Whether each line is inside a typed code fence, or closes one. fence is the one that is open above them."""
    fenced = []
    for line in lines:
        was = fence
        fence = fence_after(line, fence)
        fenced.append(was is not None)
    return fenced


def _without_added_blank_lines(old: Sequence[str], new: list[str]) -> list[str]:
    """Drop the empty lines that were added, unless the doc itself has them between its paragraphs, or they are inside a code fence."""
    texts = sum(bool(line.strip()) for line in old)
    if sum(not line.strip() for line in old) * 3 >= texts > 0:
        return new
    fenced = _fenced_lines(new)
    added = {n for _, _, b1, b2 in _changed_parts(old, new) for n in range(b1, b2)}
    return [line for n, line in enumerate(new) if line.strip() or fenced[n] or n not in added]


def _paths(draft: Path) -> tuple[Path, Path, Path]:
    return draft.with_suffix(".base.json"), draft.with_suffix(".threads.json"), draft.with_suffix(".comments.json")


def save_draft(client: GoogleDocsClient, doc_id_or_url: str, *, folder: Path, tab_id: str | None = None, with_text: bool = False) -> dict[str, Any]:
    """Write a doc's text to TITLE.md in folder, for editing, with a copy to compare it with and the open threads in files beside it."""
    doc_id, tab, tab_id_only = client._resolve_doc_and_tab(doc_id_or_url, tab_id)
    raw = client.get_raw_doc(doc_id, include_comments=True)
    title = str(raw.get("title") or doc_id)
    _, tab = select_tab(raw, tab_id=tab, id_only=tab_id_only)  # its ID, so that the draft goes back to it when tabs are moved or renamed
    tab_id_only = tab is not None
    draft = folder / (re.sub(r"[^\w.-]+", "_", title).strip("_.") + ".md")
    base_file, threads_file, comments_file = _paths(draft)
    if taken := [p for p in (draft, base_file, threads_file, comments_file) if p.exists()]:
        raise ExportTargetExistsError(
            f"Already there: {', '.join(map(str, taken))}. They may hold edits that aren't in the doc yet. Give another --dir, or delete them first."
        )
    names = doc_name_linker(client, doc_id=doc_id, doc_title="")
    lines = draft_lines(raw, tab_id=tab, tab_id_only=tab_id_only, is_short_link=names.is_short_link)
    text = "\n".join(line.shown for line in lines) + "\n"
    threads = {kind: [t for t in raw.get(kind) or [] if isinstance(t, dict) and t.get("status") == "OPEN"] for kind in ("comments", "suggestions")}
    folder.mkdir(parents=True, exist_ok=True)
    draft.write_text(text, encoding="utf-8", newline="")
    base = {"document_id": doc_id, "title": title, "tab_id": tab, "tab_id_only": tab_id_only, "text": text}
    base["numbered"] = [n for n, line in enumerate(lines) if line.number]
    base_file.write_text(json.dumps(base), encoding="utf-8")
    threads_file.write_text(json.dumps(threads, ensure_ascii=False, indent=1), encoding="utf-8")
    return {
        "output_state": "ok",
        "document_id": doc_id,
        "url": doc_url(doc_id),
        "title": title,
        "draft": str(draft),
        "threads": str(threads_file),
        "open_comments": len(threads["comments"]),
        "open_suggestions": len(threads["suggestions"]),
        "cold_read": cold_read_line(raw),
        "next": (
            f"Edit {draft}, then run nn-gdocs --account {client.account} doc_draft_apply {shlex.quote(str(draft))}. The draft leaves pending suggestions out. To comment or "
            f"reply too, first write {comments_file}: a JSON list of the comment and reply changes that doc_change_list_apply --help describes."
        ),
        "warnings": names.warnings,
        **({"text": text} if with_text else {}),
    }


def _load_comments(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        changes = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path} isn't valid JSON: {exc}. Correct it, and run the same command again.") from None
    if not isinstance(changes, list) or not all(isinstance(c, dict) and c.get("op") in ("comment", "reply") for c in changes):
        raise ValueError(f'{path} must hold a JSON list of objects whose "op" is "comment" or "reply". Edit the text in the draft itself.')
    if any("doc" in c for c in changes):
        raise ValueError(f'{path}: a comment or reply beside a draft goes to the draft\'s own doc, so leave "doc" out.')
    return changes


_THREAD_KINDS = (("comments", "commentId", "comment_id"), ("suggestions", "suggestionId", "suggestion_id"))


def _comments_that_cannot_be_posted(
    comments: list[dict[str, Any]], raw: dict[str, Any], lines: Sequence[DraftLine], finder: _ChangeFinder, *, is_changed: bool, is_renumbered: bool
) -> list[tuple[str, str]]:
    """Each such comment or reply, with the reason: what a dry run of the changes can't tell."""
    threads = {key: {thread.get(field) for thread in raw.get(kind) or []} for kind, field, key in _THREAD_KINDS}
    shown = [
        (char, at) for line in lines for part in (line.cells or (line,)) if part.at for char, at in [*zip(part.text, part.at, strict=True), ("\n", _NO_MARK)]
    ]
    shown = [(char, at) for char, at in shown if at not in finder.chips and (at != _NO_MARK or char == "\n")]
    draft_text = "".join(char for char, _ in shown)
    found = []
    for comment in comments:
        words = str(comment.get("find"))
        wrong = [f"The doc has no {key.removesuffix('_id')} {comment[key]}" for key in threads if comment.get(key) and comment[key] not in threads[key]]
        if comment["op"] == "reply" and wrong:
            found.append((str(comment.get("text")), f"{wrong[0]}. TITLE.threads.json has the IDs."))
        elif is_changed and "occurrence" in comment:
            why = "Someone has changed the doc since the draft was saved, so its occurrence may be another one now. Give words that stand there only once."
            found.append((words, why))
        elif is_renumbered and re.search(r"^\d+\. ", words, re.MULTILINE):
            why = (
                "Someone has changed the numbered items since the draft was saved, so this number may be another item's now. Give the words without the number."
            )
            found.append((words, why))
        elif "occurrence" in comment:
            forms = (words, short_links_as_words(words))
            starts = next((at for form in forms if (at := [shown[m.start()][1] for m in re.finditer(re.escape(form), draft_text)])), [])
            if starts != finder.places_of(words):
                why = "A pending suggestion or a list item's mark changes how often these words count. Give words that stand there only once."
                found.append((words, why))
    return found


def apply_draft(client: GoogleDocsClient, draft: Path, *, mode: ChangeMode = "auto", dry_run: bool = False) -> dict[str, Any]:
    """Make the changes that were made in a draft, all of them or none, and keep what others have changed in the doc since it was saved.

    The changes are found against one read of the doc, and the write is tied to it. If the doc changes in between, all of it is done again.
    """
    base_file, _, comments_file = _paths(draft)
    if not base_file.exists():
        raise FileNotFoundError(f"{base_file} isn't there, so the draft can't be compared with the doc. Save a new one with doc_draft_save.")
    base = json.loads(base_file.read_text(encoding="utf-8"))
    comments = _load_comments(comments_file)
    this_doc = base["document_id"] + (f" --tab {base['tab_id']}" if base["tab_id"] else "")
    save_again = f"nn-gdocs --account {client.account} doc_draft_save {this_doc} --dir NEW-FOLDER"
    if base.get("applied"):
        raise ValueError(
            f"{draft} was sent already. If that run ended without a clear answer, its changes may or may not be in the doc: nn-gdocs --account {client.account} "
            f"read {this_doc} shows them, also as suggestions, which a draft leaves out. For more changes, or those that are missing, save a new draft: {save_again}"
        )
    before = base["text"].removesuffix("\n").split("\n")
    after = draft.read_bytes().decode("utf-8").replace("\r\n", "\n").removesuffix("\n").split("\n")
    if not _keeps_marks_as_typed(base):  # there, an empty line is a part of the file's text
        after = _without_added_blank_lines(before, after)
    items = [before[n] for n in base.get("numbered", ())]
    before, after = _numbers_as_marks(before, frozenset(base.get("numbered", ())), after)
    doc_id, tab, tab_id_only = base["document_id"], base["tab_id"], base["tab_id_only"]
    busy = RevisionConflictError(
        f"Someone changed doc {doc_id} during each of the {_ATTEMPTS} tries, so nothing was written. Run the same command again in a few minutes."
    )
    for attempt in range(1, _ATTEMPTS + 1):
        raw = client.get_raw_doc(doc_id, include_comments=True)
        apply = functools.partial(
            apply_doc_change_list, client, default_doc=doc_id, mode=mode, tab_id=tab, expected_revision_id=str(raw.get("revisionId") or "")
        )
        names = doc_name_linker(client, doc_id=doc_id, doc_title=str(raw.get("title") or ""))
        nothing = {"changed": False, "dry_run": dry_run, "document_id": doc_id, "url": doc_url(doc_id), "changes": [], "not_made": [], "conflicts": []}
        nothing |= {"how_to_change": how_to_change(raw, tab, tab_id_only), "cold_read": cold_read_line(raw)}
        lines = draft_lines(raw, tab_id=tab, tab_id_only=tab_id_only, is_short_link=names.is_short_link)
        merged, to, clashes = merge_lines(before, [_ComparedLine(line.text, line.shown) for line in lines], after)
        if clashes:
            conflicts = [dict(zip(("was", "is_now", "yours"), (line.replace(_NUMBER, "") for line in versions), strict=True)) for versions in clashes]
            reasons = [
                f"conflict: someone changed {c['was']!r} to {c['is_now']!r} after the draft was saved, and you to {c['yours']!r}"
                if c["is_now"] != c["yours"]
                else f"conflict: someone made your change to {c['was']!r} too, after the draft was saved, and its words may now stand elsewhere in the doc"
                for c in conflicts
            ]
            reasons.append(
                f"Nothing was written. Save a new draft ({save_again}), and make your changes again in it. This draft stays as it is, so copy from it."
            )
            return {**nothing, "output_state": "refused", "conflicts": conflicts, "reasons": reasons, "warnings": names.warnings}
        is_edit = resolve_write_mode(raw, mode, tab, tab_id_only)[0] == "EDIT"
        finder = _ChangeFinder(raw, lines, names=names, is_edit=is_edit, edits_header=mode == "auto", tab_id=tab, tab_id_only=tab_id_only)
        found = finder.find(merged, to)
        is_changed = before != [line.text for line in lines]
        is_renumbered = items != [line.shown for line in lines if line.number]
        for line, reason in _comments_that_cannot_be_posted(comments, raw, lines, finder, is_changed=is_changed, is_renumbered=is_renumbered):
            found.refuse(line, reason)
        warnings = [
            *names.warnings,
            *(
                f"{line if len(line) <= 200 else line[:200] + '…'!r} gets its number as typed text, not as a numbered list: a draft can't make a line that the doc already has a numbered item."
                + (
                    ""
                    if _keeps_marks_as_typed(base)
                    else " For a real one it takes two drafts: delete the line in the first and, once the doc no longer has it (a suggested deletion must be accepted first), "
                    "add it in a new draft, as 1. or right above or below an item of a numbered list. Its comments go with the old line."
                )
                for line in found.typed_numbers
            ),
            *(
                f"The open comment on {quote!r} isn't attached to any words after this, because the draft changes them all."
                for quote in finder.comments_without_words()
            ),
        ]
        changes = [*found.changes, *comments]
        if changes:
            try:
                planned = apply(changes, dry_run=True)
            except RevisionConflictError:
                if attempt == _ATTEMPTS:
                    raise busy from None
                continue
            for change in planned["changes"]:
                if "reason" in change:
                    sent = changes[change["index"]]
                    if sent["op"] == "comment" and "overlaps change" in change["reason"]:
                        change["reason"] = "The draft changes these words too. Comment on words that it leaves as they are."
                    found.refuse(str(" | ".join(sent["cells"]) if "cells" in sent else sent.get("text") or sent.get("find")).strip("\n"), change["reason"])
        if found.not_made:
            reasons = [f"can't be made: {item['line']!r}: {item['reason']}" for item in found.not_made]
            reasons.append(
                f"Nothing was written. Correct these in {draft} (or in {comments_file.name}, for a comment or reply), and run the same command again."
            )
            return {**nothing, "output_state": "refused", "not_made": found.not_made, "reasons": reasons, "warnings": names.warnings}
        if not changes:
            return {**nothing, "output_state": "applied", "reasons": [], "warnings": names.warnings}
        if dry_run:
            return {**planned, "not_made": [], "conflicts": [], "warnings": list(dict.fromkeys([*planned["warnings"], *warnings]))}
        try:
            result = apply(changes, dry_run=False)
            break
        except RevisionConflictError:
            if attempt == _ATTEMPTS:
                raise busy from None
        except WriteUnconfirmedError:
            base_file.write_text(json.dumps({**base, "applied": True}), encoding="utf-8")
            raise
    if result["changed"]:
        base_file.write_text(json.dumps({**base, "applied": True}), encoding="utf-8")
    reasons = [r for r in result["reasons"] if not r.startswith("Fix the refused changes")]
    if reasons:  # the header edits of a #suggest doc have a write of their own, which can fail after the first
        reasons.append(f"The rest is done. For what is left, save a new draft: {save_again}")
    return {**result, "not_made": [], "conflicts": [], "reasons": reasons, "warnings": list(dict.fromkeys([*result["warnings"], *warnings]))}


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
