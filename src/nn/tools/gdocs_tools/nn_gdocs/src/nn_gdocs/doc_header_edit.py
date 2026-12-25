"""Find a doc's header lines, and decide which changes to them an agent may make directly on a #suggest doc.

On a #suggest doc the text changes only through suggestions the user accepts, but the header (Parent, Index, Owner,
Exports To, Status, Related and the #tags on those lines) is metadata that agents keep up to date themselves. The
exception is the #edit or #suggest tag, which only the user changes. So a change is direct only if it lies wholly
inside one header line, adds no line break, and leaves a doc that still reads as #suggest with the same header lines.
Anything this module can't place is treated as text, never as header.
"""

from __future__ import annotations

import re
import sys
from bisect import bisect_left
from typing import Any

from nn_gdocs.doc_text_index import (
    _FIELD_LINE_RE,
    _HEADER_LINE_START_RE,
    _HEADER_TAG_RE,
    _build_char_index_map_with_links,
    find_header_lines,
    resolve_write_mode,
)

HEADER_DIRECT_REASON = "the doc's header carries #suggest, but the change is wholly inside the header, which agents edit directly"

_EDIT_MODE_TAG_RE = re.compile(r"(?<![\w-])#(?:edit|suggest)(?![\w-])")
_LINE_BREAK_RE = re.compile(r"[\n\r\v\f\u2028\u2029]")

HeaderEdit = tuple[int, int, str]  # start index, end index (the same for an insert), new text


def _accepted_chars(element: dict[str, Any]) -> tuple[str, list[int], list[int]]:
    """The paragraph's text as it reads with every pending suggestion rejected, with each character's start and end index."""
    text, starts, ends, *_ = _build_char_index_map_with_links([element], skip_suggested_deletions=False, skip_suggested_insertions=True)
    return text, starts, ends


def header_lines(body: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return the paragraphs that are the doc's header lines, or [] when it has none.

    They are lines of the header that the #suggest tag is read from (``find_header_lines``), so no other text can pass for one.
    The first is a "Parent:", "Index:" or "Owner:" line that itself carries a #tag; only paragraphs, such as a title, may come before it.
    """
    tagged = False
    lines: list[dict[str, Any]] = []
    for text, elements in find_header_lines(body):
        tagged = tagged or bool(_HEADER_LINE_START_RE.match(text) and _HEADER_TAG_RE.search(text))
        if tagged and (len(elements) > 1 or not _is_plain_paragraph(elements[0])):
            break  # a pending suggestion splits this line, or it shares its paragraph with a rule, so its place isn't certain
        if tagged:
            lines += elements
    if not lines:
        return []
    above = body[: next(i for i, el in enumerate(body) if el is lines[0])]
    return lines if all("sectionBreak" in el or _is_plain_paragraph(el) for el in above) else []


def _is_plain_paragraph(element: dict[str, Any]) -> bool:
    return "paragraph" in element and not any("horizontalRule" in pe for pe in element["paragraph"].get("elements", []))


def _header_line_at(lines: list[dict[str, Any]], start: int, end: int) -> int | None:
    """Return which header line holds [start, end) without its closing line break, or None."""
    return next((i for i, el in enumerate(lines) if el["startIndex"] <= start and end <= el["endIndex"] - 1), None)


def is_header_only(body: list[dict[str, Any]], start: int, end: int, new_text: str) -> bool:
    """Return whether a change touches only the header, so it doesn't count as an edit of the doc's text."""
    lines = header_lines(body)
    i = _header_line_at(lines, start, end)
    if i is None:
        return False
    if "\n" not in new_text:
        return True
    # Unless the change starts a header line, its first line continues one.
    added = new_text.split("\n")[0 if start == lines[i]["startIndex"] else 1 :]
    return all(_FIELD_LINE_RE.match(line.strip()) for line in added if line.strip())


def _touches_pending(element: dict[str, Any], start: int, end: int) -> bool:
    for pe in element["paragraph"].get("elements", []):
        run = next((v for v in pe.values() if isinstance(v, dict)), {})
        if any(run.get(k) for k in run if k.startswith("suggested")):
            s, e = pe["startIndex"], pe["endIndex"]
            if (s < start <= e) if start == end else (start < e and s < end):
                return True
    return False


def _keeps_header(body: list[dict[str, Any]], lines: list[dict[str, Any]], new_texts: dict[int, str]) -> bool:
    """Return whether the tab's own edit mode stays as it was, with the same header lines and edit-mode tags, once lines get new_texts."""
    replaced = {id(lines[i]): text for i, text in new_texts.items()}
    for i, text in new_texts.items():
        before = _accepted_chars(lines[i])[0]
        if _LINE_BREAK_RE.search(text) or _EDIT_MODE_TAG_RE.findall(text) != _EDIT_MODE_TAG_RE.findall(before):
            return False
    after = [
        {**el, "paragraph": {**el["paragraph"], "elements": [{"startIndex": el["startIndex"], "textRun": {"content": replaced[id(el)] + "\n"}}]}}
        if id(el) in replaced
        else el
        for el in body
    ]
    if [el["startIndex"] for el in header_lines(after)] != [el["startIndex"] for el in lines]:
        return False
    # A tab without a tag of its own reads as #edit here and follows the first tab's, so compare instead of requiring #suggest.
    return resolve_write_mode({"body": {"content": after}}, "auto", None, False) == resolve_write_mode({"body": {"content": body}}, "auto", None, False)


def may_edit_header_directly(body: list[dict[str, Any]], edits: list[HeaderEdit]) -> bool:
    """Return whether these edits, which don't overlap, may all be made directly on a #suggest doc.

    They are judged together, since two harmless edits of one line can join up and break its #suggest tag.
    """
    lines = header_lines(body)
    by_line: dict[int, list[HeaderEdit]] = {}
    for start, end, new_text in edits:
        i = _header_line_at(lines, start, end)
        if i is None or _touches_pending(lines[i], start, end):
            return False
        by_line.setdefault(i, []).append((start, end, new_text))
    new_texts: dict[int, str] = {}
    for i, line_edits in by_line.items():
        text, starts, _ends = _accepted_chars(lines[i])
        parts, at = [], 0
        for start, end, new_text in sorted(line_edits):
            first, after = bisect_left(starts, start), bisect_left(starts, end)
            parts += [text[at:first], new_text]
            at = after
        new_texts[i] = "".join(parts) + text[at:].rstrip("\n")
    return bool(new_texts) and _keeps_header(body, lines, new_texts)


def _mentions(node: Any, suggestion_id: str) -> bool:
    if isinstance(node, dict):
        return suggestion_id in node or any(_mentions(v, suggestion_id) for v in node.values())
    if isinstance(node, list):
        return any(_mentions(v, suggestion_id) for v in node)
    return node == suggestion_id


def _header_runs(line: dict[str, Any]) -> list[dict[str, Any]]:
    return [pe["textRun"] for pe in line["paragraph"].get("elements", []) if isinstance(pe.get("textRun"), dict)]


def suggestion_is_header_only(raw: dict[str, Any], body: list[dict[str, Any]], suggestion_id: str) -> bool:
    """Return whether every part of a pending suggestion, in every tab, is text or text style in the header lines of body.

    Any other place Google records the ID, such as a paragraph style, a list, a table or another tab, makes this False.
    """
    runs = [run for line in header_lines(body) for run in _header_runs(line)]
    mine = {id(run) for run in runs if _mentions(run, suggestion_id)}

    def outside(node: Any) -> bool:
        if id(node) in mine:
            return False
        if isinstance(node, dict):
            return suggestion_id in node or any(outside(v) for v in node.values())
        if isinstance(node, list):
            return any(outside(v) for v in node)
        return bool(node == suggestion_id)

    # The threads name every suggestion and hold no position.
    return bool(mine) and not outside({k: v for k, v in raw.items() if k not in ("suggestions", "comments")})


def may_accept_in_header(body: list[dict[str, Any]], suggestion_ids: list[str]) -> bool:
    """Return whether accepting these header-only suggestions together leaves the same header lines and edit-mode tag."""
    accepted = set(suggestion_ids)
    lines = header_lines(body)
    new_texts: dict[int, str] = {}
    for i, line in enumerate(lines):
        kept = []
        for run in _header_runs(line):
            inserted, deleted = set(run.get("suggestedInsertionIds") or ()), set(run.get("suggestedDeletionIds") or ())
            if (inserted | deleted) & accepted and "\n" in run.get("content", ""):
                return False  # it would split a header line in two or join one to the next
            if inserted <= accepted and not deleted & accepted:
                kept.append(str(run.get("content", "")))
        new_texts[i] = "".join(kept).rstrip("\n")
    return bool(new_texts) and _keeps_header(body, lines, new_texts)


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
