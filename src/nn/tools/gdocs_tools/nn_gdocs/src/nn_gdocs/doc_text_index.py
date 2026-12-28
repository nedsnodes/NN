"""Exact UTF-16 index mapping over Google Docs v1 JSON structures.

Google Docs API indices are measured in UTF-16 code units (BMP chars = 1,
supplementary plane chars like emoji = 2). This module walks the document's
structural elements using Google's own ``startIndex`` values so range lookups
never drift across formatting runs, tables, or Unicode characters.
"""

from __future__ import annotations

import bisect
import copy
import itertools
import re
import sys
import unicodedata
from collections.abc import Callable, Collection, Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from nn_gdocs.nn_gdocs_errors import AmbiguousTextError, TargetNotFoundError

# Google Docs marks both edges of a code block with this private-use character. Reads leave it out, because a command
# copied with it fails, and the text index skips it but keeps every other character's own Google index.
CODE_BLOCK_EDGE = "\ue907"
SNIPPET_CONTEXT_CHARS = 60


@dataclass(frozen=True)
class TextRange:
    """A resolved UTF-16 range inside a Google Doc tab."""

    start_index: int
    end_index: int
    tab_id: str | None = None
    segment_end_index: int | None = None
    ends_on_protected_boundary: bool = False
    link: dict[str, Any] | None = None
    link_url: str | None = None
    link_addresses: frozenset[str | None] = frozenset()  # the addresses of its characters, None for text without one; line breaks can't have a link
    link_spans: tuple[tuple[int, int, str | None], ...] = ()  # each link in it: UTF-16 start and end in text, and the address, None for a heading
    ends_in_link: bool = False
    link_starts_before: bool = False  # the first character's link is also on the character before it
    link_goes_on: bool = False  # the last character's link is also on the character after it
    text: str = ""  # the doc's own characters there; a [[TITLE]] in the text to find may have matched TITLE

    def to_api_range(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "startIndex": self.start_index,
            "endIndex": self.end_index,
        }
        if self.tab_id:
            payload["tabId"] = self.tab_id
        return payload


def utf16_len(text: str) -> int:
    """Return the length of ``text`` in UTF-16 code units."""
    return len(text.encode("utf-16-le")) // 2


def select_tab(
    doc: dict[str, Any],
    tab_id: str | None = None,
    *,
    id_only: bool = False,
) -> tuple[dict[str, Any], str | None]:
    """Return ``(document_tab_dict, resolved_tab_id)`` from a ``documents.get`` response.

    Exact ``tabId`` matches are always resolved before ``title`` matches.
    When ``id_only=True`` (used for URL ``?tab=`` selectors), title fallback is
    disabled so a stale tab ID never routes edits to a surviving tab with the
    same title. Ambiguous titles raise ``ValueError``.
    """
    if tab_id is not None and not tab_id.strip():
        raise ValueError("Tab selector must not be empty.")
    tabs = doc.get("tabs")
    if tabs:
        flat_tabs = _flatten_tabs(tabs)
        if tab_id is not None:
            for tab in flat_tabs:
                props = tab.get("tabProperties", {})
                if props.get("tabId") == tab_id:
                    return tab["documentTab"], props.get("tabId")

            if not id_only:
                title_matches = [tab for tab in flat_tabs if tab.get("tabProperties", {}).get("title") == tab_id]
                if len(title_matches) == 1:
                    tab = title_matches[0]
                    return tab["documentTab"], tab.get("tabProperties", {}).get("tabId")
                if len(title_matches) > 1:
                    ids = [t.get("tabProperties", {}).get("tabId") for t in title_matches]
                    raise ValueError(f"Ambiguous tab title {tab_id!r}; matches multiple tab IDs: {', '.join(map(str, ids))}. Pass an explicit tab ID instead.")

            available = [f"{t.get('tabProperties', {}).get('tabId')} ({t.get('tabProperties', {}).get('title')})" for t in flat_tabs]
            raise TargetNotFoundError(f"Tab {tab_id!r} not found. Available tabs: {', '.join(available)}")
        first = flat_tabs[0]
        return first["documentTab"], first.get("tabProperties", {}).get("tabId")
    if tab_id is not None:
        raise TargetNotFoundError(f"Tab {tab_id!r} not found; document has no tabs.")
    return doc, None


def _flatten_tabs(tabs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for tab in tabs:
        result.append(tab)
        children = tab.get("childTabs") or []
        if children:
            result.extend(_flatten_tabs(children))
    return result


def _has_deletion_marker(obj: dict[str, Any]) -> bool:
    return bool(obj.get("suggestedDeletionIds"))


def _has_insertion_marker(obj: dict[str, Any]) -> bool:
    return bool(obj.get("suggestedInsertionIds"))


def _segment_end_of(content: list[dict[str, Any]]) -> int | None:
    if not content:
        return None
    end_idx = content[-1].get("endIndex")
    return int(end_idx) if end_idx is not None else None


def _iter_container_elements(
    content: list[dict[str, Any]],
    *,
    container_id: str,
    segment_end: int | None,
    skip_suggested_deletions: bool,
    skip_suggested_insertions: bool = False,
    skip_table_of_contents: bool = True,
) -> list[tuple[dict[str, Any], str, int | None, set[int]]]:
    """Yield ``(paragraph_element, container_id, segment_end, protected_end_indices)``.

    Protected end indices include the segment's final newline as well as the
    newline immediately preceding any table, tableOfContents, or sectionBreak
    (which Google Docs refuses to delete or use as an insertion point).
    """
    protected_ends: set[int] = set()
    if segment_end is not None:
        protected_ends.add(segment_end)
    for i in range(len(content) - 1):
        if "paragraph" in content[i] and any(k in content[i + 1] for k in ("table", "tableOfContents", "sectionBreak")):
            p_end = content[i].get("endIndex")
            if p_end is not None:
                protected_ends.add(int(p_end))

    out: list[tuple[dict[str, Any], str, int | None, set[int]]] = []
    for idx, structural in enumerate(content):
        if "paragraph" in structural:
            p = structural["paragraph"]
            if skip_suggested_deletions and _has_deletion_marker(p):
                continue
            if skip_suggested_insertions and _has_insertion_marker(p):
                continue
            for pe in p.get("elements", []):
                out.append((pe, container_id, segment_end, protected_ends))
        elif "table" in structural:
            table = structural["table"]
            if skip_suggested_deletions and _has_deletion_marker(table):
                continue
            if skip_suggested_insertions and _has_insertion_marker(table):
                continue
            for r_idx, row in enumerate(table.get("tableRows", [])):
                if skip_suggested_deletions and _has_deletion_marker(row):
                    continue
                if skip_suggested_insertions and _has_insertion_marker(row):
                    continue
                for c_idx, cell in enumerate(row.get("tableCells", [])):
                    if skip_suggested_deletions and _has_deletion_marker(cell):
                        continue
                    if skip_suggested_insertions and _has_insertion_marker(cell):
                        continue
                    cell_content = cell.get("content", [])
                    cell_container = f"{container_id}/t{idx}r{r_idx}c{c_idx}"
                    cell_end = _segment_end_of(cell_content)
                    out.extend(
                        _iter_container_elements(
                            cell_content,
                            container_id=cell_container,
                            segment_end=cell_end,
                            skip_suggested_deletions=skip_suggested_deletions,
                            skip_suggested_insertions=skip_suggested_insertions,
                            skip_table_of_contents=skip_table_of_contents,
                        )
                    )
        elif "tableOfContents" in structural:
            if skip_table_of_contents:
                continue
            toc = structural["tableOfContents"]
            if skip_suggested_deletions and _has_deletion_marker(toc):
                continue
            if skip_suggested_insertions and _has_insertion_marker(toc):
                continue
            toc_content = toc.get("content", [])
            out.extend(
                _iter_container_elements(
                    toc_content,
                    container_id=f"{container_id}/toc{idx}",
                    segment_end=_segment_end_of(toc_content),
                    skip_suggested_deletions=skip_suggested_deletions,
                    skip_suggested_insertions=skip_suggested_insertions,
                    skip_table_of_contents=skip_table_of_contents,
                )
            )
    return out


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
    return bool(find_needle_positions(text, starts, needle, shown_list_marks(body, doc_tab.get("lists") or {})))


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

    hits = find_needle_positions(full_text, starts, needle, shown_list_marks(body_content, doc_tab.get("lists") or {}))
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
            f"Text {needle!r} not found in document{tab_note}. Read the doc and give its words in the same letter case, without the marks that read "
            "adds, such as # before a heading or the brackets of a pending suggestion. Text that is suggested for deletion is never found, and a direct edit or edit-link doesn't find text that is only suggested. To comment there, quote text beside it; to change it, the suggestion must be settled first."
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


def styles_not_to_take(body: list[dict[str, Any]], old: TextRange, index: int) -> list[str]:
    """Which of bold and italic new text for ``old`` would take over at ``index``, although not all words of ``old`` have it.

    See ``styles_taken_at``.
    """
    words = _word_styles(body, old)
    return [name for name in styles_taken_at(body, index) if not all(style.get(name) for style in words)]


def has_code_font(body: list[dict[str, Any]], old: TextRange) -> bool:
    """Whether ``old`` has words, all of them in a monospaced font."""
    words = _word_styles(body, old)
    return bool(words) and all(_is_monospace_font((style.get("weightedFontFamily") or {}).get("fontFamily")) for style in words)


def has_words_in_code_font(body: list[dict[str, Any]], old: TextRange) -> bool:
    """Whether some words of ``old`` have a monospaced font."""
    return any(_is_monospace_font((style.get("weightedFontFamily") or {}).get("fontFamily")) for style in _word_styles(body, old))


def code_look_at(body: list[dict[str, Any]], index: int) -> dict[str, Any]:
    """The monospaced font, and the color, of the character at ``index``. Empty if its font isn't monospaced."""
    runs = (element for paragraph in _iter_paragraph_elements(body) for element in paragraph["paragraph"].get("elements") or [])
    run: dict[str, Any] = next((r for r in runs if r.get("startIndex", 0) <= index < r.get("endIndex", 0)), {})
    style = (run.get("textRun") or {}).get("textStyle") or {}
    is_code = _is_monospace_font((style.get("weightedFontFamily") or {}).get("fontFamily"))
    return {field: style[field] for field in ("foregroundColor", "weightedFontFamily") if field in style} if is_code else {}


def _word_styles(body: list[dict[str, Any]], old: TextRange) -> list[dict[str, Any]]:
    """The text style of each run of ``old`` that isn't only whitespace or pending deletion."""
    words: list[dict[str, Any]] = []
    for paragraph in _iter_paragraph_elements(body):
        for element in paragraph["paragraph"].get("elements") or []:
            run, start = element.get("textRun"), element.get("startIndex", 0)
            if not run:
                continue
            style = run.get("textStyle") or {}
            units = str(run.get("content") or "").encode("utf-16-le")
            inside = units[2 * max(old.start_index - start, 0) : 2 * max(old.end_index - start, 0)].decode("utf-16-le", "replace")
            if inside.strip() and not run.get("suggestedDeletionIds"):
                words.append(style)
    return words


def styles_taken_at(body: list[dict[str, Any]], index: int) -> list[str]:
    """Which of bold and italic new text at ``index`` takes on: those of the character before it, or at the start of a paragraph of the one after it."""
    for paragraph in _iter_paragraph_elements(body):
        first = paragraph.get("startIndex", 0)
        if not first <= index < paragraph.get("endIndex", 0):
            continue
        beside = index - 1 if index > first else index
        for element in paragraph["paragraph"].get("elements") or []:
            if element.get("textRun") and element.get("startIndex", 0) <= beside < element.get("endIndex", 0):
                return [name for name in ("bold", "italic") if (element["textRun"].get("textStyle") or {}).get(name)]
    return []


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


LIST_MARKER = "- "
_LIST_LINE_RE = re.compile(r"^- (?=\S)")
_SHOWN_MARK_RE = re.compile(r"^(?:- (?=\S)|\d+\. (?=.*\S))")  # an item's own words can start with a space or a tab


_HEADING_LINE_RE = re.compile(r"^(?P<marks>#{1,6})\s+(?P<title>.*\S)\s*$")


def fence_after(line: str, fence: str | None) -> str | None:
    """The code fence that is open after ``line``, given the one open before it (None: not in a fence)."""
    stripped = line.lstrip()
    mark = stripped[:3]
    if fence is None:
        # As in Markdown, a line that closes its own backticks, such as ```uv sync```, opens no fence.
        return mark if mark == "~~~" or (mark == "```" and "`" not in stripped.lstrip("`")) else None
    return None if mark == fence and not stripped.strip(f"{fence[0]} \t\r\n") else fence


def split_heading_marks(text: str, *, first_line: bool = True, last_line: bool = True, fence: str | None = None) -> tuple[str, dict[int, int]]:
    """Strip the ``#`` marks from each heading line outside code fences.

    Returns the text without those marks, and each heading's level by its 0-based line number. ``first_line`` and
    ``last_line`` say whether those lines will be whole paragraphs in the doc: one that shares its paragraph with other
    text stays as typed. ``fence`` is the code fence that is open where the text lands.
    """
    lines = text.split("\n")
    levels: dict[int, int] = {}
    for n, line in enumerate(lines):
        was_open, fence = fence, fence_after(line, fence)
        match = _HEADING_LINE_RE.match(line) if was_open is None and fence is None else None
        if match and (n > 0 or first_line) and (n < len(lines) - 1 or last_line):
            lines[n] = match["title"]
            levels[n] = len(match["marks"])
    return "\n".join(lines), levels


def split_list_markers(text: str, *, headings: Collection[int] = (), fence: str | None = None) -> tuple[str, frozenset[int]]:
    """Strip a line-start ``- `` list marker from each line outside code fences.

    Returns the text without those markers and the 0-based numbers of the lines that
    carried one. The write paths turn those lines into real bullets; a line inside a
    fence (``fence`` is the one open where the text lands), a bare ``-``, an indented ``  - `` (nesting) and the lines in ``headings`` stay literal text.
    """
    lines = text.split("\n")
    list_lines: set[int] = set()
    for n, line in enumerate(lines):
        if n in headings:
            continue
        was_open, fence = fence, fence_after(line, fence)
        if was_open is None and fence is None and _LIST_LINE_RE.match(line):
            lines[n] = line[len(LIST_MARKER) :]
            list_lines.add(n)
    return "\n".join(lines), frozenset(list_lines)


def _iter_paragraph_elements(content: list[dict[str, Any]]) -> Any:
    """Yield every paragraph structural element, tables' cells included."""
    for el in content:
        if "paragraph" in el:
            yield el
        elif "table" in el:
            for row in el["table"].get("tableRows", []):
                for cell in row.get("tableCells", []):
                    yield from _iter_paragraph_elements(cell.get("content", []))


def has_plain_numbers(bullet: dict[str, Any], lists_map: Mapping[str, Any]) -> bool:
    """Whether the top level of a list item's list has plain numbers, such as 3, whatever mark follows them."""
    levels = ((lists_map.get(str(bullet.get("listId") or "")) or {}).get("listProperties") or {}).get("nestingLevels") or [{}]
    return bool(levels[0].get("glyphType") == "DECIMAL")


def numbered_items(content: list[dict[str, Any]], lists_map: Mapping[str, Any]) -> dict[int, int]:
    """The number that the doc shows for each top-level item of a list with plain numbers, by the start index of its paragraph.

    Google counts all items of a list, wherever they stand, those with a pending suggestion included. So does a paragraph count that is only
    suggested to become an item, though it has no number here.
    """
    numbers: dict[int, int] = {}
    counts: dict[str, int] = {}
    for el in _iter_paragraph_elements(content):
        bullet = el["paragraph"].get("bullet")
        is_item = isinstance(bullet, dict)
        if not is_item:
            changes = (el["paragraph"].get("suggestedBulletChanges") or {}).values()
            bullet = next((new for change in changes if isinstance(new := change.get("bullet"), dict) and new.get("listId")), None)
        if bullet is None or int(bullet.get("nestingLevel") or 0) > 0 or not has_plain_numbers(bullet, lists_map):
            continue
        list_id = str(bullet["listId"])
        first = lists_map[list_id]["listProperties"]["nestingLevels"][0].get("startNumber")
        counts[list_id] = counts.get(list_id, (1 if first is None else int(first)) - 1) + 1
        if is_item and "startIndex" in el:
            numbers[int(el["startIndex"])] = counts[list_id]
    return numbers


def shown_list_marks(content: list[dict[str, Any]], lists_map: dict[str, Any]) -> dict[int, str]:
    """The mark that ``read`` puts before each list item, by the start index of its paragraph: ``- `` or the number that the doc shows, as in ``3. ``.

    Only top-level items outside tables have one, and of the numbered lists only those with plain numbers. A heading in a list reads as ``# text``.
    Every other block of the body has an empty mark.
    """
    numbers = numbered_items(content, lists_map)
    marks: dict[int, str] = {}
    for el in content:
        paragraph = el.get("paragraph") or {}
        start, bullet = el.get("startIndex"), paragraph.get("bullet")
        is_heading = (paragraph.get("paragraphStyle") or {}).get("namedStyleType") in _READ_HEADING_STYLES
        if start is None:
            continue
        marks[start] = ""
        if is_heading or not isinstance(bullet, dict) or int(bullet.get("nestingLevel") or 0) > 0:
            continue
        if start in numbers:
            marks[start] = f"{numbers[start]}. "
        elif not _is_numbered(bullet, lists_map):
            marks[start] = LIST_MARKER
    return marks


@dataclass(frozen=True)
class ParagraphPlace:
    """Where a body index sits in its paragraph."""

    at_start: bool = False
    at_text_end: bool = False
    bulleted: bool = False
    numbered: bool = False  # a list item with a number or letter
    nested: bool = False  # a list item below the top level
    list_level: tuple[str, int] | None = None  # the ID of a list item's list in the doc, and its level there
    below_nested: bool = False  # the paragraph above is such an item
    starts_list: bool = False  # a list item whose paragraph above isn't one, or is a heading
    paragraph_start: int = -1
    paragraph_end: int = -1  # just behind its line break
    named_style: str = ""  # of the paragraph, such as HEADING_2
    in_table: bool = False
    in_code_block: bool = False  # one of Google's own, not a typed fence
    takes_headings: bool = False  # a "# " line written here becomes a heading, unless a code fence is open
    fence: str | None = None  # the typed code fence that is open here
    below: ParagraphPlace | None = None  # at the end of a heading: the start of the paragraph right below it, if new lines can go in front of that

    @property
    def in_heading(self) -> bool:
        return self.named_style in _HEADING_STYLES

    @property
    def kind(self) -> str:
        """The paragraph's kind as paragraph_kind_set names it, or "" for any other, such as a title or a numbered item."""
        if self.bulleted:
            return "" if self.numbered or self.in_heading else "bullet"
        return {"NORMAL_TEXT": "normal_text", **{f"HEADING_{n}": f"h{n}" for n in range(1, 7)}}.get(self.named_style, "")


def paragraph_at(
    doc: dict[str, Any],
    index: int,
    *,
    tab_id: str | None = None,
    tab_id_only: bool = False,
) -> ParagraphPlace:
    """Say where ``index`` sits in its paragraph, and what kind of paragraph and doc that is."""
    doc_tab, _ = select_tab(doc, tab_id=tab_id, id_only=tab_id_only)
    body = doc_tab.get("body", {}).get("content", [])
    above_is_list_item = above_is_nested = False
    for block in body:
        for el in _iter_paragraph_elements([block]):
            bulleted = isinstance(el["paragraph"].get("bullet"), dict)
            level = int(el["paragraph"]["bullet"].get("nestingLevel") or 0) if bulleted else 0
            named_style = str((el["paragraph"].get("paragraphStyle") or {}).get("namedStyleType") or "")
            start, end = el.get("startIndex"), el.get("endIndex")
            if not (isinstance(start, int) and isinstance(end, int) and start <= index < end):
                above_is_list_item = bulleted and named_style not in _HEADING_STYLES
                above_is_nested = level > 0
                continue
            in_table = "table" in block
            blocks = _code_block_ranges(body)
            # A code block's closing edge can start the paragraph below the block; that paragraph's text starts after it.
            at_start = index == start or (index == start + 1 and any(last == start for _, last in blocks))
            below = None
            # A line break that is only suggested, or pending deletion, may go, and lines below it would then join the heading.
            line_break = (el["paragraph"].get("elements") or [{}])[-1].get("textRun") or {}
            is_pending = bool(line_break.get("suggestedInsertionIds") or line_break.get("suggestedDeletionIds"))
            if named_style in _HEADING_STYLES and index == end - 1 and not is_pending and not any(first == end for first, _ in blocks):
                below = paragraph_at(doc, end, tab_id=tab_id, tab_id_only=tab_id_only)
            return ParagraphPlace(
                at_start=at_start,
                at_text_end=index == end - 1,
                bulleted=bulleted,
                numbered=bulleted and _is_numbered(el["paragraph"]["bullet"], doc_tab.get("lists") or {}),
                nested=level > 0,
                list_level=(str(el["paragraph"]["bullet"].get("listId") or ""), level) if bulleted else None,
                below_nested=above_is_nested,
                starts_list=bulleted and not above_is_list_item,
                paragraph_start=start,
                paragraph_end=end,
                named_style=named_style,
                in_table=in_table,
                in_code_block=(in_code_block := any(first < index <= last for first, last in blocks)),
                takes_headings=not in_table and not _keeps_marks_as_typed(doc) and not in_code_block,
                fence=_open_fence_at(body, index),
                below=below if below and below.paragraph_start == end else None,  # a table or the doc's end can be there instead
            )
    return ParagraphPlace()


@dataclass(frozen=True)
class TextAround:
    """What new text lands in, for deciding whether a name in it is a doc's name or part of a path or of code."""

    before: str = ""  # the text on its left in the same paragraph
    after: str = ""
    fence: str | None = None  # the typed code fence that is open here
    is_code: bool = False  # in one of Google's own code blocks, or takes a monospaced font
    green_run: str | None = (
        None  # the text of the run whose font it takes, if that is in GREEN_TERM_STYLE and none of the run's text stays on its other side; empty in an empty paragraph
    )
    replaces_green_run: bool = False  # it takes the place of exactly that run, which has text
    drops_font: bool = False  # it would take a font from there that it must not have
    in_header: bool = False  # it starts in one of the doc's header lines
    is_whole_text: bool = False  # it is the whole text of the doc or tab, which may hold header lines of its own


@dataclass(frozen=True)
class _FontRun:
    """The text whose font new text takes. A green stretch counts as one, though bold on a part splits it into several runs."""

    text: str  # without what is pending deletion, unless all of it is, and without a line break at its end
    first: int  # where the stretch starts, pending deletions included
    start: int  # where its text starts
    end: int


def _font_run_at(elements: list[dict[str, Any]], font_run: dict[str, Any]) -> _FontRun:
    def is_green(run: dict[str, Any]) -> bool:
        return is_green_term_style((run.get("textRun") or {}).get("textStyle") or {})

    stretches = [list(runs) for green, runs in itertools.groupby(elements, is_green) if green]
    stretch = next((runs for runs in stretches if any(run is font_run for run in runs)), [font_run])
    kept = [run for run in stretch if not (run.get("textRun") or {}).get("suggestedDeletionIds")] or stretch
    texts = [str((run.get("textRun") or {}).get("content") or "") for run in kept]
    # The line break can be a run of its own, after a pending deletion that follows the last text.
    last, last_text = next(((run, text) for run, text in zip(reversed(kept), reversed(texts), strict=True) if text.rstrip("\n")), (kept[-1], ""))
    end = last.get("startIndex", 0) + utf16_len(last_text.rstrip("\n"))
    return _FontRun("".join(texts).rstrip("\n"), stretch[0].get("startIndex", 0), kept[0].get("startIndex", 0), end)


def text_around(body: list[dict[str, Any]], start: int, end: int) -> TextAround:
    """What a replacement for the text from ``start`` to ``end`` lands in; for an insertion the two are the same.

    The new text goes in at ``end``, before the old text is deleted, so it takes the font of the old text's last character.
    """
    paragraphs = [el for el in _iter_paragraph_elements(body) if isinstance(el.get("startIndex"), int)]
    first = next((el for el in paragraphs if el["startIndex"] <= start < el["endIndex"]), None)
    last = next((el for el in paragraphs if el["startIndex"] <= end < el["endIndex"]), None)
    if first is None or last is None:
        return TextAround()
    text, _, ends, *_ = build_char_index_map([first])
    before = "".join(ch for ch, char_end in zip(text, ends, strict=True) if char_end <= start)
    text, starts, *_ = build_char_index_map([last])
    after = "".join(ch for ch, char_start in zip(text, starts, strict=True) if char_start >= end).rstrip("\n")
    font_index = end - 1 if end > last["startIndex"] else end
    font_run: dict[str, Any] = next(
        (run for run in last["paragraph"].get("elements") or [] if run.get("startIndex", 0) <= font_index < run.get("endIndex", 0)), {}
    )
    run_style = (font_run.get("textRun") or {}).get("textStyle") or {}
    in_code_block = any(edge < index <= last_edge for edge, last_edge in _code_block_ranges(body) for index in (start, end))
    fence = _open_fence_at(body, start)
    run = _font_run_at(last["paragraph"].get("elements") or [], font_run)
    beside_run = end <= run.start or (end >= run.end and (start == end or start <= run.start))
    is_green = beside_run and not in_code_block and fence is None and is_green_term_style(run_style)
    return TextAround(
        before=before,
        after=after,
        fence=fence,
        is_code=in_code_block or _is_monospace_font((run_style.get("weightedFontFamily") or {}).get("fontFamily")),
        green_run=run.text if is_green else None,
        replaces_green_run=is_green and bool(run.text) and run.first <= start <= run.start and end >= max(run.end, start + 1),
        in_header=any(first is el for _, elements in find_header_lines(body) for el in elements),
        is_whole_text=not any(
            str((run.get("textRun") or {}).get("content") or "").strip() for el in paragraphs for run in el["paragraph"].get("elements") or []
        ),
    )


def _keeps_marks_as_typed(doc: dict[str, Any]) -> bool:
    """Whether the doc's title marks it as a possible plain-text master, whose text is a file's exact source."""
    return str(doc.get("title") or "").strip().endswith(("__prompt", "__instructions"))


def _paragraph_text(element: dict[str, Any]) -> str:
    return "".join(str((run.get("textRun") or {}).get("content") or "") for run in (element.get("paragraph") or {}).get("elements") or [])


def _code_block_ranges(body: list[dict[str, Any]]) -> list[tuple[int, int]]:
    """The indices of each of Google's own code blocks' two edge characters, which pair up in order.

    The closing one may start the paragraph that follows the block, so only its own index says where the block ends.
    """
    edges = [
        int(run["startIndex"]) + utf16_len(content[:pos])
        for el in body
        for run in (el.get("paragraph") or {}).get("elements") or []
        for content in [str((run.get("textRun") or {}).get("content") or "")]
        for pos in _all_positions(content, CODE_BLOCK_EDGE)
    ]
    return list(zip(edges[::2], edges[1::2], strict=False))


def _open_fence_at(body: list[dict[str, Any]], index: int) -> str | None:
    """The typed code fence that is open at ``index``, if any; the text before ``index`` in its own paragraph counts.

    Fence marks inside Google's own code blocks are that block's text.
    """
    fence: str | None = None
    blocks = _code_block_ranges(body)
    for el in body:
        start = el.get("startIndex", 0)
        if "paragraph" not in el or start >= index or any(first <= start < last for first, last in blocks):
            continue
        if el["endIndex"] <= index or index - start >= len("```"):
            fence = fence_after(_paragraph_text(el).replace(CODE_BLOCK_EDGE, ""), fence)
    return fence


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


def find_needle_positions(full_text: str, starts: list[int], needle: str, marks: Mapping[int, str]) -> list[tuple[int, int]]:
    """Every match of ``needle`` as typed, or, if there is none, with each [[WORDS]] in it as WORDS; see ``_find_typed_needle_positions``."""
    hits = _find_typed_needle_positions(full_text, starts, needle, marks)
    words = short_links_as_words(needle)
    return hits if hits or words == needle else _find_typed_needle_positions(full_text, starts, words, marks)


def _find_typed_needle_positions(full_text: str, starts: list[int], needle: str, marks: Mapping[int, str]) -> list[tuple[int, int]]:
    """Every match of ``needle`` in ``full_text`` as (start position, length), in document order, overlaps included.

    ``read`` shows a real list item as ``- item`` or ``3. item`` although the doc text holds only ``item``. So each line of a needle that
    starts with such a mark matches two ways: a line that has the mark as text (an old typed list), or, with the mark dropped, the start of a
    real item with that mark (so ``- foo`` never lands on the ``foo`` in ``kung foo``). Only when there is no such match does a mark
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

    def mark_in_front(pos: int) -> str:
        """The mark of the block that starts between the character before this one and this one, whose own first words can be pending deletion."""
        block = bisect.bisect_right(blocks, starts[pos]) - 1
        return marks[blocks[block]] if block >= 0 and (pos == 0 or blocks[block] > starts[pos - 1]) else ""

    parts = [f"(?P<mark{n}>{re.escape(marked[n])})?{re.escape(line[len(marked[n]) :])}" if n in marked else re.escape(line) for n, line in enumerate(lines)]
    hits = []
    for match in re.finditer(f"(?=(?P<all>{chr(10).join(parts)}))", full_text):
        start, off, is_hit = match.start(), match.start(), True
        for n, line in enumerate(lines):
            is_typed = n not in marked or match[f"mark{n}"] is not None
            if n in marked:
                is_hit &= n > 0 or start == 0 or full_text[start - 1] == "\n" if is_typed else mark_in_front(off) == marked[n]
            off += len(line) + 1 - (0 if is_typed else len(marked[n]))
        if is_hit:
            hits.append((start, len(match["all"])))
    return hits or every_literal


def is_item_with_mark(find: str, found: str) -> bool:
    """Whether ``find`` starts with the mark that read shows in front of a list item, and ``found``, the doc's text for it, with that item's words."""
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


# Says whether read may show the link with these words and this address as [[WORDS]].
IsShortLink = Callable[[str, str], bool]


def _no_short_link(_words: str, _url: str) -> bool:
    return False


def _render_paragraph_runs(
    elements: list[dict[str, Any]],
    links: list[dict[str, str]],
    suggestions: list[dict[str, Any]],
    *,
    inherited_deletion_ids: list[str] | None = None,
    is_short_link: IsShortLink = _no_short_link,
) -> str:
    def show_link(words: str, url: str) -> str:
        return f"[[{words}]]" if is_short_link(words, url) else f"[{words}]({url})"

    parts: list[str] = []
    for pe in elements:
        tr = pe.get("textRun") or chips_as_text(pe, as_marks=True).get("textRun")
        if not tr:
            continue
        txt = tr.get("content", "").replace(CODE_BLOCK_EDGE, "")
        if not txt:
            continue
        ins_ids = tr.get("suggestedInsertionIds") or []
        del_ids = tr.get("suggestedDeletionIds") or inherited_deletion_ids or []
        link_url = tr.get("textStyle", {}).get("link", {}).get("url")
        suggested_link_suggested = False
        suggested_link_obj: dict[str, Any] | None = None
        suggested_link_url: str | None = None
        suggested_link_ids: list[str] = []
        if isinstance(tr.get("suggestedTextStyleChanges"), dict):
            # Prefer style changes belonging to this run's own suggested insertion IDs first.
            ordered_items = sorted(
                tr["suggestedTextStyleChanges"].items(),
                key=lambda kv: (0 if kv[0] in ins_ids else 1, kv[0]),
            )
            for sid, change in ordered_items:
                if not isinstance(change, dict):
                    continue
                if change.get("textStyleSuggestionState", {}).get("linkSuggested"):
                    if not suggested_link_suggested:
                        suggested_link_suggested = True
                        raw_s_link = change.get("textStyle", {}).get("link")
                        if isinstance(raw_s_link, dict) and raw_s_link:
                            suggested_link_obj = dict(raw_s_link)
                            s_url = raw_s_link.get("url")
                            suggested_link_url = str(s_url) if s_url else None
                    suggested_link_ids.append(str(sid))
        effective_link_url = suggested_link_url if suggested_link_suggested else link_url
        if effective_link_url and txt.strip() and (del_ids or not is_short_link(txt.removesuffix("\n"), effective_link_url)):
            links.append({"text": txt.strip(), "url": effective_link_url})
        if ins_ids:
            suggestions.append({"type": "insertion", "ids": ins_ids, "text": txt, "start": pe.get("startIndex")})
        if del_ids:
            suggestions.append({"type": "deletion", "ids": del_ids, "text": txt, "start": pe.get("startIndex")})
        if suggested_link_ids and not ins_ids and not del_ids:
            suggestions.append(
                {
                    "type": "style",
                    "ids": suggested_link_ids,
                    "text": txt,
                    "url": suggested_link_url,
                    "start": pe.get("startIndex"),
                }
            )

        has_nl = txt.endswith("\n")
        body = txt[:-1] if has_nl else txt
        nl = "\n" if has_nl else ""

        if del_ids and body:
            parts.append(f"[-SUGGESTED_DEL:{body}]{nl}")
        elif ins_ids and body:
            rendered = show_link(body, effective_link_url) if (effective_link_url and body.strip()) else body
            parts.append(f"[+SUGGESTED_INS:{rendered}]{nl}")
        elif suggested_link_suggested and suggested_link_url and body.strip():
            parts.append(f"[+SUGGESTED_LINK:{show_link(body, suggested_link_url)}]{nl}")
        elif suggested_link_suggested and suggested_link_obj and body.strip():
            parts.append(f"[+SUGGESTED_LINK:{body}]{nl}")
        elif suggested_link_suggested and not suggested_link_obj and body.strip():
            parts.append(f"[-SUGGESTED_LINK:{body}]{nl}")
        elif link_url and body.strip():
            parts.append(f"{show_link(body, link_url)}{nl}")
        else:
            parts.append(txt)
    return "".join(parts).rstrip("\n")


def _render_structural_content(
    content: list[dict[str, Any]],
    links: list[dict[str, str]],
    suggestions: list[dict[str, Any]],
    *,
    inline: bool = False,
    inherited_deletion_ids: list[str] | None = None,
    marks: Mapping[int, str] | None = None,
    is_short_link: IsShortLink = _no_short_link,
) -> list[str]:
    """Recursively render paragraphs and tables (including nested tables inside cells).

    ``marks`` has the list items that read with a mark in front, from shown_list_marks for the whole body. Nested items read as plain text.
    """
    lines: list[str] = []
    for structural in content:
        if "paragraph" in structural:
            p = structural["paragraph"]
            p_del_ids = p.get("suggestedDeletionIds") or inherited_deletion_ids
            prefix = ""
            if not inline:
                style = p.get("paragraphStyle", {}).get("namedStyleType", "NORMAL_TEXT")
                prefix = {
                    "TITLE": "# ",
                    "HEADING_1": "# ",
                    "HEADING_2": "## ",
                    "HEADING_3": "### ",
                    "HEADING_4": "#### ",
                    "HEADING_5": "##### ",
                    "HEADING_6": "###### ",
                }.get(style, "")
            rendered = _render_paragraph_runs(p.get("elements", []), links, suggestions, inherited_deletion_ids=p_del_ids, is_short_link=is_short_link)
            if not inline and not prefix and rendered and (mark := (marks or {}).get(structural.get("startIndex", -1))):
                prefix = mark
                rendered = rendered.removeprefix(LIST_MARKER) if mark == LIST_MARKER else rendered
            if inline:
                if rendered:
                    lines.append(rendered)
            else:
                lines.append(f"{prefix}{rendered}" if rendered else "")
        elif "table" in structural:
            table = structural["table"]
            t_del_ids = table.get("suggestedDeletionIds") or inherited_deletion_ids
            rows = table.get("tableRows", [])
            for r_idx, row in enumerate(rows):
                r_del_ids = row.get("suggestedDeletionIds") or t_del_ids
                cells_txt: list[str] = []
                for cell in row.get("tableCells", []):
                    c_del_ids = cell.get("suggestedDeletionIds") or r_del_ids
                    cell_parts = _render_structural_content(
                        cell.get("content", []),
                        links,
                        suggestions,
                        inline=True,
                        inherited_deletion_ids=c_del_ids,
                        is_short_link=is_short_link,
                    )
                    cells_txt.append(" ".join(cell_parts).strip().replace("\n", " ").replace("|", r"\|"))
                if inline:
                    lines.append(" | ".join(cells_txt))
                else:
                    lines.append("| " + " | ".join(cells_txt) + " |")
                    if r_idx == 0:
                        lines.append("| " + " | ".join("---" for _ in cells_txt) + " |")
        elif "tableOfContents" in structural:
            toc = structural["tableOfContents"]
            toc_del_ids = toc.get("suggestedDeletionIds") or inherited_deletion_ids
            lines.extend(
                _render_structural_content(
                    toc.get("content", []),
                    links,
                    suggestions,
                    inline=inline,
                    inherited_deletion_ids=toc_del_ids,
                    is_short_link=is_short_link,
                )
            )
    return lines


# Each kind of smart chip whose words Google gives: its key in a paragraph's element, the key of its properties, and those that hold words, best first.
CHIP_WORDS = {
    "richLink": ("richLinkProperties", ("title", "uri")),
    "person": ("personProperties", ("name", "email")),
    "dateElement": ("dateElementProperties", ("displayText",)),
    "dropdown": ("dropdownProperties", ("displayValue",)),
}


def _chip(element: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """The smart chip in this element of a paragraph, and the words that it shows; both empty if there is none."""
    for kind, (properties, names) in CHIP_WORDS.items():
        if chip := element.get(kind):
            shown = chip.get(properties) or {}
            return chip, next((str(shown[name]) for name in names if shown.get(name)), "")
    return {}, ""


_CHIP_MARK = "<chip: "


def chip_mark(element: dict[str, Any]) -> str:
    """The smart chip in this element of a paragraph as read shows it, or "" if there is none, or Google gives no words for it."""
    words = " ".join(_chip(element)[1].split())
    return f"{_CHIP_MARK}{words}>" if words else ""


def chips_as_text(node: Any, *, as_marks: bool = False) -> Any:
    """This part of a doc with each smart chip replaced by a run of its words, linked if it is a link chip; or, as_marks, by what read shows for it."""
    if isinstance(node, list):
        return [chips_as_text(item, as_marks=as_marks) for item in node]
    if not isinstance(node, dict):
        return node
    chip, words = _chip(node)
    if not words:
        return {key: chips_as_text(value, as_marks=as_marks) for key, value in node.items()}
    uri = None if as_marks else (chip.get("richLinkProperties") or {}).get("uri")
    words = chip_mark(node) if as_marks else words
    run = {"content": words, "textStyle": {"link": {"url": uri}} if uri else {}}
    run |= {key: chip[key] for key in ("suggestedInsertionIds", "suggestedDeletionIds") if key in chip}
    return {"startIndex": node.get("startIndex", 0), "endIndex": node.get("endIndex", 0), "textRun": run}


def render_table_cell(cell: dict[str, Any], *, is_short_link: IsShortLink = _no_short_link) -> str:
    """The cell's text, with a chip's words and with the marks that read shows, such as links, so that it can be typed into a new cell.

    Pending suggestions of a link or a format are left out, as if they were rejected.
    """

    def without_suggestions(node: Any) -> Any:
        if isinstance(node, list):
            return [without_suggestions(item) for item in node]
        return {k: without_suggestions(v) for k, v in node.items() if not k.startswith("suggested")} if isinstance(node, dict) else node

    content = without_suggestions(chips_as_text(cell.get("content") or []))
    # One by one, because rendered together the empty lines are left out.
    return "\n".join("\n".join(_render_structural_content([part], [], [], inline=True, is_short_link=is_short_link)) for part in content)


def not_in_rendered_cell(cell: dict[str, Any]) -> str | None:
    """What the cell holds that render_table_cell can't show, such as a picture; None if it shows everything."""
    for part in cell.get("content") or []:
        if "paragraph" not in part:
            return "a table" if "table" in part else "something that isn't text"
        if part["paragraph"].get("positionedObjectIds"):
            return "a picture"
        for element in part["paragraph"].get("elements") or []:
            if "inlineObjectElement" in element:
                return "a picture"
            if "textRun" not in element and not _chip(element)[1]:
                return "something that isn't text"
            link = ((element.get("textRun") or {}).get("textStyle") or {}).get("link")
            if link and not link.get("url"):
                return "a link to a heading, a bookmark or a tab"
    return None


def _first_horizontal_rule_index(body_content: list[dict[str, Any]]) -> int | None:
    """Return index of the first top-level paragraph containing a ``horizontalRule`` element."""
    for idx, structural in enumerate(body_content):
        para = structural.get("paragraph")
        if not isinstance(para, dict):
            continue
        if any("horizontalRule" in pe for pe in para.get("elements", [])):
            return idx
    return None


# naming__AA spells the tag #last_edit; the old spelling, #last-edit, still matches. The value is a UTC time to the minute;
# headers not stamped since times came in have a plain date.
_HEADER_LAST_EDIT_RE = re.compile(
    r"(?:^|[\n·|])[ \t]*(?P<tag>#last[-_]edit:)[ \t]*(?P<value>\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}Z)?|pending)(?![A-Za-z0-9_+:-]|[ \t]+\d)"
)
_MAX_HEADER_PARAGRAPHS = 5


def _extract_header_elements(body_content: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return structural elements forming the doc's top metadata header block.

    Fails closed: a tab has a stampable header block ONLY when it contains a
    ``horizontalRule`` within the first ``_MAX_HEADER_PARAGRAPHS`` non-empty
    top-level paragraphs, with no live heading (``HEADING_*``), table,
    tableOfContents, or mid-doc sectionBreak before that rule. When no
    qualifying rule exists, returns ``[]`` so body mentions of ``#last-edit:``
    can never be stamped.
    """
    hr_idx = _first_horizontal_rule_index(body_content)
    if hr_idx is None:
        return []

    header: list[dict[str, Any]] = []
    non_empty_paras = 0
    for el in body_content[:hr_idx]:
        if "sectionBreak" in el:
            if not header:
                continue
            return []
        if "table" in el or "tableOfContents" in el:
            return []
        para = el.get("paragraph")
        if not isinstance(para, dict):
            return []
        live_text = "".join(
            pe.get("textRun", {}).get("content", "")
            for pe in para.get("elements", [])
            if isinstance(pe.get("textRun"), dict) and not pe["textRun"].get("suggestedDeletionIds") and not pe["textRun"].get("suggestedInsertionIds")
        ).strip()
        style = (para.get("paragraphStyle") or {}).get("namedStyleType", "")
        if live_text and style.startswith("HEADING_"):
            return []
        if live_text:
            non_empty_paras += 1
            if non_empty_paras > _MAX_HEADER_PARAGRAPHS:
                return []
        header.append(el)
    return header


_HEADER_LINE_START_RE = re.compile(r"^(?:Parent|Index|Owner):")
_HEADER_TAG_RE = re.compile(r"(?<![\w-])#[a-z]")
_FIELD_LINE_RE = re.compile(r"^(?:Parent|Index|Owner|Exports To|Status|Related|Read to use|Read to change):", re.IGNORECASE)
# The tags (NN_glossary) that a header line without a field may consist of. A line with any other word is ordinary text.
_DOC_TAGS = (
    "#raw",
    "#raw_notes",
    "#placeholder",
    "#aspirational",
    "#live",
    "#archived",
    "#reviewed",
    "#edit",
    "#suggest",
    "#stable",
    "#unstable",
    "#one_shot",
    "#dynamic",
    "#zero_context",
    "#minimal_context",
    "#normal_context",
    "#self_readable",
    "#writers_own_notes",
)
_DATED_TAG = r"#last[-_][a-z_-]+:[ \t]*(?:pending|\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}Z)?)"
_TAG_IN_LINE = rf"(?:(?:{'|'.join(_DOC_TAGS).replace('_', '[-_]')})(?![\w-])|{_DATED_TAG}(?![\w:-]))"
_TAG_LINE_RE = re.compile(rf"^{_TAG_IN_LINE}(?:[\s·|,]+{_TAG_IN_LINE})*[\s·|,]*$")

_TAG_OF_ANY_NAME = rf"(?:{_DATED_TAG}|#[a-z][\w-]*)(?![\w:-])"
_LINE_OF_TAGS_OF_ANY_NAME_RE = re.compile(rf"^{_TAG_OF_ANY_NAME}(?:[\s·|,]+{_TAG_OF_ANY_NAME})*[\s·|,]*$")


def is_tag_line(text: str) -> bool:
    """Whether every word of a line is one of a doc's tags, as in "#live · #suggest": the header of a doc without a parent."""
    return _TAG_LINE_RE.match(text) is not None


def is_field_line(text: str) -> bool:
    """Whether a line belongs to the header when it stands directly below a header line."""
    return _FIELD_LINE_RE.match(text) is not None or is_tag_line(text)


def is_tagged_start_line(text: str) -> bool:
    """Whether a line can start a header by itself: only tags, or a "Parent:", "Index:" or "Owner:" line with a #tag."""
    return is_tag_line(text) or (_HEADER_LINE_START_RE.match(text) is not None and _HEADER_TAG_RE.search(text) is not None)


def _header_line_without_rule(body_content: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return ``[paragraph]`` for a ruleless doc's metadata line, or ``[]`` when it has none.

    The line is the first of the first ``_MAX_HEADER_PARAGRAPHS`` non-empty top-level
    paragraphs whose accepted text starts with ``Parent:``, ``Index:`` or ``Owner:`` and carries a
    ``#tag``, or else the first of only tags, in a doc with no horizontal rule in its first paragraphs (a doc with one has
    a header rule, and the rule-based check governs). A table or table of contents before
    the line ends the search. Body prose that
    mentions a tag never matches, because it has other words and doesn't start that way.
    """
    if _has_rule_near_top(body_content):
        # The doc has a header rule; the rule-based check governs, and it failed closed.
        return []
    tag_line: list[dict[str, Any]] = []
    non_empty = 0
    for el in body_content:
        if "sectionBreak" in el:
            continue
        if "paragraph" not in el:
            return tag_line
        text, *_ = _build_char_index_map_with_links([el], skip_suggested_deletions=False, skip_suggested_insertions=True)
        text = text.strip()
        if not text:
            continue
        non_empty += 1
        if non_empty > _MAX_HEADER_PARAGRAPHS:
            return tag_line
        if _HEADER_LINE_START_RE.match(text) and _HEADER_TAG_RE.search(text):
            return [el]
        if not tag_line and is_tag_line(text):
            tag_line = [el]
    return tag_line


ChangeMode = Literal["auto", "edit", "suggest"]
_SUGGEST_TAG_RE = re.compile(r"(?<![\w-])#suggest(?![\w-])")
# Ends the mode_reason when the doc's tag chose suggestions, also when none was made, as in a dry run. Google can join a new
# suggestion, or a part of it, to the one beside it, which may be another agent's.
CHECK_FOR_PAC = (
    "If a change in this call is PAC (NN_glossary), such as a new name or a link, and the doc isn't AGENTS, make it with --mode edit instead. If this "
    "call has suggested it, first withdraw all the suggestions it made for it with delete-suggestion, but if any of them also holds other changes, "
    "leave them all as they are."
)


def resolve_write_mode(raw: dict[str, Any], mode: ChangeMode, tab_id: str | None, tab_id_only: bool) -> tuple[str, str]:
    """Pick EDIT or SUGGEST: an explicit mode wins; "auto" reads the doc's header line for #suggest (else #edit)."""
    if mode == "edit":
        return "EDIT", "mode=edit was passed"
    if mode == "suggest":
        return "SUGGEST", "mode=suggest was passed"
    doc_tab, _ = select_tab(raw, tab_id=tab_id, id_only=tab_id_only)
    text = _tab_header_text(doc_tab)
    if tab_id is not None and not _SUGGEST_TAG_RE.search(text):
        text = _tab_header_text(select_tab(raw)[0])  # the first tab's tag covers the whole doc
    if _SUGGEST_TAG_RE.search(text):
        return "SUGGEST", f"the doc's header carries #suggest. {CHECK_FOR_PAC}"
    return "EDIT", "the doc's header has no #suggest tag, so #edit (the default) applies"


def heading_hides_suggest_tag(raw: dict[str, Any], index: int, *, tab_id: str | None = None, tab_id_only: bool = False) -> bool:
    """Whether a heading written at ``index`` would stop the doc's #suggest tag from counting.

    That is so anywhere above the horizontal rule of a header whose tag counts only because it stands above that rule.
    """

    def is_suggest(doc: dict[str, Any]) -> bool:
        return resolve_write_mode(doc, "auto", tab_id, tab_id_only)[0] == "SUGGEST"

    body = select_tab(raw, tab_id=tab_id, id_only=tab_id_only)[0].get("body", {}).get("content", [])
    rule = _first_horizontal_rule_index(body)
    if rule is None or index > body[rule].get("startIndex", 0) or not is_suggest(raw):
        return False
    changed = copy.deepcopy(raw)
    for el in select_tab(changed, tab_id=tab_id, id_only=tab_id_only)[0]["body"]["content"][:rule]:
        if "paragraph" in el:
            el["paragraph"]["paragraphStyle"] = {**el["paragraph"].get("paragraphStyle", {}), "namedStyleType": "HEADING_1"}
    return not is_suggest(changed)


def _tab_header_text(doc_tab: dict[str, Any]) -> str:
    """Return the accepted text of a tab's header, where its #edit or #suggest tag counts."""
    body = doc_tab.get("body", {}).get("content", [])
    # The header is the block above a horizontal rule near the top (without one, the first tagged header paragraph), and the
    # header lines: a "Parent:", "Index:" or "Owner:" line, or one of only tags, among the first few paragraphs, with the field
    # and tag lines directly below it.
    # Body prose never counts, even near the top, since it may mention #suggest (as an instructions doc's rules or a handoff
    # doc's notes do). Accepted text only, so a pending suggestion can neither add nor hide the tag.
    block, *_ = _build_char_index_map_with_links(header_block_elements(body), skip_suggested_deletions=False, skip_suggested_insertions=True)
    return f"{block}\n{_header_lines_text(body)}\n{_tagged_start_lines(body)}"


def _header_lines_text(body: list[dict[str, Any]]) -> str:
    """Return the accepted text of the header lines, or "" when there are none."""
    return "\n".join(text for text, _ in find_header_lines(body))


def _tagged_start_lines(body: list[dict[str, Any]]) -> str:
    """Return the first "Parent:", "Index:" or "Owner:" line that itself has a #tag, and the lines of only tags above it, all among the first few lines.

    Here a tag may have any name, so that a new or misspelled one beside #suggest can't make agents edit the doc directly.
    They count for the tag even below a line that ``find_header_lines`` doesn't know, such as "Builds:" or a title. A rule or a
    table below any earlier header line ends the search.
    """
    found: list[str] = []
    started = False
    non_empty = 0
    for text, _ in _accepted_lines(body):
        if text is None:
            if started:
                break
            continue
        non_empty += 1
        if non_empty > _MAX_HEADER_PARAGRAPHS:
            break
        if is_tagged_start_line(text) or _LINE_OF_TAGS_OF_ANY_NAME_RE.match(text):
            found.append(text)
        if _HEADER_LINE_START_RE.match(text) and found and found[-1] == text:
            break
        started = started or _HEADER_LINE_START_RE.match(text) is not None or is_tag_line(text)
    return "\n".join(found)


def find_header_lines(body: list[dict[str, Any]]) -> list[tuple[str, list[dict[str, Any]]]]:
    """Return the header lines, each as its accepted text and the paragraphs that hold it, or [] when there are none.

    They start with a "Parent:", "Index:" or "Owner:" line, or with a line of only tags, and go on through the field and tag
    lines directly below it. When several groups of lines fit, the first with both a "Parent:", "Index:" or "Owner:" line and a
    #tag is the header, else the first group: a line of only tags further down may be the tag of a part of the doc.
    Only the first few lines with accepted text are searched for the start, so pending insertions above it can't hide it.
    Any other text ends the header, and so does a horizontal rule, below which only a doc without a header line above it can
    have its header.
    """
    first: list[tuple[str, list[dict[str, Any]]]] = []
    lines: list[tuple[str, list[dict[str, Any]]]] = []
    non_empty = 0

    def has_field() -> bool:
        return any(_HEADER_LINE_START_RE.match(text) for text, _ in lines)

    def is_whole() -> bool:
        return has_field() and any(_HEADER_TAG_RE.search(text) for text, _ in lines)

    for text, elements in _accepted_lines(body):
        if text is not None:
            non_empty += 1
            if lines and is_field_line(text):
                lines.append((text, elements))
                continue
        if is_whole() or (text is None and (first or lines)) or non_empty > _MAX_HEADER_PARAGRAPHS:
            break
        first = first or lines
        lines = [(text, elements)] if text is not None and (_HEADER_LINE_START_RE.match(text) or is_tag_line(text)) else []
    return lines if is_whole() else first or lines


def _accepted_lines(body: list[dict[str, Any]]) -> Iterator[tuple[str | None, list[dict[str, Any]]]]:
    """Yield each non-empty line of accepted text with the paragraphs that hold it, and None for anything else, such as a rule or a table.

    A line break, a rule or a table that is only a pending insertion ends no line, so a pending suggestion can't hide a tag. A paragraph
    whose text is all pending holds nothing of a line.
    """
    text = ""
    held: list[dict[str, Any]] = []
    for el in body:
        if any(isinstance(el.get(kind), dict) and el[kind].get("suggestedInsertionIds") for kind in ("table", "tableOfContents", "sectionBreak")):
            continue
        parts = (el.get("paragraph") or {}).get("elements") or []
        rule = next((i for i, pe in enumerate(parts) if "horizontalRule" in pe and not pe["horizontalRule"].get("suggestedInsertionIds")), None)
        if "paragraph" in el:
            before_rule = {**el, "paragraph": {**el["paragraph"], "elements": parts[:rule]}}
            part = _build_char_index_map_with_links([before_rule], skip_suggested_deletions=False, skip_suggested_insertions=True)[0]
            text += part
            if part.strip():
                held.append(el)
            last_run = (parts[-1].get("textRun") if parts else None) or {}
            if rule is None and last_run.get("suggestedInsertionIds") and str(last_run.get("content") or "").endswith("\n"):
                continue
        if text.strip():
            yield text.strip(), held
        text, held = "", []
        if rule is not None or "paragraph" not in el:
            yield None, [el]
    if text.strip():
        yield text.strip(), held


def _has_rule_near_top(body_content: list[dict[str, Any]]) -> bool:
    """Return whether a horizontal rule comes within the first ``_MAX_HEADER_PARAGRAPHS`` + 1 non-empty paragraphs."""
    non_empty = 0
    for el in body_content:
        para = el.get("paragraph")
        if not isinstance(para, dict):
            continue
        elements = para.get("elements", [])
        if any("horizontalRule" in pe for pe in elements):
            return True
        if "".join(pe.get("textRun", {}).get("content", "") for pe in elements).strip():
            non_empty += 1
            if non_empty > _MAX_HEADER_PARAGRAPHS:
                return False
    return False


def header_block_elements(body_content: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return the doc's header: the block before its header rule, else its ruleless metadata line."""
    return _extract_header_elements(body_content) or _header_line_without_rule(body_content)


def find_header_last_edit_range(
    doc: dict[str, Any],
    *,
    tab_id: str | None = None,
    tab_id_only: bool = False,
) -> tuple[TextRange, str] | None:
    """Locate the ``#last_edit: <YYYY-MM-DDTHH:MMZ|YYYY-MM-DD|pending>`` (or ``#last-edit:``) value span in the tab's header block.

    Returns ``(value_text_range, current_value)`` when a live, contiguous header
    ``#last-edit`` metadata field is present in the header (the block before the
    first horizontal rule, or a ruleless doc's ``Parent:``/``Index:``/``Owner:`` line), or
    ``None`` when the header has no such field, the doc has no qualifying header,
    or the field sits inside a pending suggestion.
    """
    doc_tab, resolved_tab_id = select_tab(doc, tab_id=tab_id, id_only=tab_id_only)
    body_content = doc_tab.get("body", {}).get("content", [])
    header_content = header_block_elements(body_content)
    if not header_content:
        return None

    # Fast-path: skip UTF-16 index mapping when the header block doesn't mention #last-edit.
    raw_header = "".join(
        pe.get("textRun", {}).get("content", "")
        for el in header_content
        if isinstance(el.get("paragraph"), dict)
        for pe in el["paragraph"].get("elements", [])
        if isinstance(pe.get("textRun"), dict)
    )
    if "#last-edit:" not in raw_header and "#last_edit:" not in raw_header:
        return None

    true_body_end = _segment_end_of(body_content)
    text, starts, ends, containers, _seg_ends, protected_flags, link_objs = _build_char_index_map_with_links(
        header_content,
        skip_suggested_deletions=True,
        skip_suggested_insertions=True,
    )

    for match in _HEADER_LAST_EDIT_RE.finditer(text):
        tag_start = match.start("tag")
        full_len = match.end() - tag_start
        val_start = match.start("value")
        val_end = match.end("value")
        if not _is_contiguous_span(tag_start, full_len, starts, ends, containers):
            continue
        if protected_flags[val_end - 1]:
            continue
        span_links = link_objs[val_start:val_end]
        first_link = span_links[0] if span_links else None
        uniform_link = dict(first_link) if first_link is not None and all(lk == first_link for lk in span_links) else None
        uniform_url = str(uniform_link["url"]) if uniform_link is not None and isinstance(uniform_link.get("url"), str) else None
        value_range = TextRange(
            start_index=starts[val_start],
            end_index=ends[val_end - 1],
            tab_id=resolved_tab_id,
            segment_end_index=true_body_end,
            ends_on_protected_boundary=False,
            link=uniform_link,
            link_url=uniform_url,
            ends_in_link=bool(span_links and span_links[-1] is not None),
        )
        return value_range, match.group("value")

    return None


_ORDERED_GLYPH_TYPES = frozenset({"DECIMAL", "ZERO_DECIMAL", "UPPER_ALPHA", "ALPHA", "UPPER_ROMAN", "ROMAN"})
_HEADING_PREFIX_MAP = {
    "TITLE": "# ",
    "HEADING_1": "# ",
    "HEADING_2": "## ",
    "HEADING_3": "### ",
    "HEADING_4": "#### ",
    "HEADING_5": "##### ",
    "HEADING_6": "###### ",
}
_MD_ESCAPE_RE = re.compile(r"([\\`*_[\]<>~|])")
_HTML_ENTITY_RE = re.compile(r"&(?=[A-Za-z][A-Za-z0-9]{1,31};|#\d{1,7};|#[xX][0-9A-Fa-f]{1,6};)")
_LINE_START_PUNCT_RE = re.compile(r"^([ \t]*)([#\-+])(?=\s|#|-|$)")
_LINE_START_ORDERED_RE = re.compile(r"^([ \t]*)(\d+)([.)])(?=\s|$)")
_MONOSPACE_FONTS = frozenset(
    {
        "anonymous pro",
        "consolas",
        "courier",
        "courier new",
        "cousine",
        "droid sans mono",
        "fira code",
        "fira mono",
        "ibm plex mono",
        "inconsolata",
        "jetbrains mono",
        "menlo",
        "monaco",
        "overpass mono",
        "pt mono",
        "roboto mono",
        "sf mono",
        "share tech mono",
        "source code pro",
        "space mono",
        "ubuntu mono",
    }
)


@dataclass(frozen=True)
class AcceptedMarkdownResult:
    """Rendered accepted Markdown plus tab and dropped-element metadata."""

    markdown: str
    tab_id: str | None
    tab_count: int
    skipped_tabs: list[dict[str, Any]]
    dropped_elements: dict[str, int]


# The style that Drive gives Markdown's backticks, so it doesn't tell a glossary term from code: only the text does.
GREEN_TERM_STYLE: dict[str, Any] = {
    "foregroundColor": {"color": {"rgbColor": {"red": 0.09411765, "green": 0.5019608, "blue": 0.21960784}}},
    "weightedFontFamily": {"fontFamily": "Roboto Mono", "weight": 400},
}


def is_green_term_style(text_style: dict[str, Any]) -> bool:
    """Whether a run has the font and color of a green glossary term; its weight, which bold text changes, doesn't count."""
    rgb = ((text_style.get("foregroundColor") or {}).get("color") or {}).get("rgbColor") or {}
    green = GREEN_TERM_STYLE["foregroundColor"]["color"]["rgbColor"]
    font = (text_style.get("weightedFontFamily") or {}).get("fontFamily")
    return font == "Roboto Mono" and all(abs(rgb.get(part, 0) - value) < 0.002 for part, value in green.items())


def header_lines_in_text(lines: list[str], *, in_header: bool = False) -> range:
    """The numbers of the header lines, such as "Owner: ...", at the start of a doc's new text; a title may stand above them.

    When several groups of lines fit, it chooses as ``find_header_lines`` does.

    ``in_header`` says that the first line goes on a header line that is already in the doc, so that lines below it count too.
    Markdown's emphasis marks around a line or before a field's name, as in "**Owner:** ...", don't count.
    """

    plain = [line.strip().strip("*_") for line in lines]

    def group_from(start: int) -> range:
        end = start + 1
        while end < len(lines) and (not lines[end].strip() or is_field_line(plain[end])):
            end += 1
        return range(max(start, 0), end)

    def is_whole(group: range) -> bool:
        return any(_HEADER_LINE_START_RE.match(plain[n]) for n in group) and any(_HEADER_TAG_RE.search(plain[n]) for n in group)

    if in_header:
        return group_from(-1)
    first: range | None = None
    for n in [n for n, line in enumerate(lines) if line.strip()][:_MAX_HEADER_PARAGRAPHS]:
        if first and lines[n].strip() == "---":
            break
        if is_field_line(plain[n]):
            group = group_from(n)
            if is_whole(group):
                return group
            first = first or group
    return first or range(0)


def loses_header_lines(body: list[dict[str, Any]], text: str) -> bool:
    """Whether a tab with ``body`` would lose its header lines, or all #tags or the #suggest in them, if it held only ``text``."""
    new_body: list[dict[str, Any]] = [{"paragraph": {"elements": [{"startIndex": 0, "textRun": {"content": f"{line}\n"}}]}} for line in text.splitlines()]

    old_lines, new_lines = (f"{_header_lines_text(content)}\n{_tagged_start_lines(content)}" for content in (body, new_body))
    loses_tag = any(tag.search(old_lines) and not tag.search(new_lines) for tag in (_HEADER_TAG_RE, _SUGGEST_TAG_RE))
    return loses_tag or bool(find_header_lines(body) and not find_header_lines(new_body))


def _is_monospace_font(font_family: str | None) -> bool:
    if not font_family:
        return False
    low = font_family.strip().lower()
    return low in _MONOSPACE_FONTS or "mono" in low or "courier" in low or "consolas" in low


def _escape_markdown_text(text: str) -> str:
    escaped = _MD_ESCAPE_RE.sub(r"\\\1", text)
    return _HTML_ENTITY_RE.sub(r"\\&", escaped)


def _is_md_punct(ch: str) -> bool:
    return bool(ch) and unicodedata.category(ch)[0] in ("P", "S")


def _escape_line_start(line: str) -> str:
    line = _LINE_START_PUNCT_RE.sub(r"\1\\\2", line)
    return _LINE_START_ORDERED_RE.sub(r"\1\2\\\3", line)


def _format_code_span(text: str, *, in_table: bool) -> str:
    code = text.replace("|", r"\|") if in_table else text
    max_ticks = max((len(m.group(0)) for m in re.finditer(r"`+", code)), default=0)
    fence = "`" * (max_ticks + 1)
    needs_pad = code.startswith("`") or code.endswith("`") or (len(code) >= 2 and code.startswith(" ") and code.endswith(" ") and code.strip())
    if needs_pad:
        return f"{fence} {code} {fence}"
    return f"{fence}{code}{fence}"


def encode_markdown_url(url: str) -> str:
    return url.replace(" ", "%20").replace("|", "%7C").replace("(", "%28").replace(")", "%29").replace("<", "%3C").replace(">", "%3E")


def _format_inline_code_run(text: str, *, in_table: bool) -> str:
    lead_len = len(text) - len(text.lstrip(" \t\n"))
    trail_len = len(text) - len(text.rstrip(" \t\n"))
    core = text[lead_len : len(text) - trail_len if trail_len else len(text)]
    if not core:
        return text
    lead = text[:lead_len]
    trail = text[len(text) - trail_len :] if trail_len else ""
    return f"{lead}{_format_code_span(core, in_table=in_table)}{trail}"


def _wrap_emphasis(
    inner: str,
    *,
    is_bold: bool,
    is_italic: bool,
    use_html: bool,
) -> str:
    if use_html:
        if is_bold and is_italic:
            return f"<strong><em>{inner}</em></strong>"
        if is_bold:
            return f"<strong>{inner}</strong>"
        return f"<em>{inner}</em>"
    if is_bold and is_italic:
        return f"***{inner}***"
    if is_bold:
        return f"**{inner}**"
    return f"*{inner}*"


def _split_runs_on_soft_breaks(
    runs: list[tuple[str, bool, bool, bool]],
) -> list[list[tuple[str, bool, bool, bool]]]:
    lines: list[list[tuple[str, bool, bool, bool]]] = [[]]
    for txt, is_code, is_bold, is_italic in runs:
        if not txt:
            continue
        pieces = txt.split("\x0b")
        for idx, piece in enumerate(pieces):
            if idx > 0:
                lines.append([])
            if piece:
                lines[-1].append((piece, is_code, is_bold, is_italic))
    return lines


def _render_styled_line_runs(
    line_runs: list[tuple[str, bool, bool, bool]],
    *,
    in_table: bool,
) -> str:
    # Group consecutive runs by outer emphasis (is_bold, is_italic) so code spans inside
    # bold/italic stay under a single outer **...** / *...* wrapper (no split ** or ****).
    emph_groups: list[tuple[bool, bool, list[tuple[str, bool, bool, bool]]]] = []
    for run in line_runs:
        _, _, is_bold, is_italic = run
        if emph_groups and emph_groups[-1][0] == is_bold and emph_groups[-1][1] == is_italic:
            emph_groups[-1][2].append(run)
        else:
            emph_groups.append((is_bold, is_italic, [run]))

    # Pre-split whitespace for emphasized groups so adjacency checks know exact outer chars.
    prepared: list[tuple[bool, bool, str, list[tuple[str, bool, bool, bool]], str]] = []
    for is_bold, is_italic, sub_runs in emph_groups:
        if not is_bold and not is_italic:
            prepared.append((False, False, "", sub_runs, ""))
        else:
            lead, core_runs, trail = _split_runs_whitespace(sub_runs)
            if not core_runs:
                prepared.append((False, False, "", [(f"{lead}{trail}", False, False, False)], ""))
            else:
                prepared.append((is_bold, is_italic, lead, core_runs, trail))

    out: list[str] = []
    count = len(prepared)
    for idx, (is_bold, is_italic, lead, core_runs, trail) in enumerate(prepared):
        merged_code = _merge_styled_runs(core_runs)
        inner = "".join(_format_inline_code_run(txt, in_table=in_table) if is_code else _escape_markdown_text(txt) for txt, is_code, _, _ in merged_code)
        if not is_bold and not is_italic:
            out.append(inner)
            continue

        prev_emph = idx > 0 and (prepared[idx - 1][0] or prepared[idx - 1][1]) and not prepared[idx - 1][4]
        next_emph = idx + 1 < count and (prepared[idx + 1][0] or prepared[idx + 1][1]) and not prepared[idx + 1][2]
        prev_char = (
            lead[-1]
            if lead
            else (
                prepared[idx - 1][4][-1] if idx > 0 and prepared[idx - 1][4] else (prepared[idx - 1][3][-1][0][-1] if idx > 0 and prepared[idx - 1][3] else "")
            )
        )
        next_char = (
            trail[0]
            if trail
            else (
                prepared[idx + 1][2][0]
                if idx + 1 < count and prepared[idx + 1][2]
                else (prepared[idx + 1][3][0][0][0] if idx + 1 < count and prepared[idx + 1][3] else "")
            )
        )

        first_raw = core_runs[0][0][0]
        last_raw = core_runs[-1][0][-1]
        # CommonMark cannot open/close * emphasis when punctuation inside meets an alphanumeric char outside,
        # or when two emphasized spans abut directly with zero separating characters.
        left_blocks = bool(prev_char) and not prev_char.isspace() and not _is_md_punct(prev_char) and _is_md_punct(first_raw)
        right_blocks = bool(next_char) and not next_char.isspace() and not _is_md_punct(next_char) and _is_md_punct(last_raw)
        abuts_emph = (not lead and prev_emph) or (not trail and next_emph)
        wrapped = _wrap_emphasis(inner, is_bold=is_bold, is_italic=is_italic, use_html=left_blocks or right_blocks or abuts_emph)
        out.append(f"{lead}{wrapped}{trail}")
    return "".join(out)


def _render_styled_runs(
    runs: list[tuple[str, bool, bool, bool]],
    *,
    line_break: str,
    in_table: bool,
) -> list[str]:
    lines = _split_runs_on_soft_breaks(runs)
    rendered_lines = [_render_styled_line_runs(line_runs, in_table=in_table) for line_runs in lines]
    return [line_break.join(rendered_lines)]


def _merge_styled_runs(runs: list[tuple[str, bool, bool, bool]]) -> list[tuple[str, bool, bool, bool]]:
    merged: list[tuple[str, bool, bool, bool]] = []
    for txt, is_code, is_bold, is_italic in runs:
        if not txt:
            continue
        if merged and merged[-1][1:] == (is_code, is_bold, is_italic):
            merged[-1] = (merged[-1][0] + txt, is_code, is_bold, is_italic)
        else:
            merged.append((txt, is_code, is_bold, is_italic))
    return merged


def _split_runs_whitespace(
    runs: list[tuple[str, bool, bool, bool]],
) -> tuple[str, list[tuple[str, bool, bool, bool]], str]:
    """Pull leading and trailing whitespace outside a sequence of styled runs."""
    if not runs:
        return "", [], ""
    lead_parts: list[str] = []
    trimmed = list(runs)
    while trimmed:
        txt, is_code, is_bold, is_italic = trimmed[0]
        stripped = txt.lstrip(" \t\n")
        if stripped:
            lead_parts.append(txt[: len(txt) - len(stripped)])
            trimmed[0] = (stripped, is_code, is_bold, is_italic)
            break
        lead_parts.append(txt)
        trimmed.pop(0)
    trail_parts: list[str] = []
    while trimmed:
        txt, is_code, is_bold, is_italic = trimmed[-1]
        stripped = txt.rstrip(" \t\n")
        if stripped:
            trail_parts.append(txt[len(stripped) :])
            trimmed[-1] = (stripped, is_code, is_bold, is_italic)
            break
        trail_parts.append(txt)
        trimmed.pop()
    trail_parts.reverse()
    return "".join(lead_parts), trimmed, "".join(trail_parts)


def _render_accepted_paragraph_runs(
    elements: list[dict[str, Any]],
    *,
    dropped: dict[str, int],
    line_break: str,
    in_table: bool,
    escape_line_starts: bool,
) -> str:
    """Render accepted paragraph elements with Markdown escaping, emphasis, code, links, and smart chips."""
    # Group consecutive runs by link URL (None for unlinked text/chips).
    groups: list[tuple[str | None, list[tuple[str, bool, bool, bool]]]] = []

    def _push(txt: str, link_url: str | None, is_code: bool, is_bold: bool, is_italic: bool) -> None:
        if not txt:
            return
        if groups and groups[-1][0] == link_url:
            groups[-1][1].append((txt, is_code, is_bold, is_italic))
        else:
            groups.append((link_url, [(txt, is_code, is_bold, is_italic)]))

    for pe in elements:
        if "textRun" in pe:
            tr = pe["textRun"]
            txt = tr.get("content", "").replace(CODE_BLOCK_EDGE, "")
            if not txt:
                continue
            ts = tr.get("textStyle") or {}
            url = (ts.get("link") or {}).get("url")
            link_url = str(url) if isinstance(url, str) and url else None
            font_family = (ts.get("weightedFontFamily") or {}).get("fontFamily")
            _push(
                txt,
                link_url,
                _is_monospace_font(font_family if isinstance(font_family, str) else None),
                bool(ts.get("bold")),
                bool(ts.get("italic")),
            )
        elif "richLink" in pe:
            rl = pe["richLink"]
            props = rl.get("richLinkProperties") or {}
            title = str(props.get("title") or "")
            uri = str(props.get("uri") or "")
            ts = rl.get("textStyle") or {}
            label = title or uri
            if label:
                _push(label, uri or None, False, bool(ts.get("bold")), bool(ts.get("italic")))
        elif "person" in pe:
            person = pe["person"]
            props = person.get("personProperties") or {}
            name = str(props.get("name") or props.get("email") or "")
            ts = person.get("textStyle") or {}
            if name:
                _push(name, None, False, bool(ts.get("bold")), bool(ts.get("italic")))
        elif "dateElement" in pe:
            de = pe["dateElement"]
            display = str((de.get("dateElementProperties") or {}).get("displayText") or "")
            ts = de.get("textStyle") or {}
            if display:
                _push(display, None, False, bool(ts.get("bold")), bool(ts.get("italic")))
        elif "footnoteReference" in pe:
            dropped["footnotes"] = dropped.get("footnotes", 0) + 1
        elif "inlineObjectElement" in pe:
            dropped["images"] = dropped.get("images", 0) + 1
        elif "equation" in pe:
            dropped["equations"] = dropped.get("equations", 0) + 1

    # Strip the paragraph-terminating newline from the very last run before formatting.
    while groups:
        _, last_runs = groups[-1]
        if not last_runs:
            groups.pop()
            continue
        txt, is_code, is_bold, is_italic = last_runs[-1]
        if txt.endswith("\n"):
            trimmed = txt.rstrip("\n")
            if trimmed:
                last_runs[-1] = (trimmed, is_code, is_bold, is_italic)
            else:
                last_runs.pop()
                if not last_runs:
                    groups.pop()
        break

    parts: list[str] = []
    for link_url, raw_runs in groups:
        if not link_url:
            parts.extend(_render_styled_runs(raw_runs, line_break=line_break, in_table=in_table))
            continue

        lead, core_runs, trail = _split_runs_whitespace(raw_runs)
        if not core_runs:
            parts.append(f"{lead}{trail}".replace("\x0b", line_break))
            continue
        label_parts = _render_styled_runs(core_runs, line_break=line_break, in_table=in_table)
        encoded_url = encode_markdown_url(link_url)
        parts.append(f"{lead.replace(chr(0x0B), line_break)}[{''.join(label_parts)}]({encoded_url}){trail.replace(chr(0x0B), line_break)}")

    rendered = "".join(parts)
    if escape_line_starts and rendered:
        rendered = "\n".join(_escape_line_start(line) for line in rendered.split("\n"))
    return rendered


# Paragraph styles read renders with a "#" prefix (see _render_structural_content).
_HEADING_STYLES = frozenset({"TITLE", "SUBTITLE", *(f"HEADING_{level}" for level in range(1, 7))})
_READ_HEADING_STYLES = _HEADING_STYLES - {"SUBTITLE"}


def _is_numbered(bullet: dict[str, Any], lists_map: dict[str, Any]) -> bool:
    """Whether a list item has a number or letter at its own nesting level."""
    level = max(0, int(bullet.get("nestingLevel") or 0))
    list_def = lists_map.get(str(bullet.get("listId") or ""))
    levels = (list_def.get("listProperties") or {}).get("nestingLevels") or [] if isinstance(list_def, dict) else []
    return level < len(levels) and isinstance(levels[level], dict) and str(levels[level].get("glyphType") or "") in _ORDERED_GLYPH_TYPES


def _list_item_prefix(
    bullet: dict[str, Any],
    lists_map: dict[str, Any],
    ordered_counters: dict[tuple[str, int], int],
    level_marker_widths: dict[int, int],
    *,
    shown: str = "",
    inline: bool = False,
) -> str:
    """The item's mark in the export; ``shown`` is the one that read gives it, if any."""
    list_id = str(bullet.get("listId") or "")
    level = max(0, int(bullet.get("nestingLevel") or 0))
    # Reset deeper counters and marker widths on BOTH bullet and ordered paths.
    for k in [k for k in ordered_counters if k[0] == list_id and k[1] > level]:
        del ordered_counters[k]
    for lvl in [lvl for lvl in level_marker_widths if lvl > level]:
        del level_marker_widths[lvl]

    if _is_numbered(bullet, lists_map):
        key = (list_id, level)
        ordered_counters[key] = ordered_counters.get(key, 0) + 1
        marker = f"{ordered_counters[key]}. "
    else:
        marker = "- "

    marker = shown or marker
    level_marker_widths[level] = len(marker)
    if inline:
        return marker
    indent_width = sum(level_marker_widths.get(lvl, 2) for lvl in range(level))
    return f"{' ' * indent_width}{marker}"


def _render_accepted_blocks(
    content: list[dict[str, Any]],
    *,
    lists_map: dict[str, Any],
    dropped: dict[str, int],
    marks: Mapping[int, str] | None = None,
    inline: bool = False,
) -> list[tuple[str, str]]:
    """Render accepted structural elements as ``(block_kind, markdown_line)`` tuples."""
    blocks: list[tuple[str, str]] = []
    ordered_counters: dict[tuple[str, int], int] = {}
    level_marker_widths: dict[int, int] = {}

    def _reset_lists() -> None:
        ordered_counters.clear()
        level_marker_widths.clear()

    for structural in content:
        if "paragraph" in structural:
            p = structural["paragraph"]
            elements = p.get("elements", [])
            has_hr = any("horizontalRule" in pe for pe in elements)
            style = (p.get("paragraphStyle") or {}).get("namedStyleType", "NORMAL_TEXT")
            heading_prefix = "" if inline else _HEADING_PREFIX_MAP.get(style, "")
            line_break = "<br>" if inline else (" " if heading_prefix else "  \n")
            bullet = p.get("bullet")
            is_top_level_bullet = not inline and not has_hr and not heading_prefix and isinstance(bullet, dict)
            rendered = _render_accepted_paragraph_runs(
                elements,
                dropped=dropped,
                line_break=line_break,
                in_table=inline,
                escape_line_starts=not bool(heading_prefix) and not inline and not is_top_level_bullet,
            )
            if inline:
                if rendered.strip():
                    if isinstance(bullet, dict):
                        prefix = _list_item_prefix(bullet, lists_map, ordered_counters, level_marker_widths, inline=True)
                        item_body = rendered.strip()
                        if prefix.endswith("- ") and item_body.startswith("- "):
                            item_body = item_body[2:]
                        blocks.append(("inline", f"{prefix}{item_body}"))
                    else:
                        _reset_lists()
                        blocks.append(("inline", rendered.strip()))
                continue
            if has_hr:
                _reset_lists()
                blocks.append(("hr", "---"))
                if rendered.strip():
                    blocks.append(("para", rendered.strip()))
                continue
            if heading_prefix:
                _reset_lists()
                if rendered.strip():
                    blocks.append(("heading", f"{heading_prefix}{rendered.strip()}"))
                continue
            if is_top_level_bullet:
                assert isinstance(bullet, dict)
                if not rendered.strip():
                    continue
                shown = (marks or {}).get(structural.get("startIndex", -1), "")
                prefix = _list_item_prefix(bullet, lists_map, ordered_counters, level_marker_widths, shown=shown)
                item_body = rendered.strip()
                # Strip ONE redundant literal "- " before line-start escaping so "- foo" -> "- foo"
                # and "- - two" -> "- \- two" (never an empty bullet holding a nested bullet).
                if prefix.endswith("- ") and item_body.startswith("- "):
                    item_body = item_body[2:]
                item_body = "\n".join(_escape_line_start(line) for line in item_body.split("\n"))
                blocks.append(("list", f"{prefix}{item_body}"))
                continue
            _reset_lists()
            if rendered.strip():
                blocks.append(("para", rendered.strip()))
        elif "table" in structural:
            _reset_lists()
            table = structural["table"]
            rows = table.get("tableRows", [])
            table_lines: list[str] = []
            for r_idx, row in enumerate(rows):
                cells_txt: list[str] = []
                for cell in row.get("tableCells", []):
                    cell_blocks = _render_accepted_blocks(cell.get("content", []), lists_map=lists_map, dropped=dropped, inline=True)
                    cell_val = "<br>".join(text for _, text in cell_blocks).strip().replace("\n", "<br>")
                    cells_txt.append(cell_val)
                if inline:
                    table_lines.append(" | ".join(cells_txt))
                else:
                    table_lines.append("| " + " | ".join(cells_txt) + " |")
                    if r_idx == 0:
                        table_lines.append("| " + " | ".join("---" for _ in cells_txt) + " |")
            if table_lines:
                if inline:
                    blocks.append(("inline", " ; ".join(table_lines)))
                else:
                    blocks.append(("table", "\n".join(table_lines)))
        elif "tableOfContents" in structural:
            toc = structural["tableOfContents"]
            blocks.extend(_render_accepted_blocks(toc.get("content", []), lists_map=lists_map, dropped=dropped, inline=inline))
    return blocks


def collect_tab_suggestion_ids(
    doc: dict[str, Any],
    *,
    tab_id: str | None = None,
    tab_id_only: bool = False,
) -> list[str]:
    """Return sorted unique suggestion IDs present in rendered structures of the selected tab.

    Walks only ``body``, ``lists``, and ``inlineObjects`` (skipping unrendered ``footnotes``,
    ``headers``, and ``footers``) and accepts list fields (``suggestedInsertionIds``), dict maps
    (``suggestedTextStyleChanges``), and singular string IDs (``suggestedInsertionId``).
    """
    doc_tab, _ = select_tab(doc, tab_id=tab_id, id_only=tab_id_only)
    found: set[str] = set()

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if key.startswith("suggested"):
                    if isinstance(value, str) and value:
                        found.add(value)
                    elif isinstance(value, list):
                        for item in value:
                            if isinstance(item, str) and item:
                                found.add(item)
                    elif isinstance(value, dict):
                        for sid in value:
                            if isinstance(sid, str) and sid:
                                found.add(sid)
                _walk(value)
        elif isinstance(node, list):
            for item in node:
                _walk(item)

    for rendered_key in ("body", "lists", "inlineObjects"):
        if rendered_key in doc_tab:
            _walk(doc_tab[rendered_key])
    return sorted(found)


def render_accepted_markdown(
    doc: dict[str, Any],
    *,
    tab_id: str | None = None,
    tab_id_only: bool = False,
) -> AcceptedMarkdownResult:
    """Render a Docs API preview document tab as clean Git Markdown with tab and dropped-element results."""
    doc_tab, resolved_tab_id = select_tab(doc, tab_id=tab_id, id_only=tab_id_only)
    flat_tabs = _flatten_tabs(doc.get("tabs") or [])
    tab_count = len(flat_tabs) if flat_tabs else 1
    skipped_tabs = [
        {
            "tab_id": t.get("tabProperties", {}).get("tabId"),
            "title": t.get("tabProperties", {}).get("title"),
        }
        for t in flat_tabs
        if t.get("tabProperties", {}).get("tabId") != resolved_tab_id
    ]

    body_content = doc_tab.get("body", {}).get("content", [])
    lists_map = doc_tab.get("lists") or {}
    dropped: dict[str, int] = {}
    blocks = _render_accepted_blocks(body_content, lists_map=lists_map, dropped=dropped, marks=shown_list_marks(body_content, lists_map))
    if not blocks:
        markdown = ""
    else:
        out_lines: list[str] = []
        prev_kind: str | None = None
        for kind, text in blocks:
            # Keep consecutive list items tight; separate all other blocks with a blank line.
            if prev_kind is not None and not (prev_kind == "list" and kind == "list"):
                out_lines.append("")
            out_lines.append(text)
            prev_kind = kind
        markdown = "\n".join(out_lines) + "\n"

    return AcceptedMarkdownResult(
        markdown=markdown,
        tab_id=resolved_tab_id,
        tab_count=tab_count,
        skipped_tabs=skipped_tabs,
        dropped_elements=dropped,
    )


def _code_block_spans(body_content: list[dict[str, Any]], marks: Mapping[int, str], is_short_link: IsShortLink) -> list[tuple[int, int]]:
    """Find where Google's own code blocks lie in the body's rendered text: its edge characters, paired in order.

    A closing edge at the start of a paragraph ends the block there: the text behind it, such as a heading, is outside.
    """
    edge_starts: list[int] = []
    edge_ends: list[int] = []
    offset = 0
    for element in body_content:
        lines = _render_structural_content([element], [], [], inline=False, marks=marks, is_short_link=is_short_link)
        end = offset + len("\n".join(lines))
        text = "".join(str((e.get("textRun") or {}).get("content") or "") for e in (element.get("paragraph") or {}).get("elements") or [])
        starts_with_edge = text.count(CODE_BLOCK_EDGE) == 1 and text.startswith(CODE_BLOCK_EDGE)
        for _ in range(text.count(CODE_BLOCK_EDGE)):
            edge_starts.append(offset)
            edge_ends.append(offset if starts_with_edge else end)
        if lines:
            offset = end + 1
    return list(zip(edge_starts[::2], edge_ends[1::2], strict=False))


def render_document_markdown(
    doc: dict[str, Any],
    *,
    tab_id: str | None = None,
    tab_id_only: bool = False,
    is_short_link: IsShortLink = _no_short_link,
) -> dict[str, Any]:
    """Render a readable view of text, inline suggestions, links, comments, and suggestion threads.

    A link that ``is_short_link`` accepts reads as [[WORDS]] and isn't in ``links``.

    Also computes ``header_before_first_hr``: the exact prefix of ``text`` rendered from
    structural elements up to and including the first ``horizontalRule`` paragraph (matching
    ``GoogleDocsClient.replace_all``'s preserved boundary), or ``""`` when the tab has no
    horizontal rule. ``code_blocks`` holds each Google code block's [start, end] in ``text``.
    """
    doc_tab, resolved_tab_id = select_tab(doc, tab_id=tab_id, id_only=tab_id_only)
    body_content = doc_tab.get("body", {}).get("content", [])
    links: list[dict[str, str]] = []
    suggestions: list[dict[str, Any]] = []
    hr_idx = _first_horizontal_rule_index(body_content)
    marks = shown_list_marks(body_content, doc_tab.get("lists") or {})
    lead_stripped = 0
    if hr_idx is None:
        lines = _render_structural_content(body_content, links, suggestions, inline=False, marks=marks, is_short_link=is_short_link)
        raw_full = "\n".join(lines)
        full_text = raw_full.strip()
        lead_stripped = len(raw_full) - len(raw_full.lstrip())
        header_before_first_hr = ""
    else:
        header_lines = _render_structural_content(body_content[: hr_idx + 1], links, suggestions, inline=False, marks=marks, is_short_link=is_short_link)
        body_lines = _render_structural_content(body_content[hr_idx + 1 :], links, suggestions, inline=False, marks=marks, is_short_link=is_short_link)
        raw_full = "\n".join(header_lines + body_lines)
        full_text = raw_full.strip()
        lead_stripped = len(raw_full) - len(raw_full.lstrip())
        header_end_in_raw = len("\n".join(header_lines)) + (1 if body_lines else 0)
        header_before_first_hr = full_text[: max(0, header_end_in_raw - lead_stripped)]

    available_tabs = [
        {
            "tab_id": t.get("tabProperties", {}).get("tabId"),
            "title": t.get("tabProperties", {}).get("title"),
        }
        for t in _flatten_tabs(doc.get("tabs") or [])
    ]
    code_blocks = [
        (max(0, start - lead_stripped), min(len(full_text), end - lead_stripped)) for start, end in _code_block_spans(body_content, marks, is_short_link)
    ]

    return {
        "document_id": doc.get("documentId"),
        "title": doc.get("title"),
        "revision_id": doc.get("revisionId"),
        "tab_id": resolved_tab_id,
        "tabs": available_tabs,
        "text": full_text,
        "header_before_first_hr": header_before_first_hr,
        "code_blocks": [[start, end] for start, end in code_blocks if start < end],
        "links": links,
        "suggestions": suggestions,
        "suggestion_threads": doc.get("suggestions", []),
        "comments": doc.get("comments", []),
    }


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
