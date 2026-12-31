"""Read and show the marks of headings, list items and code fences in the text of a Google doc."""

from __future__ import annotations

import re
import sys
from collections.abc import Collection, Mapping
from typing import Any

from nn_gdocs.doc_body_elements__common import _iter_paragraph_elements

LIST_MARKER = "- "
_LIST_LINE_RE = re.compile(r"^- (?=\S)")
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


# Each stands in front of a line of new text that gets this heading level, whatever its place says of # marks. Google drops these characters from new text.
HEADING_LEVEL_MARKS = "\ue9e1\ue9e2\ue9e3\ue9e4\ue9e5\ue9e6"


def split_heading_level_marks(text: str) -> tuple[str, dict[int, int]]:
    """The text without its HEADING_LEVEL_MARKS, and the level of each line that had one."""
    levels = {n: HEADING_LEVEL_MARKS.index(line[0]) + 1 for n, line in enumerate(text.split("\n")) if line and line[0] in HEADING_LEVEL_MARKS}
    return (text.translate(dict.fromkeys(map(ord, HEADING_LEVEL_MARKS))), levels) if levels else (text, levels)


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
        is_heading = (paragraph.get("paragraphStyle") or {}).get("namedStyleType") in SHOWN_HEADING_MARKS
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


def suggested_kind(paragraph: dict[str, Any]) -> dict[str, Any]:
    """The style and the bullet that suggestions give a paragraph; each key only if one does."""
    new: dict[str, Any] = {}
    for change in (paragraph.get("suggestedParagraphStyleChanges") or {}).values():
        if (change.get("paragraphStyleSuggestionState") or {}).get("namedStyleTypeSuggested"):
            new["paragraphStyle"] = change.get("paragraphStyle") or {}
    for change in (paragraph.get("suggestedBulletChanges") or {}).values():
        if (change.get("bulletSuggestionState") or {}).get("listIdSuggested"):
            new["bullet"] = change.get("bullet") or None
    return new


def shown_marks(content: list[dict[str, Any]], lists_map: dict[str, Any]) -> dict[int, frozenset[str]]:
    """The marks by which text to find can name each block: that of ``shown_list_marks``, or a heading's ``# `` marks.

    A paragraph whose style a pending suggestion changes also has the mark of its new style, because ``read`` shows that one by default.
    """
    marks = {}
    for el in content:
        paragraph = el.get("paragraph") or {}
        styles = [(kind.get("paragraphStyle") or {}).get("namedStyleType") for kind in (paragraph, suggested_kind(paragraph))]
        marks[el.get("startIndex")] = {SHOWN_HEADING_MARKS[style] for style in styles if style in SHOWN_HEADING_MARKS}
    return {start: frozenset({mark, *marks[start]}) for start, mark in shown_list_marks(content, lists_map).items()}


_ORDERED_GLYPH_TYPES = frozenset({"DECIMAL", "ZERO_DECIMAL", "UPPER_ALPHA", "ALPHA", "UPPER_ROMAN", "ROMAN"})
# What read shows in front of a paragraph, by its named style.
SHOWN_HEADING_MARKS = {"TITLE": "# ", **{f"HEADING_{level}": "#" * level + " " for level in range(1, 7)}}
_HEADING_STYLES = frozenset({*SHOWN_HEADING_MARKS, "SUBTITLE"})


def _is_numbered(bullet: dict[str, Any], lists_map: dict[str, Any]) -> bool:
    """Whether a list item has a number or letter at its own nesting level."""
    level = max(0, int(bullet.get("nestingLevel") or 0))
    list_def = lists_map.get(str(bullet.get("listId") or ""))
    levels = (list_def.get("listProperties") or {}).get("nestingLevels") or [] if isinstance(list_def, dict) else []
    return level < len(levels) and isinstance(levels[level], dict) and str(levels[level].get("glyphType") or "") in _ORDERED_GLYPH_TYPES


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
