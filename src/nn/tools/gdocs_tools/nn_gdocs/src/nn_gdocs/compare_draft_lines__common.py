"""Pair the lines of a draft with those of the saved doc and of the doc as it is now, and merge them."""

from __future__ import annotations

import difflib
import itertools
import re
import sys
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from typing import Self

from nn_gdocs.doc_name_links import CodeFontVerdict
from nn_gdocs.doc_paragraph_marks__common import LIST_MARKER, fence_after
from nn_gdocs.read_draft_lines__common import _MARK_RE, _NUMBER, DraftLine

_ADDRESS = r"\(https?://(?:[^()\s]|\([^()\s]*\))+\)"
_BRACKETS_IN_LINK = r"\[[^\[\]\n]*\[[^\[\]\n]*\][^\[\]\n]*\]" + _ADDRESS  # such as [[1]](https://example.com)
_CHIP_RE = re.compile(r"<chip: [^>\n]*>")
_TOKEN_RE = re.compile(rf"{_CHIP_RE.pattern}|{_BRACKETS_IN_LINK}|\[\[[^\[\]\n]+\]\]|\[[^\]\n]+\]{_ADDRESS}|\w+|\s+|[^\w\s]")
_TYPED_NUMBER_RE = re.compile(r"^\d+\. ")
_WIDE_ITEM_RE = re.compile(r"^- +(?=\S)")  # nn-gdocs makes a list item only with one space
_ROW_RE = re.compile(r"\|.*\|\s*")
_RULE_ROW_RE = re.compile(r"\|(\s*:?-{2,}:?\s*\|)+\s*")
_LONG_LINE = 120
_LEAST_LIKENESS = 0.3  # below this, two lines are a removed one and a new one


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


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
