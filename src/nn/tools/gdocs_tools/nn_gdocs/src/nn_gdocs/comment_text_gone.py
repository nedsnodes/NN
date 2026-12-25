"""Say of each comment whether the text it is attached to is gone from the doc.

comment_thread_sweep closes a thread early on this answer, so any doubt counts as "still there".
"""

from __future__ import annotations

import html
import sys
import unicodedata
from collections.abc import Iterator
from typing import Any


def comments_with_text_gone(raw: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the doc's comments, each with text_gone: True only if it has lost its place and its quoted text is in no tab.

    ``raw`` is the whole doc, read with comments and with suggestions inline. Both tests are needed: an edit
    can change the quoted text and leave the comment attached, or detach the comment and leave the text.
    The text is looked for as the doc shows it, with all pending suggestions accepted, and with all rejected.
    """
    comments = raw.get("comments") or []
    tabs = list(_document_tabs(raw.get("tabs") or []))
    if not comments or not tabs:
        return [{**comment, "text_gone": False} for comment in comments]
    attached = {
        anchor_id
        for tab in tabs
        for anchor_id, anchor in (tab.get("commentAnchors") or {}).items()
        if any(int(span.get("endIndex", 0)) > int(span.get("startIndex", 0)) for span in anchor.get("ranges") or [])
    }
    left_out = (None, "suggestedDeletionIds", "suggestedInsertionIds")
    tab_texts = [_comparable("".join(_texts(tab, skip))) for tab in tabs for skip in left_out]

    def is_gone(comment: dict[str, Any]) -> bool:
        # Google gives the quote as HTML, with entities such as &amp;, but the doc's own text as it is. Both forms of the quote
        # are looked for, since a doc can also hold a typed &amp;.
        given = str(comment.get("plainTextQuote") or "")
        quotes = [_comparable(given), _comparable(html.unescape(given))]
        if not comment.get("anchorId") or not all(quotes) or comment["anchorId"] in attached:
            return False
        return not any(quote in text for quote in quotes for text in tab_texts)

    return [{**comment, "text_gone": is_gone(comment)} for comment in comments]


def _document_tabs(tabs: list[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    for tab in tabs:
        if tab.get("documentTab"):
            yield tab["documentTab"]
        yield from _document_tabs(tab.get("childTabs") or [])


def _texts(node: Any, skip: str | None) -> Iterator[str]:
    """Yield the text in ``node`` in doc order, with tables, headers, footnotes and smart chips, without what has the ``skip`` key."""
    if isinstance(node, list):
        for item in node:
            yield from _texts(item, skip)
    elif isinstance(node, dict) and not (skip and node.get(skip)):
        for key, value in node.items():
            if skip and isinstance(value, dict) and value.get(skip):
                continue
            if key == "textRun":
                yield str(value.get("content") or "")
            elif key == "person":
                properties = value.get("personProperties") or {}
                yield str(properties.get("name") or properties.get("email") or "")
            elif key == "richLink":
                yield str((value.get("richLinkProperties") or {}).get("title") or "")
            elif key == "dateElement":
                yield str((value.get("dateElementProperties") or {}).get("displayText") or "")
            else:
                yield from _texts(value, skip)


def _comparable(text: str) -> str:
    """Drop whitespace, and the control and private-use characters Google puts in for things that aren't text."""
    return "".join(ch for ch in text if not ch.isspace() and unicodedata.category(ch)[0] != "C")


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
