"""Change a Google Doc by editing a draft: save its text as a Markdown file, then find what was changed in the file and make those changes.

``save_draft`` writes the text without pending suggestions, and beside it a copy to compare with. ``apply_draft`` compares the edited file
with that copy, merges in what others have changed in the doc since, and turns the rest into a doc_change_list (``doc_change_list_apply``).
What others wrote always stays: when both changed the same words, theirs is kept and the draft's change is reported.
"""

from __future__ import annotations

import bisect
import difflib
import json
import re
import shlex
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nn_gdocs.doc_change_list_apply import ChangeMode, apply_doc_changes, plan_doc_changes
from nn_gdocs.doc_name_links import DocNameLinker
from nn_gdocs.doc_text_index import (
    CODE_BLOCK_EDGE,
    LIST_MARKER,
    IsShortLink,
    _build_char_index_map_with_links,
    _has_insertion_marker,
    _is_top_level_unordered,
    bulleted_paragraph_starts,
    fence_after,
    find_needle_positions,
    resolve_write_mode,
    select_tab,
    utf16_len,
)
from nn_gdocs.google_docs_client import GoogleDocsClient, doc_name_linker, doc_url
from nn_gdocs.nn_gdocs_errors import ExportTargetExistsError, RevisionConflictError, WriteUnconfirmedError

_HEADING_MARKS = {"TITLE": "# ", **{f"HEADING_{n}": "#" * n + " " for n in range(1, 7)}}
_TOKEN_RE = re.compile(r"\[\[[^\[\]\n]+\]\]|\[[^\]\n]+\]\((?:[^()\s]|\([^()\s]*\))+\)|\w+|\s+|[^\w\s]")
_LINK_TOKEN_RE = re.compile(r"\[\[.+\]\]|\[.+\]\(.+\)")
_MARK_RE = re.compile(r"^(?:#{1,6} |- )")
_ROW_RE = re.compile(r"\|.*\|\s*")
_RULE_ROW_RE = re.compile(r"\|(\s*:?-{2,}:?\s*\|)+\s*")
_ANCHOR_LENGTH = 60
_LEAST_LIKENESS = 0.3  # below this, two lines are a removed one and a new one
_ATTEMPTS = 3
_NO_MARK = -1


@dataclass(frozen=True)
class DraftLine:
    """One line of a doc's Markdown, with the doc index of each of its characters (_NO_MARK for Markdown's own)."""

    text: str
    at: tuple[int, ...] = ()
    newline_at: int | None = None  # the doc index of the paragraph's line break; None for a table's lines
    cells: tuple[DraftLine, ...] = ()
    kind: str = ""  # the paragraph's style and list
    holds_more: bool = False  # something that the text doesn't show: a horizontal line, a picture, a chip or a suggested insertion

    @property
    def mark(self) -> str:
        """The heading's or list item's mark, unless it is typed text."""
        found = _MARK_RE.match(self.text)
        return found[0] if found and self.at and self.at[0] == _NO_MARK and not self.cells else ""

    @property
    def words(self) -> str:
        """The characters that are in the doc itself."""
        return "".join(char for char, at in zip(self.text, self.at, strict=True) if at != _NO_MARK)

    @property
    def start(self) -> int:
        """The doc index of the first of them, or of the line break if there are none."""
        return next((at for at in self.at if at != _NO_MARK), _NO_MARK if self.newline_at is None else self.newline_at)


@dataclass
class DraftChanges:
    changes: list[dict[str, Any]] = field(default_factory=list)
    not_made: list[dict[str, str]] = field(default_factory=list)


def _runs_as_line(runs: list[dict[str, Any]], is_short_link: IsShortLink) -> tuple[str, list[int]]:
    """The Markdown of text runs without the last line break, and each character's doc index."""
    text, at = "", []
    n = 0
    while n < len(runs):
        url = ((runs[n]["textRun"].get("textStyle") or {}).get("link") or {}).get("url")
        can_be_written = bool(url and re.match("https?://", url))  # nn-gdocs makes no other link, such as mailto:, out of brackets
        words, places = "", []
        while n < len(runs) and ((runs[n]["textRun"].get("textStyle") or {}).get("link") or {}).get("url") == url:
            index = int(runs[n]["startIndex"])
            for char in runs[n]["textRun"].get("content", ""):
                if char not in (CODE_BLOCK_EDGE, "\n"):
                    words, places = words + char, [*places, index]
                index += utf16_len(char)
            n += 1
        before, after = ("", "") if not can_be_written or not words.strip() else ("[[", "]]") if is_short_link(words, url) else ("[", f"]({url})")
        text += before + words + after
        at += [_NO_MARK] * len(before) + places + [_NO_MARK] * len(after)
    return text, at


def _paragraph_lines(content: list[dict[str, Any]], lists: dict[str, Any], is_short_link: IsShortLink, *, in_cell: bool = False) -> list[DraftLine]:
    """The lines of paragraphs as they read with every pending suggestion rejected."""
    lines: list[DraftLine] = []
    runs: list[dict[str, Any]] = []
    holds_more = False
    for element in content:
        if "table" in element:
            lines += _table_lines(element["table"], lists, is_short_link)
        paragraph = element.get("paragraph")
        if not isinstance(paragraph, dict):
            continue
        shown = [e for e in paragraph.get("elements", []) if e.get("textRun") and not e["textRun"].get("suggestedInsertionIds")]
        if not runs and all(any(isinstance(v, dict) and v.get("suggestedInsertionIds") for v in e.values()) for e in paragraph.get("elements", [])):
            continue  # all of it is only suggested
        runs += shown
        holds_more |= len(shown) < len(paragraph.get("elements", []))
        if not runs or not runs[-1]["textRun"].get("content", "").endswith("\n"):
            continue  # its line break is only suggested, so it goes on in the next paragraph
        text, at = _runs_as_line(runs, is_short_link)
        newline_at = int(runs[-1]["endIndex"]) - 1
        bullet = paragraph.get("bullet") or {}
        kind = f"{(paragraph.get('paragraphStyle') or {}).get('namedStyleType')} {bullet.get('listId')} {bullet.get('nestingLevel', 0)}"
        runs = []
        mark = "" if in_cell or not text else _HEADING_MARKS.get(paragraph.get("paragraphStyle", {}).get("namedStyleType", ""), "")
        if not mark and text and not in_cell and _is_top_level_unordered(paragraph.get("bullet"), lists):
            mark = "" if text.startswith(LIST_MARKER) else LIST_MARKER
        lines.append(DraftLine(mark + text, (*[_NO_MARK] * len(mark), *at), newline_at, kind=kind, holds_more=holds_more))
        holds_more = False
    return lines


def _table_lines(table: dict[str, Any], lists: dict[str, Any], is_short_link: IsShortLink) -> list[DraftLine]:
    if _has_insertion_marker(table):
        return []
    lines: list[DraftLine] = []
    for row in table.get("tableRows", []):
        if _has_insertion_marker(row):
            continue
        cells = []
        for cell in row.get("tableCells", []):
            if _has_insertion_marker(cell):
                continue
            text, at, end = "", [], None
            for line in _paragraph_lines(cell.get("content", []), lists, is_short_link, in_cell=True):
                if line.text:
                    # A line break in a cell shows as a space.
                    text, at = (text + " ", [*at, _NO_MARK if end is None else end]) if text else (text, at)
                    text, at = text + line.text, [*at, *(line.at or [_NO_MARK] * len(line.text))]
                end = line.newline_at
            cells.append(DraftLine(text, tuple(at), end))
        lines.append(DraftLine("| " + " | ".join(c.text.replace("|", r"\|") for c in cells) + " |", cells=tuple(cells)))
        if len(lines) == 1:
            lines.append(DraftLine("| " + " | ".join("---" for _ in cells) + " |"))
    return lines


def draft_lines(raw: dict[str, Any], *, tab_id: str | None = None, tab_id_only: bool = False, is_short_link: IsShortLink) -> list[DraftLine]:
    doc_tab, _ = select_tab(raw, tab_id=tab_id, id_only=tab_id_only)
    return _paragraph_lines(doc_tab.get("body", {}).get("content", []), doc_tab.get("lists") or {}, is_short_link)


def _changed_parts(old: Sequence[str], new: Sequence[str]) -> list[tuple[int, int, int, int]]:
    return [op[1:] for op in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes() if op[0] != "equal"]


def _likeness(old: str, new: str) -> float:
    match = difflib.SequenceMatcher(None, old, new, autojunk=False)
    return match.ratio() if match.real_quick_ratio() >= _LEAST_LIKENESS and match.quick_ratio() >= _LEAST_LIKENESS else 0.0


def _pair_lines(old: Sequence[str], new: Sequence[str], marked: Sequence[bool], moved: set[str]) -> list[tuple[int, int]]:
    """Say which old line became which new one: the pairs, in the order of both, that are the most alike taken together.

    A heading or list item, which marked is true for, becomes plain text only with the same words: otherwise it is removed, and the text added.
    A line in moved is elsewhere in the other version, so it is no other line's new text. A table row goes first with one that has the same first cell.
    """

    def likeness(before: str, after: str, is_marked: bool) -> float:
        if not before.strip() or not after.strip() or _is_row(before) != _is_row(after) or _is_rule_row(before) != _is_rule_row(after):
            return 0.0
        if _words(before) == _words(after):
            return 1.0
        if before in moved or after in moved:
            return 0.0
        if is_marked and not _MARK_RE.match(after) and _MARK_RE.sub("", before, count=1) != after:
            return 0.0
        alike = _likeness(before, after)
        if alike < _LEAST_LIKENESS and (len(old) != 1 or len(new) != 1):
            return 0.0
        has_same_key = _is_row(before) and _row_cells(before)[0] == _row_cells(after)[0] != ""
        return max(alike, _LEAST_LIKENESS) ** 2 + has_same_key  # squared, because one close match is worth more than two poor ones

    scores = [[likeness(before, after, is_marked) for after in new] for before, is_marked in zip(old, marked, strict=True)]
    best = [[0.0] * (len(new) + 1) for _ in range(len(old) + 1)]  # best[i][j] is for the lines from old i and new j on
    for i in reversed(range(len(old))):
        for j in reversed(range(len(new))):
            paired = scores[i][j] + best[i + 1][j + 1] if scores[i][j] else 0.0
            best[i][j] = max(paired, best[i + 1][j], best[i][j + 1])
    pairs: list[tuple[int, int]] = []
    i = j = 0
    while i < len(old) and j < len(new):
        if scores[i][j] and best[i][j] == scores[i][j] + best[i + 1][j + 1]:
            pairs.append((i, j))
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            i += 1
        else:
            j += 1
    return pairs


def _changed_lines(old: Sequence[str], new: Sequence[str], marked: Sequence[bool] = ()) -> list[tuple[int, int, int, int]]:
    """The changed parts, with each changed line on its own: one line that became another, one that was removed, or lines that were added."""
    marked = marked or [False] * len(old)
    changed = _changed_parts(old, new)
    moved = {line for a1, a2, _, _ in changed for line in old[a1:a2]} & {line for _, _, b1, b2 in changed for line in new[b1:b2]}
    parts: list[tuple[int, int, int, int]] = []
    for a1, a2, b1, b2 in changed:
        became = {a1 + i: b1 + j for i, j in _pair_lines(old[a1:a2], new[b1:b2], marked[a1:a2], moved)}
        taken = b1
        for n in range(a1, a2):
            if n not in became:
                parts.append((n, n + 1, taken, taken))
                continue
            if became[n] > taken:
                parts.append((n, n, taken, became[n]))
            parts.append((n, n + 1, became[n], became[n] + 1))
            taken = became[n] + 1
        if taken < b2:
            parts.append((a2, a2, taken, b2))
    return parts


def _words(line: str) -> str:
    """A line without its mark."""
    return _MARK_RE.sub("", line, count=1)


def merge_texts(
    base: Sequence[str], theirs: Sequence[str], ours: Sequence[str], *, are_lines: bool = True
) -> tuple[list[str], list[tuple[list[str], list[str], list[str]]]]:
    """Merge two changed copies of base. Where both changed the same items, theirs stays, and the three versions are in the second result."""
    find_parts = _changed_lines if are_lines else _changed_parts
    parts = sorted([(*p, 0) for p in find_parts(base, theirs)] + [(*p, 1) for p in find_parts(base, ours)])
    # A line that ours moved must not come back at its new place if theirs removed it, or changed it where it was.
    # Its mark may have changed too, and other lines may read the same.
    changed = [{at for b1, b2, _, _, side in parts if side == n for at in range(b1, b2) if base[at].strip()} for n in (0, 1)]
    removed = {at for b1, b2, s1, s2, _ in parts if s1 == s2 for at in range(b1, b2)}
    fewer = Counter(base) - Counter(theirs)
    gone = {_words(base[at]) for at in changed[0] & changed[1] & removed if base[at] in fewer} if are_lines else set()
    merged: list[str] = []
    clashes: list[tuple[list[str], list[str], list[str]]] = []
    done = 0
    n = 0
    while n < len(parts):
        group, start, end = [parts[n]], parts[n][0], parts[n][1]
        n += 1
        # Changes to words that only touch count as one too: a word added right beside words that the other removed makes no sense alone.
        while n < len(parts) and (parts[n][0] < end or (parts[n][0] == end and (not are_lines or parts[n][:2] == (start, start)))):
            group.append(parts[n])
            end = max(end, parts[n][1])
            n += 1
        merged += base[done:start]
        done = end
        versions = []
        for side, items in ((0, theirs), (1, ours)):
            mine = [p for p in group if p[4] == side]
            whole: list[str] = []
            at = start
            for b1, b2, s1, s2, _ in mine:
                back = [item for item in items[s1:s2] if side and _words(item) in gone]
                clashes += [([item], [], [item]) for item in back]
                whole += [*base[at:b1], *(item for item in items[s1:s2] if item not in back)]
                at = b2
            versions.append([*whole, *base[at:end]])
        their_part, our_part = versions
        sides = {p[4] for p in group}
        if sides == {1}:
            merged += our_part
        elif sides == {0} or their_part == our_part:
            merged += their_part
        elif start == end and are_lines:  # both added lines at one place
            merged += [*their_part, *our_part]
        else:
            old = list(base[start:end])
            if are_lines and len(old) == len(their_part) == len(our_part) == 1:
                words, word_clashes = merge_texts(*(_TOKEN_RE.findall(v[0]) for v in (old, their_part, our_part)), are_lines=False)
                merged.append("".join(words))
                clashes += [(["".join(p)] for p in clash) for clash in word_clashes]  # type: ignore[misc]
            else:
                merged += their_part
                clashes.append((old, their_part, our_part))
    return [*merged, *base[done:]], [tuple(list(v) for v in clash) for clash in clashes]  # type: ignore[misc]


def _row_cells(line: str) -> list[str]:
    return [c.strip().replace(r"\|", "|") for c in re.split(r"(?<!\\)\|", line.strip()[1:-1])]


def _is_row(line: str) -> bool:
    return bool(_ROW_RE.fullmatch(line))


def _is_rule_row(line: str) -> bool:
    return bool(_RULE_ROW_RE.fullmatch(line))


class _ChangeFinder:
    """Turns the differences between a doc's lines and new lines into changes for a doc_change_list."""

    def __init__(self, raw: dict[str, Any], lines: list[DraftLine], *, is_edit: bool, tab_id: str | None, tab_id_only: bool) -> None:
        doc_tab, _ = select_tab(raw, tab_id=tab_id, id_only=tab_id_only)
        body = doc_tab.get("body", {}).get("content", [])
        self.text, self.starts, *_ = _build_char_index_map_with_links(body, skip_suggested_insertions=is_edit)
        self.bullets = bulleted_paragraph_starts(body, doc_tab.get("lists") or {})
        self.lines = lines
        self.removed: set[int] = set()  # the numbers of the lines that the draft leaves out
        self.is_edit = is_edit
        self.gets_lines: set[int] = set()  # the numbers of the lines that new lines were put below, not counting removed lines between them
        self.restyled: set[int] = set()  # the numbers of the lines that get another mark
        self.last_insert: int | None = None  # where in the text the last change was, if it only added something below or behind
        self.last_before: int | None = None  # its doc index, if it added something in front
        self.found = DraftChanges()

    def not_made(self, line: str, reason: str) -> None:
        self.found.not_made.append({"line": line if len(line) <= 200 else line[:200] + "…", "reason": reason})

    def _add(self, op: str, first: int, words: str, line: str, **more: Any) -> None:
        """Add a change of the words that start at doc index first, unless a pending suggestion or a picture is among them."""
        pos = bisect.bisect_left(self.starts, first)
        end = pos + len(words)
        is_unbroken = all(self.starts[n] + utf16_len(self.text[n]) == self.starts[n + 1] for n in range(pos, min(end, len(self.starts)) - 1))
        if self.starts[pos : pos + 1] != [first] or self.text[pos:end].replace("\n", " ") != words.replace("\n", " ") or not is_unbroken:
            why = (
                "A pending suggestion, a picture or a chip is among these words. Withdraw the suggestion first if it is yours; if not, comment on nearby text."
            )
            self.not_made(line, why)
            return
        words = self.text[pos:end]
        if op == "insert_after" and self.last_insert == end:  # new lines below a line that got new words at its end
            self.found.changes[-1] |= {"text": self.found.changes[-1]["text"] + more["text"], **{k: v for k, v in more.items() if k != "text"}}
            return
        is_right_behind = pos > 0 and self.last_insert == pos and self.starts[pos - 1] + utf16_len(self.text[pos - 1]) == first
        if op == "insert_before" and (self.last_before == first or is_right_behind):  # new lines above a line that got new words in front
            self.found.changes[-1]["text"] += more["text"]
            return
        self.last_insert = self.last_before = None
        hits = [at for at, _ in find_needle_positions(self.text, self.starts, words, self.bullets)]
        while pos not in hits:  # "- x" is found only as a real bullet when there is one, so take in the character before it
            if not pos or self.text[pos - 1] == "\n" or self.starts[pos - 1] + utf16_len(self.text[pos - 1]) != self.starts[pos]:
                self.not_made(
                    line, "These words can't be told from a list item elsewhere in the doc. Use doc_change_list_apply with more of the text around them."
                )
                return
            pos, words = pos - 1, self.text[pos - 1] + words
            if op == "replace":
                more["text"] = words[0] + more["text"]
            hits = [at for at, _ in find_needle_positions(self.text, self.starts, words, self.bullets)]
        where = {"occurrence": hits.index(pos) + 1} if len(hits) > 1 else {}
        self.found.changes.append({"op": op, "find": words, **more, **where})
        self.last_insert = end if op == "insert_after" else None
        self.last_before = first if op == "insert_before" else None

    def change_words(self, old: DraftLine, new: str, *, mark: str = "") -> None:
        """Change only the words that differ, so that links, formatting and comments on the others stay. A new mark goes in front of the first words."""
        tokens = _TOKEN_RE.findall(old.text)
        offsets = [0]
        for token in tokens:
            offsets.append(offsets[-1] + len(token))
        new_tokens = _TOKEN_RE.findall(new)
        parts: list[list[int]] = []
        for part in _changed_parts(tokens, new_tokens):
            between = slice(offsets[parts[-1][1]], offsets[part[0]]) if parts else slice(0)
            # Only spaces or punctuation are between them, and not the break between two paragraphs of a table cell.
            breaks = [at for at in old.at[between] if at != _NO_MARK and self.text[bisect.bisect_left(self.starts, at)] == "\n"]
            if parts and not breaks and not any(char.isalnum() for char in old.text[between]):
                parts[-1][1], parts[-1][3] = part[1], part[3]
            else:
                parts.append(list(part))
        if mark and (parts[0][0] or parts[0][2] == parts[0][3]):  # no new words come first, so only the paragraph changes
            unchanged = next((a1 for a1, *_ in parts if a1), len(tokens))
            first = DraftLine(old.text[: offsets[unchanged]], old.at[: offsets[unchanged]])
            self._add("replace", first.start, first.words, mark + new, text=mark + first.words)
            mark = ""
        for a1, a2, b1, b2 in parts:
            text, op = mark + "".join(new_tokens[b1:b2]), "replace"
            mark = ""
            if a1 == a2 and a1:
                a1, op = a1 - 1, "insert_after"
            elif a1 == a2:
                a2, op = 1, "insert_before"
            part_of_line = DraftLine(old.text[offsets[a1] : offsets[a2]], old.at[offsets[a1] : offsets[a2]])
            had_link = op == "replace" and any(_LINK_TOKEN_RE.fullmatch(t) for t in tokens[a1:a2])
            self._add(op, part_of_line.start, part_of_line.words, new, text=text, **({"preserve_link": False} if had_link else {}))

    def change_line(self, n: int, new: str) -> None:
        old = self.lines[n]
        if not old.at and _is_rule_row(old.text):
            return
        if old.cells or _is_row(new) and not old.at:
            self._change_row(n, new)
            return
        found = _MARK_RE.match(new)
        mark = found[0] if found else ""
        if mark != old.mark:
            self.restyled.add(n)
        if old.mark == mark or not old.mark and (not mark or old.text.startswith(mark)):
            cut = len(old.mark)
            self.change_words(DraftLine(old.text[cut:], old.at[cut:], old.newline_at), new[cut:])
        elif old.holds_more:
            self.not_made(
                new,
                "This line holds something that the draft doesn't show, so its mark (#, - or none) can't be changed. Leave the mark as it is, or put a heading on a new line above it.",
            )
        elif new[len(mark) :] == old.text[len(old.mark) :]:  # only the mark differs, so the words, their links and comments stay
            self._add("replace", old.start, old.words, new, text=mark + old.words, **({} if mark else {"ends_list": True}))
        elif mark == LIST_MARKER or _TOKEN_RE.findall(new[len(mark) :])[:1] == _TOKEN_RE.findall(old.text[len(old.mark) :])[:1]:
            cut = len(old.mark)
            self.change_words(DraftLine(old.text[cut:], old.at[cut:], old.newline_at), new[len(mark) :], mark=mark)
        else:  # a heading mark is only read in front of words that stay, or of a whole paragraph
            had_link = any(_LINK_TOKEN_RE.fullmatch(t) for t in _TOKEN_RE.findall(old.text))
            self._add("replace", old.start, old.words, new, text=new, **({"preserve_link": False} if had_link else {}))

    def _change_row(self, n: int, new: str) -> None:
        cells = _row_cells(new) if _is_row(new) else []
        old = self.lines[n]
        if len(cells) != len(old.cells):
            self.not_made(new, f"The table has {len(old.cells)} columns, and this line {len(cells)}. Write | inside a cell as \\|.")
            return
        for old_cell, cell in zip(old.cells, cells, strict=True):
            if old_cell.text.strip() == cell:
                continue
            if old_cell.text:
                self.change_words(old_cell, cell)
            else:
                self._add("insert_before", old_cell.newline_at or 0, "\n", new, text=cell)

    def _ends_code_block(self, n: int) -> bool:
        """Whether an empty line holds the edge of one of Google's code blocks, a character that the text leaves out."""
        pos = bisect.bisect_left(self.starts, self.lines[n].newline_at or 0)
        return pos > 0 and self.starts[pos - 1] + utf16_len(self.text[pos - 1]) != self.lines[n].newline_at

    def add_lines(self, n: int, new: list[str]) -> None:
        """Add lines above line n of the doc."""
        while new and not new[-1].strip() and n == len(self.lines):
            new = new[:-1]
        if not new:
            return
        above = n - 1
        while above in self.removed:
            above -= 1
        place = above + 1
        self.gets_lines.add(above)
        if above >= 0 and _is_rule_row(self.lines[above].text) and not self.lines[above].at:
            above -= 1
        if not (above >= 0 and self.lines[above].at and _is_row(self.lines[above].text)):  # rows below a row that is typed as text are text too
            new = self._add_table_lines(self.lines[above] if above >= 0 else None, new)
            if not new:
                return
        text = "\n".join(new)
        # After the last text above, over any empty lines between them.
        last = above
        while (
            last >= 0
            and not self.lines[last].text
            and self.lines[last].newline_at is not None
            and not self.lines[last].holds_more
            and not self._ends_code_block(last)
            and last - 1 not in self.removed
        ):
            last -= 1
        if last >= 0 and self.lines[last].newline_at is not None:
            anchor = self.lines[last]
            newline = bisect.bisect_left(self.starts, anchor.newline_at or 0)
            end = newline + above - last
            is_text_to_the_end = bool(anchor.words) and newline > 0 and self.starts[newline - 1] + utf16_len(self.text[newline - 1]) == anchor.newline_at
            is_text_to_the_end &= self.text[newline - 1] != "\n"  # a suggested line break
            if is_text_to_the_end and self.text[newline:end] == "\n" * (above - last):
                start = end
                while start > max(self.text.rfind("\n", 0, newline) + 1, end - _ANCHOR_LENGTH) and (
                    start == end or self.starts[start] == self.starts[start - 1] + utf16_len(self.text[start - 1])
                ):
                    start -= 1
                ends_list = {"ends_list": True} if anchor.mark == LIST_MARKER and above == last else {}
                self._add("insert_after", self.starts[start], self.text[start:end], new[0], text="\n" + text, **ends_list)
                return
        below = self.lines[place] if place < len(self.lines) else None  # maybe a line that is removed: its place is still there
        if below and below.newline_at is not None and place in self.removed and not below.mark and not below.holds_more:
            # The old line's paragraph takes the new text, which would get the style of the line below it otherwise.
            self.removed.discard(place)
            had_link = {"preserve_link": False} if below.words else {}
            self._add("replace" if below.words else "insert_before", below.start, below.words or "\n", new[0], text=text, **had_link)
            return
        after = next((line for m, line in enumerate(self.lines) if m > place and m not in self.removed), None)
        if below and place in self.removed and below.mark == LIST_MARKER and after and after.mark not in ("", LIST_MARKER):
            # The new text would become part of the heading below.
            self.not_made(new[0], f"The list item {below.words!r} can't become this text here. Add the text elsewhere, and delete the item by itself.")
            return
        if (
            last >= 0 and self.lines[last].newline_at is not None and above == last and place < len(self.lines) and not self.lines[place].cells
        ):  # the line ends in a picture or the like, so go to the start of the next
            self._add("insert_after", self.lines[last].newline_at or 0, "\n", new[0], text=text + "\n")
            return
        end_line = self.lines[-1] if place == len(self.lines) and self.lines else None
        if end_line and end_line.newline_at is not None and not end_line.text and not end_line.holds_more:  # the empty line that ends a doc below a table
            self._add("insert_before", end_line.newline_at, "\n", new[0], text=text)
            return
        if below and below.newline_at is not None and not below.holds_more:
            first_word = _TOKEN_RE.match(below.words)
            self._add("insert_before", below.start, first_word[0] if first_word else "\n", new[0], text=text + "\n")
            return
        self.not_made(new[0], "There is no text just above or below this place to put the new lines beside. Add them to a line that has text.")

    def _add_table_lines(self, above: DraftLine | None, new: list[str]) -> list[str]:
        """Add the rows among the new lines to the table above, and return the lines that aren't in a table."""
        rows = 0
        while above and above.cells and rows < len(new) and _is_row(new[rows]) and not (rows + 1 < len(new) and _is_rule_row(new[rows + 1])):
            rows += 1
        if above and rows:
            self._add_rows(above, new[:rows])
        rest = new[rows:]
        if table := [line for line in rest if _is_row(line)]:
            self.not_made(table[0], "A new table can't be added this way. Ask tools_manager to add it.")
        return [line for line in rest if not _is_row(line)]

    def _add_rows(self, above: DraftLine, rows: list[str]) -> None:
        cell = next((c for c in above.cells if c.words), None)
        for row in rows:
            cells = _row_cells(row)
            if _is_rule_row(row):
                continue
            if cell is None:
                self.not_made(row, "The row above is empty, so the new one can't be placed. Fill the row above first.")
                continue
            if len(cells) != len(above.cells):
                self.not_made(row, f"The table has {len(above.cells)} columns, and this row {len(cells)}. Write | inside a cell as \\|.")
                continue
            words, end = "", cell.start  # its first paragraph, up to any link
            for char, at in zip(cell.text, cell.at, strict=True):
                if at == end:
                    words, end = words + char, end + utf16_len(char)
                elif words:
                    break
            self._add("table_row_insert", cell.start, words, row, cells=cells)

    def _can_be_deleted(self, n: int) -> bool:
        return n in self.removed and self.lines[n].newline_at is not None and not self.lines[n].holds_more

    def remove_line(self, n: int) -> None:
        line = self.lines[n]
        if line.cells:
            self.not_made(line.text, "A table row can't be deleted this way. gdocs_tools__runbook, under Gotchas, says how.")
        elif line.holds_more:
            why = (
                "This line holds something that the draft doesn't show: a horizontal line, a picture, a chip or a suggested insertion. So it was left as it is."
            )
            self.not_made(line.text, why)
        elif line.newline_at is not None:
            first, following = n, n + 1
            while self._can_be_deleted(first - 1):
                first -= 1
            while self._can_be_deleted(following):
                following += 1
            kept = self.lines[first - 1] if first else None
            # Google keeps a doc's last line break, and with it the last line's style, so it can end the kept line only if that has the same.
            # A suggested deletion takes the kept line's break only once it is accepted, which would give a new style there, or new lines, the last line's style.
            ends_kept = self.is_edit or first - 1 not in self.gets_lines | self.restyled
            if following == len(self.lines) and ends_kept and kept and kept.newline_at is not None and kept.kind == self.lines[-1].kind:
                self._add("replace", self.lines[n - 1].newline_at or 0, "\n" + line.words, line.text, text="")
            elif n + 1 < len(self.lines) and not self.lines[n + 1].cells:
                self._add("replace", line.start, line.words + "\n", line.text, text="")
            elif line.words:  # the last line, or one above a table
                self._add("replace", line.start, line.words, line.text, text="")
            else:
                self.not_made(line.text, "The empty line above a table, or at the end of the doc, stays.")


def _without_added_blank_lines(old: Sequence[str], new: list[str]) -> list[str]:
    """Drop the empty lines that were added, unless the doc itself has them between its paragraphs, or they are inside a code fence."""
    texts = sum(bool(line.strip()) for line in old)
    if sum(not line.strip() for line in old) * 3 >= texts > 0:
        return new
    keep = [True] * len(new)
    fence, fenced = None, []
    for line in new:
        fence = fence_after(line, fence)
        fenced.append(fence is not None)
    for _, _, b1, b2 in _changed_parts(old, new):
        for n in range(b1, b2):
            keep[n] = bool(new[n].strip()) or fenced[n]
    return [line for line, kept in zip(new, keep, strict=True) if kept]


def _stretches(old: Sequence[str], new: Sequence[str], marked: Sequence[bool] = ()) -> list[list[tuple[int, int, int, int]]]:
    """The changed lines, as in _changed_lines, in groups with no unchanged line inside."""
    stretches: list[list[tuple[int, int, int, int]]] = []
    for part in _changed_lines(old, new, marked):
        if stretches and stretches[-1][-1][1::2] == part[::2]:
            stretches[-1].append(part)
        else:
            stretches.append([part])
    return stretches


def _changed_texts(stretch: list[tuple[int, int, int, int]], old: Sequence[str], new: Sequence[str]) -> set[str]:
    """The words of its lines, without marks: a line that moved may have got another one."""
    return {_words(line) for a1, a2, b1, b2 in stretch for line in [*old[a1:a2], *new[b1:b2]] if line.strip()}


def _loses_words(old: str, new: str) -> bool:
    return bool(Counter(re.findall(r"\w+", old)) - Counter(re.findall(r"\w+", new)))


def _moves_words(old: str, new: str) -> bool:
    """Whether words that were taken out at one place of a line are among those put in at another."""
    before, after = _TOKEN_RE.findall(old), _TOKEN_RE.findall(new)
    parts = _changed_parts(before, after)
    out, put_in = ([set(re.findall(r"\w+", "".join(words))) for words in side] for side in zip(*((before[a:b], after[c:d]) for a, b, c, d in parts)))
    return any(words & others for n, words in enumerate(out) for m, others in enumerate(put_in) if n != m)


def find_draft_changes(
    raw: dict[str, Any],
    lines: list[DraftLine],
    new: list[str],
    *,
    is_edit: bool,
    tab_id: str | None = None,
    tab_id_only: bool = False,
    together: Sequence[set[str]] = (),
    names: DocNameLinker | None = None,
) -> DraftChanges:
    """The changes that turn the doc's lines into the new ones, and those that can't be made this way, with the reason.

    together has the lines that the draft itself changed in one place, which lines of others may have split up since. With names, a
    [[TITLE]] that no doc has counts as a change that can't be made.
    """
    old = [line.text for line in lines]
    new = _without_added_blank_lines(old, new)
    stretches = _stretches(old, new, [bool(line.mark) for line in lines])
    removed = [{a1 for a1, a2, b1, b2 in parts if a1 < a2 and b1 == b2} for parts in stretches]
    # Where a new line can't be made, the lines that it may stand for stay. Then the others may need other places, so all of it is done again.
    kept: set[int] = set()
    while True:
        finder = _ChangeFinder(raw, lines, is_edit=is_edit, tab_id=tab_id, tab_id_only=tab_id_only)
        finder.removed = set().union(*removed) - kept
        failures: list[tuple[list[tuple[int, int, int, int]], bool]] = []  # each stretch where a part failed, and whether new lines did
        made: list[tuple[int, list[tuple[int, int, int, int]], bool]] = []  # each part's stretch, with the number of changes up to its end
        failed: set[int] = set()
        torn = {a1: _moves_words(old[a1], new[b1]) for parts in stretches for a1, a2, b1, b2 in parts if a1 < a2 and b1 < b2 and a1 not in kept}
        ends: list[tuple[int, int]] = []  # the number of changes up to the end of each changed line
        for parts in stretches:
            for a1, a2, b1, b2 in parts:
                reported = len(finder.found.not_made)
                if a1 == a2:
                    finder.add_lines(a1, new[b1:b2])
                elif b1 < b2 and a1 not in kept:
                    finder.change_line(a1, new[b1])
                made.append((len(finder.found.changes), parts, a1 == a2))
                if a1 < a2 and b1 < b2:
                    ends.append((len(finder.found.changes), a1))
                if len(finder.found.not_made) > reported:
                    failures.append((parts, a1 == a2))
                    if torn.get(a1) and a1 < a2:
                        failed.add(a1)
        if finder.found.changes:  # what the plan will refuse isn't made either
            plan = plan_doc_changes(raw, finder.found.changes, mode="edit" if is_edit else "suggest", tab_id=tab_id, tab_id_only=tab_id_only, names=names)
            for result in plan.results:
                if result["status"] != "would_apply":
                    line = next((n for end, n in ends if result["index"] < end), None)
                    if line is not None and torn.get(line):
                        failed.add(line)
                    last, stretch = next((end, parts) for end, parts, _ in made if result["index"] < end)
                    # New lines below a changed line can be in one change with it.
                    failures.append((stretch, any(is_new for end, parts, is_new in made if end == last and parts is stretch)))
        for parts, new_lines_failed in failures:
            texts = _changed_texts(parts, old, new)
            texts = texts.union(*(group for group in together if group & texts))
            failed |= {n for n in set().union(*removed) if _words(old[n]) in texts} | {a1 for a1, a2, b1, b2 in parts if a1 < a2 and b1 == b2}
            if new_lines_failed:  # words taken out of a line that was changed with them may have gone into them
                failed |= {
                    a1
                    for stretch in stretches
                    if stretch is parts or _changed_texts(stretch, old, new) & texts
                    for a1, a2, b1, b2 in stretch
                    if a1 < a2 and b1 < b2 and _loses_words(old[a1], new[b1])
                }
        if failed <= kept:
            break
        kept |= failed
    for n in sorted(finder.removed | kept):
        if n not in kept or lines[n].newline_at is None and n in set().union(*removed):
            finder.remove_line(n)
        elif old[n].strip():
            finder.not_made(old[n], "This line stays, because a change right beside it couldn't be made. If it is to go, delete it by itself.")
    return finder.found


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
    text = "\n".join(line.text for line in lines) + "\n"
    threads = {kind: [t for t in raw.get(kind) or [] if isinstance(t, dict) and t.get("status") == "OPEN"] for kind in ("comments", "suggestions")}
    folder.mkdir(parents=True, exist_ok=True)
    draft.write_text(text, encoding="utf-8", newline="")
    base_file.write_text(json.dumps({"document_id": doc_id, "tab_id": tab, "tab_id_only": tab_id_only, "text": text}), encoding="utf-8")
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


def apply_draft(client: GoogleDocsClient, draft: Path, *, mode: ChangeMode = "auto", dry_run: bool = False) -> dict[str, Any]:
    """Make the changes that were made in a draft, keeping what others have changed in the doc since it was saved.

    The changes are found against one read of the doc, and the write is tied to it. If the doc changes in between, all of it is done again.
    """
    base_file, _, comments_file = _paths(draft)
    if not base_file.exists():
        raise FileNotFoundError(f"{base_file} isn't there, so the draft can't be compared with the doc. Save a new one with doc_draft_save.")
    base = json.loads(base_file.read_text(encoding="utf-8"))
    comments = _load_comments(comments_file)
    save_again = (
        f"nn-gdocs --account {client.account} doc_draft_save {base['document_id']}"
        + (f" --tab {base['tab_id']}" if base["tab_id"] else "")
        + " --dir NEW-FOLDER"
    )
    if base.get("applied"):
        raise ValueError(
            f"{draft} was sent already. If that run ended without a clear answer, its changes may or may not be in the doc. Save a new draft for more changes, "
            f"or to check for the old ones and make those that are missing: {save_again}"
        )
    before = base["text"].removesuffix("\n").split("\n")
    after = draft.read_bytes().decode("utf-8").replace("\r\n", "\n").removesuffix("\n").split("\n")
    doc_id, tab, tab_id_only = base["document_id"], base["tab_id"], base["tab_id_only"]
    after = _without_added_blank_lines(before, after)
    together = [_changed_texts(stretch, before, after) for stretch in _stretches(before, after)]
    for attempt in range(1, _ATTEMPTS + 1):
        raw = client.get_raw_doc(doc_id, include_comments=True)
        names = doc_name_linker(client, doc_id=doc_id, doc_title=str(raw.get("title") or ""))
        lines = draft_lines(raw, tab_id=tab, tab_id_only=tab_id_only, is_short_link=names.is_short_link)
        merged, clashes = merge_texts(before, [line.text for line in lines], after)
        is_edit = resolve_write_mode(raw, mode, tab, tab_id_only)[0] == "EDIT"
        found = find_draft_changes(raw, lines, merged, is_edit=is_edit, tab_id=tab, tab_id_only=tab_id_only, together=together, names=names)
        changes = [*found.changes, *comments]
        if not changes:
            result: dict[str, Any] = {"output_state": "applied", "changed": False, "dry_run": dry_run, "document_id": doc_id, "url": doc_url(doc_id)}
            result |= {"changes": [], "reasons": [], "warnings": []}
            break
        try:
            result = apply_doc_changes(client, doc_id, changes, mode=mode, tab_id=tab, dry_run=dry_run, read=raw)
            break
        except RevisionConflictError:
            if attempt == _ATTEMPTS:
                raise RevisionConflictError(
                    f"Someone changed doc {doc_id} during each of the {_ATTEMPTS} tries, so nothing was written. Run the same command again in a few minutes."
                ) from None
        except WriteUnconfirmedError:
            base_file.write_text(json.dumps({**base, "applied": True}), encoding="utf-8")
            raise
    if result["changed"] is not False and not dry_run:
        base_file.write_text(json.dumps({**base, "applied": True}), encoding="utf-8")
    result["warnings"] = list(dict.fromkeys([*result["warnings"], *names.warnings]))
    conflicts = [{"was": "\n".join(old), "is_now": "\n".join(theirs), "yours": "\n".join(ours)} for old, theirs, ours in clashes]
    reasons = [r for r in result["reasons"] if not r.startswith(("Fix the refused changes", "Nothing was written."))]
    reasons += [f"not made: {item['line']!r}: {item['reason']}" for item in found.not_made]
    reasons += [
        f"conflict: someone changed {c['was']!r} to {c['is_now']!r} after the draft was saved, so that stays, and not {c['yours']!r}" for c in conflicts
    ]
    # The change list gives the reason for each change that it refused itself.
    refused = [c for c in result["changes"] if c["index"] < len(found.changes) and "reason" in c]

    def line_of(change: dict[str, Any]) -> str:
        return " | ".join(change["cells"]) if "cells" in change else (change["text"] or change["find"]).strip("\n")

    not_made = [*found.not_made, *({"line": line_of(found.changes[c["index"]]), "reason": c["reason"]} for c in refused)]
    state = result["output_state"]
    if state in ("applied", "refused") and reasons:
        state = "partly_applied" if result["changed"] else "refused"
    if reasons and state != "error":
        reasons.append(
            f"The rest is done. For what is left, save a new draft ({save_again}) or use doc_change_list_apply."
            if result["changed"] and not dry_run
            else "Nothing was written."
        )
    return {**result, "output_state": state, "not_made": not_made, "conflicts": conflicts, "reasons": reasons}


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
