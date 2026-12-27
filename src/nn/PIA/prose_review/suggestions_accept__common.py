"""The text that nn-gdocs read gives, as it will be once every pending suggestion is accepted.

remove_suggestion_markers, in gdocs_tools, does the opposite: it gives the text without the suggestions.
"""

from __future__ import annotations

import re
import sys
from typing import NamedTuple

# What a marker holds: anything, with brackets only in pairs. In it, a link [[NAME]] nests two deep.
_IN_BRACKETS = r"(?:[^\[\]]|\[(?:[^\[\]]|\[[^\[\]]*\])*\])*"
_DELETION = rf"\[-SUGGESTED_DEL:{_IN_BRACKETS}\]"
_MARKER_RE = re.compile(rf"(?P<deletion>{_DELETION})|\[\+SUGGESTED_INS:(?P<insertion>{_IN_BRACKETS})\]|\[[+-]SUGGESTED_LINK:(?P<link>{_IN_BRACKETS})\]")
_LINE_MARKS = r"[ \t#|-]*"  # what nn-gdocs read adds to a heading, a list item or a table's row
_DELETED_LINE_RE = re.compile(rf"^{_LINE_MARKS}(?:{_DELETION}{_LINE_MARKS})+$", re.MULTILINE)


class DocPart(NamedTuple):
    text: str
    is_suggested: bool  # with an empty text, this is a place where a deletion is suggested


def split_at_suggestions(text: str) -> list[DocPart]:
    """The accepted text in parts. A line with nothing but suggested deletions becomes empty: its bullet or its table cells go too."""
    text = _DELETED_LINE_RE.sub(lambda line: "".join(re.findall(_DELETION, line[0])), text)
    parts, done = [], 0
    for marker in _MARKER_RE.finditer(text):
        parts.append(DocPart(text[done : marker.start()], False))
        if marker["link"] is not None:
            parts.append(DocPart(marker["link"], False))
        else:
            parts.append(DocPart(marker["insertion"] or "", True))
        done = marker.end()
    return [*parts, DocPart(text[done:], False)]


def accept_suggestions(text: str) -> str:
    return "".join(part.text for part in split_at_suggestions(text))


if __name__ == "__main__":
    sys.stderr.write("suggestions_accept__common is a module for other programs; it has no command.\n")
    sys.exit(2)
