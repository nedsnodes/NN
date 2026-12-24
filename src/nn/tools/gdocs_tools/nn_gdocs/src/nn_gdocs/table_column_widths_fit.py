"""Find the column widths that show a table in the fewest lines, within a maximum total width.

A row is as tall as its tallest cell, so a table's height is the sum over its rows of the most
lines any cell in the row needs. Of the widths with the lowest height, this picks the ones whose
cells wrap least, and of those the narrowest, so a table that needs little room stays small. When some
words must be split across lines, each break inside a word counts as SPLIT_COST_LINES more lines of height.

The Docs API doesn't report how text wraps, so the lines are computed from the fonts' letter widths.
"""

from __future__ import annotations

import re
import sys
import unicodedata
from dataclasses import dataclass
from functools import cache
from typing import Any

# A word wider than this share of the maximum table width (a long path or URL) may be split across lines.
MAX_WORD_SHARE = 1 / 3
# What one line break inside a word costs, in lines of height.
SPLIT_COST_LINES = 2
# How much wider each try is when a table may pass its usual maximum to split fewer words.
_WIDER_TRY_STEP_PT = 20
# Room for rounding between these letter widths and the ones Docs draws with.
_COLUMN_SLACK_PT = 2
_DEFAULT_CELL_PADDING_PT = 5.0
_DEFAULT_FONT_SIZE_PT = 11.0
_MOVE_STEPS_PT = (160, 80, 40, 20, 10, 5, 2, 1)

# Letter widths in thousandths of the font size, for the characters from space to ~.
# fmt: off
_ARIAL = (
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556, 556, 556,
    556, 556, 278, 278, 584, 584, 584, 556, 1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778,
    667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556, 333, 556, 556, 500, 556, 556, 278, 556,
    556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584,
)
_ARIAL_BOLD = (
    278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556, 556, 556,
    556, 556, 333, 333, 584, 584, 584, 611, 975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722, 778,
    667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556, 333, 556, 611, 556, 611, 556, 333, 611,
    611, 278, 278, 556, 278, 889, 611, 611, 611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500, 389, 280, 389, 584,
)
# fmt: on
_FULL_WIDTH_PUNCTUATION = frozenset("—…→←↔")
_CURLY_QUOTES = {"‘": "'", "’": "'", "“": '"', "”": '"'}
_MONO_WIDTH = 600
_OTHER_CHAR_WIDTH = 611


@dataclass(frozen=True)
class Word:
    """Text that stays on one line, and the space after it, which may hang past the line's end."""

    char_widths_pt: tuple[float, ...]
    space_pt: float
    width_pt: float

    def split(self, room_pt: float) -> tuple[int, float]:
        """Fill lines this wide with whole characters; return the line breaks needed and the last line's width."""
        breaks = 0
        used = 0.0
        for width in self.char_widths_pt:
            if used and used + width > room_pt:
                breaks += 1
                used = 0.0
            used += width
        return breaks, used


@dataclass(frozen=True)
class CellText:
    """A cell's text as measured words, one tuple per line that starts with a line break."""

    padding_pt: float
    paragraphs: tuple[tuple[float, tuple[Word, ...]], ...]  # (indent, words)

    @property
    def widest_word_pt(self) -> float:
        """The narrowest column that splits no word."""
        return max((indent + word.width_pt for indent, words in self.paragraphs for word in words), default=0.0) + self.padding_pt

    def count_lines(self, column_pt: float) -> tuple[int, int]:
        """The lines this cell needs in a column this wide, and how many line breaks fall inside words."""
        lines = splits = 0
        for indent, words in self.paragraphs:
            room = max(column_pt - self.padding_pt - indent, 1.0)
            lines += 1
            used = 0.0
            for word in words:
                if used and used + word.width_pt > room:
                    lines += 1
                    used = 0.0
                width = word.width_pt
                if width > room:
                    breaks, width = word.split(room)
                    lines += breaks
                    splits += breaks
                used += width + word.space_pt
        return max(lines, 1), splits


@cache
def _char_width(char: str, *, bold: bool, mono: bool) -> int:
    if unicodedata.combining(char) or char == "\u200b":
        return 0
    if unicodedata.east_asian_width(char) in ("W", "F") or char in _FULL_WIDTH_PUNCTUATION:
        return 1000
    if mono:
        return _MONO_WIDTH
    # An accented letter is as wide as its base letter.
    base = _CURLY_QUOTES.get(char) or unicodedata.normalize("NFD", char)[0]
    index = ord(base) - ord(" ")
    table = _ARIAL_BOLD if bold else _ARIAL
    return table[index] if 0 <= index < len(table) else _OTHER_CHAR_WIDTH


def _measure_chars(text: str, style: dict[str, Any]) -> list[float]:
    family = str((style.get("weightedFontFamily") or {}).get("fontFamily", ""))
    size = float((style.get("fontSize") or {}).get("magnitude", _DEFAULT_FONT_SIZE_PT))
    bold = bool(style.get("bold"))
    mono = any(name in family for name in ("Mono", "Courier", "Consolas"))
    return [_char_width(char, bold=bold, mono=mono) * size / 1000 for char in text]


def _split_words(runs: list[tuple[str, dict[str, Any]]]) -> tuple[Word, ...]:
    """Measure the words in styled runs; a word may cross runs. Docs breaks lines at spaces only, not after hyphens."""
    words: list[Word] = []
    chars: list[float] = []
    space = 0.0
    for text, style in runs:
        for part in re.findall(r"\s+|\S+", text):
            widths = _measure_chars(part, style)
            if part.isspace():
                space += sum(widths)
                continue
            if space:
                words.append(Word(tuple(chars), space, sum(chars)))
                chars, space = [], 0.0
            chars.extend(widths)
    if chars or space:
        words.append(Word(tuple(chars), space, sum(chars)))
    return tuple(words)


def _padding_pt(cell_style: dict[str, Any], side: str) -> float:
    """A cell's padding on one side; the API leaves out a magnitude of 0."""
    padding = cell_style.get(side)
    return _DEFAULT_CELL_PADDING_PT if padding is None else float(padding.get("magnitude", 0.0))


def measure_cell(cell: dict[str, Any], normal_text_style: dict[str, Any]) -> CellText:
    """Measure a raw Docs API table cell; normal_text_style is the tab's NORMAL_TEXT text style."""
    cell_style = cell.get("tableCellStyle") or {}
    padding = _padding_pt(cell_style, "paddingLeft") + _padding_pt(cell_style, "paddingRight")
    paragraphs: list[tuple[float, tuple[Word, ...]]] = []
    for element in cell.get("content", []):
        paragraph = element.get("paragraph")
        if paragraph is None:
            continue
        indent = float(((paragraph.get("paragraphStyle") or {}).get("indentStart") or {}).get("magnitude", 0.0))
        lines: list[list[tuple[str, dict[str, Any]]]] = [[]]
        for part in paragraph.get("elements", []):
            run = part.get("textRun") or {}
            style = {**normal_text_style, **(run.get("textStyle") or {})}
            first, *rest = str(run.get("content", "")).rstrip("\n").split("\v")
            lines[-1].append((first, style))
            lines.extend([(text, style)] for text in rest)
        paragraphs.extend((indent, _split_words(line)) for line in lines)
    return CellText(padding, tuple(paragraphs))


def _limit_to_total(widths: list[int], minimum: int, total: int) -> list[int]:
    """Lower the largest widths to one shared limit, no lower than minimum, so that they add up to at most total."""
    limit = max(widths)
    while limit > minimum and sum(min(width, limit) for width in widths) > total:
        limit -= 1
    return [min(width, limit) for width in widths]


class _Table:
    """The rows being fitted, with each column's line and split counts remembered per width."""

    def __init__(self, rows: list[list[CellText]], ncols: int) -> None:
        self._columns = [[row[ci] if ci < len(row) else CellText(0.0, ()) for row in rows] for ci in range(ncols)]
        self._counts: dict[tuple[int, int], tuple[list[int], int]] = {}

    def _count_column(self, ci: int, width: int) -> tuple[list[int], int]:
        key = (ci, width)
        if key not in self._counts:
            counts = [cell.count_lines(width - _COLUMN_SLACK_PT) for cell in self._columns[ci]]
            self._counts[key] = [lines for lines, _ in counts], sum(splits for _, splits in counts)
        return self._counts[key]

    def score(self, widths: list[int]) -> tuple[int, int]:
        """The table's height in lines plus the cost of its split words, then the lines of all its cells; lower is better."""
        columns = [self._count_column(ci, width) for ci, width in enumerate(widths)]
        height = sum(map(max, zip(*(lines for lines, _ in columns), strict=True)))
        return height + SPLIT_COST_LINES * sum(splits for _, splits in columns), sum(sum(lines) for lines, _ in columns)

    def words_width(self, ci: int) -> float:
        return sum(word.width_pt + word.space_pt for cell in self._columns[ci] for _, words in cell.paragraphs for word in words)


def _improve(table: _Table, widths: list[int], floors: list[int]) -> tuple[tuple[int, int], list[int]]:
    """Move width between pairs of columns for as long as that lowers the score."""
    best = table.score(widths)
    improved = True
    while improved:
        improved = False
        for step in _MOVE_STEPS_PT:
            for giver in range(len(widths)):
                for taker in range(len(widths)):
                    if giver == taker or widths[giver] - step < floors[giver]:
                        continue
                    trial = list(widths)
                    trial[giver] -= step
                    trial[taker] += step
                    score = table.score(trial)
                    if score < best:
                        best, widths, improved = score, trial, True
    return best, widths


def _narrow(table: _Table, widths: list[int], floors: list[int]) -> list[int]:
    """Take away the width that isn't saving any line. A column's lines never drop as it narrows, so bisect."""
    widths = list(widths)
    target = table.score(widths)
    for ci in range(len(widths)):
        low, high = floors[ci], widths[ci]
        while low < high:
            middle = (low + high) // 2
            if table.score([*widths[:ci], middle, *widths[ci + 1 :]]) == target:
                high = middle
            else:
                low = middle + 1
        widths[ci] = low
    return widths


def _whole_word_starts(whole_words: list[int], minimum: int, total: int) -> list[list[int]]:
    """For words that can't all stay whole: starts that each keep some columns' words whole while the rest share what is left.

    Keep each column alone, then the two, three and more columns with the shortest words.
    """
    ncols = len(whole_words)
    by_width = sorted(range(ncols), key=whole_words.__getitem__)
    starts = []
    for kept in [[ci] for ci in range(ncols)] + [by_width[:count] for count in range(2, ncols)]:
        others = [ci for ci in range(ncols) if ci not in kept]
        room = max(total - minimum * len(others), minimum * len(kept))
        kept_widths = _limit_to_total([whole_words[ci] for ci in kept], minimum, room)
        share = max(minimum, (total - sum(kept_widths)) // max(1, len(others)))
        start = [share] * ncols
        for ci, width in zip(kept, kept_widths, strict=True):
            start[ci] = width
        starts.append(start)
    return starts


def fit_column_widths(rows: list[list[CellText]], ncols: int, *, max_total_pt: float, min_col_pt: float) -> list[float]:
    """Return the column widths (whole points) for these rows; pass the rows of several tables to fit them alike.

    No word is split unless it is wider than MAX_WORD_SHARE of max_total_pt, or the columns' longest words
    don't fit side by side. The total passes max_total_pt only if ncols * min_col_pt does.
    """
    total = int(max_total_pt)
    minimum = max(1, round(min_col_pt))
    word_limit = int(total * MAX_WORD_SHARE)
    whole_words = []  # per column, the width that splits no word
    for ci in range(ncols):
        widest = max((row[ci].widest_word_pt for row in rows if ci < len(row)), default=0.0)
        whole_words.append(max(minimum, int(widest) + 1 + _COLUMN_SLACK_PT))
    base = _limit_to_total([max(minimum, min(width, word_limit)) for width in whole_words], minimum, total)
    # When the words can't all stay whole, the search may narrow any column, to choose which words to split.
    words_fit = sum(whole_words) <= total
    floors = base if words_fit else [minimum] * ncols

    table = _Table(rows, ncols)
    text_widths = [table.words_width(ci) for ci in range(ncols)]
    # The search only improves on where it starts, so start from several places: three splits of the spare width, from
    # widths that keep every word whole too if they fit, and otherwise from ones that keep different columns' words whole.
    starts = []
    for lowest in [base, whole_words] if words_fit else [base]:
        spare = max(0, total - sum(lowest))
        for weights in ([1.0] * ncols, text_widths, [width**0.5 for width in text_widths]):
            weight_sum = sum(weights) or 1.0
            starts.append([width + int(spare * weight / weight_sum) for width, weight in zip(lowest, weights, strict=True)])
    if not words_fit:
        starts += _whole_word_starts(whole_words, minimum, total)
    results = []
    for start in starts:
        score, widths = _improve(table, start, floors)
        widths = _narrow(table, widths, floors)
        results.append((score, sum(widths), widths))
    return [float(width) for width in min(results)[2]]


def _count_word_breaks(rows: list[list[CellText]], widths: list[float]) -> int:
    return sum(cell.count_lines(width - _COLUMN_SLACK_PT)[1] for row in rows for cell, width in zip(row, widths, strict=False))


def fit_column_widths_with_fewest_splits(
    rows: list[list[CellText]], ncols: int, *, max_total_pt: float, wide_max_total_pt: float, min_col_pt: float
) -> list[float]:
    """Fit within max_total_pt; if that splits words, use the narrowest maximum up to wide_max_total_pt that splits fewest.

    Only split words make a table wider, never fewer lines, so a table of plain prose stays within max_total_pt.
    A split that fit_column_widths chose to save lines, in a word wider than MAX_WORD_SHARE, counts too.
    """
    best = fit_column_widths(rows, ncols, max_total_pt=max_total_pt, min_col_pt=min_col_pt)
    fewest = _count_word_breaks(rows, best)
    total = max_total_pt
    while fewest and total < wide_max_total_pt:
        total = min(total + _WIDER_TRY_STEP_PT, wide_max_total_pt)
        widths = fit_column_widths(rows, ncols, max_total_pt=total, min_col_pt=min_col_pt)
        breaks = _count_word_breaks(rows, widths)
        if breaks < fewest:
            best, fewest = widths, breaks
    return best


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs format-tables --help\n")
    sys.exit(2)
