"""Find the lines that a write should have made a bullet, a numbered item or a heading, but that the doc read after it doesn't show as one."""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from typing import Any, NamedTuple

from nn_gdocs.doc_change_parts__common import _Located, _overlaps
from nn_gdocs.doc_paragraph_marks__common import _HEADING_STYLES, _is_numbered
from nn_gdocs.find_new_suggestions__common import follow_requests
from nn_gdocs.write_mode__common import WriteMode

_SHOWN_CHARS = 60


class LineWithoutKind(NamedTuple):
    words: str  # that the line starts with
    kind: str  # that it should have, as paragraph_kind_set names it, or number

    def __str__(self) -> str:
        name = {"bullet": "a bullet", "number": "a numbered item", "normal_text": "normal text"}.get(self.kind) or f"a heading of level {self.kind[1:]}"
        return f"{json.dumps(self.words, ensure_ascii=False)} is not {name}"


def missing_kinds_warning(index: int, missing: list[LineWithoutKind], *, may_set_kind: bool) -> str:
    """Tell the caller of a doc_change_list which lines change ``index`` left without their kind. ``may_set_kind``: whether paragraph_kind_set can help."""
    changes = [{"op": "paragraph_kind_set", "find": line.words, "kind": line.kind} for line in missing if line.words and line.kind != "number"]
    what_to_do = "Tell tools_manager."
    if may_set_kind and changes:
        what_to_do = f"Send this list instead: {json.dumps(changes, ensure_ascii=False)}. If a change in it is unverified too, tell tools_manager."
        what_to_do += " Also tell tools_manager of the missing numbers." if any(line.kind == "number" for line in missing) else ""
    return f"change {index}: the write went through and the words are in the doc, but {'; '.join(map(str, missing))}. Don't send the words again. {what_to_do}"


def lines_without_kind(loc: _Located, doc_tab: dict[str, Any], text_start: int, write_mode: WriteMode) -> list[LineWithoutKind]:
    """Each paragraph that the requests of ``loc`` asked Google to give a kind, and that doesn't have it.

    ``doc_tab`` is the tab read after the write, and ``text_start`` the index of the change's new text in it. A line that the requests leave plain, or
    that keeps the kind that it had, isn't looked at.
    """
    followed = follow_requests(loc, write_mode)
    shift = text_start - followed.first_char  # from the changes in front of this one
    lists = doc_tab.get("lists") or {}
    missing: list[LineWithoutKind] = []
    for element in doc_tab.get("body", {}).get("content", []):
        if "paragraph" not in element:
            continue
        paragraph, span = element["paragraph"], (element.get("startIndex", 0), element["endIndex"])
        asked_style = asked_list = ""  # what the last request for this paragraph asked for
        for start, end, request in followed.styled:
            if not _overlaps(span, (start + shift, end + shift)):
                continue
            if new_list := request.get("createParagraphBullets"):
                asked_list = "number" if new_list["bulletPreset"].startswith("NUMBERED") else "bullet"
            elif "deleteParagraphBullets" in request:
                asked_list = ""
            elif "namedStyleType" in request["updateParagraphStyle"]["fields"]:
                asked_style = request["updateParagraphStyle"]["paragraphStyle"].get("namedStyleType", "")
        kinds = {"number" if _is_numbered(bullet, lists) else "bullet" for bullet in _bullets_of(paragraph)}
        if asked_list and asked_list not in kinds:
            missing.append(LineWithoutKind(_words(paragraph), asked_list))
        if asked_style in _HEADING_STYLES and asked_style not in _named_styles_of(paragraph):
            missing.append(LineWithoutKind(_words(paragraph), f"h{asked_style[-1]}"))
    return missing


def _bullets_of(paragraph: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """The bullet that a paragraph has, and those that suggestions give it."""
    for holder in (paragraph, *(paragraph.get("suggestedBulletChanges") or {}).values()):
        if isinstance(bullet := holder.get("bullet"), dict) and bullet.get("listId"):  # a suggestion that takes a bullet away has {}
            yield bullet


def _named_styles_of(paragraph: dict[str, Any]) -> set[str]:
    holders = (paragraph, *(paragraph.get("suggestedParagraphStyleChanges") or {}).values())
    return {str((holder.get("paragraphStyle") or {}).get("namedStyleType") or "") for holder in holders}


def _words(paragraph: dict[str, Any]) -> str:
    """The first words of the paragraph, without those that are pending deletion."""
    runs = [run.get("textRun") or {} for run in paragraph.get("elements") or []]
    text = "".join(str(run.get("content") or "") for run in runs if not run.get("suggestedDeletionIds")).strip()
    return text[:_SHOWN_CHARS].rstrip()


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs doc_change_list_apply --help\n")
    sys.exit(2)
