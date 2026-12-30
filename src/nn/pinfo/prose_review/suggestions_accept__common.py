"""The text that nn-gdocs read gives, as it will be once every pending suggestion is accepted.

remove_suggestion_markers, in gdocs_tools, does the opposite: it gives the text without the suggestions.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Collection
from typing import NamedTuple

# What a marker holds if we don't know the suggestions: anything, with brackets only in pairs. In it, a link [[NAME]] nests two deep.
_IN_BRACKETS = r"(?:[^\[\]]|\[(?:[^\[\]]|\[[^\[\]]*\])*\])*"
_LINE_MARKS = r"[ \t#|-]*"  # what nn-gdocs read adds to a heading, a bullet or a table's row
_ITEM_NUMBER = r"(?:\d+\. )?"  # and to a numbered list item


class DocPart(NamedTuple):
    text: str
    is_suggested: bool  # with an empty text, this is a place where a deletion is suggested
    has_suggested_link: bool = False  # only the link of these words is to change


def split_at_suggestions(text: str, suggested_texts: Collection[str] | None = None) -> list[DocPart]:
    """The accepted text in parts. A line with nothing but suggested deletions becomes empty: its bullet or its table cells go too.

    suggested_texts: the text of each entry in read's field suggestions. With it, only a marker that holds one of them
    counts, so that a marker quoted in the doc stays, and one that holds a lone bracket is found.
    """
    held = _IN_BRACKETS if suggested_texts is None else _any_of_these(suggested_texts)
    deletion = rf"\[-SUGGESTED_DEL:{held}\]"
    marker_re = re.compile(rf"{deletion}|\[\+SUGGESTED_INS:(?P<insertion>{held})\]|\[[+-]SUGGESTED_LINK:(?P<link>{held})\]")
    deleted_line_re = re.compile(rf"^{_ITEM_NUMBER}{_LINE_MARKS}(?:{deletion}{_LINE_MARKS})+$", re.MULTILINE)
    text = deleted_line_re.sub(lambda line: "".join(re.findall(deletion, line[0])), text)
    parts, done = [], 0
    for marker in marker_re.finditer(text):
        parts.append(DocPart(text[done : marker.start()], False))
        if marker["link"] is not None:
            parts.append(DocPart(marker["link"], False, has_suggested_link=True))
        else:
            parts.append(DocPart(marker["insertion"] or "", True))
        done = marker.end()
    return [*parts, DocPart(text[done:], False)]


def _any_of_these(texts: Collection[str]) -> str:
    """A pattern for one of these texts as read shows it in a marker: without its line break, perhaps as a link, and with \\| for | in a table."""
    shown = sorted({text.removesuffix("\n") for text in texts} - {""}, key=len, reverse=True)
    words = "|".join(re.escape(text).replace(r"\|", r"\\?\|") for text in shown)
    return rf"(?:\[(?:{words})\]\(\S*?\)|\[\[(?:{words})\]\]|(?:{words}))" if shown else "(?!)"


def accept_suggestions(text: str, suggested_texts: Collection[str] | None = None) -> str:
    """suggested_texts: as split_at_suggestions takes them."""
    return "".join(part.text for part in split_at_suggestions(text, suggested_texts))


if __name__ == "__main__":
    sys.stderr.write("suggestions_accept__common is a module for other programs; it has no command.\n")
    sys.exit(2)
