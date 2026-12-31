"""Read the text that an agent gives for a write: its links, headings and list marks."""

from __future__ import annotations

import re
import sys
from collections.abc import Collection
from typing import NamedTuple

from nn_gdocs.doc_body_elements__common import TextRange, utf16_len
from nn_gdocs.doc_name_links import InlineLinkSpan
from nn_gdocs.doc_paragraph_marks__common import HEADING_LEVEL_MARKS, LIST_MARKER, split_heading_level_marks, split_heading_marks, split_list_markers
from nn_gdocs.doc_paragraph_place__common import ParagraphPlace
from nn_gdocs.doc_text_index import short_links_as_words
from nn_gdocs.numbered_lines import NUMBER_MARKS, NumberMarks, split_number_marks

_INLINE_LINK_HEAD_RE = re.compile(r"\[([^\[\]\n]+)\]\((https?://)")
_DOCS_STRIPPED_CTRL_RE = re.compile(r"[\x00-\x08\x0c\x0e-\x1f\x7f\ue000-\uf8ff]")


def _normalize_docs_text(text: str, *, keeps_line_marks: bool = False) -> str:
    """Normalize newlines and strip control chars that Google Docs drops on ``insertText``.

    ``keeps_line_marks`` keeps those that our own code puts in front of a line: NUMBER_MARKS and HEADING_LEVEL_MARKS.
    """
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return _DOCS_STRIPPED_CTRL_RE.sub(lambda char: char[0] if keeps_line_marks and char[0] in NUMBER_MARKS + HEADING_LEVEL_MARKS else "", normalized)


def parse_inline_links(text: str) -> tuple[str, list[InlineLinkSpan]]:
    """Strip inline Markdown ``[label](https://...)`` syntax into plain text + UTF-16 link spans.

    Supports balanced parentheses inside URLs (e.g. Wikipedia links) and normalizes
    CRLF/CR newlines plus Docs-stripped control characters first so UTF-16 link offsets
    stay exact after Google Docs ingestion.
    """
    normalized = _normalize_docs_text(text)
    if "](" not in normalized:
        return normalized, []

    parts: list[str] = []
    spans: list[InlineLinkSpan] = []
    cursor_in_src = 0
    utf16_cursor = 0
    n = len(normalized)

    while cursor_in_src < n:
        match = _INLINE_LINK_HEAD_RE.search(normalized, cursor_in_src)
        if not match:
            break
        label = match.group(1)
        url_start = match.start(2)
        # Walk URL allowing balanced parentheses and stopping at whitespace or unmatched ')'.
        idx = url_start
        depth = 0
        closed_at: int | None = None
        while idx < n:
            ch = normalized[idx]
            if ch in " \t\n\r":
                break
            if ch == "(":
                depth += 1
            elif ch == ")":
                if depth == 0:
                    closed_at = idx
                    break
                depth -= 1
            idx += 1

        if closed_at is None or closed_at == url_start:
            # Malformed / unclosed URL: emit up through '](' literally and continue scanning.
            literal_end = match.start(2)
            chunk = normalized[cursor_in_src:literal_end]
            parts.append(chunk)
            utf16_cursor += utf16_len(chunk)
            cursor_in_src = literal_end
            continue

        prefix = normalized[cursor_in_src : match.start()]
        if prefix:
            parts.append(prefix)
            utf16_cursor += utf16_len(prefix)

        url = normalized[url_start:closed_at]
        label_len = utf16_len(label)
        parts.append(label)
        spans.append(InlineLinkSpan(utf16_cursor, utf16_cursor + label_len, url))
        utf16_cursor += label_len
        cursor_in_src = closed_at + 1

    tail = normalized[cursor_in_src:]
    if tail:
        parts.append(tail)
    return "".join(parts), spans


_PLAIN_PLACE = ParagraphPlace()


class NewText(NamedTuple):
    """New text as a write inserts it, without its marks, and what they said. Lines are given by their 0-based number."""

    plain: str
    links: list[InlineLinkSpan]
    list_lines: frozenset[int]  # that become bullets
    headings: dict[int, int]  # line -> level
    numbers: NumberMarks

    @property
    def marked_lines(self) -> frozenset[int]:
        """The lines that aren't just text without a mark."""
        return self.list_lines | self.headings.keys() | self.numbers.lines


def parse_new_text(text: str, place: ParagraphPlace, *, at_start: bool, lists: bool = True) -> NewText:
    """Parse text written at ``place``: its links, ``- `` lines, ``# `` lines, HEADING_LEVEL_MARKS and the marks of numbered_lines.py.

    ``at_start`` says whether the text starts its paragraph: for a replacement that is where the old text starts, while
    ``place`` is where it ends, since the new text goes in there. Then ``- `` stays literal in a first line that lands
    mid-paragraph, in a code fence (``place.fence`` is the one open there), in a table and without ``lists``.
    """
    normalized = _normalize_docs_text(text, keeps_line_marks=True)
    normalized, levels = split_heading_level_marks(normalized)
    headings: dict[int, int] = {}
    if place.takes_headings:
        normalized, headings = split_heading_marks(normalized, first_line=at_start, last_line=place.at_text_end, fence=place.fence)
    headings |= levels
    list_lines: frozenset[int] = frozenset()
    if lists and not (place.in_table or place.in_code_block):
        normalized, list_lines = split_list_markers(normalized, headings=headings, fence=place.fence)
    if 0 in list_lines and not at_start:
        normalized, list_lines = LIST_MARKER + normalized, list_lines - {0}
    normalized, numbers = split_number_marks(normalized)
    plain, links = parse_inline_links(normalized)
    return NewText(plain, links, list_lines, headings, numbers)


def replace_changes_nothing(
    find: str, text: str, target: TextRange, *, at_paragraph_start: bool, preserve_link: bool = True, place: ParagraphPlace = _PLAIN_PLACE
) -> bool:
    """Say whether replacing ``find``, matched at ``target``, with ``text`` would leave the doc as it is.

    The same characters still change the doc when the write turns them into a link, a bullet or a heading, or drops the old link.
    """
    words = short_links_as_words(find)
    if text not in (find, words) or not preserve_link:
        return False
    # The match may be of find as typed, or with each [[WORDS]] in it as WORDS. In the second case the doc already holds the words.
    for found in dict.fromkeys((text, words)):
        new = parse_new_text(found, place, at_start=at_paragraph_start)
        # A "- " or a number found as the mark of a real item isn't text in the doc, so the match is as long as the words without it.
        is_restyled = new.links or new.headings or new.numbers.new_lists or new.numbers.off_list
        if not is_restyled and target.end_index - target.start_index == utf16_len(new.plain):
            return True
    return False


def _goes_above(lines: list[str], place: ParagraphPlace, *, last_line_ends_paragraph: bool, ends_list: bool = False) -> bool:
    """Whether the text is whole lines right above a heading or a list, or with ends_list any list item, which leave that paragraph as it is."""
    is_whole_lines = len(lines) > 1 and (not last_line_ends_paragraph or not lines[-1])
    return place.at_start and (place.in_heading or place.starts_list or ends_list and place.bulleted) and is_whole_lines


def heading_lines_after_write(
    plain_text: str, *, list_lines: Collection[int], headings: Collection[int], place: ParagraphPlace, last_line_ends_paragraph: bool
) -> set[int]:
    """The lines of the new text that are in a heading or title once build_list_paragraph_requests has run."""
    lines = plain_text.split("\n")
    last = len(lines) - 1
    found = set(headings)
    goes_above = _goes_above(lines, place, last_line_ends_paragraph=last_line_ends_paragraph)
    if place.in_heading and 0 not in list_lines and not goes_above:
        found.add(0)
    keeps_last_line = last == 0 or goes_above or not last_line_ends_paragraph
    if place.in_heading and last not in list_lines and keeps_last_line:
        found.add(last)
    return found


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
