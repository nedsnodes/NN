"""Decide what becomes of the numbered lines in new text: items of a list beside them, a new list, or text as typed.

The rules are in tools__contract, section 2, "Numbered lines and numbered lists". The decision is made once for each change, from all of its text and
the paragraphs beside it, and then stands in the text itself: a mark takes the place of the number of each line that becomes an item. So the text can
be cut into the pieces that a write needs, and nothing has to judge a piece again. The marks are characters that Google drops from new text."""

from __future__ import annotations

import itertools
import re
import sys
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from nn_gdocs.doc_body_elements__common import TextRange, _has_deletion_marker, _has_insertion_marker, select_tab
from nn_gdocs.doc_paragraph_marks__common import _HEADING_LINE_RE, _LIST_LINE_RE, fence_after, has_plain_numbers, numbered_items
from nn_gdocs.doc_paragraph_place__common import _keeps_marks_as_typed, paragraph_at
from nn_gdocs.doc_text_index import is_found_by_mark, split_at_line_breaks

NUMBERED_LINE_RE = re.compile(r"^([1-9]\d{0,2})\. +(?=\S)")
ITEM_LINE_RE = re.compile(r"^([1-9]\d{0,2})\. (?=.*\S)")  # in the place of an item's words, which can start with a space or a tab
_NUMBER_IN_FRONT_RE = re.compile(r"^[1-9]\d{0,2}\.(?: |$)")  # in old words, of which the text to find can have only the number
_ITEM = "\ue9f2"  # already in the place of an item's words, or becomes one by taking on the list and level of the item that it is put in at
_JOINS_BELOW = "\ue9f3"  # as _ITEM, but the item that it is put in at is the one below
_NEW_LIST = "\ue9f4"
_OFF_LIST = "\ue9f5"  # stays as typed, as normal text also where the lines beside it are items
_REST = "\ue9f6"  # somewhere in a text whose other lines are put in at an item, so that its lines without a mark aren't taken for more items
NUMBER_MARKS = f"{_ITEM}{_JOINS_BELOW}{_NEW_LIST}{_OFF_LIST}{_REST}"
_WITHOUT_MARKS = dict.fromkeys(map(ord, NUMBER_MARKS))
_SHOWN_CHARS = 60


@dataclass(frozen=True)
class NumberMarks:
    """The lines of new text whose number was settled, by their 0-based number."""

    items: frozenset[int] = frozenset()  # of a list that is there
    new_lists: frozenset[int] = frozenset()  # each group of lines that follow each other is one list
    off_list: frozenset[int] = frozenset()
    is_rest: bool = False  # the text is what is left of one whose other lines are put in at an item

    @property
    def lines(self) -> frozenset[int]:
        return self.items | self.new_lists | self.off_list

    def runs(self) -> list[tuple[int, int]]:
        """The first and the last line of each new list."""
        return _runs(self.new_lists)

    def below_first(self) -> NumberMarks:
        """The marks of the text without its first line."""
        return NumberMarks(*(frozenset(n - 1 for n in lines if n) for lines in (self.items, self.new_lists, self.off_list)), self.is_rest)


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
    is_item: bool = False  # it takes the place of the words of an item whose mark the text to find has
    has_typed_number: bool = False  # the old words that the line takes the place of start with a number of their own, which the text to find has too


@dataclass(frozen=True)
class _CountedLine:
    """A new line that becomes a numbered item."""

    line: int  # its 0-based number in the text
    text: str  # as typed
    list_id: str  # empty for a new list
    is_new: bool  # and not the new words of an item
    base: int  # its number, if the same write neither adds nor takes away an item above it
    place: tuple[float, int]  # sorts it among the old paragraphs, by their start, and among the other new lines


@dataclass
class SettledText:
    """New text with its marks, and which of its lines have to be put in elsewhere to become items."""

    text: str
    above: ListItem | None = None  # the item at whose end the first lines go in
    head: int = 0  # how many lines that is
    below: ListItem | None = None  # the item at whose start the last lines go in
    tail: int = 0
    reasons: list[str] = field(default_factory=list)  # why lines stay as typed
    counted: list[_CountedLine] = field(default_factory=list)
    items_beside: list[tuple[ListItem, bool]] = field(
        default_factory=list
    )  # whose list new lines join, which works only while they stay items, and whether each is above
    items_filled: set[int] = field(default_factory=set)  # the starts of those that a line gives new words
    continued_from: int | None = None  # the start of the item whose list lines go on with that keep their typed number

    @property
    def depends_on_items(self) -> bool:
        """Whether another change to the items there can change what becomes of the lines."""
        return bool(self.items_beside or self.items_filled or self.continued_from is not None)

    def warnings(self, others: Iterable[SettledText] = (), gone: Iterable[ListItem] = (), shown: Mapping[int, int] | None = None) -> list[str]:
        """Which lines stay as typed or get another number. others are the other new texts of the same write, and gone the items that it takes away.

        shown has the numbers that the doc shows after the write, by the line, where they are known.
        """
        new = [line for settled in (self, *others) for line in settled.counted if line.is_new]
        gone = list(gone)

        def number_of(line: _CountedLine) -> int:
            if shown and line.line in shown:
                return shown[line.line]
            added = sum(other.list_id == line.list_id and other.place < line.place for other in new)
            return line.base + added - sum(item.list_id == line.list_id and item.number is not None and item.start < line.place[0] for item in gone)

        others_than_typed = [(line.text, number) for line in self.counted if (number := number_of(line)) != int(line.text.partition(".")[0])]
        if not others_than_typed:
            return self.reasons
        text, number = others_than_typed[0]
        rest = f", and {len(others_than_typed) - 1} more numbered lines below it get other numbers too" if len(others_than_typed) > 1 else ""
        return [*self.reasons, f"{_shown([text])} is item {number} of its list now{rest}: Google counts the items itself, whatever number is typed."]

    def adds_only_items_of(self, list_id: str) -> bool:
        """Whether every line break in the text comes with a new item of the list."""
        return self.text.count("\n") == sum(line.is_new and line.list_id == list_id for line in self.counted)

    def rest_of(self, lines: Sequence[str]) -> str:
        """These lines of the text without those that are put in at the items above and below."""
        rest = "\n".join(lines[self.head : len(lines) - self.tail])
        return rest + _REST if "\n" in rest and (self.head or self.tail) else rest

    def pieces(self, index: int) -> list[tuple[int, str]]:
        """What to insert, and where, for text that goes in at index. The highest index comes first, so that the others stay right."""
        lines = self.text.split("\n")
        end = len(lines) - self.tail
        found = [
            (self.below.start if self.below else -1, "".join(f"{line}\n" for line in lines[end:])),
            (index, self.rest_of(lines)),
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

    return text.translate(_WITHOUT_MARKS), NumberMarks(with_mark(_ITEM + _JOINS_BELOW), with_mark(_NEW_LIST), with_mark(_OFF_LIST), _REST in text)


def count_lines_joining_above(lines: Sequence[str]) -> int:
    """How many of these lines, from the first on, are put in at the item above them."""
    return sum(1 for _ in itertools.takewhile(lambda line: line.startswith(_ITEM), lines))


def settle_insertion(
    raw: dict[str, Any],
    index: int,
    text: str,
    *,
    tab_id: str | None = None,
    tab_id_only: bool = False,
    without_items: Collection[int] = (),
    is_append: bool = False,
    ends_list: bool = False,
) -> SettledText:
    """Settle the numbered lines of text that goes in at index. The list items that start at ``without_items`` count as none, because other changes take them away.

    With ``is_append``, the first line fills an empty item at index. Otherwise whole lines go in above it. With ``ends_list``, lines without a mark
    don't go on with the list at index, as in an append.
    """
    text = _with_plain_line_breaks(text)
    if not has_numbered_line(text):
        return SettledText(text)
    place = paragraph_at(raw, index, tab_id=tab_id, tab_id_only=tab_id_only)
    if place.in_table or place.in_code_block:
        return SettledText(text)
    count = text.count("\n") + 1
    slots = [_Slot() for _ in range(count)]
    if not place.at_start:
        slots[0] = _Slot(index, starts=False, is_whole=False)
    if is_append and place.at_start and place.at_text_end and place.bulleted:
        slots[0] = _Slot(index)
    elif count == 1 and place.at_start or count > 1 and not (place.at_text_end and not place.at_start):
        slots[-1] = _Slot(index, is_whole=place.at_text_end)
    is_above_list = place.at_start and place.starts_list
    adds_to_list = count > 1 and place.bulleted and not (place.in_heading or is_append or ends_list or is_above_list or place.paragraph_start in without_items)
    return _Settler(raw, tab_id, tab_id_only, without_items).settle(text, slots, index, index, fence=place.fence, adds_to_list=adds_to_list)


def settle_replacement(
    raw: dict[str, Any],
    target: TextRange,
    find: str,
    text: str,
    *,
    tab_id: str | None = None,
    tab_id_only: bool = False,
    without_items: Collection[int] = (),
) -> SettledText:
    """Settle the numbered lines of text that takes the place of target, matched by ``find``. ``without_items``: see ``settle_insertion``."""
    text = _with_plain_line_breaks(text)
    if not has_numbered_line(text):
        return SettledText(text)
    words = split_at_line_breaks(raw, target, tab_id=tab_id, tab_id_only=tab_id_only)
    first, last = (paragraph_at(raw, at, tab_id=tab_id, tab_id_only=tab_id_only) for at in (target.start_index, target.end_index))
    if any(place.in_table or place.in_code_block for place in (first, last)):
        return SettledText(text)
    count, old = text.count("\n") + 1, len(words)
    has_mark = [is_found_by_mark(line, there.text) for line, there in zip(find.split("\n"), words, strict=True)]
    starts = first.at_start or has_mark[0]  # an item's first words can be pending deletion

    def has_typed_number(n: int) -> bool:
        return bool(_NUMBER_IN_FRONT_RE.match(words[n].text)) and not has_mark[n]

    def slot(n: int) -> _Slot:
        return _Slot(
            words[n].start_index,
            starts=n > 0 or starts,
            is_whole=(n > 0 or starts) and (n < old - 1 or old == 1 < count or last.at_text_end),
            is_item=has_mark[n],
            has_typed_number=has_typed_number(n),
        )

    if old == count:
        slots = [slot(n) for n in range(old)]
    elif count == 1:
        slots = [_Slot(words[-1].start_index, starts=starts, is_whole=starts and last.at_text_end, has_typed_number=has_typed_number(old - 1))]
    else:
        slots = [slot(0), *(_Slot() for _ in range(count - 2)), slot(old - 1) if old > 1 else _Slot()]
        if old == 1 and not last.at_text_end:
            slots[-1] = _Slot(target.end_index, is_whole=False)
    adds_to_list = old != count > 1 and all(place.bulleted and not place.in_heading and place.paragraph_start not in without_items for place in (first, last))
    settler = _Settler(raw, tab_id, tab_id_only, without_items)
    return settler.settle(text, slots, target.start_index, target.end_index, fence=first.fence, adds_to_list=adds_to_list)


def list_items(raw: dict[str, Any], *, tab_id: str | None = None, tab_id_only: bool = False) -> list[ListItem]:
    """The paragraphs of the body itself that are in a list whose top level has plain numbers."""
    return list(_Settler(raw, tab_id, tab_id_only).items.values())


def settle_whole_text(text: str) -> SettledText:
    """Settle the numbered lines of text that is all there is, as in edit-replace-all."""
    text = _with_plain_line_breaks(text)
    return (
        _Settler(None, None, False).settle(text, [_Slot() for _ in range(text.count("\n") + 1)], 0, 0, fence=None)
        if has_numbered_line(text)
        else SettledText(text)
    )


def items_taken(items: Iterable[ListItem], start: int, end: int, *, old_lines: int, new_lines: int) -> list[ListItem]:
    """The items whose paragraphs a direct edit takes away when it puts new lines in the place of the text from start to end."""
    if old_lines == new_lines:
        return []
    # Of several new lines, the first stays in the first paragraph. The last paragraph always stays.
    return [item for item in items if start < item.end <= end and (new_lines == 1 or item.start > start)]


def _with_plain_line_breaks(text: str) -> str:
    return text.translate(_WITHOUT_MARKS).replace("\r\n", "\n").replace("\r", "\n")


def has_numbered_line(text: str) -> bool:
    return any(map(ITEM_LINE_RE.match, text.split("\n")))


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


def _stay_typed(lines: Sequence[str], reason: str) -> str:
    return f"{_shown(lines)} {'stays' if len(lines) == 1 else 'stay'} as typed text, not a numbered list: {reason}"


def _become_items_with_typed_number(lines: Sequence[str], reason: str) -> str:
    return (
        f"{_shown(lines)} {'goes' if len(lines) == 1 else 'go'} on with the list there and also {'keeps' if len(lines) == 1 else 'keep'} the typed number. "
        f"Why the number stays: {reason} Why there are new items: in text put into a list in which no line becomes a bullet or a heading, every line "
        "becomes an item, an empty one too. For ordinary items, leave out the typed "
        "numbers and the empty lines. For normal text below the list, use insert_after with ends_list in doc_change_list_apply."
    )


class _Settler:
    """Settles the numbered lines of one new text."""

    def __init__(self, raw: dict[str, Any] | None, tab_id: str | None, tab_id_only: bool, without_items: Collection[int] = ()) -> None:
        self.raw, self.tab_id, self.tab_id_only, self.without_items = raw, tab_id, tab_id_only, without_items
        self.items: dict[int, ListItem] = {}  # by the start of the paragraph
        self.paragraphs: list[tuple[int, int]] = []  # the start and the end of each block in the body that is one
        self.pending: set[int] = set()  # the starts of those whose line break is pending
        if raw is not None:
            doc_tab, _ = select_tab(raw, tab_id=tab_id, id_only=tab_id_only)
            content = doc_tab.get("body", {}).get("content", [])
            self.items = _items_of(content, doc_tab.get("lists") or {})
            self.items = {start: item for start, item in self.items.items() if start not in without_items}
            self.paragraphs = [(int(el.get("startIndex", 0)), int(el["endIndex"])) for el in content if "paragraph" in el]
            self.pending = {int(el.get("startIndex", 0)) for el in content if "paragraph" in el and _ends_pending(el)}

    def settle(self, text: str, slots: Sequence[_Slot], start: int, end: int, *, fence: str | None, adds_to_list: bool = False) -> SettledText:
        """Settle the text that takes the place of what is from start to end. With ``adds_to_list``, its lines become list items if none of them becomes a bullet or a heading."""
        lines = text.split("\n")
        settled = SettledText(text)
        numbers: dict[int, int] = {}  # what each numbered line has typed in front of it
        for n, line in enumerate(lines):
            was_open, fence = fence, fence_after(line, fence)
            takes_heading = slots[n].is_whole and not (self.raw and _keeps_marks_as_typed(self.raw))
            has_mark = _LIST_LINE_RE.match(line) or takes_heading and _HEADING_LINE_RE.match(line)
            if was_open is None and fence is None and slots[n].starts and has_mark:
                adds_to_list = False
            if (
                was_open is None
                and fence is None
                and self._starts_a_plain_paragraph(slots[n])
                and (match := NUMBERED_LINE_RE.match(line) or self._item_whose_words_go(slots[n]) and ITEM_LINE_RE.match(line))
            ):
                numbers[n] = int(match[1])
        runs = _runs(numbers)
        marks: dict[int, str] = {}
        typed_runs: list[tuple[list[str], str]] = []  # the numbered lines that stay as typed, with the reason
        with_new_words: set[int] = set()  # the lines that take the place of an item's words

        def place_of(n: int) -> tuple[float, int]:
            """Behind the old paragraph that the closest line above it went into, or in front of the one at start."""
            above = next((slots[m].index for m in range(n, -1, -1) if slots[m].index is not None), None)
            return (start - 0.25 if above is None else above + 0.25), n

        for run_number, (first, last) in enumerate(runs):
            run = range(first, last + 1)
            keeps = {n: item for n in run if (item := self._item_whose_words_go(slots[n]))}
            is_typed = any(n not in keeps and self._stays_typed(slots[n]) for n in run)
            with_new_words |= keeps.keys()
            others = [n for n in run if n not in keeps]
            if is_typed and (added := [lines[n] for n in others if not self._stays_typed(slots[n])]):
                typed_runs.append((added, "the numbered line right above or below in the same text is typed text too."))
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
                    settled.items_beside.append((donor, mark == _ITEM))
                    # The item is beyond the paragraph that the text goes into, so these lines are put in there.
                    if mark == _ITEM and a == 0:
                        settled.above, settled.head = donor, b - a + 1
                    if mark == _JOINS_BELOW and b == len(lines) - 1:
                        settled.below, settled.tail = donor, b - a + 1
                    is_put_above, is_put_below = mark == _ITEM and a == 0, mark == _JOINS_BELOW
                    for n in range(a, b + 1):
                        place = (donor.end - 0.5, n) if is_put_above else (donor.start - 0.5, n) if is_put_below else place_of(n)
                        settled.counted.append(_CountedLine(n, lines[n], donor.list_id, True, donor.number + (mark == _ITEM), place))
                elif not reason:
                    typed = [numbers[n] for n in range(a, b + 1)]
                    before_next_list = itertools.takewhile(lambda n: numbers[n] != 1, (start for start, _ in runs[run_number + 1 :]))
                    later = [n for n in before_next_list if numbers[n] == typed[-1] + 1]
                    mark, reason = self._start_list(typed, lines[later[0]] if later else "", slots[a : b + 1])
                if reason:
                    settled.items_beside += [
                        (item, item is above) for item in (above, below) if item and item.level == 0
                    ]  # an indented one is still there when a list is made
                    typed_runs.append((part, reason))
                if mark == _NEW_LIST:  # beside other changes, Google can still put it into a list
                    settled.counted += [_CountedLine(n, lines[n], "", False, numbers[n], place_of(n)) for n in range(a, b + 1)]
                marks |= {n: mark for n in range(a, b + 1) if mark}
            for n, item in keeps.items():
                marks[n] = _ITEM
                settled.items_filled.add(item.start)
                # A line behind the item's first words breaks it in two, and the rest of the old words follow the line.
                is_new = not (slots[n].is_item or self._place_at(slots[n].index or 0).at_start)
                settled.counted.append(_CountedLine(n, lines[n], item.list_id, is_new, (item.number or 0) + is_new, place_of(n) if is_new else (item.start, 0)))
        if typed_runs and adds_to_list and not marks:
            settled.continued_from = self._place_at(start).paragraph_start
        for typed_lines, reason in typed_runs:
            settled.reasons.append((_stay_typed if settled.continued_from is None else _become_items_with_typed_number)(typed_lines, reason))
        settled.counted.sort(key=lambda line: line.place)
        for n in sorted(marks):
            if marks[n] != _OFF_LIST:
                lines[n] = (ITEM_LINE_RE if n in with_new_words else NUMBERED_LINE_RE).sub("", lines[n], count=1)
            lines[n] = marks[n] + lines[n]
        settled.text = "\n".join(lines)
        return settled

    def _place_at(self, index: int) -> Any:
        assert self.raw is not None
        return paragraph_at(self.raw, index, tab_id=self.tab_id, tab_id_only=self.tab_id_only)

    def _item_whose_words_go(self, slot: _Slot) -> ListItem | None:
        """The item that the line starts, if read shows its number: then only the item's words change."""
        if slot.index is None or not slot.starts or slot.has_typed_number:
            return None
        place = self._place_at(slot.index)
        item = self.items.get(place.paragraph_start)
        return item if item and item.level == 0 and not place.in_heading else None

    def _starts_a_plain_paragraph(self, slot: _Slot) -> bool:
        """Whether the line starts a paragraph that isn't a heading or gets another kind. Elsewhere a number is ordinary text."""
        if slot.index is None:
            return slot.starts
        place = self._place_at(slot.index)
        return slot.starts and not place.in_heading and place.paragraph_start not in self.without_items

    def _stays_typed(self, slot: _Slot) -> bool:
        """Whether a numbered line is ordinary text there, so that nobody has to be told."""
        if slot.index is None:
            return False
        return not slot.is_whole or slot.has_typed_number

    def _item_beside(self, lines: Sequence[str], slots: Sequence[_Slot], n: int, index: int, *, is_above: bool) -> ListItem | None:
        """The item right above or below some new lines: that of new line n, or the paragraph beyond the one at index if there is no such line."""
        if 0 <= n < len(lines):
            slot = slots[n]
            if slot.index is None or (slot.starts and self._becomes_other(lines[n], slot)):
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

    def _becomes_other(self, line: str, slot: _Slot) -> bool:
        """Whether the line makes the paragraph that it takes a bullet or a heading."""
        if _LIST_LINE_RE.match(line):
            return True
        assert slot.index is not None
        return bool(_HEADING_LINE_RE.match(line)) and slot.is_whole and self._place_at(slot.index).takes_headings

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
            return ("" if replaces_paragraph else _OFF_LIST), "it stands right above an indented item. Put it in after or before a top-level item of that list."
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
            return "", "in a doc whose title ends in __prompt, __instructions or __messages, only edit-replace-all makes a new list."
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
