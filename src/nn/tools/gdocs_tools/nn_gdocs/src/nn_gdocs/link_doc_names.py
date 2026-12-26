"""Make the names of NN docs that are already in a doc's text links to those docs, in one write that changes no words.

doc_name_links finds the names, as it does in new text; this module says which of the doc's text it must leave alone.
For a program that runs it again and again (unattended), it also keeps a record of each doc's links, so that a link which
someone takes off stays off.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from nn_gdocs.cold_read_check import cold_read_line
from nn_gdocs.doc_name_links import DocNameLinker, InlineLinkSpan, delete_kept_titles, state_folder, write_state_json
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
from nn_gdocs.google_docs_client import WriteResult, _api_range, doc_name_linker, doc_url, extract_folder_id
from nn_gdocs.nn_agents_config import nn_folder, scratchpad_id, website_docs
from nn_gdocs.nn_gdocs_errors import SuggestTagRefusedError

if TYPE_CHECKING:
    from nn_gdocs.google_docs_client import GoogleDocsClient

_WORDS_AROUND_CHARS = 20
_SCRATCHPAD_ARCHIVE_TITLE = "NN Scratchpad Archive"  # scratchpad_entries_archive titles its docs so


@dataclass(frozen=True)
class _PlacedName:
    """A title in the doc's text, linked or not, with the text on both sides of it in its paragraph."""

    title: str
    before: str
    after: str


@dataclass(frozen=True)
class _NameToLink:
    start: int  # doc indexes
    end: int
    url: str
    context: str
    placed: _PlacedName


@dataclass
class _LinkRecord:
    """What the last unattended run left in a doc: its links on names, and the titles whose link someone took off."""

    links: list[_PlacedName] = field(default_factory=list)
    taken_off: list[str] = field(default_factory=list)


def _record_path(doc_id: str) -> Path:
    return state_folder() / "doc_links" / f"{doc_id}.json"


def _load_record(doc_id: str) -> _LinkRecord:
    path = _record_path(doc_id)
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        record = _LinkRecord([_PlacedName(*link) for link in saved["links"]], saved["taken_off"])
        if not all(isinstance(part, str) for link in saved["links"] for part in link) or not all(isinstance(title, str) for title in saved["taken_off"]):
            raise TypeError("it holds something other than text")
    except FileNotFoundError:
        return _LinkRecord()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ValueError(
            f"No name was linked in {doc_id}, because the record of its links, {path}, can't be used ({type(exc).__name__}: {exc}). "
            "tools_manager: repair the file or delete it. Without it, links that people took off come back."
        ) from exc
    return record


def _save_record(doc_id: str, record: _LinkRecord, links_added: int) -> None:
    path = _record_path(doc_id)
    try:
        write_state_json(path, {"links": [[link.title, link.before, link.after] for link in record.links], "taken_off": record.taken_off})
    except OSError as exc:
        raise RuntimeError(
            f"{links_added or 'No'} links were added in {doc_id}, but the record of its links, {path}, couldn't be written ({type(exc).__name__}: {exc}). "
            "Make the file writable and run this again; until then, a link that someone takes off may come back."
        ) from exc


def _titles_taken_off(record: _LinkRecord, linked: list[_PlacedName], plain: list[_PlacedName]) -> list[str]:
    """The record's titles, and those that stand plain where the record has a link that is gone."""
    gone = Counter(record.links) - Counter(linked)
    return sorted({*record.taken_off, *(name.title for name in plain if name in gone)})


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


def _names_in_paragraph(
    element: dict[str, Any], names: DocNameLinker, *, fence: str | None, code_blocks: list[tuple[int, int]]
) -> tuple[list[_NameToLink], list[_PlacedName]]:
    """The names to link, and the names that are links already."""
    text = ""
    indices: list[int] = []  # the doc index of each UTF-16 unit of the text, which leaves out the edges of code blocks
    kept: list[InlineLinkSpan] = []
    linked: list[InlineLinkSpan] = []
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
        if (url := ((run.get("textStyle") or {}).get("link") or {}).get("url")) and not _is_pending(run):
            if linked and linked[-1].utf16_end == first_unit and linked[-1].url == url:  # bold on a part of a link splits it
                first_unit = linked.pop().utf16_start
            linked.append(InlineLinkSpan(first_unit, len(indices), url))
    units = text.encode("utf-16-le")

    def words(start: int, end: int) -> str:
        return units[2 * start : 2 * end].decode("utf-16-le")

    def placed(span: InlineLinkSpan) -> _PlacedName:
        before, after = words(0, span.utf16_start), words(span.utf16_end, len(indices))
        return _PlacedName(words(span.utf16_start, span.utf16_end), before[-_WORDS_AROUND_CHARS:], after[:_WORDS_AROUND_CHARS])

    to_link = []
    # A soft line break also ends a line of code, and is as long as a real one.
    for link in names.at(TextAround(fence=fence))(text.replace("\x0b", "\n"), kept, ()).links:
        start, end = indices[link.utf16_start], indices[link.utf16_end - 1] + 1
        if end - start != link.utf16_end - link.utf16_start:  # a picture or a code block's edge is in the middle
            continue
        name = placed(link)
        context = text_snippet(text, len(words(0, link.utf16_start)), len(name.title))
        to_link.append(_NameToLink(start, end, link.url, context, name))
    return to_link, [name for link in linked if names.is_link_to_its_title((name := placed(link)).title, link.url)]


def _find_names(body: list[dict[str, Any]], names: DocNameLinker) -> tuple[list[_NameToLink], list[_PlacedName]]:
    """The names to link in a tab's text, and the names in it that are links already."""
    to_link: list[_NameToLink] = []
    linked: list[_PlacedName] = []
    code_blocks = _code_block_ranges(body)
    fence: str | None = None
    for block in body:
        for element in _settled_paragraphs([block]):
            if (element["paragraph"].get("paragraphStyle") or {}).get("namedStyleType") in _HEADING_STYLES:
                continue
            found, already = _names_in_paragraph(element, names, fence=fence, code_blocks=code_blocks)
            to_link += found
            linked += already
        # As for new text: marks in a table, or in one of Google's own code blocks, open and close no fence.
        if "paragraph" in block and not any(first <= block.get("startIndex", 0) < last for first, last in code_blocks):
            fence = fence_after(_paragraph_text(block).replace(CODE_BLOCK_EDGE, ""), fence)
    return to_link, linked


def _why_left_alone(doc_id: str, title: str, names: DocNameLinker, *, is_suggest: bool) -> str | None:
    """Why an unattended run mustn't touch the doc, or None."""
    if doc_id in website_docs():
        return "it is published on a website (website_docs in nn-agents.json)"
    if doc_id == scratchpad_id() or title.startswith(_SCRATCHPAD_ARCHIVE_TITLE):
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
    result = WriteResult(
        changed=False, dry_run=dry_run, document_id=doc_id, url=doc_url(doc_id), write_mode="EDIT", revision_id=raw.get("revisionId"), last_edit=None
    )
    if unattended and (why := _why_left_alone(doc_id, title, names, is_suggest=is_suggest)):
        reason = f"No names are linked in {doc_id}, because {why}. Nothing needs to be done."
        return {**result.model_dump(), "output_state": "refused", "reasons": [reason], "link_state": "left_alone", "links": [], "taken_off": [], "warnings": []}

    doc_tab, resolved_tab_id = select_tab(raw, tab_id=effective_tab, id_only=tab_id_only)
    links, linked = _find_names(doc_tab.get("body", {}).get("content", []), names)
    if names.load_error:
        raise ValueError(f"No name was linked in {doc_id}, because {names.load_error}. Try again.")
    taken_off: list[str] = []
    if unattended:
        taken_off = _titles_taken_off(_load_record(doc_id), linked, [link.placed for link in links])
        links = [link for link in links if link.placed.title not in taken_off]

    result.changed = bool(links)
    if links and not dry_run:
        # Links change no words, so #last_edit stays.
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
        result = written.model_copy(update={"last_edit": None, "cold_read": cold_read_line(raw)})
    if unattended and not dry_run:
        _save_record(doc_id, _LinkRecord([*linked, *(link.placed for link in links)], taken_off), len(links))
    return {
        **result.model_dump(),
        "links": [{"title": link.placed.title, "url": link.url, "context": link.context} for link in links],
        **({"link_state": "linked" if links else "nothing_to_link", "taken_off": taken_off} if unattended else {}),
        "warnings": names.warnings,
    }


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
