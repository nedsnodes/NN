"""Where the words of a page's open comments and suggestions stand in its text, because a cut there would take away what people still talk about."""

from __future__ import annotations

import html
import re
import sys
from collections.abc import Sequence
from typing import Any

from nn.pinfo.prose_review.suggestions_accept__common import accept_suggestions, split_at_suggestions

Span = tuple[int, int]  # start and stop; both are the same where a deletion is suggested


def find_suggestions(marked_text: str, suggested_texts: Sequence[str]) -> tuple[str, list[Span]]:
    """The text with every suggestion accepted, and where it is only suggested. marked_text: as nn-gdocs read gives it with --pending_suggestions mark."""
    text, spans = "", []
    for part in split_at_suggestions(marked_text, suggested_texts):
        if part.is_suggested:
            spans.append((len(text), len(text) + len(part.text)))
        text += part.text
    return text, spans


def move_into_accepted_text(spans: Sequence[Sequence[int]], marked_text: str, suggested_texts: Sequence[str]) -> list[Span]:
    """Places in marked_text as places in the text with every suggestion accepted."""
    return [
        (len(accept_suggestions(marked_text[:start], suggested_texts)), len(accept_suggestions(marked_text[:stop], suggested_texts))) for start, stop in spans
    ]


def find_comments(text: str, comments: Sequence[dict[str, Any]]) -> list[Span]:
    """Each place with the words that an open comment is about. If they stand there twice, both count, because nn-gdocs gives only the words."""
    spans = []
    for comment in comments:
        words = re.findall(r"\w+", html.unescape(comment.get("plainTextQuote") or ""))  # the first and the last can be a part of a word
        if words:
            spans += [match.span() for match in re.finditer(r"\W+".join(map(re.escape, words)), text)]
    return spans


if __name__ == "__main__":
    print("open_threads: a library module. Run this tool as: uv run python -m nn.pinfo.prose_review.least_useful_lines_cut", file=sys.stderr)
    sys.exit(2)
