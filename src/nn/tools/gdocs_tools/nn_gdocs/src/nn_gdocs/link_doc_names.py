"""Make the names of NN docs that are already in a doc's text links to those docs, in one write that changes no words.

doc_name_links finds the names, as it does in new text; this module says which of the doc's text it must leave alone.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

from nn_gdocs.cold_read_check import cold_read_line
from nn_gdocs.doc_header_edit import is_header_only
from nn_gdocs.doc_name_links import DocNameLinker, InlineLinkSpan
from nn_gdocs.doc_text_index import (
    _HEADING_STYLES,
    CODE_BLOCK_EDGE,
    TextAround,
    _code_block_ranges,
    _has_deletion_marker,
    _has_insertion_marker,
    _is_monospace_font,
    _paragraph_text,
    fence_after,
    resolve_write_mode,
    select_tab,
    text_snippet,
    utf16_len,
)
from nn_gdocs.google_docs_client import WriteResult, _api_range, doc_name_linker, doc_url, merge_last_edit_stamp_requests, plan_last_edit_stamp
from nn_gdocs.nn_agents_config import nn_folder
from nn_gdocs.nn_gdocs_errors import SuggestTagRefusedError

if TYPE_CHECKING:
    from nn_gdocs.google_docs_client import GoogleDocsClient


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


def _links_in_paragraph(
    element: dict[str, Any], names: DocNameLinker, *, fence: str | None, code_blocks: list[tuple[int, int]]
) -> Iterator[tuple[int, int, dict[str, str]]]:
    """The doc range of each name to link, with what the result says about it."""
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
        if _must_stay(run) and len(indices) > first_unit:
            kept.append(InlineLinkSpan(first_unit, len(indices), ""))
    # A soft line break also ends a line of code, and is as long as a real one.
    for link in names.at(TextAround(fence=fence))(text.replace("\x0b", "\n"), kept, ()).links:
        start, end = indices[link.utf16_start], indices[link.utf16_end - 1] + 1
        if end - start != link.utf16_end - link.utf16_start:  # a picture or a code block's edge is in the middle
            continue
        before = text.encode("utf-16-le")[: 2 * link.utf16_start].decode("utf-16-le")
        title = text.encode("utf-16-le")[2 * link.utf16_start : 2 * link.utf16_end].decode("utf-16-le")
        yield start, end, {"title": title, "url": link.url, "context": text_snippet(text, len(before), len(title))}


def _plan_links(body: list[dict[str, Any]], names: DocNameLinker) -> list[tuple[int, int, dict[str, str]]]:
    links: list[tuple[int, int, dict[str, str]]] = []
    code_blocks = _code_block_ranges(body)
    fence: str | None = None
    for block in body:
        for element in _settled_paragraphs([block]):
            if (element["paragraph"].get("paragraphStyle") or {}).get("namedStyleType") in _HEADING_STYLES:
                continue
            links.extend(_links_in_paragraph(element, names, fence=fence, code_blocks=code_blocks))
        # As for new text: marks in a table, or in one of Google's own code blocks, open and close no fence.
        if "paragraph" in block and not any(first <= block.get("startIndex", 0) < last for first, last in code_blocks):
            fence = fence_after(_paragraph_text(block).replace(CODE_BLOCK_EDGE, ""), fence)
    return links


def link_doc_names(client: GoogleDocsClient, doc_id_or_url: str, *, tab_id: str | None = None, dry_run: bool = False) -> dict[str, Any]:
    """Link the names of NN docs in one tab's text; refused on a #suggest doc. ``links`` in the result lists them in order."""
    doc_id, effective_tab, tab_id_only = client._resolve_doc_and_tab(doc_id_or_url, tab_id)
    raw = client.get_raw_doc(doc_id, include_comments=False)
    where: dict[str, Any] = {"tab_id": effective_tab, "tab_id_only": tab_id_only}
    if resolve_write_mode(raw, "auto", effective_tab, tab_id_only)[0] == "SUGGEST":
        raise SuggestTagRefusedError(
            f"Refusing to link names in {doc_id}: the doc's header carries #suggest, and this command only makes direct edits. "
            f"To suggest a link for one name, run nn-gdocs edit-link {doc_id} --text NAME --url ADDRESS."
        )
    if nn_folder() is None:
        raise ValueError("No NN folder is set (NN_GDOCS_DEFAULT_FOLDER, or folder_id in ~/.config/nn-agents/nn-agents.json), so no names are known.")
    doc_tab, resolved_tab_id = select_tab(raw, tab_id=effective_tab, id_only=tab_id_only)
    body = doc_tab.get("body", {}).get("content", [])
    names = doc_name_linker(client, doc_id=doc_id, doc_title=str(raw.get("title") or ""), colors_terms=False)
    links = _plan_links(body, names)
    if names.load_error:
        raise ValueError(f"No name was linked in {doc_id}, because {names.load_error}. Try again.")

    stamp_info, stamp_range, stamp_requests = plan_last_edit_stamp(
        raw,
        **where,
        has_doc_changes=bool(links),
        header_only=all(is_header_only(body, start, end, "") for start, end, _ in links),
        dry_run=dry_run,
    )
    result = WriteResult(
        changed=bool(links),
        dry_run=dry_run,
        document_id=doc_id,
        url=doc_url(doc_id),
        write_mode="EDIT",
        revision_id=raw.get("revisionId"),
        last_edit=stamp_info,
    )
    if links and not dry_run:
        requests: list[dict[str, Any]] = [
            {"updateTextStyle": {"range": _api_range(start, end, resolved_tab_id), "textStyle": {"link": {"url": link["url"]}}, "fields": "link"}}
            for start, end, link in links
        ]
        # Links move no text, so the stamp may come last wherever it is.
        requests = merge_last_edit_stamp_requests(requests, stamp_requests, stamp_range=stamp_range, main_range=None)
        write_control = {"requiredRevisionId": raw["revisionId"], "writeMode": "EDIT"}
        written = client.batch_update(doc_id, {"requests": requests, "writeControl": write_control})
        result = written.model_copy(update={"last_edit": stamp_info, "cold_read": cold_read_line(raw)})
    return {**result.model_dump(), "links": [link for _, _, link in links], "warnings": names.warnings}


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
