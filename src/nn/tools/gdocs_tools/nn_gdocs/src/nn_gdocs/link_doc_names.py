"""Make the names of NN docs that are already in a doc's text links to those docs, in one write that changes no words.

doc_name_links finds the names, as it does in new text; this module says which of the doc's text it must leave alone.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from nn_gdocs.build_text_requests__common import _api_range, build_link_request
from nn_gdocs.cold_read_check import cold_read_line
from nn_gdocs.doc_and_folder_ids__common import doc_url, extract_folder_id
from nn_gdocs.doc_body_elements__common import CODE_BLOCK_EDGE, _iter_paragraph_elements, select_tab, utf16_len
from nn_gdocs.doc_header_lines__common import resolve_write_mode
from nn_gdocs.doc_name_links import DocNameLinker, InlineLinkSpan, delete_kept_titles
from nn_gdocs.doc_paragraph_marks__common import _HEADING_STYLES, fence_after
from nn_gdocs.doc_paragraph_place__common import TextAround, _code_block_ranges, _paragraph_text
from nn_gdocs.doc_text_index import _is_contiguous_span, build_char_index_map, text_snippet
from nn_gdocs.doc_text_styles__common import _is_monospace_font
from nn_gdocs.google_docs_client import WriteResult, doc_name_linker
from nn_gdocs.nn_agents_config import nn_folder, website_docs
from nn_gdocs.nn_gdocs_errors import SuggestTagRefusedError
from nn_gdocs.pages_with_file_as_home import read_pages_by_doc, refuse_if_home_is_file, why_home_is_file
from nn_gdocs.print_cli_result__common import DOC_HELP, CommandList, _print_json, _print_reasons

if TYPE_CHECKING:
    from nn_gdocs.google_docs_client import GoogleDocsClient


def _must_stay(run: dict[str, Any]) -> bool:
    """Whether a text run is linked already, is code by its font, or has a pending suggestion on it."""
    style = run.get("textStyle") or {}
    font = (style.get("weightedFontFamily") or {}).get("fontFamily")
    return bool(style.get("link")) or _is_monospace_font(font) or any(value for key, value in run.items() if key.startswith("suggested"))


def _links_in_paragraph(
    element: dict[str, Any], names: DocNameLinker, *, fence: str | None, code_blocks: list[tuple[int, int]], tab_id: str | None
) -> list[tuple[dict[str, Any], dict[str, str]]]:
    text, starts, ends, containers, *_ = build_char_index_map([element], skip_suggested_deletions=False)
    chars: list[int] = []  # for each UTF-16 unit of the text, the number of the character that it is part of
    for n, ch in enumerate(text):
        chars.extend([n] * utf16_len(ch))
    stays = list(code_blocks)  # the doc indexes of what is to be left alone
    for part in element["paragraph"].get("elements") or []:
        if _must_stay(part.get("textRun") or {}):
            stays.append((part["startIndex"], part["endIndex"]))
    kept = [InlineLinkSpan(unit, unit + 1, "") for unit, n in enumerate(chars) if any(first <= starts[n] < last for first, last in stays)]
    found = []
    # A soft line break also ends a line of code, and is as long as a real one.
    for link in names.at(TextAround(fence=fence))(text.replace("\x0b", "\n"), kept, ()).links:
        first, last = chars[link.utf16_start], chars[link.utf16_end - 1]
        length = last + 1 - first
        if _is_contiguous_span(first, length, starts, ends, containers):  # else a picture or a code block's edge is in the middle
            request = build_link_request(_api_range(starts[first], ends[last], tab_id), {"url": link.url})
            found.append((request, {"title": text[first : last + 1], "url": link.url, "context": text_snippet(text, first, length)}))
    return found


def _find_links(body: list[dict[str, Any]], names: DocNameLinker, tab_id: str | None) -> list[tuple[dict[str, Any], dict[str, str]]]:
    """The links to make in a tab's text: the request for each, and what the result says of it."""
    found: list[tuple[dict[str, Any], dict[str, str]]] = []
    code_blocks = _code_block_ranges(body)
    fence: str | None = None
    for block in body:
        for element in _iter_paragraph_elements([block]):
            if (element["paragraph"].get("paragraphStyle") or {}).get("namedStyleType") not in _HEADING_STYLES:
                found += _links_in_paragraph(element, names, fence=fence, code_blocks=code_blocks, tab_id=tab_id)
        # As for new text: marks in a table, or in one of Google's own code blocks, open and close no fence.
        if "paragraph" in block and not any(first <= block.get("startIndex", 0) < last for first, last in code_blocks):
            fence = fence_after(_paragraph_text(block).replace(CODE_BLOCK_EDGE, ""), fence)
    return found


def _why_left_alone(doc_id: str, names: DocNameLinker, *, is_suggest: bool) -> str | None:
    """Why an unattended run mustn't touch the doc, or None."""
    if title := read_pages_by_doc().get(doc_id):
        return why_home_is_file(title)
    if doc_id in website_docs():
        return "it is published on a website (website_docs in nn-agents.json)"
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
    if not unattended:
        refuse_if_home_is_file(doc_id)
    else:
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
    if unattended and (why := _why_left_alone(doc_id, names, is_suggest=is_suggest)):
        reason = f"No names are linked in {doc_id}, because {why}. Nothing needs to be done."
        return {**result.to_dict(), "output_state": "refused", "reasons": [reason], "link_state": "left_alone", "links": [], "warnings": []}

    doc_tab, resolved_tab_id = select_tab(raw, tab_id=effective_tab, id_only=tab_id_only)
    found = _find_links(doc_tab.get("body", {}).get("content", []), names, resolved_tab_id)
    if names.load_error:
        raise ValueError(f"No name was linked in {doc_id}, because {names.load_error}. Try again.")
    result.changed = bool(found)
    if found and not dry_run:
        written = client.batch_update(
            doc_id, {"requests": [request for request, _ in found], "writeControl": {"requiredRevisionId": raw["revisionId"], "writeMode": "EDIT"}}
        )
        result = replace(written, cold_read=cold_read_line(raw))
    return {
        **result.to_dict(),
        "links": [link for _, link in found],
        **({"link_state": "linked" if found else "nothing_to_link"} if unattended else {}),
        "warnings": names.warnings,
    }


def add_link_doc_names_command(sub: CommandList) -> None:
    ln = sub.add_parser(
        "link_doc_names",
        help="Make the names of NN docs that are already in one tab's text (default: first tab) links to those docs.",
        description=(
            "Make each name of an NN doc in one tab's text a link to that doc. No words change; existing links, headings, code, paths and pending suggestions "
            "stay as they are. The result's links list says what was linked. "
            "Exit 0 if done (or nothing to link), 1 if doc/tab not found, the doc is a #suggest doc or it changed, 2 on error."
        ),
    )
    ln.add_argument("doc", help=DOC_HELP)
    ln.add_argument("--tab", help="Optional tab ID or title.")
    ln.add_argument("--dry-run", action="store_true", help="List the names that would be linked, without modifying the doc.")
    ln.add_argument(
        "--unattended",
        action="store_true",
        help="For a program that runs this again and again: works on the first tab, also links a name again whose link someone took off, and gives a link_state: "
        "linked, nothing_to_link, or left_alone (exit 1) for a #suggest doc, a website doc or one outside the NN folder.",
    )
    ln.set_defaults(run=_run_link_doc_names)


def _run_link_doc_names(client: GoogleDocsClient, args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    if args.unattended and args.tab is not None:
        parser.error("--unattended works on the first tab, so it can't go with --tab.")
    linked = link_doc_names(client, args.doc, tab_id=args.tab, dry_run=args.dry_run, unattended=args.unattended)
    _print_json(linked)
    if linked.get("link_state") != "left_alone":
        return 0
    _print_reasons(linked)
    return 1


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
