"""Remove the suggestion markers that nn-gdocs read puts in a doc's text, so that it reads as if no pending suggestion were accepted."""

from __future__ import annotations

import re
import sys

_INSERTION_MARKER = "[+SUGGESTED_INS:"
_NEW_LINK_MARKER = "[+SUGGESTED_LINK:"
_MARKERS = (_INSERTION_MARKER, "[-SUGGESTED_DEL:", _NEW_LINK_MARKER, "[-SUGGESTED_LINK:")
_LINK_RE = re.compile(r"\[([^\]]+)\]\(https?://[^)\s]+\)")
_BARE_ITEM_MARK_RE = re.compile(r"^(?:- |\d+\. )\Z", re.MULTILINE)


def _closing_bracket(text: str, start: int) -> int | None:
    """Where the bracket that opens at start is closed; brackets inside it are skipped."""
    depth = 0
    for i in range(start, len(text)):
        depth += {"[": 1, "]": -1}.get(text[i], 0)
        if depth == 0:
            return i
    return None


def drop_bare_item_mark(before: str, after: str) -> str:
    """``before``, but if its last line ends there and has only the - or the number that read shows in front of a list item, without that mark.

    For use where a marker between ``before`` and ``after`` was taken out: an item whose words are all gone has no mark either.
    """
    return _BARE_ITEM_MARK_RE.sub("", before) if after[:1] in ("", "\n") else before


def remove_suggestion_markers(text: str) -> str:
    """The text without what is only suggested; text with a suggested deletion, or a suggested change of its link, stays as it is now."""
    parts = []
    pos = 0
    while pos < len(text):
        marker = next((m for m in _MARKERS if text.startswith(m, pos)), None)
        end = _closing_bracket(text, pos) if marker else None
        if marker and end is not None:
            inner = text[pos + len(marker) : end]
            if marker == _NEW_LINK_MARKER and (link := _LINK_RE.fullmatch(inner)):
                inner = link[1]
            pos = end + 1
            if marker == _INSERTION_MARKER:
                parts = [drop_bare_item_mark("".join(parts), text[pos : pos + 1])]
            else:
                parts.append(inner)
        else:
            next_bracket = text.find("[", pos + 1)
            end = len(text) if next_bracket == -1 else next_bracket
            parts.append(text[pos:end])
            pos = end
    result = "".join(parts)
    return result if not result or result.endswith("\n") else result + "\n"


if __name__ == "__main__":
    sys.stderr.write("remove_suggestion_markers is a module for other programs; it has no command.\n")
    sys.exit(2)
