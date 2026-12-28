"""Apply a doc_change_list to Google Docs in one call per doc: read once, locate, write once, verify.

Each change is one of:
  {"op": "replace", "find": TEXT, "text": NEW_TEXT, "occurrence": N?}   (NEW_TEXT "" deletes)
  {"op": "insert_after", "find": TEXT, "text": NEW_TEXT, "occurrence": N?, "ends_list": bool?}   (ends_list: below a list item, new lines without "- " are normal text)
  {"op": "insert_before", "find": TEXT, "text": NEW_TEXT, "occurrence": N?, "ends_list": bool?}   (ends_list as for insert_after; whole lines before the first words of a paragraph end with a line break)
  {"op": "paragraph_kind_set", "find": TEXT, "kind": "h1".."h6" | "bullet" | "normal_text", "occurrence": N?}   (changes no words)
  {"op": "append", "text": NEW_TEXT}
  {"op": "comment", "find": TEXT, "text": COMMENT, "occurrence": N?}
  {"op": "reply", "comment_id" | "suggestion_id": ID, "text": REPLY, "resolve": bool?}   (resolve only a thread an agent started)
  {"op": "table_row_insert", "find": TEXT_IN_A_ROW, "cells": [CELL_TEXT, ...], "occurrence": N?}  (new row below that row)
  {"op": "table_row_delete", "row_key": FIRST_CELL}   (not a table's first row, or a row with a person's open comment or suggestion; the result has its cells)
  {"op": "table_cell_set", "row_key": FIRST_CELL, "column": HEADER, "text": NEW, "expect": OLD?}  (compare-and-swap with expect)
and may name its doc with "doc" (ID or URL); changes are grouped into one write per doc, or
two when a #suggest doc gets both suggestions and header edits (see apply_doc_changes).

Every change is located against the same read. A change that can't be placed safely (text not found,
found several times with no occurrence given, touching a pending suggestion or another change in the
batch) is refused and reported; the rest go out in one documents.batchUpdate pinned to the read's
revision, so nothing lands on text the tool did not see. The doc is then re-read and compared with the
text the plan predicts, which confirms every text change and returns each edited paragraph, so the
caller needs no separate verify read.
"""

from __future__ import annotations

import bisect
import sys
from collections import Counter
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field, replace
from functools import partial
from typing import Any, Self

from nn_gdocs.build_insertion__common import build_append_requests, build_insertion, split_append
from nn_gdocs.build_text_requests__common import (
    PARAGRAPH_KINDS,
    _build_inline_link_style_requests,
    build_font_clear_requests,
    build_paragraph_kind_requests,
    place_of_kind,
)
from nn_gdocs.build_thread_requests__common import build_insert_comment_requests, build_reply_comment_requests, what_reply_lacks
from nn_gdocs.cold_read_check import cold_read_line
from nn_gdocs.doc_and_folder_ids__common import doc_url, extract_doc_and_tab, is_doc_title
from nn_gdocs.doc_body_elements__common import TextRange, select_tab, utf16_len
from nn_gdocs.doc_chips__common import CHIP_WORDS, chips_as_text
from nn_gdocs.doc_header_edit import HEADER_DIRECT_REASON, is_calling_agent_settled, is_header_only, may_edit_header_directly
from nn_gdocs.doc_header_lines__common import CHECK_FOR_PAC, ChangeMode, heading_hides_suggest_tag, resolve_write_mode
from nn_gdocs.doc_name_links import CodeFontVerdict, DocNameLinker, NameFinder, find_no_names
from nn_gdocs.doc_paragraph_marks__common import _HEADING_STYLES, shown_list_marks
from nn_gdocs.doc_paragraph_place__common import ParagraphPlace, TextAround, paragraph_at, text_around
from nn_gdocs.doc_text_index import (
    CHIP_IN_FIND,
    _all_positions,
    _build_char_index_map_with_links,
    body_end_index,
    body_ends_in_link,
    build_char_index_map,
    find_needle_positions,
    find_text_range,
    needs_chip,
    short_links_as_words,
    text_snippet,
)
from nn_gdocs.google_docs_client import (
    FOUND_DOC_FIELDS,
    GoogleDocsClient,
    doc_name_linker,
    found_by_title,
    is_thread_of_a_person,
    thread_settle_refusals,
    threads_of_people_refusals,
)
from nn_gdocs.nn_agents_config import nn_folder
from nn_gdocs.nn_gdocs_errors import ApiNotFoundError, RevisionConflictError, TargetNotFoundError, WriteUnconfirmedError
from nn_gdocs.notified_agents import asks_something, note_calling_agent
from nn_gdocs.numbered_lines import ListItem, SettledText, list_items, settle_insertion
from nn_gdocs.parse_new_text__common import parse_inline_links, parse_new_text
from nn_gdocs.plan_replacement__common import Replacement, build_replace_requests, plan_replacement
from nn_gdocs.render_doc_read__common import not_in_rendered_cell, render_table_cell
from nn_gdocs.write_mode__common import WriteMode, how_to_change

INLINE_CONTENT = ("textRun", "inlineObjectElement", *CHIP_WORDS)
WAITS_FOR_USER = "waits_for_user"  # in a doc's result only until apply_doc_change_list has seen it
PARAGRAPH_REQUESTS = ("updateParagraphStyle", "createParagraphBullets", "deleteParagraphBullets")
CHANGE_OPS = (
    "replace",
    "insert_after",
    "insert_before",
    "paragraph_kind_set",
    "append",
    "comment",
    "reply",
    "table_row_insert",
    "table_row_delete",
    "table_cell_set",
)
_PARAGRAPH_CLIP = 240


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
    leaves_list: bool = False  # a paragraph_kind_set that takes a list item off its list, also to make a numbered one a bullet
    heading_end: ParagraphPlace | None = None  # for new lines that a suggestion puts below a heading: where the heading ends
    build_below_heading: Callable[[ParagraphPlace], list[dict[str, Any]]] | None = None  # their requests, for another paragraph below them, or for none


@dataclass
class ChangesPlan:
    write_mode: str
    mode_reason: str
    revision_id: str | None
    visible_text: str
    results: list[dict[str, Any]]
    located: list[_Located] = field(default_factory=list)
    requests: list[dict[str, Any]] = field(default_factory=list)
    items_gone: list[ListItem] = field(default_factory=list)  # that the write takes off their lists

    def number_warnings(self, shown: Mapping[int, dict[int, int]]) -> list[str]:
        """shown has the numbers that the doc shows after the write, by the index of the change and the line of its new text, where they are known."""
        located = sorted((o for o in self.located if o.settled), key=lambda o: (o.start, o.end))
        return [
            warning
            for loc in located
            if loc.settled
            for warning in loc.settled.warnings([o.settled for o in located if o is not loc and o.settled], self.items_gone, shown.get(loc.indices[0]))
        ]


def _visible_text(raw: dict[str, Any], tab_id: str | None, tab_id_only: bool, *, skip_insertions: bool) -> str:
    doc_tab, _ = select_tab(raw, tab_id=tab_id, id_only=tab_id_only)
    text, *_ = _build_char_index_map_with_links(doc_tab.get("body", {}).get("content", []), skip_suggested_insertions=skip_insertions)
    return text


def _suggestion_spans(doc_tab: dict[str, Any]) -> list[tuple[int, int]]:
    """Return the [start, end) index span of each pending suggested insertion or deletion.

    A link or a green term splits one suggestion into several runs, which count as one span, so that nothing lands between them.
    """
    spans: list[tuple[int, int]] = []
    last_ids: set[str] = set()

    def walk(node: Any) -> None:
        nonlocal last_ids
        if isinstance(node, dict):
            run = next((node[kind] for kind in INLINE_CONTENT if kind in node), None)
            ids = {*(run.get("suggestedInsertionIds") or []), *(run.get("suggestedDeletionIds") or [])} if isinstance(run, dict) else set()
            if ids:
                start, end = int(node.get("startIndex", 0)), int(node.get("endIndex", 0))
                if spans and spans[-1][1] == start and ids & last_ids:
                    start = spans.pop()[0]
                spans.append((start, end))
                last_ids = ids
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(doc_tab.get("body", {}).get("content", []))
    return spans


def _suggestion_ids_by_span(
    doc_tab: dict[str, Any], keys: tuple[str, ...] = ("suggestedInsertionIds", "suggestedDeletionIds")
) -> list[tuple[int, int, set[str]]]:
    """Return the start index, end index and suggestion IDs of each run of text that a pending suggestion inserts or deletes, or what keys says."""
    runs: list[tuple[int, int, set[str]]] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            run = node.get("textRun")
            if isinstance(run, dict) and (ids := {sid for key in keys for sid in run.get(key) or ()}):
                runs.append((int(node.get("startIndex", 0)), int(node.get("endIndex", 0)), ids))
        for value in node.values() if isinstance(node, dict) else node if isinstance(node, list) else ():
            walk(value)

    walk(doc_tab.get("body", {}).get("content", []))
    return runs


def _deleted_rows(doc_tab: dict[str, Any]) -> list[tuple[int, int, set[str]]]:
    """Return the start index, end index and suggestion IDs of each table row that a pending suggestion deletes."""
    rows = [row for el in doc_tab.get("body", {}).get("content", []) for row in (el.get("table") or {}).get("tableRows") or []]
    return [(row["startIndex"], row["endIndex"], set(ids)) for row in rows if (ids := row.get("suggestedDeletionIds"))]


def _style_suggestions(doc_tab: dict[str, Any]) -> list[tuple[int, int, set[str]]]:
    """Return the start index, end index and suggestion IDs of each paragraph whose style or list a pending suggestion changes."""
    found: list[tuple[int, int, set[str]]] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict) and isinstance(paragraph := node.get("paragraph"), dict):
            if ids := {*(paragraph.get("suggestedParagraphStyleChanges") or {}), *(paragraph.get("suggestedBulletChanges") or {})}:
                found.append((int(node.get("startIndex", 0)), int(node.get("endIndex", 0)), ids))
            return
        for value in node.values() if isinstance(node, dict) else node if isinstance(node, list) else ():
            walk(value)

    walk(doc_tab.get("body", {}).get("content", []))
    return found


@dataclass(frozen=True)
class _NewSuggestions:
    """Where the suggestions of a write stand in the doc read after it, each as start index, end index and suggestion IDs."""

    runs: list[tuple[int, int, set[str]]]  # text that is inserted or deleted, but not with a row
    rows: list[tuple[int, int, set[str]]]  # table rows that are deleted
    paragraphs: list[tuple[int, int, set[str]]]  # with a new style or list
    text_styles: list[tuple[int, int, set[str]]]  # words whose text style is reset, as a suggestion of its own: a new kind of paragraph can do that

    @classmethod
    def read(cls, old_tab: dict[str, Any], new_tab: dict[str, Any]) -> Self:
        # A change right beside an older suggestion can become part of it, so an ID of text counts when its suggestion is new or has grown.
        runs, rows = _suggestion_ids_by_span(new_tab), _deleted_rows(new_tab)
        old_size, new_size = (_size_by_suggestion_id(found) for found in (_suggestion_ids_by_span(old_tab), runs))
        old_ids = {sid for sid, size in old_size.items() if size >= new_size[sid]}

        def text_styles(tab: dict[str, Any]) -> list[tuple[int, int, set[str]]]:
            return _suggestion_ids_by_span(tab, ("suggestedTextStyleChanges",))

        def without(found: list[tuple[int, int, set[str]]], old: set[str]) -> list[tuple[int, int, set[str]]]:
            return [(start, end, ids - old) for start, end, ids in found if ids - old]

        return cls(
            runs=without([run for run in runs if not any(_overlaps(run[:2], row[:2]) for row in rows)], old_ids),
            rows=without(rows, old_ids),
            paragraphs=without(_style_suggestions(new_tab), {sid for *_, ids in _style_suggestions(old_tab) for sid in ids}),
            # New words can also have a text style under the ID that inserts them, such as another link.
            text_styles=without(text_styles(new_tab), {sid for *_, ids in [*text_styles(old_tab), *runs] for sid in ids}),
        )

    def ids_of(self, loc: _Located, found: int, char_starts: list[int], char_ends: list[int]) -> set[str]:
        """The IDs of the suggestions that a change to text or a table row made. Its new text is at the character ``found`` of the doc's text."""
        if loc.cells is not None or not loc.new_text:  # it only deletes, so all of it is between two characters
            gap = (char_ends[found - 1] if found else 0, char_starts[found])
            return _ids_in(self.runs if loc.cells is None else self.rows, [gap])
        if loc.row_insert:
            return _ids_in(self.runs, [(char_starts[found], char_ends[found + len(loc.new_text) - 1])])
        written, styled, first_char = _follow_requests(loc)
        shift = char_starts[found] - first_char  # from the changes in front of this one
        written, styled = ([(start + shift, end + shift) for start, end in spans] for spans in (written, styled))
        # In a paragraph of a new kind, a reset text style belongs to the change that gives it that kind.
        in_old_kinds = [run for run in self.text_styles if not any(_overlaps(run[:2], paragraph[:2]) for paragraph in self.paragraphs)]
        return _ids_in([*self.runs, *in_old_kinds], written) | self.ids_of_restyled(styled)

    def ids_of_restyled(self, spans: list[tuple[int, int]]) -> set[str]:
        """The IDs of the suggestions that give the paragraphs at these spans a new style or list, with the text styles that this resets."""
        paragraphs = [(start, end) for start, end, _ in self.paragraphs if any(_overlaps((start, end), span) for span in spans)]
        return _ids_in([*self.paragraphs, *self.text_styles], paragraphs)


def _ids_in(suggestions: list[tuple[int, int, set[str]]], spans: list[tuple[int, int]]) -> set[str]:
    return {sid for start, end, ids in suggestions if any(_overlaps((start, end), span) for span in spans) for sid in ids}


def _follow_requests(loc: _Located) -> tuple[list[tuple[int, int]], list[tuple[int, int]], int]:
    """Where the text that a suggested change inserts or deletes, the paragraphs that it restyles and the first character of its new text are.

    The indexes are those after its requests alone. Text of the doc that it deletes stays until the suggestion is accepted.
    """
    inserted: list[tuple[int, int]] = []
    deleted: list[tuple[int, int]] = []
    styled: list[tuple[int, int]] = []

    def move(index: Callable[[int, bool], int]) -> None:
        for spans in (inserted, deleted, styled):
            spans[:] = [(a, b) for start, end in spans if (a := index(start, True)) < (b := index(end, False))]

    for request in loc.requests:
        for kind, value in request.items():
            if kind == "insertText":
                at, size = value.get("location", {}).get("index", loc.start), utf16_len(value["text"])  # without a location it is the doc's end
                move(lambda i, is_start, at=at, size=size: i + size if i > at or (is_start and i == at) else i)
                inserted.append((at, at + size))
            elif kind == "deleteContentRange":
                start, end = value["range"]["startIndex"], value["range"]["endIndex"]
                if any(a <= start and end <= b for a, b in inserted):  # its own new text goes at once
                    move(lambda i, _, start=start, end=end: i - max(0, min(i, end) - start))
                else:
                    deleted.append((start, end))
            elif kind in PARAGRAPH_REQUESTS:
                styled.append((value["range"]["startIndex"], value["range"]["endIndex"]))
    first_char = loc.start
    for start, end in sorted(deleted):
        if start <= first_char < end:
            first_char = end
    return [*inserted, *deleted], styled, first_char


def _size_by_suggestion_id(runs: list[tuple[int, int, set[str]]]) -> Counter[str]:
    sizes: Counter[str] = Counter()
    for start, end, ids in runs:
        sizes.update(dict.fromkeys(ids, end - start))
    return sizes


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


def _paragraph_at(text: str, pos: int) -> str:
    start = text.rfind("\n", 0, pos) + 1
    end = text.find("\n", pos)
    para = text[start : end if end != -1 else len(text)]
    return para if len(para) <= _PARAGRAPH_CLIP else para[:_PARAGRAPH_CLIP] + "…"


def _find_landed(expected: str, after: str, pos: int, new_text: str) -> int | None:
    """Return where the edit planned at pos in expected sits in after, or None if after doesn't show it.

    Another writer's edit higher up moves it, so its whole paragraph is looked for. An older copy of the same paragraph
    elsewhere doesn't count: after must hold as many copies as expected does.
    """
    if new_text and after[pos : pos + len(new_text)] == new_text:
        return pos
    if not new_text and _paragraph_at(after, pos) == _paragraph_at(expected, pos):
        return pos
    # Text that starts or ends with a line break leaves the paragraph beyond that break untouched, so that one isn't checked.
    line_start = expected.rfind("\n", 0, pos) + 1
    start = pos + 1 if new_text.startswith("\n") and pos > line_start else line_start
    ends_line = new_text.endswith("\n") and new_text.strip("\n")
    end = pos + len(new_text) - 1 if ends_line else expected.find("\n", pos + len(new_text))
    paragraph = expected[start : end if end != -1 else len(expected)]
    if not paragraph.strip() and end != -1:  # a cleared paragraph is only a blank line, so look for it with the line below it
        next_end = expected.find("\n", end + 1)
        paragraph = expected[start : next_end if next_end != -1 else len(expected)]
    line = f"\n{paragraph}\n"  # whole lines only, so a line that still has words the edit removed doesn't count
    copies = _all_positions(f"\n{after}\n", line) if paragraph else []
    if not copies or len(copies) < len(_all_positions(f"\n{expected}\n", line)):
        return None
    return min((max(copy + pos - start, 0) for copy in copies), key=lambda found: abs(found - pos))


def _lines_are_back(old_text: str, new_text: str, expected: str, after: str) -> bool:
    """Whether a change only deleted whole lines, such as a table row, and after still has them.

    The place itself doesn't show it, because the line below the deleted ones is there either way.
    after must hold more copies than expected does: the same list may add the lines again elsewhere, to move them.
    """
    if new_text or not old_text.strip() or not old_text.endswith("\n"):
        return False
    lines = f"\n{old_text}"
    return len(_all_positions(f"\n{after}", lines)) > len(_all_positions(f"\n{expected}", lines))


def _refuse(index: int, op: str, status: str, reason: str, **extra: Any) -> dict[str, Any]:
    return {"index": index, "op": op, "status": status, "reason": reason, **extra}


def plan_doc_changes(
    raw: dict[str, Any],
    changes: list[dict[str, Any]],
    *,
    mode: ChangeMode = "auto",
    tab_id: str | None = None,
    tab_id_only: bool = False,
    header_only: bool = False,
    index_map: list[int] | None = None,
    resolve_refusals: dict[str, str] | None = None,
    threads_of_people: Collection[str] = (),
    names: DocNameLinker | None = None,
) -> ChangesPlan:
    """Locate every change against one read of the doc and build one index-safe batchUpdate request list.

    header_only is for direct edits on a #suggest doc: any text change that isn't one an agent may make directly in the
    header is refused, checked against this same read. index_map gives the caller's number for each change, for messages.
    resolve_refusals says which comment threads may not be resolved, and why (thread_settle_refusals); without it, none may.
    threads_of_people holds the threads in which a reply must have what what_reply_lacks asks for.
    names finds the names of NN docs to link; a plan made only to see where changes land needs none.
    """

    def find_names_at(start: int, end: int) -> NameFinder:
        return names.at(text_around(body, start, end)) if names else find_no_names

    def find_names_off_code_at(fence: str | None, start: int, end: int) -> NameFinder:
        return names.at(names.without_code_font(replace(text_around(body, start, end), fence=fence))) if names else find_no_names

    write_mode, mode_reason = resolve_write_mode(raw, mode, tab_id, tab_id_only)
    if header_only:
        mode_reason = HEADER_DIRECT_REASON
    is_edit = write_mode == "EDIT"
    doc_tab, resolved_tab = select_tab(raw, tab_id=tab_id, id_only=tab_id_only)
    body = doc_tab.get("body", {}).get("content", [])
    full_text, char_starts, *_ = _build_char_index_map_with_links(body, skip_suggested_insertions=is_edit)
    list_marks = shown_list_marks(body, doc_tab.get("lists") or {})
    pending = _suggestion_spans(doc_tab)
    pending_kinds = [(start, end) for start, end, _ in _style_suggestions(doc_tab)]
    plan = ChangesPlan(write_mode, mode_reason, raw.get("revisionId"), full_text, results=[])
    replies: list[dict[str, Any]] = []
    appends: list[tuple[int, str]] = []
    losing_font: dict[int, tuple[tuple[int, int, bool], ...]] = {}  # by the start of a line: see CodeFontVerdict

    for i, change in enumerate(changes):
        op = str(change.get("op", ""))
        text = change.get("text")
        if op not in CHANGE_OPS:
            plan.results.append(_refuse(i, op, "invalid", f"op must be one of {', '.join(CHANGE_OPS)}"))
            continue
        cells = change.get("cells")
        if not isinstance(change.get("ends_list", False), bool):
            plan.results.append(_refuse(i, op, "invalid", f"ends_list must be true or false, not {change['ends_list']!r}"))
            continue
        if op == "table_row_insert":
            if not isinstance(cells, list) or not cells or not all(isinstance(c, str) for c in cells):
                plan.results.append(_refuse(i, op, "invalid", "cells must be a non-empty list of strings, one per column"))
                continue
        elif op == "table_row_delete":
            if not isinstance(change.get("row_key"), str) or not change["row_key"].strip():
                plan.results.append(_refuse(i, op, "invalid", "row_key must be a non-empty string"))
                continue
        elif op == "paragraph_kind_set":
            if change.get("kind") not in PARAGRAPH_KINDS:
                plan.results.append(_refuse(i, op, "invalid", f"kind must be one of {', '.join(PARAGRAPH_KINDS)}, not {change.get('kind')!r}"))
                continue
        elif not isinstance(text, str) or (op not in ("replace", "table_cell_set") and not text):
            plan.results.append(_refuse(i, op, "invalid", 'text must be a string, non-empty except for replace and table_cell_set, where "" deletes'))
            continue
        if names and op in ("append", "table_row_insert", "table_cell_set"):  # the others first need their place in the doc
            try:
                if op == "append":
                    end = body_end_index(raw, tab_id=tab_id, tab_id_only=tab_id_only)[0]
                    text = names.write_out_short_links(text, around=text_around(body, end, end))
                elif isinstance(text, str):
                    text = names.write_out_short_links(text)
                cells = [names.write_out_short_links(c) for c in cells] if op == "table_row_insert" else cells
            except ValueError as exc:
                plan.results.append(_refuse(i, op, "invalid", str(exc)))
                continue
        if op == "append":
            appends.append((i, text))
            plan.results.append({"index": i, "op": op, "status": "would_apply"})
            continue
        try:
            if op == "reply":
                reply_requests = build_reply_comment_requests(
                    comment_id=change.get("comment_id"),
                    content=text,
                    suggestion_id=change.get("suggestion_id"),
                    action="RESOLVE" if change.get("resolve") else None,
                )["requests"]
                if change.get("resolve"):
                    thread = str(change["comment_id"])
                    refusal = "who started the thread wasn't checked" if resolve_refusals is None else resolve_refusals.get(thread)
                    if refusal:
                        plan.results.append(_refuse(i, op, "refused", refusal))
                        continue
                if str(change.get("comment_id") or change.get("suggestion_id")) in threads_of_people and (lacks := what_reply_lacks(text)):
                    plan.results.append(_refuse(i, op, "refused", lacks))
                    continue
                replies.extend(reply_requests)
                plan.results.append({"index": i, "op": op, "status": "would_apply"})
                continue
            if op == "table_cell_set":
                find = str(change.get("row_key") or "")
                found = _plan_table_cell_set(
                    body,
                    {**change, "text": text},
                    i,
                    write_mode=write_mode,
                    is_edit=is_edit,
                    tab=resolved_tab,
                    char_starts=char_starts,
                    find_names_at=find_names_at,
                )
                if isinstance(found, dict):
                    plan.results.append(found)
                    continue
                loc, span = found, (found.start, found.end)
            elif op == "table_row_delete":
                find = change["row_key"]
                found = _plan_table_row_delete(raw, doc_tab, find, i, is_edit=is_edit, tab=resolved_tab, char_starts=char_starts, names=names)
                if isinstance(found, dict):
                    plan.results.append(found)
                    continue
                loc, span = found, (found.start, found.end)
            else:
                find = change.get("find")
                if not isinstance(find, str) or not find:
                    plan.results.append(_refuse(i, op, "invalid", "find must be a non-empty string"))
                    continue
                # The same positions find_text_range counts, a read's "- item" matching a real list item included.
                hits = find_needle_positions(full_text, char_starts, find, list_marks)
                occurrence = change.get("occurrence")
                if occurrence is not None and (not isinstance(occurrence, int) or isinstance(occurrence, bool) or occurrence < 1):
                    plan.results.append(_refuse(i, op, "invalid", f"occurrence must be a whole number from 1 up, not {occurrence!r}"))
                    continue
                if not hits and needs_chip(doc_tab, find, skip_suggested_insertions=is_edit):
                    plan.results.append(_refuse(i, op, "invalid", f"find text {find!r}: {CHIP_IN_FIND}"))
                    continue
                if not hits:
                    hint = ". Give only the words of a link, without its brackets and address" if "](http" in find else ""
                    plan.results.append(_refuse(i, op, "not_found", f"find text {find!r} is not in the doc as it reads now{hint}"))
                    continue
                if occurrence is None and len(hits) > 1:
                    matches = [text_snippet(full_text, p, n) for p, n in hits[:3]]
                    reason = f"find text {find!r} occurs {len(hits)} times; pass occurrence (1-based) or a longer find"
                    plan.results.append(_refuse(i, op, "ambiguous", reason, matches=matches))
                    continue
                nth = occurrence or 1
                if not 1 <= nth <= len(hits):
                    plan.results.append(_refuse(i, op, "not_found", f"find text {find!r} occurs {len(hits)} times, so occurrence {nth} does not exist"))
                    continue
                target = find_text_range(raw, find, occurrence=nth, tab_id=tab_id, tab_id_only=tab_id_only, skip_suggested_insertions=is_edit)
                pos, match_len = hits[nth - 1]
                verdict = verdict if isinstance(verdict := change.get("code_font_verdict"), CodeFontVerdict) else None  # only doc_draft gives one
                if op in ("insert_after", "insert_before"):
                    if op == "insert_before":  # the same insertion, after nothing at the place where the found text starts; no link beside it spreads to it
                        target = replace(target, end_index=target.start_index, ends_on_protected_boundary=False, ends_in_link=True)
                        match_len = 0
                    span = (target.end_index, target.end_index)
                    place = paragraph_at(raw, target.end_index, tab_id=tab_id, tab_id_only=tab_id_only)
                    if place.at_start:  # text put at the start of a paragraph would take on a link that begins there
                        target = replace(target, ends_in_link=True)
                    around, drops_font = text_around(body, *span), verdict is not None and verdict.code_font == "dropped"
                    lands_in_code = verdict and names and names.takes_code_font(around)
                    if names:
                        text = names.write_out_short_links(
                            text, around=names.without_code_font(replace(around, fence=verdict.fence)) if verdict and drops_font else around
                        )
                    loc = _locate_insertion(
                        raw,
                        target,
                        text,
                        [i],
                        pos + match_len,
                        write_mode=write_mode,
                        find_names_at=partial(find_names_off_code_at, verdict.fence) if verdict and drops_font else find_names_at,
                        ends_list=change.get("ends_list") is True,
                        tab_id=tab_id,
                        tab_id_only=tab_id_only,
                        font=verdict if lands_in_code else None,
                    )
                elif op == "replace":
                    span = (target.start_index, target.end_index)
                    plan_it = partial(plan_replacement, raw, target, find=find, text=text, preserve_link=change.get("preserve_link", True), names=names)
                    plan_it = partial(plan_it, tab_id=tab_id, tab_id_only=tab_id_only, verdict=verdict)
                    loc = _locate_replacement(plan_it, [i], pos, match_len, full_text[pos + match_len : pos + match_len + 1], write_mode)
                elif op == "table_row_insert":
                    loc = _plan_table_row_insert(body, target.start_index, cells, i, tab=resolved_tab, char_starts=char_starts, names=names)
                    span = (loc.start, loc.end)
                elif op == "paragraph_kind_set":
                    span = (target.start_index, target.end_index)
                    place = paragraph_at(raw, target.start_index, tab_id=tab_id, tab_id_only=tab_id_only)
                    loc = _plan_paragraph_kind_set(i, change["kind"], target, place, full_text, char_starts, tab=resolved_tab)
                    loc.makes_heading = change["kind"][0] == "h"
                else:  # comment
                    span = (target.start_index, target.end_index)
                    loc = _Located([i], *span, build_insert_comment_requests(target, text)["requests"])
                if loc.makes_heading and heading_hides_suggest_tag(raw, loc.start, tab_id=tab_id, tab_id_only=tab_id_only):
                    raise ValueError("a heading there would end the doc's header, and its #suggest tag would stop working")
        except ValueError as exc:  # includes TargetNotFoundError and the request builders' refusals
            plan.results.append(_refuse(i, op, "invalid", " ".join(str(exc).split())))
            continue
        first, end = loc.sets_kind_at or 0, loc.paragraph_end
        touches_kind = loc.kind and (
            any(_overlaps(line_break, p) for p in pending for line_break in ((first - 1, first), (end - 1, end)))  # settling it joins two paragraphs
            or any(_overlaps((first, end), p) for p in pending_kinds)
        )
        is_unchanged_cell = op == "table_cell_set" and not loc.requests
        if touches_kind or (any(_overlaps(span, p) for p in pending) and not is_unchanged_cell):
            plan.results.append(
                _refuse(i, op, "overlaps_pending_suggestion", f"find text {find!r} touches a pending suggestion; resolve that suggestion first")
            )
            continue
        if header_only and loc.text_pos is not None and not (op in ("replace", "insert_after", "insert_before") and _may_edit_directly(body, [loc])):
            plan.results.append(_refuse(i, op, "not_in_header", "the doc is #suggest and this is no longer a change to its header alone; send it again"))
            continue
        stacked_rows = op == "table_row_insert"  # rows below the same row stack; the write order keeps the caller's order
        clash = next((o for o in plan.located if _clash(loc, o) and not (stacked_rows and o.row_insert)), None)
        if clash is not None:
            other = index_map[clash.indices[0]] if index_map else clash.indices[0]
            plan.results.append(_refuse(i, op, "overlaps_other_change", f"overlaps change {other} in this batch; merge the two into one change"))
            continue
        if op in ("replace", "insert_after", "insert_before") and verdict and verdict.staying:
            losing_font[verdict.line_start] = verdict.staying
        plan.located.append(loc)
        plan.results.append({"index": i, "op": op, "status": "would_apply", **({} if loc.cells is None else {"cells": loc.cells})})

    if appends:  # one append, so several appends keep their order whichever request form the builder picks
        text_pos = max(0, len(full_text) - 1) if full_text.endswith("\n") else len(full_text)
        plan.located.append(_locate_append(raw, appends, text_pos, write_mode=write_mode, find_names_at=find_names_at, tab_id=tab_id, tab_id_only=tab_id_only))

    has_numbered_lines = any(o.settled and (o.settled.counted or o.settled.reasons) for o in plan.located)
    items = list_items(raw, tab_id=tab_id, tab_id_only=tab_id_only) if has_numbered_lines else []
    _settle_beside_other_changes(plan.located, items, full_text)
    for heading in (o for o in plan.located if o.kind and o.makes_heading):  # a number in one is ordinary text, so nobody has to be told
        for words in (o for o in plan.located if o.settled and "\n" not in o.new_text and heading.start <= o.start < heading.paragraph_end):
            words.settled = None
    for kind_set in (o for o in plan.located if o.kind and o.requests):  # in a heading, glossary terms aren't green
        for words in (o for o in plan.located if o.build_in_kind and (kind_set.sets_kind_at or 0) <= o.start < kind_set.paragraph_end):
            words.requests = words.build_in_kind(kind_set.kind)
    for kind_set in (o for o in plan.located if o.leaves_list):
        for new_lines in (o for o in plan.located if o.build_off_list and kind_set.start < o.start < kind_set.paragraph_end):
            new_lines.requests = new_lines.build_off_list()
    for new_lines in (o for o in plan.located if o.build_at):
        # They are written after the new kinds of the paragraph above and of the one they go in front of.
        above = next((o for o in plan.located if o.leaves_list and o.paragraph_end == new_lines.end), None)
        below = next((o for o in plan.located if o is not new_lines and o.becomes and o.requests and new_lines.end in (o.start, o.sets_kind_at)), None)
        if above or below:
            place = paragraph_at(raw, new_lines.end, tab_id=tab_id, tab_id_only=tab_id_only)
            if above:  # the next item now starts the list
                place = replace(place, starts_list=place.bulleted)
            place = place_of_kind(place, below.becomes) if below else place
            new_lines.requests = new_lines.build_at(place)
            new_lines.heading_end = new_lines.heading_end and place

    for new_lines in (o for o in plan.located if o.heading_end and o.build_below_heading) if not is_edit else ():
        # They go in above the next paragraph, after it has its new kind, but not into text that another change deletes from the heading's end on,
        # and not above lines that another change puts there, whose kind they would take.
        heading_end, others = new_lines.heading_end, [o for o in plan.located if o is not new_lines and not o.kind]
        next_kind = next((o.becomes for o in plan.located if o.becomes and o.requests and heading_end.paragraph_end in (o.start, o.sets_kind_at)), "")
        is_taken = any(o.start <= new_lines.end < o.end or o.start == o.end == heading_end.paragraph_end for o in others)
        if is_taken or next_kind:
            below = None if is_taken else place_of_kind(heading_end.below, next_kind)
            new_lines.requests = new_lines.build_below_heading(replace(heading_end, below=below))

    if is_edit and items:
        plan.items_gone = [item for o in plan.located for item in o.items_gone(items)]
    text_changes = [o for o in plan.located if o.text_pos is not None]
    if header_only and text_changes and not _may_edit_directly(body, text_changes):
        reason = "together, the header changes in this list would alter the doc's #suggest tag or its header lines, which only the user does"
        dropped = {i for o in text_changes for i in o.indices}
        plan.results = [_refuse(r["index"], r["op"], "refused", reason) if r["index"] in dropped else r for r in plan.results]
        plan.located = [o for o in plan.located if o.text_pos is None]

    # Highest index first, so each write leaves every lower index still valid; on a tie the wider span goes first, and the
    # append goes before an insert_after at the same index, so the appended text still ends up last.
    appended = {i for i, _ in appends}
    # Rows stacked below one row go in last first: each lands directly below the anchor row, above the ones before it.
    # A paragraph's kind is set after every change from its first character on, and before anything is put in front of that.
    key = lambda o: (o.start, o.start + 0.5 if o.kind else o.end, bool(appended & set(o.indices)), o.row_insert and o.indices[0])
    ordered = sorted(plan.located, key=key, reverse=True)
    for line_start, staying in sorted(losing_font.items(), reverse=True):  # after the changes of that line, and of lines put in at its start
        made = next((n for n, loc in enumerate(ordered) if loc.start < line_start), len(ordered))
        after = [request for loc in ordered[:made] for request in loc.requests]
        clears = [
            request
            for start, end, is_link in sorted(staying, reverse=True)
            for request in build_font_clear_requests(
                raw, start, end, is_link=is_link, after=after, write_mode=plan.write_mode, tab_id=tab_id, tab_id_only=tab_id_only
            )
        ]
        ordered.insert(made, _Located([], line_start, line_start, clears))
    for loc in ordered:
        plan.requests.extend(loc.requests)
    plan.requests.extend(replies)
    return plan


def _locate_insertion(
    raw: dict[str, Any],
    target: TextRange,
    text: str,
    indices: list[int],
    text_pos: int,
    *,
    write_mode: WriteMode,
    find_names_at: Callable[[int, int], NameFinder],
    ends_list: bool,
    tab_id: str | None,
    tab_id_only: bool,
    font: CodeFontVerdict | None,
    without_items: Collection[int] = (),
) -> _Located:
    """Place text, with its short links written out, right behind target. ``without_items``: see ``settle_insertion``."""
    at = target.end_index
    place = paragraph_at(raw, at, tab_id=tab_id, tab_id_only=tab_id_only)
    ends_list = ends_list or place.paragraph_start in without_items
    settled = settle_insertion(raw, at, text, tab_id=tab_id, tab_id_only=tab_id_only, without_items=without_items)
    kinds: list[str] = []  # the one that the paragraph above the new lines gets by another change

    def find_names(index: int) -> NameFinder:
        found = find_names_at(index, index)
        return _find_names_below_words(found, is_heading=kinds[-1][0] == "h") if kinds and index == at else found

    def build_in_kind(kind: str) -> list[dict[str, Any]]:
        kinds.append(kind)
        return build(place)

    build = partial(
        _insert_requests,
        raw,
        settled,
        target,
        write_mode=write_mode,
        find_names_at=find_names,
        ends_list=ends_list,
        replaces_code=font is not None,
        tab_id=tab_id,
        tab_id_only=tab_id_only,
    )
    new = parse_new_text(settled.text, place, at_start=place.at_start)
    loc = _Located(indices, at, at, build(place), text_pos=text_pos, new_text=new.plain, starts_line=place.at_start, settled=settled)
    loc.font = font if font and font.in_doubt else None
    loc.makes_heading = bool(new.headings)
    if settled.items_beside or settled.items_filled:
        loc.settle_again = lambda starts: _locate_insertion(
            raw,
            target,
            text,
            indices,
            text_pos,
            write_mode=write_mode,
            find_names_at=find_names_at,
            ends_list=ends_list,
            tab_id=tab_id,
            tab_id_only=tab_id_only,
            font=font,
            without_items=starts,
        )
    if "\n" not in new.plain:
        loc.build_in_kind = lambda kind: build(place_of_kind(place, kind))
    elif not place.at_start:
        loc.build_in_kind = build_in_kind
    if place.bulleted and "\n" in new.plain and not (new.marked_lines or ends_list):
        loc.build_off_list = partial(build, place, ends_list=True)
    if place.below and "\n" in new.plain:
        loc.heading_end, loc.build_below_heading = place, build
    if place.at_start:
        loc.build_at = build
        last_line = new.plain.count("\n")  # what this paragraph's own words follow
        if not new.plain.endswith("\n") and last_line in new.list_lines | new.numbers.new_lists | new.headings.keys():
            loc.sets_kind_at = place.paragraph_start
    return loc


def _locate_append(
    raw: dict[str, Any],
    appends: list[tuple[int, str]],
    text_pos: int,
    *,
    write_mode: WriteMode,
    find_names_at: Callable[[int, int], NameFinder],
    tab_id: str | None,
    tab_id_only: bool,
    without_items: Collection[int] = (),
) -> _Located:
    index, resolved_tab = body_end_index(raw, tab_id=tab_id, tab_id_only=tab_id_only)
    place = paragraph_at(raw, index, tab_id=tab_id, tab_id_only=tab_id_only)
    settled = settle_insertion(
        raw, index, "".join(text for _, text in appends), tab_id=tab_id, tab_id_only=tab_id_only, without_items=without_items, is_append=True
    )
    find_names = find_names_at(index, index)
    at_item_above, rest = split_append(
        raw, settled, write_mode=write_mode, find_names_at=lambda at: find_names_at(at, at), tab_id=tab_id, tab_id_only=tab_id_only
    )
    requests = build_append_requests(
        rest,
        write_mode=write_mode,
        tab_id=resolved_tab,
        insert_index=index,
        ends_in_link=body_ends_in_link(raw, tab_id=tab_id, tab_id_only=tab_id_only),
        at_paragraph_start=place.at_start,
        ends_in_list_item=place.bulleted,
        place=place,
        find_names=find_names,
        at_item_above=at_item_above,
    )["requests"]
    new_text = parse_new_text(settled.text, place, at_start=place.at_start).plain
    loc = _Located([i for i, _ in appends], index, index, requests, text_pos=text_pos, new_text=new_text, settled=settled, is_append=True)
    if settled.items_beside or settled.items_filled:
        loc.settle_again = lambda starts: _locate_append(
            raw,
            appends,
            text_pos,
            write_mode=write_mode,
            find_names_at=find_names_at,
            tab_id=tab_id,
            tab_id_only=tab_id_only,
            without_items=starts,
        )
    return loc


def _locate_replacement(
    plan_it: Callable[..., Replacement],
    indices: list[int],
    text_pos: int,
    old_len: int,
    next_char: str,
    write_mode: WriteMode,
    without_items: Collection[int] = (),
) -> _Located:
    asked = plan_it(without_items=without_items)
    planned, pos, size, follows = asked.narrowed or asked, text_pos, old_len, next_char
    if asked.narrowed:
        pos += sum(len(line) + 1 for line in asked.target.text.split("\n")[: asked.lines_above])
        size, follows = len(planned.target.text), "\n" if asked.lines_below else next_char
    target, first, last, headings = planned.target, planned.first, planned.last, planned.headings
    leaves_list = "\n" in planned.plain_text and first.paragraph_start in without_items
    reqs = planned.build_requests(write_mode, leaves_list=leaves_list)  # none if nothing changes, but the change is still placed, so that every check sees it
    new_text = planned.text_in_doc(write_mode)
    loc = _Located(indices, target.start_index, target.end_index, reqs, text_pos=pos, old_len=size, new_text=new_text)
    loc.starts_line, loc.settled, loc.next_char = first.at_start, planned.settled, follows
    loc.makes_heading = bool(headings)
    loc.items_gone = planned.items_gone
    loc.font = planned.font_to_tell if reqs else None
    if planned.settled.items_beside or planned.settled.items_filled:
        loc.settle_again = lambda starts: _locate_replacement(plan_it, indices, text_pos, old_len, next_char, write_mode, starts)
    if reqs and first.bulleted and "\n" in new_text and not planned.is_marked:
        loc.build_off_list = partial(planned.build_requests, write_mode, leaves_list=True)
    if reqs and "\n" not in target.text + new_text:
        loc.build_in_kind = lambda kind: planned.build_requests(write_mode, place_of_kind(last, kind))
    if reqs and last.below and "\n" in new_text:
        loc.heading_end, loc.build_below_heading = last, partial(planned.build_requests, write_mode)
    if reqs and "\n" in target.text and last.at_start:
        loc.build_at = partial(planned.build_requests, write_mode)
    becomes_item = planned.list_lines | planned.numbers.new_lists
    if reqs and first.at_start and (0 in becomes_item or 0 in headings):
        loc.sets_kind_at = first.paragraph_start
        # One suggested line for several paragraphs goes in the last one, so until it is accepted the first one keeps its kind.
        if write_mode == "EDIT" or "\n" not in target.text or "\n" in planned.plain_text:
            loc.becomes = f"h{headings[0]}" if 0 in headings else "bullet" if 0 in planned.list_lines else "number"
    last_line = planned.plain_text.count("\n")
    if reqs and "\n" in target.text and (last_line in becomes_item or last_line in headings or planned.restyles_last_paragraph):
        loc.sets_last_kind_at = last.paragraph_start
    return loc


def _insert_requests(raw: dict[str, Any], settled: SettledText, target: TextRange, place: ParagraphPlace, **options: Any) -> list[dict[str, Any]]:
    return build_insertion(raw, settled, target, place=place, **options)


def _plan_paragraph_kind_set(i: int, kind: str, target: TextRange, place: ParagraphPlace, text: str, char_starts: list[int], *, tab: str | None) -> _Located:
    if place.in_table or place.in_code_block:
        raise ValueError(f"the find text is in a {'table cell' if place.in_table else 'code block'}, whose paragraphs stay as they are")
    if target.end_index > place.paragraph_end:
        raise ValueError("the find text goes over a line break; give text from the one paragraph to change")
    text_pos = bisect.bisect_left(char_starts, place.paragraph_start)
    if kind == "bullet" and text[text_pos] == "\t" and place.kind != kind:
        raise ValueError("the paragraph starts with a tab, which Google deletes when it makes a bullet; delete the tab first, in a list of its own")
    start = char_starts[text_pos]  # behind the edge of a code block above, which is not in the text
    return _Located(
        [i],
        start,
        start,
        build_paragraph_kind_requests(place, kind, start=start, tab_id=tab),
        text_pos=text_pos,
        kind=kind,
        sets_kind_at=place.paragraph_start,
        becomes=kind,
        leaves_list=place.bulleted and (place.numbered or kind != "bullet"),
        items_gone=lambda items: [item for item in items if item.start == place.paragraph_start and kind != place.kind],
        paragraph_end=place.paragraph_end,
        found_end=min(target.end_index, place.paragraph_end - 1),
    )


def _settle_beside_other_changes(located: list[_Located], items: Collection[ListItem], full_text: str) -> None:
    """Settle new lines again that would join a list at an item which the other changes take off it, or part from them."""
    without: dict[int, frozenset[int]] = {}
    is_settled = False
    while not is_settled:
        is_settled = True
        for n, loc in enumerate(located):
            others = [o for o in located if o is not loc]
            beside = loc.settled.items_beside if loc.settled and loc.settle_again else []
            lost = {item.start for item, is_above in beside if not _stays_beside(item, loc, others, items, full_text, is_above=is_above)}
            if loc.settled and loc.settle_again:  # a number in front of words that become a heading or a bullet is a part of them
                lost |= loc.settled.items_filled & {start for o in others for start in (o.sets_kind_at, o.sets_last_kind_at)}
            if lost:
                without[n] = without.get(n, frozenset()) | lost
                settled_again = loc.settle_again(without[n]) if loc.settle_again else loc
                if any(o.kind and _clash(settled_again, o) for o in others):  # then it stays typed
                    settled_again = replace(loc, settle_again=None)
                located[n], is_settled = settled_again, False


def _stays_beside(item: ListItem, loc: _Located, others: list[_Located], items: Collection[ListItem], full_text: str, *, is_above: bool) -> bool:
    """Whether an item of the same list still stands where the new lines of loc join it, right above or below them, once the other changes are made."""
    edge = item.end if is_above else item.start
    # What stands on the other side of deleted lines moves there.
    whole_lines = [o for o in others if o.text_pos is not None and o.starts_line and full_text[o.text_pos : o.text_pos + o.old_len].endswith("\n")]
    deletions = [o for o in whole_lines if o.start < o.end and not o.new_text]
    while gone := next((o for o in deletions if edge == (o.end if is_above else o.start)), None):
        edge = gone.start if is_above else gone.end
    found = next((o for o in items if edge == (o.end if is_above else o.start)), None)
    if found is None or found.list_id != item.list_id or (found.level > 0 and not is_above):
        return False
    for o in others:
        old_breaks = full_text[o.text_pos : o.text_pos + o.old_len].count("\n") if o.text_pos is not None else 0
        new_breaks = o.new_text.count("\n")
        if found.start in (o.sets_kind_at, o.sets_last_kind_at) or (
            old_breaks != new_breaks and (o.start < found.end <= o.end or (not is_above and o.start < found.start < o.end))
        ):
            return False
        is_behind = not loc.is_append and loc.end <= o.start  # what goes in at the end of loc's place comes after its new lines
        is_between = found.start < o.end < found.end and not is_behind if is_above else loc.end <= o.start == o.end <= found.start
        continues_list = is_above and o.build_off_list is not None  # lines without a mark below an item are items too
        if is_between and not is_above and o.start < found.start and o.new_text.partition("\n")[0]:
            return False  # words for the end of loc's last line, which would be written before that line goes in above the item
        if is_between and new_breaks > old_breaks and not continues_list and not (o.settled and o.settled.adds_only_items_of(item.list_id)):
            return False
    return True


def _clash(a: _Located, b: _Located) -> bool:
    """Whether two changes can't both be made.

    A paragraph_kind_set clashes only with what sets its paragraph's kind too, takes away its line break, writes over the one above, splits it,
    or may leave a tab at the start of a new bullet.
    """
    if {a.sets_kind_at, a.sets_last_kind_at} & {b.sets_kind_at, b.sets_last_kind_at} - {None}:
        return True
    if a.row_start is not None and a.row_start == b.row_start:
        return True
    if not a.kind and not b.kind:
        return _overlaps((a.start, a.end), (b.start, b.end))
    kind_set, other = (a, b) if a.kind else (b, a)
    if other.text_pos is None or other.kind or kind_set.sets_kind_at is None:
        return False
    first, line_break = kind_set.sets_kind_at, kind_set.paragraph_end - 1
    # Whole lines above may go. Text in their place, or the rest of a line that loses its break, would come into this paragraph after it has its new kind.
    removes_lines = other.end == first and other.starts_line and not other.new_text
    joins_above = other.start < first <= other.end and not removes_lines
    # New lines may go above the paragraph or below its last words. Anywhere else they split it, and only one part would get the kind.
    goes_above = other.starts_line and other.end <= kind_set.start
    goes_below = other.end == line_break and other.start >= kind_set.found_end
    splits = "\n" in other.new_text and first <= other.start <= line_break and not (goes_above or goes_below)
    # Google deletes the tabs that a paragraph starts with when it makes a bullet, and that is written last. Another change may
    # delete the words in front of this one, so a tab counts anywhere in the paragraph.
    leads_with = other.new_text.rsplit("\n", 1)[-1] or other.next_char
    shows_tab = kind_set.kind == "bullet" and bool(kind_set.requests) and first <= other.start < line_break and leads_with.startswith("\t")
    return joins_above or splits or shows_tab or other.start <= line_break < other.end


def _may_edit_directly(body: list[dict[str, Any]], located: list[_Located]) -> bool:
    # A list item's "- " and a heading's "# " are no longer in new_text, so look for the requests that make them.
    if any("createParagraphBullets" in r or "updateParagraphStyle" in r for o in located for r in o.requests):
        return False
    return may_edit_header_directly(body, [(o.start, o.end, o.new_text) for o in located])


def _cell_text(cell: dict[str, Any], *, is_edit: bool) -> tuple[str, list[int], list[int], list[dict[str, Any] | None]]:
    """The cell's text, and each character's start index, end index and link."""
    text, starts, ends, *_, links = _build_char_index_map_with_links(cell.get("content") or [], skip_suggested_insertions=is_edit)
    return text, starts, ends, links


def _find_names_in_cell(find_names: NameFinder, cell: dict[str, Any]) -> NameFinder:
    """The finder for text whose every line takes the cell's paragraph style, which may be a heading's."""
    is_heading = (cell["content"][0].get("paragraph", {}).get("paragraphStyle") or {}).get("namedStyleType") in _HEADING_STYLES
    return lambda text, links, _in_headings: find_names(text, links, range(text.count("\n") + 1) if is_heading else ())


def _find_names_below_words(find_names: NameFinder, *, is_heading: bool) -> NameFinder:
    """The finder for lines whose first goes on with a paragraph that another change makes a heading, or no heading any more."""
    return lambda text, links, in_headings: find_names(text, links, {*in_headings, 0} if is_heading else {*in_headings} - {0})


def _reads_as(typed: str, read: str) -> bool:
    return read.strip() in (typed.strip(), short_links_as_words(typed).strip())


def _which_read_as(typed: str, texts: list[str], with_marks: list[str]) -> list[int]:
    """The numbers of the texts that read as typed; only if there are none, of those that [[WORDS]] in it means as WORDS; and last,
    of those that read so with <chip: WORDS> for each smart chip."""
    as_typed = [n for n, text in enumerate(texts) if text.strip() == typed.strip()]
    return as_typed or next((found for form in (texts, with_marks) if (found := [n for n, text in enumerate(form) if _reads_as(typed, text)])), [])


def _rows_with_key(body: list[dict[str, Any]], key: str, *, is_edit: bool, with_all_pending: bool = False) -> list[tuple[dict[str, Any], int]]:
    """Each table row whose first cell, with its smart chips as words or as read shows them, reads key: its table's element and its number there; 0 is
    a table's first row.

    with_all_pending also reads the text that a pending suggestion inserts or deletes.
    """

    def text(cell: dict[str, Any], *, as_marks: bool) -> str:
        return _build_char_index_map_with_links(
            chips_as_text(cell.get("content") or [], as_marks=as_marks),
            skip_suggested_insertions=is_edit and not with_all_pending,
            skip_suggested_deletions=not with_all_pending,
        )[0]

    rows = [(el, r, row) for el in body for r, row in enumerate((el.get("table") or {}).get("tableRows") or []) if row.get("tableCells")]
    found = _which_read_as(key, *([text(row["tableCells"][0], as_marks=as_marks) for *_, row in rows] for as_marks in (False, True)))
    return [rows[n][:2] for n in found]


def _no_such_row(i: int, op: str, body: list[dict[str, Any]], key: str, *, is_edit: bool) -> dict[str, Any]:
    """Refuse a key that no row has, and name the rows that have it but for a smart chip."""
    first_cells = [row["tableCells"][0] for el in body for row in (el.get("table") or {}).get("tableRows") or [] if row.get("tableCells")]
    with_chip = [
        shown
        for cell in first_cells
        if _reads_as(key, _cell_text(cell, is_edit=is_edit)[0]) and not _reads_as(key, shown := _text_with_chips(cell, is_edit=is_edit))
    ]
    hint = f"; with its smart chip, a first cell is {' or '.join(map(repr, with_chip))}" if with_chip else ""
    return _refuse(i, op, "not_found", f"no table row has first cell {key!r}{hint}")


def _text_with_chips(cell: dict[str, Any], *, is_edit: bool, as_marks: bool = False) -> str:
    return _cell_text({"content": chips_as_text(cell.get("content") or [], as_marks=as_marks)}, is_edit=is_edit)[0].strip()


def _all_suggestion_ids(node: Any) -> set[str]:
    """The IDs of all pending suggestions in this part of a doc, those of a link or a format included."""
    if isinstance(node, list):
        return {sid for item in node for sid in _all_suggestion_ids(item)}
    if not isinstance(node, dict):
        return set()
    return {sid for key, value in node.items() for sid in (value or () if key.startswith("suggested") else _all_suggestion_ids(value))}


def _threads_in_row(raw: dict[str, Any], doc_tab: dict[str, Any], row: dict[str, Any]) -> dict[str, dict[str, Any] | None]:
    """The threads of the open comments on any part of the row and of the suggestions in it, by ID; None for one that isn't in the read."""
    anchors = doc_tab.get("commentAnchors") or {}
    row_span = (row["startIndex"], row["endIndex"])
    threads: dict[str, dict[str, Any] | None] = {}
    for comment in raw.get("comments") or []:
        ranges = (anchors.get(comment.get("anchorId")) or {}).get("ranges") or []
        # A range with a segment ID is in a header, footer or footnote; an empty one is left when the comment's words are gone.
        spans = [(r.get("startIndex", 0), r.get("endIndex", 0)) for r in ranges if not r.get("segmentId")]
        if comment.get("status") == "OPEN" and any(start < end and _overlaps(row_span, (start, end)) for start, end in spans):
            threads[comment["commentId"]] = comment
    suggestions = {s.get("suggestionId"): s for s in raw.get("suggestions") or []}
    return threads | {sid: suggestions.get(sid) for sid in sorted(_all_suggestion_ids(row))}


def _plan_table_row_delete(
    raw: dict[str, Any], doc_tab: dict[str, Any], key: str, i: int, *, is_edit: bool, tab: str | None, char_starts: list[int], names: DocNameLinker | None
) -> _Located | dict[str, Any]:
    """Plan deleting the one table row whose first cell is key. raw must be read with comments."""
    op = "table_row_delete"
    body = doc_tab.get("body", {}).get("content", [])
    # A row that is itself pending may read as empty: it is found too, and then refused for its suggestion.
    found = _rows_with_key(body, key, is_edit=is_edit) or _rows_with_key(body, key, is_edit=is_edit, with_all_pending=True)
    hits = [(el, r) for el, r in found if r > 0]
    if len(hits) > 1:
        return _refuse(i, op, "ambiguous", f"{len(hits)} table rows have first cell {key!r}; row keys must be unique")
    if not hits:
        if found:
            return _refuse(i, op, "refused", f"the row with first cell {key!r} is the first row of its table, which holds the column headings")
        return _no_such_row(i, op, body, key, is_edit=is_edit)
    [(el, r)] = hits
    row = el["table"]["tableRows"][r]
    # Google marks a merge only on its topmost cell.
    spans = [
        (top, (cell.get("tableCellStyle") or {}).get("rowSpan", 1))
        for top, above in enumerate(el["table"]["tableRows"][: r + 1])
        for cell in above["tableCells"]
    ]
    if any(span > 1 and top + span > r for top, span in spans):
        return _refuse(i, op, "refused", "a cell of the row is merged with a cell of another row, which Google may delete too")
    if lost := next((what for cell in row["tableCells"] if (what := not_in_rendered_cell(cell))), None):
        return _refuse(i, op, "refused", f"the row holds {lost}, which the result's cells couldn't give back")
    if not raw.get("revisionId"):
        return _refuse(i, op, "refused", "Google gave no revision ID, as for an account that may not edit the doc, so the deletion can't be tied to this read")
    if of_people := threads_of_people_refusals(_threads_in_row(raw, doc_tab, row)):
        why = "; ".join(f"{thread}: {reason}" for thread, reason in of_people.items())
        return _refuse(i, op, "refused", f"the row holds an open comment or suggestion that may be a person's ({why}); leave the row until that is settled")
    table_loc = {"index": el["startIndex"], **({"tabId": tab} if tab else {})}
    text_pos = bisect.bisect_left(char_starts, row["startIndex"])
    return _Located(
        [i],
        row["startIndex"],
        row["endIndex"],
        [{"deleteTableRow": {"tableCellLocation": {"tableStartLocation": table_loc, "rowIndex": r, "columnIndex": 0}}}],
        text_pos=text_pos,
        old_len=bisect.bisect_left(char_starts, row["endIndex"]) - text_pos,
        row_start=row["startIndex"],
        cells=[render_table_cell(cell, **({"is_short_link": names.is_short_link} if names else {})) for cell in row["tableCells"]],
    )


def _plan_table_cell_set(
    body: list[dict[str, Any]],
    change: dict[str, Any],
    i: int,
    *,
    write_mode: str,
    is_edit: bool,
    tab: str | None,
    char_starts: list[int],
    find_names_at: Callable[[int, int], NameFinder],
) -> _Located | dict[str, Any]:
    """Plan setting one table cell, addressed by its row's first cell and its column's header; refuse unless it reads expect."""
    op, key, column = "table_cell_set", change.get("row_key"), change.get("column")
    if not isinstance(key, str) or not key.strip() or not isinstance(column, str) or not column.strip():
        return _refuse(i, op, "invalid", "row_key and column must be non-empty strings")
    hits = [(el["table"]["tableRows"], r) for el, r in _rows_with_key(body, key, is_edit=is_edit) if r > 0]
    if not hits:
        return _no_such_row(i, op, body, key, is_edit=is_edit)
    if len(hits) > 1:
        return _refuse(i, op, "ambiguous", f"{len(hits)} table rows have first cell {key!r}; row keys must be unique")
    rows, r = hits[0]
    headers, marked = ([_text_with_chips(c, is_edit=is_edit, as_marks=m) for c in rows[0].get("tableCells") or []] for m in (False, True))
    cells = rows[r]["tableCells"]
    cols = _which_read_as(column.lower(), [h.lower() for h in headers], [h.lower() for h in marked])
    if len(cols) != 1 or cols[0] >= len(cells):
        return _refuse(i, op, "not_found", f"column {column!r} is not one header of that table (headers: {headers})")
    cell = cells[cols[0]]
    old, starts, ends, old_links = _cell_text(cell, is_edit=is_edit)
    old_body = old.rstrip("\n")
    if (shown := _text_with_chips(cell, is_edit=is_edit)) != old.strip():
        return _refuse(i, op, "refused", f"the cell reads {shown!r} with the words of its smart chip, which this change would leave beside the new text")
    expect = change.get("expect")
    if expect is not None and (not isinstance(expect, str) or not _reads_as(expect, old_body)):
        return _refuse(i, op, "expect_mismatch", f"cell ({key!r}, {column!r}) reads {old_body!r}, not {expect!r}; someone changed it first", current=old_body)
    new_plain, links = parse_inline_links(change["text"])
    has_link = any(old_links)
    start = starts[0] if old_body else int(cell["content"][0]["startIndex"])
    end = ends[len(old_body) - 1] if old_body else start
    unchanged = _Located([i], start, end, [])  # nothing to write, but still placed, so that a deletion of its row overlaps it
    if new_plain == old_body and not links and not has_link:
        return unchanged
    if old_body:
        target = TextRange(start_index=start, end_index=end, tab_id=tab, ends_in_link=has_link)
        find_names = _find_names_in_cell(find_names_at(start, end), cell)
        if new_plain == old_body:
            new_links = [*links, *find_names(new_plain, links, ()).links]
            new_urls = [next((n.url for n in new_links if n.utf16_start <= at - start < n.utf16_end), None) for at in starts[: len(old_body)]]
            if new_urls == [(link or {}).get("url") for link in old_links[: len(old_body)]]:
                return unchanged
        reqs = build_replace_requests(target, change["text"], write_mode=write_mode, preserve_link=False, lists=False, find_names=find_names)["requests"]
    else:
        reqs = []
        if new_plain:
            reqs.append({"insertText": {"location": {"index": start, **({"tabId": tab} if tab else {})}, "text": new_plain}})
            reqs.extend(
                _build_inline_link_style_requests(
                    base_index=start,
                    plain_text=new_plain,
                    inline_links=links,
                    tab_id=tab,
                    ends_in_link=False,
                    preserve_link=False,
                    names=_find_names_in_cell(find_names_at(start, start), cell)(new_plain, links, ()),
                )
            )
    return _Located([i], start, end, reqs, text_pos=bisect.bisect_left(char_starts, start), old_len=len(old_body), new_text=new_plain)


def _plan_table_row_insert(
    body: list[dict[str, Any]], at_index: int, cells: list[str], i: int, *, tab: str | None, char_starts: list[int], names: DocNameLinker | None
) -> _Located:
    """Plan a new table row below the row holding doc index at_index, with its cells filled, as one write."""
    for el in body:
        for r, row in enumerate((el.get("table") or {}).get("tableRows") or []):
            if not row["startIndex"] <= at_index < row["endIndex"]:
                continue
            width = len(row.get("tableCells") or [])
            if len(cells) != width:
                raise ValueError(f"the table has {width} columns but cells has {len(cells)} entries")
            new_row = row["endIndex"]
            table_loc: dict[str, Any] = {"index": el["startIndex"], **({"tabId": tab} if tab else {})}
            reqs: list[dict[str, Any]] = [
                {"insertTableRow": {"tableCellLocation": {"tableStartLocation": table_loc, "rowIndex": r, "columnIndex": 0}, "insertBelow": True}}
            ]
            # A new row is a row marker, then per cell a cell marker and an empty paragraph; fill the last cell first.
            for k in reversed(range(width)):
                plain, links = parse_inline_links(cells[k])
                if not plain:
                    continue
                idx = new_row + 2 + 2 * k
                # Google gives a new cell the font of the cell above it.
                above = int(row["tableCells"][k]["content"][0]["startIndex"])
                look = text_around(body, above, above)
                above_text, *_ = build_char_index_map(row["tableCells"][k]["content"])
                fits_green = bool(look.green_run) and above_text.strip("\n") == look.green_run
                around = TextAround(is_code=look.is_code, green_run=look.green_run, replaces_green_run=fits_green)
                find_names = _find_names_in_cell(names.at(around), row["tableCells"][k]) if names else find_no_names
                reqs.append({"insertText": {"location": {"index": idx, **({"tabId": tab} if tab else {})}, "text": plain}})
                reqs.extend(
                    _build_inline_link_style_requests(
                        base_index=idx,
                        plain_text=plain,
                        inline_links=links,
                        tab_id=tab,
                        ends_in_link=False,
                        preserve_link=False,
                        names=find_names(plain, links, ()),
                    )
                )
            new_text = "".join(parse_inline_links(c)[0] + "\n" for c in cells)
            return _Located(
                [i], new_row, new_row, reqs, text_pos=bisect.bisect_left(char_starts, new_row), new_text=new_text, row_insert=True, row_start=row["startIndex"]
            )
    raise ValueError("the find text is not inside a table row; table_row_insert needs text from the row to insert below")


def _predict_text(plan: ChangesPlan) -> tuple[str, dict[int, int]]:
    """Apply the plan's text edits to the read's visible text; return it and each change's position in it."""
    # On a tie the insert (old_len 0) comes first: the write order puts an insert at X before a replace starting at X.
    edits = sorted((o for o in plan.located if o.text_pos is not None), key=lambda o: (o.text_pos or 0, o.old_len, bool(o.kind)))
    text, shift, where = plan.visible_text, 0, {}
    for o in edits:
        pos = (o.text_pos or 0) + shift
        text = text[:pos] + o.new_text + text[pos + o.old_len :]
        for i in o.indices:
            where[i] = pos
        shift += len(o.new_text) - o.old_len
    return text, where


def _outcome(results: list[dict[str, Any]], *, written: bool) -> tuple[str, list[str]]:
    """Return the output_state for these per-change results, and why any were refused."""
    refused = [r for r in results if r["status"] not in ("applied", "would_apply", "unverified")]
    if not refused and not any(r["status"] == "unverified" for r in results):
        state = "applied"
    else:
        state = "refused" if len(refused) == len(results) else "partly_applied"
    reasons = [f"change {r['index']} ({r['op']}): {r['status']}: {r['reason']}" for r in refused]
    if refused:
        reasons.append("Fix the refused changes and send only those in the next call; the others are already applied." if written else "Nothing was written.")
    return state, reasons


def _settle_waiting(client: GoogleDocsClient, results: list[dict[str, Any]]) -> None:
    """Take the marks out that the calling agent now waits for the user, and note it once in each doc where it does, after all writes."""
    last: dict[str, int] = {}
    waits: set[str] = set()
    for n, result in enumerate(results):
        if WAITS_FOR_USER in result:
            last[result["document_id"]] = n
            if result.pop(WAITS_FOR_USER):
                waits.add(result["document_id"])
    for doc_id in waits:
        results[last[doc_id]] = note_calling_agent(client, results[last[doc_id]])


def _needs_comments(changes: list[dict[str, Any]]) -> bool:
    return any(change.get("op") == "table_row_delete" for change in changes)


def _conflict(doc_id: str, raw: dict[str, Any] | None = None) -> RevisionConflictError:
    if raw is not None and not raw.get("revisionId"):
        why = "Google gives this account no revision ID of it, as for an account that may not edit the doc, so nothing was written. Use an account that may."
        return RevisionConflictError(f"Doc {doc_id} can't be checked against the expected revision: {why}")
    return RevisionConflictError(
        f"Doc {doc_id} is no longer at the expected revision, so nothing was written. Search or read it again, and make the list anew."
    )


def _check_revision(doc_id: str, raw: dict[str, Any], expected_revision_id: str | None) -> None:
    if expected_revision_id is not None and raw.get("revisionId") != expected_revision_id:
        raise _conflict(doc_id, raw)


def _apply_in_one_mode(
    client: GoogleDocsClient,
    doc_id: str,
    changes: list[dict[str, Any]],
    *,
    raw: dict[str, Any] | None,
    mode: ChangeMode,
    header_only: bool,
    tab_id: str | None,
    tab_id_only: bool,
    dry_run: bool,
    index_map: list[int],
    resolve_refusals: dict[str, str],
    threads_of_people: Collection[str],
    names: DocNameLinker,
    expected_revision_id: str | None = None,
) -> dict[str, Any]:
    """Read (unless raw is given), plan, write once (pinned to the read's revision; one re-plan if another writer got in first), verify.

    With expected_revision_id, a doc at another revision is a conflict at once, and revision_id in the result is the one that the write itself gave:
    the read that verifies it may see a later change.
    """
    for attempt in (1, 2):
        if raw is None or attempt == 2:
            raw = client.get_raw_doc(doc_id, include_comments=_needs_comments(changes))
        _check_revision(doc_id, raw, expected_revision_id)
        plan = plan_doc_changes(
            raw,
            changes,
            mode=mode,
            tab_id=tab_id,
            tab_id_only=tab_id_only,
            header_only=header_only,
            index_map=index_map,
            resolve_refusals=resolve_refusals,
            threads_of_people=threads_of_people,
            names=names,
        )
        if dry_run or not plan.requests:
            break
        payload = {"requests": plan.requests, "writeControl": {"writeMode": plan.write_mode, "requiredRevisionId": plan.revision_id}}
        try:
            write_result = client.batch_update(doc_id, payload)
            break
        except ApiNotFoundError as exc:
            threads = [c.get("comment_id") or c.get("suggestion_id") for c in changes if c.get("op") == "reply"]
            if not threads:
                raise
            raise ApiNotFoundError(
                f"Doc {doc_id} was read but Google refused the write as not found, so a reply's thread ID is probably wrong "
                f"(this batch replies to {', '.join(map(str, threads))}); nothing from this batch was written. Read the doc "
                "with include_comments to get the right IDs, then send the batch again."
            ) from exc
        except RevisionConflictError:
            if expected_revision_id is not None:
                raise _conflict(doc_id) from None
            if attempt == 2:
                raise RevisionConflictError(
                    f"Doc {doc_id} changed between read and write twice in a row; nothing from this batch was written. "
                    "Someone else is probably editing it. Read the doc again and redo the list for its new text before you resend; after three refusals, stop and say so."
                ) from None

    written = not dry_run and bool(plan.requests)
    new_revision = plan.revision_id
    warnings: list[str] = []
    is_as_planned = True
    expected, where = _predict_text(plan)
    after_text = expected
    reread_failed = False
    latest = raw
    if written:
        try:
            after = client.get_raw_doc(doc_id, include_comments=False)
            after_text = _visible_text(after, tab_id, tab_id_only, skip_insertions=plan.write_mode == "EDIT")
        except Exception as exc:  # noqa: BLE001 - the write already landed, so the caller must hear that, not only this error
            reread_failed = True
            new_revision = write_result.revision_id
            warnings.append(
                f"The write went through, but the read to check it failed ({type(exc).__name__}: {' '.join(str(exc).split())}); "
                "read the doc before sending any of these changes again, or they may be made twice."
            )
        else:
            new_revision = after.get("revisionId") or new_revision if expected_revision_id is None else write_result.revision_id
            latest = after
    whole_doc_matches = after_text == expected
    suggestions: _NewSuggestions | None = None
    if written and not reread_failed and plan.write_mode == "SUGGEST":
        suggestions = _NewSuggestions.read(*(select_tab(doc, tab_id=tab_id, id_only=tab_id_only)[0] for doc in (raw, latest)))
    if written and not reread_failed:
        new_body = select_tab(latest, tab_id=tab_id, id_only=tab_id_only)[0].get("body", {}).get("content", [])
        _, char_starts, char_ends, *_ = _build_char_index_map_with_links(new_body, skip_suggested_insertions=plan.write_mode == "EDIT")
    items_now: list[ListItem] | None = None
    numbers_now: dict[int, dict[int, int]] = {}
    edits_by_index = {i: o for o in plan.located for i in o.indices}
    is_suggested = plan.write_mode == "SUGGEST" and any(o.requests for o in plan.located if o.text_pos is not None)
    has_asked = any(
        r["status"] == "would_apply" and r["op"] in ("comment", "reply") and asks_something(str(changes[r["index"]].get("text") or "")) for r in plan.results
    )
    for res in plan.results:
        local = res["index"]
        res["index"] = index_map[local]
        if res["status"] != "would_apply":
            continue
        res["status"] = "would_apply" if dry_run else "applied"
        loc = edits_by_index.get(local)
        if loc is None or loc.text_pos is None:
            continue
        if reread_failed:
            res["status"] = "unverified"
            continue
        pos = where[local]
        found = pos if whole_doc_matches else _find_landed(expected, after_text, pos, loc.new_text)
        if not whole_doc_matches and _lines_are_back(plan.visible_text[loc.text_pos : loc.text_pos + loc.old_len], loc.new_text, expected, after_text):
            found = None
        if found is not None and loc.kind and loc.requests and written:
            at = char_starts[found] if found < len(char_starts) else -1
            ids = suggestions.ids_of_restyled([(at, at + 1)]) if suggestions else set()
            if not ids and paragraph_at(latest, at, tab_id=tab_id, tab_id_only=tab_id_only).kind != loc.kind:
                found = None
            elif suggestions:  # a paragraph that a suggested line break ends has the new style already, as part of that suggestion
                paragraph_end = paragraph_at(latest, at, tab_id=tab_id, tab_id_only=tab_id_only).paragraph_end
                ids = ids or {sid for start, end, new in suggestions.runs if start < paragraph_end <= end for sid in new}
                res["suggestion_ids"] = sorted(ids)
        if found is not None and written and loc.settled and loc.settled.counted:
            if items_now is None:
                items_now = list_items(latest, tab_id=tab_id, tab_id_only=tab_id_only)
            line_starts = [found, *(found + n + 1 for n, char in enumerate(loc.new_text) if char == "\n")]
            at_lines = {line.line: char_starts[at] for line in loc.settled.counted if (at := line_starts[line.line]) < len(char_starts)}
            numbers_now[loc.indices[0]] = {n: item.number for n, at in at_lines.items() for item in items_now if item.start <= at < item.end and item.number}
        if found is not None:
            if loc.cells is None:  # where a row was deleted, the next row's text would be taken for it
                res["paragraph"] = _paragraph_at(after_text, found + len(loc.new_text) - len(loc.new_text.lstrip("\n")))
            if suggestions and loc.requests and found < len(char_starts) and not loc.kind:
                ids = suggestions.ids_of(loc, found, char_starts, char_ends)
                verdict = changes[local].get("code_font_verdict")
                if isinstance(verdict, CodeFontVerdict) and verdict.staying:  # the words that stay are in front of the new text or behind it
                    ends = (char_starts[found], char_starts[min(found + len(loc.new_text), len(char_starts) - 1)])
                    first, last = (paragraph_at(latest, at, tab_id=tab_id, tab_id_only=tab_id_only) for at in ends)
                    ids |= _ids_in(suggestions.text_styles, [(first.paragraph_start, last.paragraph_end)])
                res["suggestion_ids"] = sorted(ids)
        else:
            res["status"] = "unverified"
            is_as_planned = False
            warnings.append(
                f"change {res['index']}: the write went through but the re-read differs from the plan there; read the doc around it before retrying"
            )
    if written and not whole_doc_matches and is_as_planned and not reread_failed:
        warnings.append("The re-read differs from the planned text outside these changes; another writer may have edited the doc at the same time.")

    font_tab = tab_id and select_tab(raw, tab_id=tab_id, id_only=tab_id_only)[1]  # a title can hold spaces
    font_warnings = dict.fromkeys(loc.font.warning(client.account, doc_id, font_tab, plan.write_mode, dry_run=dry_run) for loc in plan.located if loc.font)
    warnings += [*plan.number_warnings(numbers_now), *font_warnings]
    state, reasons = _outcome(plan.results, written=written)
    return {
        "output_state": state,
        "how_to_change": how_to_change(latest, tab_id, tab_id_only),
        "changed": written or (dry_run and bool(plan.requests)),
        "dry_run": dry_run,
        "document_id": doc_id,
        "url": doc_url(doc_id),
        "write_mode": plan.write_mode,
        "mode_reason": plan.mode_reason,
        "read_revision_id": plan.revision_id,
        "revision_id": new_revision,
        "changes": plan.results,
        "reasons": reasons,
        "warnings": warnings,
        "cold_read": cold_read_line(latest),
        WAITS_FOR_USER: written and (is_suggested or has_asked) and not is_calling_agent_settled(latest),
    }


def _header_edit_indices(raw: dict[str, Any], changes: list[dict[str, Any]], tab_id: str | None, tab_id_only: bool) -> list[int]:
    """Return which changes to make directly on a #suggest doc: those to its header alone, found at the same place in either mode.

    Comments on the header go with them, so one that overlaps a header edit is refused as in any other list.
    """
    body = select_tab(raw, tab_id=tab_id, id_only=tab_id_only)[0].get("body", {}).get("content", [])
    direct, comments = [], []
    for i, change in enumerate(changes):
        if change.get("op") not in ("replace", "insert_after", "insert_before", "comment"):
            continue
        as_edit = plan_doc_changes(raw, [change], mode="edit", tab_id=tab_id, tab_id_only=tab_id_only, header_only=True)
        spot = [(o.start, o.end) for o in as_edit.located]
        if not spot or not is_header_only(body, *spot[0], ""):
            continue
        as_suggestion = plan_doc_changes(raw, [change], mode="suggest", tab_id=tab_id, tab_id_only=tab_id_only)
        if spot == [(o.start, o.end) for o in as_suggestion.located]:
            (comments if change["op"] == "comment" else direct).append(i)
    return sorted(direct + comments) if direct else []


def _loses_its_place(raw: dict[str, Any], change: dict[str, Any], removed: list[tuple[int, int]], tab_id: str | None, tab_id_only: bool) -> bool:
    """Whether suggestions that remove these spans hide the words that a header edit looks for, or end just where it inserts."""
    found = find_text_range(
        raw, change["find"], occurrence=change.get("occurrence") or 1, tab_id=tab_id, tab_id_only=tab_id_only, skip_suggested_insertions=True
    )
    words = (found.start_index, found.end_index)
    is_before = change["op"] == "insert_before"
    return any(_overlaps(words, span) or (is_before and span[1] == words[0]) for span in removed)


def apply_doc_changes(
    client: GoogleDocsClient,
    doc_id_or_url: str,
    changes: list[dict[str, Any]],
    *,
    mode: ChangeMode = "auto",
    tab_id: str | None = None,
    dry_run: bool = False,
    index_map: list[int] | None = None,
    expected_revision_id: str | None = None,
) -> dict[str, Any]:
    """Apply one doc's changes in one pinned write, or in two when a #suggest doc gets both suggestions and header edits.

    Google takes one write mode per write. The suggestions go first, and the header edits are then found again. A pending
    suggestion can hide a match of a header edit's find text, so a change to a later match (occurrence 2 or more) becomes a
    suggestion too when others in the list change text, and so does one whose own words another suggestion removes. index_map[i] is change i's position in the caller's own list, so every result and
    message uses the caller's numbering. With expected_revision_id, nothing is
    written unless the doc is still at that revision, and the second write only if it is at the one that the first gave.
    """
    if not isinstance(changes, list) or not changes:
        raise ValueError("changes must be a non-empty list of change objects.")
    doc_id, tab, tab_id_only = client._resolve_doc_and_tab(doc_id_or_url, tab_id)
    index_map = index_map or list(range(len(changes)))
    to_resolve = [str(c["comment_id"]) for c in changes if c.get("op") == "reply" and c.get("resolve") and c.get("comment_id")]
    lacking = {str(c.get("comment_id") or c.get("suggestion_id")) for c in changes if c.get("op") == "reply" and what_reply_lacks(str(c.get("text") or ""))}
    raw = client.get_raw_doc(doc_id, include_comments=bool(to_resolve or lacking) or _needs_comments(changes))
    _check_revision(doc_id, raw, expected_revision_id)
    resolve_refusals = thread_settle_refusals(raw, comment_ids=to_resolve)
    reply_warnings: list[str] = []
    threads_of_people = {thread for thread in sorted(lacking) if is_thread_of_a_person(raw, thread, reply_warnings)}
    names = doc_name_linker(client, doc_id=doc_id, doc_title=str(raw.get("title") or ""))

    def with_name_warnings(result: dict[str, Any]) -> dict[str, Any]:
        return {**result, "warnings": [*result["warnings"], *names.warnings, *reply_warnings]}

    def run(picked: list[int], *, header_only: bool, first: bool, expected: str | None = expected_revision_id) -> dict[str, Any]:
        return _apply_in_one_mode(
            client,
            doc_id,
            [changes[i] for i in picked],
            raw=raw if first or dry_run else None,
            mode="edit" if header_only else mode,
            header_only=header_only,
            tab_id=tab,
            tab_id_only=tab_id_only,
            dry_run=dry_run,
            index_map=[index_map[i] for i in picked],
            resolve_refusals=resolve_refusals,
            threads_of_people=threads_of_people,
            names=names,
            expected_revision_id=expected,
        )

    everything = list(range(len(changes)))
    direct = _header_edit_indices(raw, changes, tab, tab_id_only) if mode == "auto" and resolve_write_mode(raw, mode, tab, tab_id_only)[0] == "SUGGEST" else []
    if not direct:
        return with_name_warnings(run(everything, header_only=False, first=True))
    while True:
        rest = [i for i in everything if i not in direct]
        # The same plan as the first write's: if that write changes text, a numbered match may move before the header edits are placed.
        first_write = plan_doc_changes(raw, [changes[i] for i in rest], mode="suggest", tab_id=tab, tab_id_only=tab_id_only)
        writes = [o for o in first_write.located if o.requests and changes[rest[o.indices[0]]]["op"] not in ("comment", "paragraph_kind_set")]
        removed = [(o.start, o.end) for o in writes if o.start < o.end]
        still_direct = [
            i for i in direct if not (writes and (changes[i].get("occurrence") or 1) > 1) and not _loses_its_place(raw, changes[i], removed, tab, tab_id_only)
        ]
        if still_direct == direct:
            break
        direct = still_direct  # a change that joins the suggestions may remove text too, so look again
    if all(changes[i]["op"] == "comment" for i in direct):
        return with_name_warnings(run(everything, header_only=False, first=True))
    if all(changes[i].get("op") == "reply" for i in rest):  # a reply is the same in either mode, so it needs no write of its own
        return with_name_warnings(run(everything, header_only=True, first=True))

    suggested = run(rest, header_only=False, first=True)
    failure, conflict = "", False
    try:
        edited = run(direct, header_only=True, first=False, expected=None if expected_revision_id is None else suggested["revision_id"] or "")
    except Exception as exc:
        if not suggested["changed"]:
            raise
        status = "unverified" if isinstance(exc, WriteUnconfirmedError) else "not_written"
        conflict = isinstance(exc, RevisionConflictError)
        why = "the doc kept changing under the write" if conflict else f"{type(exc).__name__}: {' '.join(str(exc).split())}"
        failed = [{"index": index_map[i], "op": changes[i]["op"], "status": status, "reason": why} for i in direct]
        edited = {"changed": False, "changes": failed, "warnings": []}
        failure = f"The header edits failed after the rest of the list was written ({why}). Never send the whole list again: send only the header edits"
        failure += ", after reading the doc to see whether they landed." if status == "unverified" else "."
        failure += " Read or search the doc again first, because their occurrence numbers may have changed." if expected_revision_id is not None else ""
    for part in (suggested, edited):
        for res in part["changes"]:
            res["write_mode"] = part.get("write_mode", "EDIT")
    results = sorted([*suggested["changes"], *edited["changes"]], key=lambda r: r["index"])
    changed = suggested["changed"] or edited["changed"]
    state, reasons = _outcome(results, written=changed and not dry_run)
    if failure:
        state, reasons = state if conflict else "error", [failure, *(r for r in suggested["reasons"][:-1])]
    latest = suggested if failure else edited
    mixed = {
        **suggested,
        "cold_read": latest["cold_read"],
        "output_state": state,
        "changed": changed,
        "write_mode": "MIXED",
        "mode_reason": f"the doc's header carries #suggest, so changes to its text are suggestions and changes to its header alone are direct edits. {CHECK_FOR_PAC}",
        "revision_id": edited.get("revision_id", suggested["revision_id"]),
        "changes": results,
        "reasons": reasons,
        "warnings": [*suggested["warnings"], *edited["warnings"]],
        WAITS_FOR_USER: suggested[WAITS_FOR_USER] or edited.get(WAITS_FOR_USER, False),
    }
    return with_name_warnings(mixed)


def _find_docs_by_title(client: GoogleDocsClient, doc_refs: list[str]) -> dict[str, tuple[str, str] | ValueError]:
    """(ID, title) for each doc that is named by its exact title, or why it can't be found, with one look at the NN folder for all of them."""
    folder = nn_folder()
    titles = [ref for ref in dict.fromkeys(doc_refs) if is_doc_title(ref, folder)]
    files = client.list_folder(folder) if titles else []
    found: dict[str, tuple[str, str] | ValueError] = {}
    for ref in titles:
        try:
            doc_id, title = client.resolve_doc_title(ref, folder, files=files)
            found[ref] = (doc_id, str(title))
        except ValueError as exc:
            found[ref] = exc
    return found


def apply_doc_change_list(
    client: GoogleDocsClient,
    changes: list[dict[str, Any]],
    *,
    default_doc: str | None = None,
    mode: ChangeMode = "auto",
    tab_id: str | None = None,
    dry_run: bool = False,
    expected_revision_id: str | None = None,
) -> dict[str, Any]:
    """Apply a doc_change_list that may span several docs: group by each change's "doc" (else default_doc), one batch per doc.

    A doc is an ID, a URL or an exact title. One doc returns that doc's result unchanged. Several docs return {"output_state", "docs": [...]}, where each change's
    "index" is its position in the caller's list. A doc that fails is reported and the other docs still run. "changed" is None
    where a write may or may not have landed.
    """
    if not isinstance(changes, list) or not changes or not all(isinstance(c, dict) for c in changes):
        raise ValueError("changes must be a non-empty list of change objects.")
    refs = [str(change.get("doc") or default_doc or "") for change in changes]
    if "" in refs:
        raise ValueError(f'change {refs.index("")} names no doc; give it a "doc" field or pass the doc argument.')
    by_title = _find_docs_by_title(client, refs)
    groups: dict[tuple[str, str | None], tuple[str, list[int]]] = {}  # (doc ID, URL tab) -> (doc as first given, or its ID, and indices)
    titles: dict[tuple[str, str | None], str] = {}
    not_found: dict[tuple[str, str | None], ValueError] = {}
    for i, ref in enumerate(refs):
        match by_title.get(ref):
            case ValueError() as why:
                doc, key = ref, (ref, None)
                not_found[key] = why
            case (doc, title):
                key = (doc, None)
                titles[key] = title
            case _:
                doc, key = ref, extract_doc_and_tab(ref)
        groups.setdefault(key, (doc, []))[1].append(i)
    if expected_revision_id is not None and not expected_revision_id.strip():
        raise ValueError("the expected revision ID is empty, so there is nothing to check the doc against; leave the option out to write without that check.")
    if expected_revision_id is not None and len(groups) > 1:
        raise ValueError("the expected revision ID is one doc's, but the list has changes to more than one doc or tab.")
    if len(groups) == 1:
        ((key, (doc, _)),) = groups.items()
        if key in not_found:
            raise not_found[key]
        if key in titles:
            found_by_title.set(dict(zip(FOUND_DOC_FIELDS, (titles[key], key[0]), strict=True)))
        docs = [apply_doc_changes(client, doc, changes, mode=mode, tab_id=tab_id, dry_run=dry_run, expected_revision_id=expected_revision_id)]
        _settle_waiting(client, docs)
        return docs[0]

    docs = []
    for key, (doc, indices) in groups.items():
        doc_id = None if key in not_found else key[0]
        try:
            if key in not_found:
                raise not_found[key]
            out = apply_doc_changes(client, doc, [changes[i] for i in indices], mode=mode, tab_id=tab_id, dry_run=dry_run, index_map=indices)
        except (TargetNotFoundError, ApiNotFoundError) as exc:
            out = {"output_state": "not_found", "changed": False, "document_id": doc_id, "reasons": [" ".join(str(exc).split())], "warnings": []}
        except RevisionConflictError as exc:
            out = {"output_state": "conflict", "changed": False, "document_id": doc_id, "reasons": [" ".join(str(exc).split())], "warnings": []}
        except WriteUnconfirmedError as exc:
            out = {"output_state": "error", "changed": None, "document_id": doc_id, "reasons": [str(exc)], "warnings": []}
        except Exception as exc:  # noqa: BLE001 - one doc's failure must not hide what the other docs did
            out = {
                "output_state": "error",
                "changed": False,
                "document_id": doc_id,
                "reasons": [f"{type(exc).__name__}: {' '.join(str(exc).split())}"],
                "warnings": [],
            }
        if key in titles:
            out = {"output_state": out["output_state"], **dict(zip(FOUND_DOC_FIELDS, (titles[key], doc_id), strict=True)), **out}
        docs.append(out)
    _settle_waiting(client, docs)
    states = {d["output_state"] for d in docs}
    if "error" in states:
        state = "error"
    elif states == {"applied"}:
        state = "applied"
    elif not states & {"applied", "partly_applied"}:
        state = "refused"
    else:
        state = "partly_applied"
    return {
        "output_state": state,
        "changed": True if any(d["changed"] for d in docs) else None if any(d["changed"] is None for d in docs) else False,
        "dry_run": dry_run,
        "docs": docs,
        "reasons": [f"{d['document_id']}: {r}" if d["document_id"] else r for d in docs for r in d.get("reasons", [])],
    }


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs doc_change_list_apply --help\n")
    sys.exit(2)
