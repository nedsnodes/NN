"""Find the lines that a write should have made a bullet, a numbered item or a heading, but that the doc read after it doesn't show as one."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from typing import Any

from nn_gdocs.doc_change_parts__common import _Located, _overlaps
from nn_gdocs.doc_paragraph_marks__common import _HEADING_STYLES, _is_numbered
from nn_gdocs.find_new_suggestions__common import follow_requests
from nn_gdocs.write_mode__common import WriteMode

_SHOWN_CHARS = 60


def lines_without_kind(loc: _Located, doc_tab: dict[str, Any], text_start: int, write_mode: WriteMode) -> list[str]:
    """What is missing, such as '"some words" is not a bullet', for each paragraph that the requests of ``loc`` asked Google to give a kind.

    ``doc_tab`` is the tab read after the write, and ``text_start`` the index of the change's new text in it. A line that the requests leave plain, or
    that keeps the kind that it had, isn't looked at.
    """
    followed = follow_requests(loc, write_mode)
    shift = text_start - followed.first_char  # from the changes in front of this one
    lists = doc_tab.get("lists") or {}
    missing: list[str] = []
    for element in doc_tab.get("body", {}).get("content", []):
        if "paragraph" not in element:
            continue
        paragraph, span = element["paragraph"], (element.get("startIndex", 0), element["endIndex"])
        asked_style = asked_list = ""  # what the last request for this paragraph asked for
        for start, end, request in followed.styled:
            if not _overlaps(span, (start + shift, end + shift)):
                continue
            if new_list := request.get("createParagraphBullets"):
                asked_list = "numbered item" if new_list["bulletPreset"].startswith("NUMBERED") else "bullet"
            elif "deleteParagraphBullets" in request:
                asked_list = ""
            elif "namedStyleType" in request["updateParagraphStyle"]["fields"]:
                asked_style = request["updateParagraphStyle"]["paragraphStyle"].get("namedStyleType", "")
        kinds = {"numbered item" if _is_numbered(bullet, lists) else "bullet" for bullet in _bullets_of(paragraph)}
        if asked_list and asked_list not in kinds:
            missing.append(f"{_words(paragraph)} is not a {asked_list}")
        if asked_style in _HEADING_STYLES and asked_style not in _named_styles_of(paragraph):
            missing.append(f"{_words(paragraph)} is not a heading of level {asked_style[-1]}")
    return missing


def _bullets_of(paragraph: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """The bullet that a paragraph has, and those that suggestions give it."""
    for holder in (paragraph, *(paragraph.get("suggestedBulletChanges") or {}).values()):
        if isinstance(bullet := holder.get("bullet"), dict):
            yield bullet


def _named_styles_of(paragraph: dict[str, Any]) -> set[str]:
    holders = (paragraph, *(paragraph.get("suggestedParagraphStyleChanges") or {}).values())
    return {str((holder.get("paragraphStyle") or {}).get("namedStyleType") or "") for holder in holders}


def _words(paragraph: dict[str, Any]) -> str:
    """The paragraph's words in quotes, without those that are pending deletion."""
    runs = [run.get("textRun") or {} for run in paragraph.get("elements") or []]
    text = "".join(str(run.get("content") or "") for run in runs if not run.get("suggestedDeletionIds")).strip()
    return f'"{text if len(text) <= _SHOWN_CHARS else text[:_SHOWN_CHARS] + "…"}"'


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs doc_change_list_apply --help\n")
    sys.exit(2)
