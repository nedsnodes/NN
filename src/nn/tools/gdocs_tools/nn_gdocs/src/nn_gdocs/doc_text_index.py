"""Exact UTF-16 index mapping over Google Docs v1 JSON structures.

Google Docs API indices are measured in UTF-16 code units (BMP chars = 1,
supplementary plane chars like emoji = 2). This module walks the document's
structural elements using Google's own ``startIndex`` values so range lookups
never drift across formatting runs, tables, or Unicode characters.
"""

from __future__ import annotations

import bisect
import itertools
import re
import sys
from collections.abc import Collection, Mapping
from typing import Any

from nn_gdocs.doc_body_elements__common import CODE_BLOCK_EDGE, TextRange, _iter_container_elements, _segment_end_of, select_tab, utf16_len
from nn_gdocs.doc_chips__common import _CHIP_MARK, chip_mark, chips_as_text
from nn_gdocs.doc_paragraph_marks__common import fence_after, shown_marks
from nn_gdocs.nn_gdocs_errors import AmbiguousTextError, TargetNotFoundError

SNIPPET_CONTEXT_CHARS = 60


def _build_char_index_map_with_links(
    body_content: list[dict[str, Any]],
    *,
    skip_suggested_deletions: bool = True,
    skip_suggested_insertions: bool = False,
    skip_table_of_contents: bool = True,
) -> tuple[
    str,
    list[int],
    list[int],
    list[str],
    list[int | None],
    list[bool],
    list[dict[str, Any] | None],
]:
    """Build character-to-UTF-16 index tables plus structural, boundary, and hyperlink metadata."""
    chars: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    containers: list[str] = []
    seg_ends: list[int | None] = []
    protected_flags: list[bool] = []
    link_objs: list[dict[str, Any] | None] = []

    body_end = _segment_end_of(body_content)
    for pe, container_id, seg_end, protected_ends in _iter_container_elements(
        body_content,
        container_id="body",
        segment_end=body_end,
        skip_suggested_deletions=skip_suggested_deletions,
        skip_suggested_insertions=skip_suggested_insertions,
        skip_table_of_contents=skip_table_of_contents,
    ):
        tr = pe.get("textRun")
        if not tr:
            continue
        if skip_suggested_deletions and tr.get("suggestedDeletionIds"):
            continue
        if skip_suggested_insertions and tr.get("suggestedInsertionIds"):
            continue
        text = tr.get("content", "")
        if not text:
            continue
        raw_link_obj = tr.get("textStyle", {}).get("link")
        run_link_obj = dict(raw_link_obj) if isinstance(raw_link_obj, dict) and raw_link_obj else None
        cursor = int(pe["startIndex"])
        if CODE_BLOCK_EDGE not in text and max(text) <= "\uffff":  # nearly every run: each character is one unit wide, so whole lists can be added at once
            end = cursor + len(text)
            first = len(chars)
            chars.extend(text)
            starts.extend(range(cursor, end))
            ends.extend(range(cursor + 1, end + 1))
            containers.extend([container_id] * len(text))
            seg_ends.extend([seg_end] * len(text))
            protected_flags.extend([False] * len(text))
            for protected in protected_ends:
                if cursor < protected <= end:
                    protected_flags[first + protected - cursor - 1] = True
            link_objs.extend([run_link_obj] * len(text))
            continue
        for ch in text:
            width = utf16_len(ch)
            end_pos = cursor + width
            if ch == CODE_BLOCK_EDGE:
                cursor = end_pos
                continue
            chars.append(ch)
            starts.append(cursor)
            ends.append(end_pos)
            containers.append(container_id)
            seg_ends.append(seg_end)
            protected_flags.append(end_pos in protected_ends)
            link_objs.append(run_link_obj)
            cursor = end_pos

    return (
        "".join(chars),
        starts,
        ends,
        containers,
        seg_ends,
        protected_flags,
        link_objs,
    )


def needs_chip(doc_tab: dict[str, Any], needle: str, **skipped: bool) -> bool:
    """Whether text to find that isn't in the tab would be, if the marks that read shows for smart chips were text."""
    if _CHIP_MARK not in needle:
        return False
    body = chips_as_text(doc_tab.get("body", {}).get("content", []), as_marks=True)
    text, starts, *_ = _build_char_index_map_with_links(body, **skipped)
    return bool(find_needle_positions(text, starts, needle, shown_marks(body, doc_tab.get("lists") or {})))


def build_char_index_map(
    body_content: list[dict[str, Any]],
    *,
    skip_suggested_deletions: bool = True,
    skip_suggested_insertions: bool = False,
    skip_table_of_contents: bool = True,
) -> tuple[str, list[int], list[int], list[str], list[int | None], list[bool]]:
    """Build character-to-UTF-16 index tables plus structural container & boundary metadata."""
    text, starts, ends, containers, seg_ends, protected_flags, _ = _build_char_index_map_with_links(
        body_content,
        skip_suggested_deletions=skip_suggested_deletions,
        skip_suggested_insertions=skip_suggested_insertions,
        skip_table_of_contents=skip_table_of_contents,
    )
    return text, starts, ends, containers, seg_ends, protected_flags


CHIP_IN_FIND = "read shows a smart chip as <chip: WORDS>, but a chip can't be found or changed as text. Give only text from one side of it."


def _is_contiguous_span(
    start_pos: int,
    length: int,
    starts: list[int],
    ends: list[int],
    containers: list[str],
) -> bool:
    for i in range(start_pos, start_pos + length - 1):
        if containers[i] != containers[i + 1] or ends[i] != starts[i + 1]:
            return False
    return True


def _link_at(body_content: list[dict[str, Any]], index: int) -> dict[str, Any] | None:
    """The link on the character at ``index``, text with a pending suggestion included; None without a link, or if no text is there."""
    for pe, *_ in _iter_container_elements(body_content, container_id="body", segment_end=None, skip_suggested_deletions=False):
        run = pe.get("textRun")
        if run and int(pe["startIndex"]) <= index < int(pe["endIndex"]):
            return (run.get("textStyle") or {}).get("link") or None
    return None


def find_text_range(
    doc: dict[str, Any],
    needle: str,
    *,
    occurrence: int | None = None,
    tab_id: str | None = None,
    tab_id_only: bool = False,
    skip_suggested_deletions: bool = True,
    skip_suggested_insertions: bool = False,
) -> TextRange:
    """Locate the Nth (1-based) visible occurrence of ``needle`` and validate contiguity.

    Without ``occurrence``, a needle that occurs more than once raises AmbiguousTextError.

    Counts visible occurrences first so a discontiguous earlier occurrence never
    silently shifts ``occurrence=1`` onto a later match; instead, the unsafe
    occurrence is rejected cleanly with ``ValueError``.
    """
    if not needle:
        raise ValueError("Search text must not be empty.")
    if occurrence is not None and occurrence < 1:
        raise ValueError("occurrence must be >= 1.")

    doc_tab, resolved_tab_id = select_tab(doc, tab_id=tab_id, id_only=tab_id_only)
    body_content = doc_tab.get("body", {}).get("content", [])
    full_text, starts, ends, containers, seg_ends, protected_flags, link_objs = _build_char_index_map_with_links(
        body_content,
        skip_suggested_deletions=skip_suggested_deletions,
        skip_suggested_insertions=skip_suggested_insertions,
    )

    hits = find_needle_positions(full_text, starts, needle, shown_marks(body_content, doc_tab.get("lists") or {}))
    tab_note = f" tab {resolved_tab_id!r}" if resolved_tab_id else ""
    if occurrence is None and len(hits) > 1:
        shown = "; ".join(repr(text_snippet(full_text, pos, length)) for pos, length in hits[:3])
        raise AmbiguousTextError(
            f"Text {needle!r} occurs {len(hits)} times in document{tab_note}, so nothing was written. Give more of the text around the one you "
            f"mean, or pass occurrence (1 to {len(hits)}, counted from the top). {'The first 3' if len(hits) > 3 else 'They'} are: {shown}"
        )
    occurrence = occurrence or 1
    if not hits:
        if needs_chip(doc_tab, needle, skip_suggested_deletions=skip_suggested_deletions, skip_suggested_insertions=skip_suggested_insertions):
            raise ValueError(f"Text {needle!r}: {CHIP_IN_FIND}")
        raise TargetNotFoundError(
            f"Text {needle!r} not found in document{tab_note}. Read the doc and give its words in the same letter case, without the brackets "
            "that read puts around a pending suggestion. In front of a heading, give as many # as read shows, or none. Text that is suggested for deletion is never found, and a direct edit or edit-link doesn't find text that is only suggested. To comment there, quote text beside it; to change it, the suggestion must be settled first."
        )
    if occurrence > len(hits):
        times = "once" if len(hits) == 1 else f"{len(hits)} times"
        raise TargetNotFoundError(f"Text {needle!r} (occurrence {occurrence}) not found in document{tab_note}: the text occurs only {times}.")
    found_pos, needle_len = hits[occurrence - 1]

    if not _is_contiguous_span(found_pos, needle_len, starts, ends, containers):
        inside = range(starts[found_pos], ends[found_pos + needle_len - 1])
        elements = _iter_container_elements(body_content, container_id="body", segment_end=None, skip_suggested_deletions=False)
        chips = [chip for element, *_ in elements if int(element.get("startIndex", -1)) in inside and (chip := chip_mark(element))]
        crossed = (
            f"the smart chip {' and '.join(chips)}"
            if chips
            else "a pending deletion, inline object, table-cell boundary, or the hidden character at a code block's edge"
        )
        raise ValueError(
            f"Text {needle!r} (occurrence {occurrence}) in document{tab_note} is not a contiguous span (it crosses {crossed}) "
            "and was rejected to avoid modifying unselected content. Use text from one side of it."
        )

    return _text_range_at(body_content, found_pos, needle_len, full_text, starts, ends, seg_ends, protected_flags, link_objs, tab_id=resolved_tab_id)


def _text_range_at(
    body_content: list[dict[str, Any]],
    found_pos: int,
    length: int,
    full_text: str,
    starts: list[int],
    ends: list[int],
    seg_ends: list[int | None],
    protected_flags: list[bool],
    link_objs: list[dict[str, Any] | None],
    *,
    tab_id: str | None,
) -> TextRange:
    """The range of ``length`` characters, at least one, from ``found_pos`` in the text index that the lists make up."""
    last_char_idx = found_pos + length - 1
    span_objs = link_objs[found_pos : last_char_idx + 1]
    first_link = span_objs[0]
    uniform_link = dict(first_link) if first_link is not None and all(obj == first_link for obj in span_objs) else None
    uniform_url = str(uniform_link["url"]) if uniform_link and uniform_link.get("url") else None
    link_spans: list[tuple[int, int, str | None]] = []
    at = 0
    for link, chars in itertools.groupby(range(found_pos, last_char_idx + 1), key=lambda pos: link_objs[pos]):
        end = at + utf16_len("".join(full_text[pos] for pos in chars))
        if link is not None:
            link_spans.append((at, end, link.get("url")))
        at = end
    return TextRange(
        text=full_text[found_pos : found_pos + length],
        start_index=starts[found_pos],
        end_index=ends[last_char_idx],
        tab_id=tab_id,
        segment_end_index=seg_ends[last_char_idx],
        ends_on_protected_boundary=protected_flags[last_char_idx],
        link=uniform_link,
        link_url=uniform_url,
        link_addresses=frozenset((obj or {}).get("url") for ch, obj in zip(full_text[found_pos:], span_objs, strict=False) if ch != "\n"),
        link_spans=tuple(link_spans),
        ends_in_link=link_objs[last_char_idx] is not None,
        link_starts_before=first_link is not None and _link_at(body_content, starts[found_pos] - 1) == first_link,
        link_goes_on=span_objs[-1] is not None and _link_at(body_content, ends[last_char_idx]) == span_objs[-1],
    )


def split_at_line_breaks(
    doc: dict[str, Any], target: TextRange, *, tab_id: str | None = None, tab_id_only: bool = False, skip_suggested_insertions: bool = False
) -> list[TextRange]:
    """The words of ``target`` in each paragraph that it reaches, without the line breaks; an empty range where it has none there.

    ``skip_suggested_insertions`` is what ``target`` was found with.
    """
    doc_tab, _ = select_tab(doc, tab_id=tab_id, id_only=tab_id_only)
    body = doc_tab.get("body", {}).get("content", [])
    full_text, starts, ends, _, *char_facts = _build_char_index_map_with_links(body, skip_suggested_insertions=skip_suggested_insertions)
    ranges: list[TextRange] = []
    pos = starts.index(target.start_index)
    for n, words in enumerate(target.text.split("\n")):
        if words:
            ranges.append(_text_range_at(body, pos, len(words), full_text, starts, ends, *char_facts, tab_id=target.tab_id))
        else:
            index = target.start_index if n == 0 else ends[pos - 1]
            # New text at the start of a paragraph would take on a link that begins there.
            ranges.append(TextRange(index, index, tab_id=target.tab_id, ends_in_link=n > 0 or _link_at(body, index - 1) is not None))
        pos += len(words) + 1
    return ranges


def part_of_target(doc: dict[str, Any], target: TextRange, offset: int, length: int, *, tab_id: str | None = None, tab_id_only: bool = False) -> TextRange:
    """The ``length`` characters from ``offset`` on in the text of ``target``. An empty part at the end of a line stands right behind its words."""
    doc_tab, _ = select_tab(doc, tab_id=tab_id, id_only=tab_id_only)
    body = doc_tab.get("body", {}).get("content", [])
    full_text, starts, ends, _, *char_facts = _build_char_index_map_with_links(body)
    pos = starts.index(target.start_index) + offset
    if length:
        return _text_range_at(body, pos, length, full_text, starts, ends, *char_facts, tab_id=target.tab_id)
    index = ends[pos - 1] if offset else target.start_index
    return TextRange(index, index, tab_id=target.tab_id, ends_in_link=True)


_SHOWN_MARK_RE = re.compile(r"^(?:- (?=\S)|(?:\d+\.|#{1,6}) (?=.*\S))")  # an item's own words can start with a space or a tab


def text_snippet(text: str, pos: int, length: int) -> str:
    """The match, between » and «, with some text on both sides of it, on one line."""
    end = pos + length
    marked = f"{text[max(0, pos - SNIPPET_CONTEXT_CHARS) : pos]}»{text[pos:end]}«{text[end : end + SNIPPET_CONTEXT_CHARS]}"
    return marked.replace("\n", " ⏎ ")


# [[TITLE]] is how read shows a link to the NN doc with that title. Words with a space at either end are a shell test.
SHORT_LINK_RE = re.compile(r"\[\[(?! )([^\[\]\n]+)(?<! )\]\]")


def short_links_as_words(text: str) -> str:
    """The text with each [[WORDS]] written as WORDS, which is what the doc itself holds."""
    return SHORT_LINK_RE.sub(r"\1", text)


def find_needle_positions(full_text: str, starts: list[int], needle: str, marks: Mapping[int, Collection[str]]) -> list[tuple[int, int]]:
    """Every match of ``needle`` as typed, or, if there is none, with each [[WORDS]] in it as WORDS; see ``_find_typed_needle_positions``."""
    hits = _find_typed_needle_positions(full_text, starts, needle, marks)
    words = short_links_as_words(needle)
    return hits if hits or words == needle else _find_typed_needle_positions(full_text, starts, words, marks)


def _find_typed_needle_positions(full_text: str, starts: list[int], needle: str, marks: Mapping[int, Collection[str]]) -> list[tuple[int, int]]:
    """Every match of ``needle`` in ``full_text`` as (start position, length), in document order, overlaps included.

    ``read`` shows a real list item as ``- item`` or ``3. item``, and a heading as ``## words``, although the doc text holds only ``item`` or
    ``words``. So each line of a needle that starts with such a mark matches two ways: a line that has the mark as text (an old typed list), or,
    with the mark dropped, the start of a real item or heading with that mark (so ``- foo`` never lands on the ``foo`` in ``kung foo``). Only when there is no such match does a mark
    in the middle of a line count, so prose such as ``well - foo`` never shadows a list item while ``- b`` in ``a - b`` is still found.
    """
    lines, marked = needle.split("\n"), {}
    fence = None
    for n, line in enumerate(lines):
        was_open, fence = fence, fence_after(line, fence)
        if was_open is None and fence is None and (mark := _SHOWN_MARK_RE.match(line)):
            marked[n] = mark[0]
    every_literal = [(pos, len(needle)) for pos in _all_positions(full_text, needle)]
    if not marked:
        return every_literal
    blocks = sorted(marks)

    def marks_in_front(pos: int) -> Collection[str]:
        """The marks of the block that starts between the character before this one and this one, whose own first words can be pending deletion."""
        block = bisect.bisect_right(blocks, starts[pos]) - 1
        return marks[blocks[block]] if block >= 0 and (pos == 0 or blocks[block] > starts[pos - 1]) else ()

    parts = [f"(?P<mark{n}>{re.escape(marked[n])})?{re.escape(line[len(marked[n]) :])}" if n in marked else re.escape(line) for n, line in enumerate(lines)]
    hits = []
    for match in re.finditer(f"(?=(?P<all>{chr(10).join(parts)}))", full_text):
        start, off, is_hit = match.start(), match.start(), True
        for n, line in enumerate(lines):
            is_typed = n not in marked or match[f"mark{n}"] is not None
            if n in marked:
                is_hit &= n > 0 or start == 0 or full_text[start - 1] == "\n" if is_typed else marked[n] in marks_in_front(off)
            off += len(line) + 1 - (0 if is_typed else len(marked[n]))
        if is_hit:
            hits.append((start, len(match["all"])))
    return hits or every_literal


def is_found_by_mark(find: str, found: str) -> bool:
    """Whether ``find`` starts with the mark that read shows in front of a list item or a heading, and ``found``, the doc's text for it, with its words."""
    line, words = find.split("\n")[0], found.split("\n")[0]
    mark = _SHOWN_MARK_RE.match(line)
    return bool(mark) and words in (line[mark.end() :], short_links_as_words(line)[mark.end() :])


def _all_positions(text: str, needle: str) -> list[int]:
    out, pos = [], text.find(needle)
    while pos != -1:
        out.append(pos)
        pos = text.find(needle, pos + 1)
    return out


def body_ends_in_link(
    doc: dict[str, Any],
    *,
    tab_id: str | None = None,
    tab_id_only: bool = False,
) -> bool:
    """Return True if the character immediately before the body's final newline has any link."""
    insert_idx, resolved_tab = body_end_index(doc, tab_id=tab_id, tab_id_only=tab_id_only)
    if insert_idx <= 1:
        return False
    doc_tab, _ = select_tab(doc, tab_id=resolved_tab, id_only=bool(resolved_tab))
    body_content = doc_tab.get("body", {}).get("content", [])
    _, _, ends, _, _, _, link_objs = _build_char_index_map_with_links(
        body_content,
        skip_suggested_deletions=True,
        skip_suggested_insertions=False,
    )
    for end_pos, link_obj in zip(ends, link_objs, strict=True):
        if end_pos == insert_idx:
            return link_obj is not None
    return False


def body_end_index(
    doc: dict[str, Any],
    *,
    tab_id: str | None = None,
    tab_id_only: bool = False,
) -> tuple[int, str | None]:
    """Return the insertion index just before the final trailing newline of a body."""
    doc_tab, resolved_tab_id = select_tab(doc, tab_id=tab_id, id_only=tab_id_only)
    content = doc_tab.get("body", {}).get("content", [])
    if not content:
        return 1, resolved_tab_id
    end_idx = int(content[-1].get("endIndex", 2))
    return max(1, end_idx - 1), resolved_tab_id


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
