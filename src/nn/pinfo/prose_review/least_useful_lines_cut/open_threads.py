"""Where the words of a page's open comments and suggestions stand in its text, because a cut there would take away what people still talk about."""

from __future__ import annotations

import html
import re
import sys
from collections.abc import Sequence
from typing import Any

from nn.pinfo.prose_review.least_useful_lines_cut.page_units import LIST_MARK
from nn.pinfo.prose_review.suggestions_accept__common import accept_suggestions, split_at_suggestions

_BETWEEN_WORDS = r"(?:\]\([^()\s]*\)|\W)+"  # nn-gdocs read writes the address of a link behind its words
_SPACE = r"(?:\n(?:#{1,6} |- |\d+\. )|\s)*"
Span = tuple[int, int]  # start and stop; both are the same where a deletion is suggested


def find_suggestions(marked_text: str, suggested_texts: Sequence[str]) -> tuple[str, list[Span]]:
    """The text with every suggestion accepted, and where something is suggested. marked_text: as nn-gdocs read gives it with --pending_suggestions mark."""
    text, spans = "", []
    for part in split_at_suggestions(marked_text, suggested_texts):
        if part.is_suggested or part.has_suggested_link:
            spans.append((len(text), len(text) + len(part.text)))
        text += part.text
    return text, spans


def list_suggestion_ids(about: dict[str, Any]) -> set[str]:
    """The IDs of all open suggestions. about: as nn-gdocs read gives it."""
    ids = {thread["suggestionId"] for thread in about.get("suggestion_threads") or []}
    return ids | {id_ for suggestion in about.get("suggestions") or [] for id_ in suggestion.get("ids") or []}


def widen_to_neighbors(spans: Sequence[Span], text: str) -> list[Span]:
    """Each span up to the words before and after it, over spaces, line breaks and the marks of headings and list items, which the doc doesn't have."""
    widened = []
    for start, stop in spans:
        before = re.search(rf"{_SPACE}$", text[:start])
        after = re.match(_SPACE, text[stop:])
        widened.append((before.start() if before else start, stop + (after.end() if after else 0)))
    return widened


def move_code_blocks(blocks: Sequence[Sequence[int]], marked_text: str, suggested_texts: Sequence[str]) -> list[Span]:
    """Places in marked_text as places in the text that find_suggestions gives."""
    return [
        (len(accept_suggestions(marked_text[:start], suggested_texts)), len(accept_suggestions(marked_text[:stop], suggested_texts))) for start, stop in blocks
    ]


def move_spans(spans: Sequence[Span], text: str, page_text: str) -> list[Span] | None:
    """Places in text as places in page_text, or None if the two don't have the same lines.

    They are the same text, once made here from the marked one and once by nn-gdocs. Where a whole line is suggested to go, only this one still has an
    empty line, and the numbers of a list can differ. Such a line's place becomes the end of the line before it.
    """
    lines, page_lines = _list_lines(text), _list_lines(page_text)
    if [line for _, line in lines] != [line for _, line in page_lines]:
        return None
    moved = []
    for start, stop in spans:
        places, before = [], 0
        for (line_start, line), (page_line_start, _) in zip(lines, page_lines, strict=True):
            line_stop = line_start + len(line)
            first, last = max(start, line_start), min(stop, line_stop)
            if first < last or first == last == start == stop:
                places.append((page_line_start + first - line_start, page_line_start + last - line_start))
            if line_stop <= start:
                before = page_line_start + len(line)
        moved += places or [(before, before)]
    return moved


def _list_lines(text: str) -> list[tuple[int, str]]:
    """Each line that isn't blank, without a list item's mark, and where it starts."""
    lines, start = [], 0
    for line in text.split("\n"):
        mark = LIST_MARK.match(line)
        words = line[mark.end() :] if mark else line
        if words.strip():
            lines.append((start + len(line) - len(words), words.rstrip()))
        start += len(line) + 1
    return lines


def find_comments(text: str, comments: Sequence[dict[str, Any]]) -> list[Span]:
    """Each place with the words that an open comment is about. If they stand there twice, both count, because nn-gdocs gives only the words."""
    spans = []
    for comment in comments:
        words = re.findall(r"\w+", html.unescape(comment.get("plainTextQuote") or ""))  # the first and the last can be a part of a word
        if words:
            spans += [match.span() for match in re.finditer(_BETWEEN_WORDS.join(map(re.escape, words)), text)]
    return spans


def has_unplaced_thread(text: str, about: dict[str, Any]) -> bool:
    """Whether an open comment or suggestion is about words that can't be told from what nn-gdocs read gives (about).

    A comment stays on words that were changed since, but is given with the old ones. A suggestion that changes only the format is given without a place.
    """
    placed = {id_ for suggestion in about.get("suggestions") or [] for id_ in suggestion.get("ids") or []}
    if any(thread["suggestionId"] not in placed for thread in about.get("suggestion_threads") or []):
        return True
    return any(
        re.search(r"\w", comment.get("plainTextQuote") or "") and not comment.get("text_gone") and not find_comments(text, [comment])
        for comment in about.get("comments") or []
    )


if __name__ == "__main__":
    print("open_threads: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.least_useful_lines_cut", file=sys.stderr)
    sys.exit(2)
