"""Find which suggestions stand in which words of a doc, and which of them a write made."""

from __future__ import annotations

import sys
from collections import Counter
from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import Any, NamedTuple, Self

from nn_gdocs.doc_body_elements__common import select_tab, utf16_len
from nn_gdocs.doc_change_parts__common import INLINE_CONTENT, PARAGRAPH_REQUESTS, _Located, _overlaps
from nn_gdocs.doc_text_index import _build_char_index_map_with_links
from nn_gdocs.write_mode__common import WriteMode


def _visible_text(raw: dict[str, Any], tab_id: str | None, tab_id_only: bool, *, skip_insertions: bool) -> str:
    doc_tab, _ = select_tab(raw, tab_id=tab_id, id_only=tab_id_only)
    text, *_ = _build_char_index_map_with_links(doc_tab.get("body", {}).get("content", []), skip_suggested_insertions=skip_insertions)
    return text


def all_suggestion_ids(node: Any) -> set[str]:
    """The IDs of all pending suggestions in this part of a doc, those of a link or a format included."""
    if isinstance(node, list):
        return {sid for item in node for sid in all_suggestion_ids(item)}
    if not isinstance(node, dict):
        return set()

    def ids(key: str, value: Any) -> Collection[str]:
        if not key.startswith("suggested"):
            return all_suggestion_ids(value)
        return [value] if isinstance(value, str) else value or ()  # Google gives one ID, a list of them, or an object with a key for each

    return {sid for key, value in node.items() for sid in ids(key, value)}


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


def suggestion_ids_at(doc_tab: dict[str, Any], *spans: tuple[int, int], kind_of: tuple[int, int] | None = None) -> list[str]:
    """The IDs of the pending suggestions that insert or delete text in the spans, or change the kind of the paragraph ``kind_of``."""
    found = [ids for start, end, ids in _suggestion_ids_by_span(doc_tab) if any(_overlaps(span, (start, end)) for span in spans)]
    found += [ids for start, end, ids in _style_suggestions(doc_tab) if kind_of and _overlaps(kind_of, (start, end))]
    return sorted(set().union(*found))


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
        followed = follow_requests(loc, "SUGGEST")
        shift = char_starts[found] - followed.first_char  # from the changes in front of this one
        written = [(start + shift, end + shift) for start, end in followed.written]
        styled = [(start + shift, end + shift) for start, end, _ in followed.styled]
        # In a paragraph of a new kind, a reset text style belongs to the change that gives it that kind.
        in_old_kinds = [run for run in self.text_styles if not any(_overlaps(run[:2], paragraph[:2]) for paragraph in self.paragraphs)]
        return _ids_in([*self.runs, *in_old_kinds], written) | self.ids_of_restyled(styled)

    def ids_of_restyled(self, spans: list[tuple[int, int]]) -> set[str]:
        """The IDs of the suggestions that give the paragraphs at these spans a new style or list, with the text styles that this resets."""
        paragraphs = [(start, end) for start, end, _ in self.paragraphs if any(_overlaps((start, end), span) for span in spans)]
        return _ids_in([*self.paragraphs, *self.text_styles], paragraphs)


def _ids_in(suggestions: list[tuple[int, int, set[str]]], spans: list[tuple[int, int]]) -> set[str]:
    return {sid for start, end, ids in suggestions if any(_overlaps((start, end), span) for span in spans) for sid in ids}


class _FollowedRequests(NamedTuple):
    """Where a change's requests did what, in the indexes that hold after these requests alone."""

    written: list[tuple[int, int]]  # text that it inserts or suggests to delete
    styled: list[tuple[int, int, dict[str, Any]]]  # paragraphs that it restyles, with the request, in the order of the requests
    first_char: int  # of its new text


def follow_requests(loc: _Located, write_mode: WriteMode) -> _FollowedRequests:
    """Follow what the requests of a change do. As a suggestion, text of the doc that it deletes stays until the suggestion is accepted."""
    inserted: list[tuple[int, int]] = []
    deleted: list[tuple[int, int]] = []
    styled: list[tuple[int, int, dict[str, Any]]] = []

    def move(index: Callable[[int, bool], int]) -> None:
        for spans in (inserted, deleted, styled):
            spans[:] = [(a, b, *more) for start, end, *more in spans if (a := index(start, True)) < (b := index(end, False))]

    for request in loc.requests:
        for kind, value in request.items():
            if kind == "insertText":
                at, size = value.get("location", {}).get("index", loc.start), utf16_len(value["text"])  # without a location it is the doc's end
                move(lambda i, is_start, at=at, size=size: i + size if i > at or (is_start and i == at) else i)
                inserted.append((at, at + size))
            elif kind == "deleteContentRange":
                start, end = value["range"]["startIndex"], value["range"]["endIndex"]
                if write_mode == "EDIT" or any(a <= start and end <= b for a, b in inserted):  # its own new text goes at once
                    move(lambda i, _, start=start, end=end: i - max(0, min(i, end) - start))
                else:
                    deleted.append((start, end))
            elif kind in PARAGRAPH_REQUESTS:
                styled.append((value["range"]["startIndex"], value["range"]["endIndex"], request))
    first_char = loc.start
    for start, end in sorted(deleted):
        if start <= first_char < end:
            first_char = end
    return _FollowedRequests([*inserted, *deleted], styled, first_char)


def _size_by_suggestion_id(runs: list[tuple[int, int, set[str]]]) -> Counter[str]:
    sizes: Counter[str] = Counter()
    for start, end, ids in runs:
        sizes.update(dict.fromkeys(ids, end - start))
    return sizes


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs doc_change_list_apply --help\n")
    sys.exit(2)
