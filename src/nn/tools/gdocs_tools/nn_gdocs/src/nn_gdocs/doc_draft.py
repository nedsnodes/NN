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
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nn_gdocs.doc_change_list_apply import ChangeMode, apply_doc_changes
from nn_gdocs.doc_text_index import (
    CODE_BLOCK_EDGE,
    LIST_MARKER,
    IsShortLink,
    _build_char_index_map_with_links,
    _has_insertion_marker,
    _is_top_level_unordered,
    bulleted_paragraph_starts,
    find_needle_positions,
    resolve_write_mode,
    select_tab,
    utf16_len,
)
from nn_gdocs.google_docs_client import GoogleDocsClient, doc_name_linker, doc_url
from nn_gdocs.nn_gdocs_errors import ExportTargetExistsError, RevisionConflictError, WriteUnconfirmedError

_HEADING_MARKS = {"TITLE": "# ", **{f"HEADING_{n}": "#" * n + " " for n in range(1, 7)}}
_TOKEN_RE = re.compile(r"\[\[[^\[\]\n]+\]\]|\[[^\]\n]+\]\([^)\s]+\)|\w+|\s+|[^\w\s]")
_LINK_TOKEN_RE = re.compile(r"\[\[.+\]\]|\[.+\]\(.+\)")
_MARK_RE = re.compile(r"#{1,6} |- ")
_ROW_RE = re.compile(r"\|.*\|\s*")
_RULE_ROW_RE = re.compile(r"\|(\s*:?-{3,}:?\s*\|)+\s*")
_FENCE_RE = re.compile(r"\s*(```|~~~)")
_ANCHOR_LENGTH = 60
_LEAST_LIKENESS = 0.3  # below this, two lines are a removed one and a new one
_LEAST_WORDS_APART = 3  # changes in one line with fewer unchanged words between them become one
_ATTEMPTS = 3
_NO_MARK = -1


@dataclass(frozen=True)
class DraftLine:
    """One line of a doc's Markdown, with the doc index of each of its characters (_NO_MARK for Markdown's own)."""

    text: str
    at: tuple[int, ...] = ()
    newline_at: int | None = None  # the doc index of the paragraph's line break; None for a table's lines
    cells: tuple[DraftLine, ...] = ()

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
        words, places = "", []
        while n < len(runs) and ((runs[n]["textRun"].get("textStyle") or {}).get("link") or {}).get("url") == url:
            index = int(runs[n]["startIndex"])
            for char in runs[n]["textRun"].get("content", ""):
                if char not in (CODE_BLOCK_EDGE, "\n"):
                    words, places = words + char, [*places, index]
                index += utf16_len(char)
            n += 1
        before, after = ("", "") if not url or not words.strip() else ("[[", "]]") if is_short_link(words, url) else ("[", f"]({url})")
        text += before + words + after
        at += [_NO_MARK] * len(before) + places + [_NO_MARK] * len(after)
    return text, at


def _paragraph_lines(content: list[dict[str, Any]], lists: dict[str, Any], is_short_link: IsShortLink, *, in_cell: bool = False) -> list[DraftLine]:
    """The lines of paragraphs as they read with every pending suggestion rejected."""
    lines: list[DraftLine] = []
    runs: list[dict[str, Any]] = []
    for element in content:
        if "table" in element:
            lines += _table_lines(element["table"], lists, is_short_link)
        paragraph = element.get("paragraph")
        if not isinstance(paragraph, dict):
            continue
        runs += [e for e in paragraph.get("elements", []) if e.get("textRun") and not e["textRun"].get("suggestedInsertionIds")]
        if not runs or not runs[-1]["textRun"].get("content", "").endswith("\n"):
            continue  # its line break is only suggested, so it goes on in the next paragraph
        text, at = _runs_as_line(runs, is_short_link)
        newline_at = int(runs[-1]["endIndex"]) - 1
        runs = []
        mark = "" if in_cell or not text else _HEADING_MARKS.get(paragraph.get("paragraphStyle", {}).get("namedStyleType", ""), "")
        if not mark and text and not in_cell and _is_top_level_unordered(paragraph.get("bullet"), lists):
            mark = "" if text.startswith(LIST_MARKER) else LIST_MARKER
        lines.append(DraftLine(mark + text, (*[_NO_MARK] * len(mark), *at), newline_at))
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
            text, at = "", []
            for line in _paragraph_lines(cell.get("content", []), lists, is_short_link, in_cell=True):
                if line.text:
                    text, at = (text + " ", [*at, _NO_MARK]) if text else (text, at)
                    text, at = text + line.text, [*at, *line.at]
            cells.append(DraftLine(text, tuple(at)))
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


def _pair_lines(old: Sequence[str], new: Sequence[str]) -> list[tuple[int, int]]:
    """Say which old line became which new one: the pairs, in the order of both, that are the most alike taken together."""

    def likeness(before: str, after: str) -> float:
        # A heading or list item can't become plain text where it stands, so it is removed, and the text added.
        if not before.strip() or not after.strip() or _is_row(before) != _is_row(after) or (_MARK_RE.match(before) and not _MARK_RE.match(after)):
            return 0.0
        alike = _likeness(before, after)
        return alike if alike >= _LEAST_LIKENESS or len(old) != 1 or len(new) != 1 else _LEAST_LIKENESS

    scores = [[likeness(before, after) for after in new] for before in old]
    best = [[0.0] * (len(new) + 1) for _ in range(len(old) + 1)]  # best[i][j] is for the lines from old i and new j on
    for i in reversed(range(len(old))):
        for j in reversed(range(len(new))):
            paired = scores[i][j] + best[i + 1][j + 1] if scores[i][j] >= _LEAST_LIKENESS else 0.0
            best[i][j] = max(paired, best[i + 1][j], best[i][j + 1])
    pairs: list[tuple[int, int]] = []
    i = j = 0
    while i < len(old) and j < len(new):
        if scores[i][j] >= _LEAST_LIKENESS and best[i][j] == scores[i][j] + best[i + 1][j + 1]:
            pairs.append((i, j))
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            i += 1
        else:
            j += 1
    return pairs


def _changed_lines(old: Sequence[str], new: Sequence[str]) -> list[tuple[int, int, int, int]]:
    """The changed parts, with each changed line on its own: one line that became another, one that was removed, or lines that were added."""
    parts: list[tuple[int, int, int, int]] = []
    for a1, a2, b1, b2 in _changed_parts(old, new):
        became = {a1 + i: b1 + j for i, j in _pair_lines(old[a1:a2], new[b1:b2])}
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


def merge_texts(
    base: Sequence[str], theirs: Sequence[str], ours: Sequence[str], *, are_lines: bool = True
) -> tuple[list[str], list[tuple[list[str], list[str], list[str]]]]:
    """Merge two changed copies of base. Where both changed the same items, theirs stays, and the three versions are in the second result."""
    find_parts = _changed_lines if are_lines else _changed_parts
    parts = sorted([(*p, 0) for p in find_parts(base, theirs)] + [(*p, 1) for p in find_parts(base, ours)])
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
                whole += [*base[at:b1], *items[s1:s2]]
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


class _ChangeFinder:
    """Turns the differences between a doc's lines and new lines into changes for a doc_change_list."""

    def __init__(self, raw: dict[str, Any], lines: list[DraftLine], *, is_edit: bool, tab_id: str | None, tab_id_only: bool) -> None:
        doc_tab, _ = select_tab(raw, tab_id=tab_id, id_only=tab_id_only)
        body = doc_tab.get("body", {}).get("content", [])
        self.text, self.starts, *_ = _build_char_index_map_with_links(body, skip_suggested_insertions=is_edit)
        self.bullets = bulleted_paragraph_starts(body, doc_tab.get("lists") or {})
        self.lines = lines
        self.removed: set[int] = set()  # the numbers of the lines that the draft leaves out
        self.found = DraftChanges()

    def not_made(self, line: str, reason: str) -> None:
        self.found.not_made.append({"line": line if len(line) <= 200 else line[:200] + "…", "reason": reason})

    def _add(self, op: str, first: int, words: str, line: str, **more: Any) -> None:
        """Add a change of the words that start at doc index first, unless a pending suggestion or a picture is among them."""
        pos = bisect.bisect_left(self.starts, first)
        end = pos + len(words)
        is_unbroken = all(self.starts[n] + utf16_len(self.text[n]) == self.starts[n + 1] for n in range(pos, min(end, len(self.starts)) - 1))
        if self.starts[pos : pos + 1] != [first] or self.text[pos:end] != words or not is_unbroken:
            why = (
                "A pending suggestion, a picture or a chip is among these words. Withdraw the suggestion first if it is yours; if not, comment on nearby text."
            )
            self.not_made(line, why)
            return
        hits = [at for at, _ in find_needle_positions(self.text, self.starts, words, self.bullets)]
        where = {"occurrence": hits.index(pos) + 1} if len(hits) > 1 else {}
        self.found.changes.append({"op": op, "find": words, **more, **where})

    def change_words(self, old: DraftLine, new: str) -> None:
        """Change only the words that differ, so that links, formatting and comments on the others stay."""
        tokens = _TOKEN_RE.findall(old.text)
        offsets = [0]
        for token in tokens:
            offsets.append(offsets[-1] + len(token))
        new_tokens = _TOKEN_RE.findall(new)
        parts: list[list[int]] = []
        for part in _changed_parts(tokens, new_tokens):
            if parts and sum(t[0].isalnum() or len(t) > 1 for t in tokens[parts[-1][1] : part[0]] if t.strip()) < _LEAST_WORDS_APART:
                parts[-1][1], parts[-1][3] = part[1], part[3]
            else:
                parts.append(list(part))
        for a1, a2, b1, b2 in parts:
            text, op = "".join(new_tokens[b1:b2]), "replace"
            if a1 == a2 and a1:
                a1, op = a1 - 1, "insert_after"
            elif a1 == a2:
                a2, text = 1, text + tokens[0]
            part_of_line = DraftLine(old.text[offsets[a1] : offsets[a2]], old.at[offsets[a1] : offsets[a2]])
            had_link = op == "replace" and any(_LINK_TOKEN_RE.fullmatch(t) for t in tokens[a1:a2])
            self._add(op, part_of_line.start, part_of_line.words, new, text=text, **({"preserve_link": False} if had_link else {}))

    def change_line(self, n: int, new: str) -> None:
        old = self.lines[n]
        if old.cells or _is_row(new) and not old.at:
            self._change_row(n, new)
            return
        if _RULE_ROW_RE.fullmatch(old.text):
            return
        found = _MARK_RE.match(new)
        mark = found[0] if found else ""
        if old.mark == mark or not old.mark and (not mark or old.text.startswith(mark)):
            cut = len(old.mark)
            self.change_words(DraftLine(old.text[cut:], old.at[cut:], old.newline_at), new[cut:])
        else:
            self._add("replace", old.start, old.words, new, text=new)

    def _change_row(self, n: int, new: str) -> None:
        cells = _row_cells(new) if _is_row(new) else []
        old = self.lines[n]
        if len(cells) != len(old.cells):
            self.not_made(new, f"The table has {len(old.cells)} columns, and this line {len(cells)}. Write | inside a cell as \\|.")
            return
        for column, (old_cell, cell) in enumerate(zip(old.cells, cells, strict=True)):
            if old_cell.text.strip() == cell:
                continue
            if old_cell.text:
                self.change_words(old_cell, cell)
            else:
                self._fill_cell(n, column, cell)

    def _fill_cell(self, n: int, column: int, text: str) -> None:
        top = next(i for i in range(n, -1, -1) if self.lines[i].cells and i + 1 < len(self.lines) and _RULE_ROW_RE.fullmatch(self.lines[i + 1].text))
        row_key, header = self.lines[n].cells[0].words, self.lines[top].cells[column].words
        self.found.changes.append({"op": "table_cell_set", "row_key": row_key, "column": header, "text": text, "expect": ""})

    def add_lines(self, n: int, new: list[str]) -> None:
        """Add lines above line n of the doc."""
        while new and not new[-1].strip() and n == len(self.lines):
            new = new[:-1]
        if not any(line.strip() for line in new):
            return
        above = n - 1
        while above in self.removed:
            above -= 1
        if above >= 0 and _RULE_ROW_RE.fullmatch(self.lines[above].text) and not self.lines[above].at:
            above -= 1
        rows = [line for line in new if _is_row(line)]
        if above >= 0 and self.lines[above].cells and rows:
            self._add_rows(self.lines[above], rows)
            new = [line for line in new if not _is_row(line)]
            if not any(line.strip() for line in new):
                return
        elif rows and not (above >= 0 and self.lines[above].at and _is_row(self.lines[above].text)):  # rows typed as text go on as text
            self.not_made(rows[0], "A new table can't be added this way. Ask tools_manager, or make the doc again with nn-gdocs create --from-md.")
            return
        text = "\n".join(new)
        # After the last text above, over any empty lines between them.
        last = above
        while last >= 0 and not self.lines[last].text and self.lines[last].newline_at is not None and last - 1 not in self.removed:
            last -= 1
        if last >= 0 and not self.lines[last].cells and self.lines[last].newline_at is not None:
            end = bisect.bisect_left(self.starts, self.lines[last].newline_at or 0) + above - last
            line_start = self.text.rfind("\n", 0, end - (above - last)) + 1
            start = end
            while start > max(line_start, end - _ANCHOR_LENGTH) and (
                start == end or self.starts[start] == self.starts[start - 1] + utf16_len(self.text[start - 1])
            ):
                start -= 1
            if 0 < end <= len(self.starts) and start < end and self.text[end - (above - last) : end] == "\n" * (above - last):
                self._add("insert_after", self.starts[start], self.text[start:end], new[0], text="\n" + text)
                return
        below = self.lines[n] if n < len(self.lines) else None
        if below and below.at and not below.cells and not below.mark:
            words = below.words.split()[0] if below.words.split() else below.words
            self._add("replace", below.start + below.words.index(words), words, new[0], text=f"{text}\n{words}")
            return
        self.not_made(new[0], "There is no text just above or below this place to put the new lines beside. Add them to a line that has text.")

    def _add_rows(self, above: DraftLine, rows: list[str]) -> None:
        cell = next((c for c in above.cells if c.words), None)
        for row in rows:
            cells = _row_cells(row)
            if _RULE_ROW_RE.fullmatch(row):
                continue
            if cell is None or len(cells) != len(above.cells):
                self.not_made(row, f"The table has {len(above.cells)} columns, and this row {len(cells)}. Write | inside a cell as \\|.")
                continue
            unbroken = [char for n, (char, at) in enumerate(zip(cell.text, cell.at, strict=True)) if at == cell.start + n]  # its first paragraph, to any link
            words = "".join(unbroken) or cell.words[0]
            self._add("table_row_insert", cell.start, words, row, cells=cells)

    def remove_line(self, n: int) -> None:
        line = self.lines[n]
        if line.cells:
            self.not_made(line.text, "A table row can't be deleted this way. gdocs_tools__runbook, under Gotchas, says how.")
        elif line.newline_at is not None:
            is_last = n + 1 == len(self.lines) or bool(self.lines[n + 1].cells)
            if not is_last:
                self._add("replace", line.start, line.words + "\n", line.text, text="")
            elif line.words:  # Google keeps the line break at the end of a doc and above a table
                self._add("replace", line.start, line.words, line.text, text="")


def _without_added_blank_lines(old: Sequence[str], new: list[str]) -> list[str]:
    """Drop the empty lines that were added, unless the doc itself has them between its paragraphs, or they are inside a code fence."""
    texts = sum(bool(line.strip()) for line in old)
    if sum(not line.strip() for line in old) * 3 >= texts > 0:
        return new
    keep = [True] * len(new)
    in_fence, fenced = False, []
    for line in new:
        in_fence ^= bool(_FENCE_RE.match(line))
        fenced.append(in_fence)
    for _, _, b1, b2 in _changed_parts(old, new):
        for n in range(b1, b2):
            keep[n] = bool(new[n].strip()) or fenced[n]
    return [line for line, kept in zip(new, keep, strict=True) if kept]


def find_draft_changes(
    raw: dict[str, Any], lines: list[DraftLine], new: list[str], *, is_edit: bool, tab_id: str | None = None, tab_id_only: bool = False
) -> DraftChanges:
    """The changes that turn the doc's lines into the new ones, and those that can't be made this way, with the reason."""
    old = [line.text for line in lines]
    new = _without_added_blank_lines(old, new)
    finder = _ChangeFinder(raw, lines, is_edit=is_edit, tab_id=tab_id, tab_id_only=tab_id_only)
    parts = _changed_lines(old, new)
    finder.removed = {a1 for a1, a2, b1, b2 in parts if a1 < a2 and b1 == b2}
    for a1, a2, b1, b2 in parts:
        if a1 == a2:
            finder.add_lines(a1, new[b1:b2])
        elif b1 == b2:
            finder.remove_line(a1)
        else:
            finder.change_line(a1, new[b1])
    return finder.found


def _paths(draft: Path) -> tuple[Path, Path, Path]:
    return draft.with_suffix(".base.json"), draft.with_suffix(".threads.json"), draft.with_suffix(".comments.json")


def save_draft(client: GoogleDocsClient, doc_id_or_url: str, *, folder: Path, tab_id: str | None = None) -> dict[str, Any]:
    """Write a doc's text to TITLE.md in folder, for editing, with a copy to compare it with and the open threads in files beside it."""
    doc_id, tab, tab_id_only = client._resolve_doc_and_tab(doc_id_or_url, tab_id)
    raw = client.get_raw_doc(doc_id, include_comments=True)
    title = str(raw.get("title") or doc_id)
    draft = folder / (re.sub(r"[^\w.-]+", "_", title).strip("_.") + ".md")
    base_file, threads_file, comments_file = _paths(draft)
    if taken := [p for p in (draft, base_file) if p.exists()]:
        raise ExportTargetExistsError(f"{taken[0]} is already there, and may hold edits that aren't in the doc yet. Give another --dir, or delete it first.")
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
            f"Edit {draft}, then run nn-gdocs --account {client.account} doc_draft_apply {draft}. The draft leaves pending suggestions out. To comment or "
            f"reply too, first write {comments_file}: a JSON list of the comment and reply changes that doc_change_list_apply --help describes."
        ),
        "warnings": names.warnings,
    }


def _load_comments(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    changes = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(changes, list) or not all(isinstance(c, dict) and c.get("op") in ("comment", "reply") for c in changes):
        raise ValueError(f'{path} must hold a JSON list of objects whose "op" is "comment" or "reply". Edit the text in the draft itself.')
    return changes


def apply_draft(client: GoogleDocsClient, draft: Path, *, mode: ChangeMode = "auto", dry_run: bool = False) -> dict[str, Any]:
    """Make the changes that were made in a draft, keeping what others have changed in the doc since it was saved.

    The changes are found against one read of the doc, and the write is tied to it. If the doc changes in between, all of it is done again.
    """
    base_file, _, comments_file = _paths(draft)
    if not base_file.exists():
        raise FileNotFoundError(f"{base_file} isn't there, so the draft can't be compared with the doc. Save a new one with doc_draft_save.")
    base = json.loads(base_file.read_text(encoding="utf-8"))
    if base.get("applied"):
        raise ValueError(f"{draft} was applied already. For more changes, save a new draft with doc_draft_save {base['document_id']} --dir NEW-FOLDER.")
    comments = _load_comments(comments_file)
    before = base["text"].removesuffix("\n").split("\n")
    after = draft.read_bytes().decode("utf-8").replace("\r\n", "\n").removesuffix("\n").split("\n")
    doc_id, tab, tab_id_only = base["document_id"], base["tab_id"], base["tab_id_only"]
    after = _without_added_blank_lines(before, after)
    for attempt in range(1, _ATTEMPTS + 1):
        raw = client.get_raw_doc(doc_id, include_comments=True)
        names = doc_name_linker(client, doc_id=doc_id, doc_title="")
        lines = draft_lines(raw, tab_id=tab, tab_id_only=tab_id_only, is_short_link=names.is_short_link)
        merged, clashes = merge_texts(before, [line.text for line in lines], after)
        is_edit = resolve_write_mode(raw, mode, tab, tab_id_only)[0] == "EDIT"
        found = find_draft_changes(raw, lines, merged, is_edit=is_edit, tab_id=tab, tab_id_only=tab_id_only)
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
                raise
        except WriteUnconfirmedError:
            base_file.write_text(json.dumps({**base, "applied": True}), encoding="utf-8")
            raise
    if result["changed"] is not False and not dry_run:
        base_file.write_text(json.dumps({**base, "applied": True}), encoding="utf-8")
    conflicts = [{"was": "\n".join(old), "is_now": "\n".join(theirs), "yours": "\n".join(ours)} for old, theirs, ours in clashes]
    reasons = [r for r in result["reasons"] if not r.startswith("Fix the refused changes")]
    reasons += [f"not made: {item['line']!r}: {item['reason']}" for item in found.not_made]
    reasons += [
        f"conflict: someone changed {c['was']!r} to {c['is_now']!r} after the draft was saved, so that stays, and not {c['yours']!r}" for c in conflicts
    ]
    state = result["output_state"]
    if state in ("applied", "refused") and reasons:
        state = "partly_applied" if result["changed"] else "refused"
    if reasons and state != "error":
        reasons.append(
            f"The rest is done. For what is left, save a new draft (nn-gdocs doc_draft_save {doc_id} --dir NEW-FOLDER) or use doc_change_list_apply."
            if result["changed"] and not dry_run
            else "Nothing was written."
        )
    return {**result, "output_state": state, "not_made": found.not_made, "conflicts": conflicts, "reasons": reasons}


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
