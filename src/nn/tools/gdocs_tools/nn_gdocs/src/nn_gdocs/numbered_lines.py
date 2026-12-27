"""Decide what becomes of the numbered lines in new text: items of a list beside them, a new list, or text as typed.

The rules are in tools__contract, section 2, "Numbered lines and numbered lists". The decision is made once for each change, from all of its text and
the paragraphs beside it, and then stands in the text itself: a mark takes the place of the number of each line that becomes an item. So the text can
be cut into the pieces that a write needs, and nothing has to judge a piece again. The marks are characters that Google drops from new text."""

from __future__ import annotations

import itertools
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from nn_gdocs.doc_text_index import (
    LIST_MARKER,
    TextRange,
    _has_deletion_marker,
    _has_insertion_marker,
    _keeps_marks_as_typed,
    fence_after,
    has_plain_numbers,
    numbered_items,
    paragraph_at,
    select_tab,
    split_at_line_breaks,
)

NUMBERED_LINE_RE = re.compile(r"^([1-9]\d{0,2})\. (?=\S)")
_ITEM = "\ue9f2"  # already in the place of an item's words, or becomes one by taking on the list and level of the item that it is put in at
_JOINS_BELOW = "\ue9f3"  # as _ITEM, but the item that it is put in at is the one below
_NEW_LIST = "\ue9f4"
_OFF_LIST = "\ue9f5"  # stays as typed, as normal text also where the lines beside it are items
NUMBER_MARKS = f"{_ITEM}{_JOINS_BELOW}{_NEW_LIST}{_OFF_LIST}"
_WITHOUT_MARKS = dict.fromkeys(map(ord, NUMBER_MARKS))
_SHOWN_CHARS = 60


@dataclass(frozen=True)
class NumberMarks:
    """The lines of new text whose number was settled, by their 0-based number."""

    items: frozenset[int] = frozenset()  # of a list that is there
    new_lists: frozenset[int] = frozenset()  # each group of lines that follow each other is one list
    off_list: frozenset[int] = frozenset()

    @property
    def lines(self) -> frozenset[int]:
        return self.items | self.new_lists | self.off_list

    def runs(self) -> list[tuple[int, int]]:
        """The first and the last line of each new list."""
        return _runs(self.new_lists)

    def below_first(self) -> NumberMarks:
        """The marks of the text without its first line."""
        return NumberMarks(*(frozenset(n - 1 for n in lines if n) for lines in (self.items, self.new_lists, self.off_list)))


NO_NUMBER_MARKS = NumberMarks()


@dataclass(frozen=True)
class ListItem:
    """A paragraph in a list whose top level has plain numbers."""

    list_id: str
    level: int
    number: int | None  # that the doc shows at the top level
    start: int
    end: int  # just behind its line break


@dataclass(frozen=True)
class _Slot:
    """Where a new line lands: in a paragraph of its own (no index), or in an old paragraph, given by an index in it."""

    index: int | None = None
    starts: bool = True  # the line is what that paragraph then starts with
    is_whole: bool = True  # no old text of that paragraph is left beside the line
    old_words: str = ""  # that the line takes the place of


@dataclass
class SettledText:
    """New text with its marks, and which of its lines have to be put in elsewhere to become items."""

    text: str
    above: ListItem | None = None  # the item at whose end the first lines go in
    head: int = 0  # how many lines that is
    below: ListItem | None = None  # the item at whose start the last lines go in
    tail: int = 0
    reasons: list[str] = field(default_factory=list)  # why lines stay as typed
    counted: list[tuple[str, int, bool]] = field(default_factory=list)  # each line that is an item, as typed, the number that it gets, and whether it is new
    item_below: ListItem | None = None  # whose list lines above it join, which works only while it stays an item
    list_id: str = ""  # of those items
    added: int = 0  # how many of them are new
    merged: int = 0  # how many items above the one that stays go into it, when one line takes the place of several

    def warnings(self, shift: int = 0, *, is_edit: bool = False) -> list[str]:
        """With shift, that many items more stand above these, because of other changes in the same write. As a suggestion, merged items still count."""
        merged = self.merged if is_edit else 0
        numbers = [(line, number + shift if is_new else number - merged) for line, number, is_new in self.counted]
        others = [(line, number) for line, number in numbers if int(line.partition(".")[0]) != number]
        if not others:
            return self.reasons
        line, number = others[0]
        rest = f", and {len(others) - 1} more numbered lines below it get other numbers too" if len(others) > 1 else ""
        return [*self.reasons, f"{_shown([line])} is item {number} of its list now{rest}: Google counts the items itself, whatever number is typed."]

    def pieces(self, index: int) -> list[tuple[int, str]]:
        """What to insert, and where, for text that goes in at index. The highest index comes first, so that the others stay right."""
        lines = self.text.split("\n")
        end = len(lines) - self.tail
        found = [
            (self.below.start if self.below else -1, "".join(f"{line}\n" for line in lines[end:])),
            (index, "\n".join(lines[self.head : end])),
            (self.above.end - 1 if self.above else -1, "".join(f"\n{line}" for line in lines[: self.head])),
        ]
        return [(at, text) for at, text in found if text]


def split_number_marks(text: str) -> tuple[str, NumberMarks]:
    """The text without its marks, and the lines that had them."""
    if not any(mark in text for mark in NUMBER_MARKS):
        return text, NO_NUMBER_MARKS
    lines = text.split("\n")

    def with_mark(marks: str) -> frozenset[int]:
        return frozenset(n for n, line in enumerate(lines) if line and line[0] in marks)

    return text.translate(_WITHOUT_MARKS), NumberMarks(with_mark(_ITEM + _JOINS_BELOW), with_mark(_NEW_LIST), with_mark(_OFF_LIST))


def count_lines_joining_above(lines: Sequence[str]) -> int:
    """How many of these lines, from the first on, are put in at the item above them."""
    return sum(1 for _ in itertools.takewhile(lambda line: line.startswith(_ITEM), lines))


def settle_insertion(
    raw: dict[str, Any], index: int, text: str, *, tab_id: str | None = None, tab_id_only: bool = False, without_item_at: int | None = None
) -> SettledText:
    """Settle the numbered lines of text that goes in at index. The list item that starts at ``without_item_at`` counts as none, because another change takes it away."""
    text = text.translate(_WITHOUT_MARKS)
    if not _has_numbered_line(text):
        return SettledText(text)
    place = paragraph_at(raw, index, tab_id=tab_id, tab_id_only=tab_id_only)
    if place.in_table or place.in_code_block:
        return SettledText(text)
    count = text.count("\n") + 1
    slots = [_Slot() for _ in range(count)]
    if not place.at_start:
        slots[0] = _Slot(index, starts=False, is_whole=False)
    if count == 1 and place.at_start or count > 1 and not (place.at_text_end and not place.at_start):
        slots[-1] = _Slot(index, is_whole=place.at_text_end)
    return _Settler(raw, tab_id, tab_id_only, without_item_at).settle(text, slots, index, index, fence=place.fence)


def settle_replacement(
    raw: dict[str, Any], target: TextRange, text: str, *, tab_id: str | None = None, tab_id_only: bool = False, without_item_at: int | None = None
) -> SettledText:
    """Settle the numbered lines of text that takes the place of target. ``without_item_at``: see ``settle_insertion``."""
    text = text.translate(_WITHOUT_MARKS)
    if not _has_numbered_line(text):
        return SettledText(text)
    words = split_at_line_breaks(raw, target, tab_id=tab_id, tab_id_only=tab_id_only)
    first, last = (paragraph_at(raw, at, tab_id=tab_id, tab_id_only=tab_id_only) for at in (target.start_index, target.end_index))
    if any(place.in_table or place.in_code_block for place in (first, last)):
        return SettledText(text)
    count, old = text.count("\n") + 1, len(words)

    def slot(n: int) -> _Slot:
        return _Slot(
            words[n].start_index,
            starts=n > 0 or first.at_start,
            is_whole=(n > 0 or first.at_start) and (n < old - 1 or last.at_text_end),
            old_words=words[n].text,
        )

    if old == count:
        slots = [slot(n) for n in range(old)]
    elif count == 1:
        slots = [_Slot(words[-1].start_index, starts=first.at_start, is_whole=first.at_start and last.at_text_end, old_words=words[-1].text)]
    else:
        slots = [slot(0), *(_Slot() for _ in range(count - 2)), slot(old - 1) if old > 1 else _Slot()]
        if old == 1 and not last.at_text_end:
            slots[-1] = _Slot(target.end_index, is_whole=False)
    settler = _Settler(raw, tab_id, tab_id_only, without_item_at)
    settled = settler.settle(text, slots, target.start_index, target.end_index, fence=first.fence)
    if count == 1:
        gone = [item for item in settler.items.values() if target.start_index < item.end <= words[-1].start_index]
        settled.merged = sum(item.list_id == settled.list_id and item.number is not None for item in gone)
    return settled


def list_items(raw: dict[str, Any], *, tab_id: str | None = None, tab_id_only: bool = False) -> list[ListItem]:
    """The paragraphs of the body itself that are in a list whose top level has plain numbers."""
    return list(_Settler(raw, tab_id, tab_id_only).items.values())


def settle_whole_text(text: str) -> SettledText:
    """Settle the numbered lines of text that is all there is, as in edit-replace-all."""
    text = text.translate(_WITHOUT_MARKS)
    return (
        _Settler(None, None, False).settle(text, [_Slot() for _ in range(text.count("\n") + 1)], 0, 0, fence=None)
        if _has_numbered_line(text)
        else SettledText(text)
    )


def _has_numbered_line(text: str) -> bool:
    return any(map(NUMBERED_LINE_RE.match, re.split(r"\r\n?|\n", text)))


def _runs(numbers: Iterable[int]) -> list[tuple[int, int]]:
    """The first and the last of each group of numbers that follow each other."""
    groups = itertools.groupby(enumerate(sorted(numbers)), lambda pair: pair[1] - pair[0])
    return [(found[0], found[-1]) for _, group in groups if (found := [n for _, n in group])]


def _shown(lines: Sequence[str]) -> str:
    """The first of the lines, in quotes and cut short, and how many follow."""
    line = lines[0] if len(lines[0]) <= _SHOWN_CHARS else lines[0][:_SHOWN_CHARS] + "…"
    return repr(line) + (
        f" and the {len(lines) - 1} numbered lines below it" if len(lines) > 2 else " and the numbered line below it" if len(lines) == 2 else ""
    )


class _Settler:
    """Settles the numbered lines of one new text."""

    def __init__(self, raw: dict[str, Any] | None, tab_id: str | None, tab_id_only: bool, without_item_at: int | None = None) -> None:
        self.raw, self.tab_id, self.tab_id_only = raw, tab_id, tab_id_only
        self.items: dict[int, ListItem] = {}  # by the start of the paragraph
        self.paragraphs: list[tuple[int, int]] = []  # the start and the end of each block in the body that is one
        self.pending: set[int] = set()  # the starts of those whose line break is pending
        if raw is not None:
            doc_tab, _ = select_tab(raw, tab_id=tab_id, id_only=tab_id_only)
            content = doc_tab.get("body", {}).get("content", [])
            self.items = _items_of(content, doc_tab.get("lists") or {})
            self.items.pop(-1 if without_item_at is None else without_item_at, None)
            self.paragraphs = [(int(el.get("startIndex", 0)), int(el["endIndex"])) for el in content if "paragraph" in el]
            self.pending = {int(el.get("startIndex", 0)) for el in content if "paragraph" in el and _ends_pending(el)}

    def settle(self, text: str, slots: Sequence[_Slot], start: int, end: int, *, fence: str | None) -> SettledText:
        lines = re.split(r"\r\n?|\n", text)
        settled = SettledText(text)
        numbers: dict[int, int] = {}  # what each numbered line has typed in front of it
        for n, line in enumerate(lines):
            was_open, fence = fence, fence_after(line, fence)
            if was_open is None and fence is None and (match := NUMBERED_LINE_RE.match(line)):
                numbers[n] = int(match[1])
        runs = _runs(numbers)
        # An item goes on with the count of the one above it in the same text.
        counted: dict[int, int] = {}
        marks: dict[int, str] = {}

        for run_number, (first, last) in enumerate(runs):
            run = range(first, last + 1)
            keeps = {n: item for n in run if (item := self._item_whose_words_go(slots[n]))}
            is_typed = any(n not in keeps and self._stays_typed(slots[n]) for n in run)
            others = [n for n in run if n not in keeps]
            for a, b in _runs(others):
                if is_typed:
                    break
                part = [lines[n] for n in range(a, b + 1)]
                above = self._item_beside(lines, slots, a - 1, start, is_above=True)
                below = self._item_beside(lines, slots, b + 1, end, is_above=False)
                mark, reason = self._join(slots[a : b + 1], above, below)
                if mark in (_ITEM, _JOINS_BELOW):
                    donor = above if mark == _ITEM else below
                    assert donor is not None and donor.number is not None
                    counted[a] = donor.number + (mark == _ITEM)
                    settled.list_id, settled.added = donor.list_id, settled.added + b - a + 1
                    # The item is beyond the paragraph that the text goes into, so these lines are put in there.
                    if mark == _ITEM and a == 0:
                        settled.above, settled.head = donor, b - a + 1
                    if mark == _JOINS_BELOW:
                        settled.item_below = donor
                        if b == len(lines) - 1:
                            settled.below, settled.tail = donor, b - a + 1
                elif not reason:
                    typed = [numbers[n] for n in range(a, b + 1)]
                    later = [runs[k][0] for k in range(run_number + 1, len(runs)) if numbers[runs[k][0]] == typed[-1] + 1]
                    mark, reason = self._start_list(typed, lines[later[0]] if later else "", slots[a : b + 1])
                if reason:
                    settled.reasons.append(f"{_shown(part)} {'stays' if len(part) == 1 else 'stay'} as typed text, not a numbered list: {reason}")
                marks |= {n: mark for n in range(a, b + 1) if mark}
            for n, item in keeps.items():
                marks[n] = _ITEM
                settled.list_id = item.list_id
                counted.setdefault(n, item.number or 0)
        count = None
        for n in sorted(marks):
            if marks[n] in (_ITEM, _JOINS_BELOW):
                count = count + 1 if count is not None and marks.get(n - 1) in (_ITEM, _JOINS_BELOW) else counted[n]
                settled.counted.append((lines[n], count, slots[n].index is None))
            if marks[n] != _OFF_LIST:
                lines[n] = NUMBERED_LINE_RE.sub("", lines[n], count=1)
            lines[n] = marks[n] + lines[n]
        settled.text = "\n".join(lines)
        return settled

    def _place_at(self, index: int) -> Any:
        assert self.raw is not None
        return paragraph_at(self.raw, index, tab_id=self.tab_id, tab_id_only=self.tab_id_only)

    def _item_whose_words_go(self, slot: _Slot) -> ListItem | None:
        """The item that the line starts, if read shows its number: then only the item's words change."""
        if slot.index is None or not slot.starts or NUMBERED_LINE_RE.match(slot.old_words):
            return None
        place = self._place_at(slot.index)
        item = self.items.get(place.paragraph_start)
        return item if item and item.level == 0 and not place.in_heading else None

    def _stays_typed(self, slot: _Slot) -> bool:
        """Whether a numbered line is ordinary text there, so that nobody has to be told."""
        if slot.index is None:
            return False
        place = self._place_at(slot.index)
        return place.in_heading or not slot.is_whole or bool(NUMBERED_LINE_RE.match(slot.old_words))

    def _item_beside(self, lines: Sequence[str], slots: Sequence[_Slot], n: int, index: int, *, is_above: bool) -> ListItem | None:
        """The item right above or below some new lines: that of new line n, or the paragraph beyond the one at index if there is no such line."""
        if 0 <= n < len(lines):
            slot = slots[n]
            if slot.index is None or (slot.starts and (lines[n].startswith(LIST_MARKER) or re.match(r"#{1,6} ", lines[n]))):
                return None  # a line of its own, or an item that becomes something else
            return self.items.get(self._place_at(slot.index).paragraph_start)
        at = next((k for k, (start, end) in enumerate(self.paragraphs) if start <= index < end), None)
        if at is None or not 0 <= (beyond := at - 1 if is_above else at + 1) < len(self.paragraphs):
            return None
        first, second = sorted((at, beyond))
        item = self.items.get(self.paragraphs[beyond][0])
        # Text put in beside a pending line break could go with that suggestion.
        is_pending = not self.pending.isdisjoint({self.paragraphs[first][0], self.paragraphs[second][0]})
        return item if not is_pending and self.paragraphs[first][1] == self.paragraphs[second][0] else None

    def _join(self, slots: Sequence[_Slot], above: ListItem | None, below: ListItem | None) -> tuple[str, str]:
        """The mark of lines beside these items, or why they stay typed. Neither if there is no list to join."""
        if any(slot.index is not None and (place := self._place_at(slot.index)).bulleted and (place.numbered or place.nested) for slot in slots):
            return "", "the line takes the place of the words of an indented or lettered item, which stays one."
        if not above and not below:
            return "", ""
        replaces_paragraph = any(slot.index is not None for slot in slots)
        can_join_below = below is not None and below.level == 0 and (above is None or above.list_id == below.list_id)
        if above and above.level == 0:
            mark = _ITEM
        elif can_join_below:
            mark = _JOINS_BELOW
        elif above:
            return ("" if replaces_paragraph else _OFF_LIST), (
                "right below an indented item, Google can make it a top-level item only if one of that list follows. Put it above the indented item."
            )
        else:
            return "", "it stands right above an indented item. Put it in after or before a top-level item of that list."
        if replaces_paragraph:
            how = (
                "after the item above, in a text that starts with a line break"
                if mark == _ITEM
                else "before the item below, in a text that ends with a line break"
            )
            return "", (
                f"it is in the place of a paragraph that isn't an item of the list beside it, and Google can't make it one. "
                f"To add it to the list, delete the typed text from the doc once it is there, and insert it {how}."
            )
        return mark, ""

    def _start_list(self, typed: Sequence[int], later: str, slots: Sequence[_Slot]) -> tuple[str, str]:
        """The mark of lines that aren't beside a list of numbers, or why they stay typed. later is a line further down that goes on with their count."""
        if typed[0] != 1:
            return "", "a new list starts at 1, and a line joins a list only right above or below one of its items."
        if list(typed) != list(range(1, len(typed) + 1)):
            return "", "the numbers don't go up by one."
        if later:
            return (
                "",
                f"{_shown([later])} goes on with the numbers below other lines, and only part of them would be a list. Put the numbered lines right below each other.",
            )
        if self.raw is not None and _keeps_marks_as_typed(self.raw):
            return "", "in a doc whose title ends in __prompt or __instructions, only edit-replace-all makes a new list."
        return _NEW_LIST, ""


def _items_of(content: list[dict[str, Any]], lists_map: Mapping[str, Any]) -> dict[int, ListItem]:
    """The paragraphs of the body itself that are in a list whose top level has plain numbers."""
    numbers = numbered_items(content, lists_map)
    found = {}
    for el in content:
        bullet = (el.get("paragraph") or {}).get("bullet")
        if not isinstance(bullet, dict) or "startIndex" not in el or not has_plain_numbers(bullet, lists_map):
            continue
        start, end = int(el["startIndex"]), int(el["endIndex"])
        found[start] = ListItem(str(bullet["listId"]), int(bullet.get("nestingLevel") or 0), numbers.get(start), start, end)
    return found


def _ends_pending(element: dict[str, Any]) -> bool:
    """Whether a paragraph's line break is only suggested, or pending deletion."""
    line_break = (element["paragraph"].get("elements") or [{}])[-1].get("textRun") or {}
    return _has_insertion_marker(line_break) or _has_deletion_marker(line_break)


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
