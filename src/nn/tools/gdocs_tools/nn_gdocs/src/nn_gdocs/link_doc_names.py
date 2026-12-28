"""Make the names of NN docs that are already in a doc's text links to those docs, in one write that changes no words.

doc_name_links finds the names, as it does in new text; this module says which of the doc's text it must leave alone.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from nn_gdocs.build_text_requests__common import _api_range
from nn_gdocs.cold_read_check import cold_read_line
from nn_gdocs.doc_and_folder_ids__common import doc_url, extract_folder_id
from nn_gdocs.doc_body_elements__common import CODE_BLOCK_EDGE, _has_deletion_marker, _has_insertion_marker, select_tab, utf16_len
from nn_gdocs.doc_header_lines__common import resolve_write_mode
from nn_gdocs.doc_name_links import DocNameLinker, InlineLinkSpan, delete_kept_titles
from nn_gdocs.doc_paragraph_marks__common import _HEADING_STYLES, fence_after
from nn_gdocs.doc_paragraph_place__common import TextAround, _code_block_ranges, _paragraph_text
from nn_gdocs.doc_text_index import text_snippet
from nn_gdocs.doc_text_styles__common import _is_monospace_font
from nn_gdocs.google_docs_client import WriteResult, doc_name_linker
from nn_gdocs.nn_agents_config import nn_folder, scratchpad_id, website_docs
from nn_gdocs.nn_gdocs_errors import SuggestTagRefusedError

if TYPE_CHECKING:
    from nn_gdocs.google_docs_client import GoogleDocsClient

SCRATCHPAD_ARCHIVE_TITLE = "NN Scratchpad Archive"


@dataclass(frozen=True)
class _NameToLink:
    start: int  # doc indexes
    end: int
    url: str
    title: str
    context: str


def _is_pending(obj: dict[str, Any]) -> bool:
    return _has_insertion_marker(obj) or _has_deletion_marker(obj)


def _settled_paragraphs(content: list[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    """Every paragraph, tables' cells included, except in a table, row or cell that is only suggested or is pending deletion."""
    for el in content:
        if "paragraph" in el:
            yield el
        elif "table" in el and not _is_pending(el["table"]):
            for row in el["table"].get("tableRows", []):
                for cell in [] if _is_pending(row) else row.get("tableCells", []):
                    if not _is_pending(cell):
                        yield from _settled_paragraphs(cell.get("content", []))


def _must_stay(run: dict[str, Any]) -> bool:
    """Whether a text run is linked already, is code by its font, or has a pending suggestion on it."""
    style = run.get("textStyle") or {}
    font = (style.get("weightedFontFamily") or {}).get("fontFamily")
    return bool(style.get("link")) or _is_monospace_font(font) or any(value for key, value in run.items() if key.startswith("suggested"))


def _names_in_paragraph(element: dict[str, Any], names: DocNameLinker, *, fence: str | None, code_blocks: list[tuple[int, int]]) -> list[_NameToLink]:
    text = ""
    indices: list[int] = []  # the doc index of each UTF-16 unit of the text, which leaves out the edges of code blocks
    kept: list[InlineLinkSpan] = []
    for pe in element["paragraph"].get("elements") or []:
        run = pe.get("textRun") or {}
        index = pe.get("startIndex", 0)
        first_unit = len(indices)
        for ch in run.get("content") or "":
            width = utf16_len(ch)
            if ch != CODE_BLOCK_EDGE:
                if any(first < index < last for first, last in code_blocks):
                    kept.append(InlineLinkSpan(len(indices), len(indices) + width, ""))
                text += ch
                indices.extend(range(index, index + width))
            index += width
        if len(indices) == first_unit:
            continue
        if _must_stay(run):
            kept.append(InlineLinkSpan(first_unit, len(indices), ""))
    units = text.encode("utf-16-le")

    def words(start: int, end: int) -> str:
        return units[2 * start : 2 * end].decode("utf-16-le")

    to_link = []
    # A soft line break also ends a line of code, and is as long as a real one.
    for link in names.at(TextAround(fence=fence))(text.replace("\x0b", "\n"), kept, ()).links:
        start, end = indices[link.utf16_start], indices[link.utf16_end - 1] + 1
        if end - start != link.utf16_end - link.utf16_start:  # a picture or a code block's edge is in the middle
            continue
        title = words(link.utf16_start, link.utf16_end)
        to_link.append(_NameToLink(start, end, link.url, title, text_snippet(text, len(words(0, link.utf16_start)), len(title))))
    return to_link


def _find_names(body: list[dict[str, Any]], names: DocNameLinker) -> list[_NameToLink]:
    """The names to link in a tab's text."""
    to_link: list[_NameToLink] = []
    code_blocks = _code_block_ranges(body)
    fence: str | None = None
    for block in body:
        for element in _settled_paragraphs([block]):
            if (element["paragraph"].get("paragraphStyle") or {}).get("namedStyleType") in _HEADING_STYLES:
                continue
            to_link += _names_in_paragraph(element, names, fence=fence, code_blocks=code_blocks)
        # As for new text: marks in a table, or in one of Google's own code blocks, open and close no fence.
        if "paragraph" in block and not any(first <= block.get("startIndex", 0) < last for first, last in code_blocks):
            fence = fence_after(_paragraph_text(block).replace(CODE_BLOCK_EDGE, ""), fence)
    return to_link


def _why_left_alone(doc_id: str, title: str, names: DocNameLinker, *, is_suggest: bool) -> str | None:
    """Why an unattended run mustn't touch the doc, or None."""
    if doc_id in website_docs():
        return "it is published on a website (website_docs in nn-agents.json)"
    if doc_id == scratchpad_id() or title.startswith(SCRATCHPAD_ARCHIVE_TITLE):
        return "it holds scratchpad entries, which stay as they were posted"
    if not names.knows_doc(doc_id):
        delete_kept_titles(extract_folder_id(nn_folder() or ""))  # someone may have made the doc by hand since the list was kept
        if not names.knows_doc(doc_id):
            return "it isn't in the NN folder"
    return "its header carries #suggest" if is_suggest else None


def link_doc_names(
    client: GoogleDocsClient, doc_id_or_url: str, *, tab_id: str | None = None, dry_run: bool = False, unattended: bool = False
) -> dict[str, Any]:
    """Link the names of NN docs in one tab's text. ``links`` in the result lists them in order.

    A #suggest doc is refused. Unattended, that and the other docs to leave alone give a result with output_state refused.
    """
    doc_id, effective_tab, tab_id_only = client._resolve_doc_and_tab(doc_id_or_url, tab_id)
    if unattended:
        effective_tab, tab_id_only = None, False
    raw = client.get_raw_doc(doc_id, include_comments=False)
    is_suggest = resolve_write_mode(raw, "auto", effective_tab, tab_id_only)[0] == "SUGGEST"
    if is_suggest and not unattended:
        raise SuggestTagRefusedError(
            f"Refusing to link names in {doc_id}: the doc's header carries #suggest, and this command only makes direct edits. "
            f"To suggest a link for one name, run nn-gdocs edit-link {doc_id} --text NAME --url ADDRESS."
        )
    if nn_folder() is None:
        raise ValueError("No NN folder is set (NN_GDOCS_DEFAULT_FOLDER, or folder_id in ~/.config/nn-agents/nn-agents.json), so no names are known.")
    title = str(raw.get("title") or "")
    names = doc_name_linker(client, doc_id=doc_id, doc_title=title, colors_terms=False)
    result = WriteResult(changed=False, dry_run=dry_run, document_id=doc_id, url=doc_url(doc_id), write_mode="EDIT", revision_id=raw.get("revisionId"))
    if unattended and (why := _why_left_alone(doc_id, title, names, is_suggest=is_suggest)):
        reason = f"No names are linked in {doc_id}, because {why}. Nothing needs to be done."
        return {**result.model_dump(), "output_state": "refused", "reasons": [reason], "link_state": "left_alone", "links": [], "warnings": []}

    doc_tab, resolved_tab_id = select_tab(raw, tab_id=effective_tab, id_only=tab_id_only)
    links = _find_names(doc_tab.get("body", {}).get("content", []), names)
    if names.load_error:
        raise ValueError(f"No name was linked in {doc_id}, because {names.load_error}. Try again.")
    result.changed = bool(links)
    if links and not dry_run:
        requests: list[dict[str, Any]] = [
            {
                "updateTextStyle": {
                    "range": _api_range(link.start, link.end, resolved_tab_id),
                    "textStyle": {"link": {"url": link.url}},
                    "fields": "link",
                }
            }
            for link in links
        ]
        written = client.batch_update(doc_id, {"requests": requests, "writeControl": {"requiredRevisionId": raw["revisionId"], "writeMode": "EDIT"}})
        result = written.model_copy(update={"cold_read": cold_read_line(raw)})
    return {
        **result.model_dump(),
        "links": [{"title": link.title, "url": link.url, "context": link.context} for link in links],
        **({"link_state": "linked" if links else "nothing_to_link"} if unattended else {}),
        "warnings": names.warnings,
    }


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
