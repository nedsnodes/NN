"""Find texts in all NN docs, in any letter case, with what doc_change_list_apply needs to change each of them. Writes nothing.

Drive's exports, which don't use the read quota that all Claude agents share, tell which docs may hold a text; only those are read.
"""

from __future__ import annotations

import html
import re
import sys
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, unquote, urlsplit

import httpx

from nn_gdocs.doc_change_list_apply import _overlaps, _suggestion_spans
from nn_gdocs.doc_text_index import (
    _build_char_index_map_with_links,
    _flatten_tabs,
    _is_contiguous_span,
    bulleted_paragraph_starts,
    find_needle_positions,
    resolve_write_mode,
)
from nn_gdocs.google_docs_client import doc_url
from nn_gdocs.junk_doc_check import EXPORTS_AT_ONCE, docs_to_search
from nn_gdocs.nn_agents_config import nn_folder
from nn_gdocs.nn_gdocs_errors import ApiNotFoundError

if TYPE_CHECKING:
    from nn_gdocs.doc_change_list_apply import ChangeMode
    from nn_gdocs.google_docs_client import GoogleDocsClient

_READS_AT_ONCE = 2
_NOT_FOUND = "No NN doc holds any of these texts, apart from what --help says is left out."


def _plain_spaces(text: str) -> str:
    return text.replace("\xa0", " ")


def _matches(text: str, wanted: Sequence[str]) -> list[tuple[int, int]]:
    """Where each of these texts stands, as (start, end), in any letter case, overlaps included."""
    plain = _plain_spaces(text)
    return sorted({(m.start(), m.start() + len(m[1])) for w in wanted for m in re.finditer(f"(?=({re.escape(_plain_spaces(w))}))", plain, re.IGNORECASE)})


def _may_hold(page_html: str, wanted: Sequence[str]) -> bool:
    page = re.sub(r"<style.*?</style>", "", page_html, flags=re.DOTALL)
    page = re.sub(r'<a href="#(?:cmnt|ftnt)[^>]*>.*?</a>', "", page, flags=re.DOTALL)  # the mark of a comment, such as [a], can stand inside a name
    text = html.unescape(re.sub(r"<[^>]+>", "", page))  # bold on part of a word puts tags inside it
    return bool(_matches(text, wanted)) or any(_matches(address, wanted) for address in _addresses(page))


def _addresses(page_html: str) -> Iterator[str]:
    """The address of each link, both as written and with %20 and the like as characters."""
    for written in re.findall(r'href="([^"]*)"', page_html):
        address = html.unescape(written)
        if address.startswith("https://www.google.com/url?"):  # Drive wraps addresses in this one, with parameters of its own
            address = parse_qs(urlsplit(address).query).get("q", [address])[0]
        yield address
        yield unquote(address)


def _links(text: str, starts: Sequence[int], ends: Sequence[int], link_of_char: Sequence[dict[str, Any] | None]) -> Iterator[tuple[int, str, str]]:
    """Each link: where it starts in the doc, its words and its address. A picture between two links parts them."""
    start = 0
    for end in range(1, len(text) + 1):
        address = (link_of_char[start] or {}).get("url")
        if end == len(text) or (link_of_char[end] or {}).get("url") != address or starts[end] != ends[end - 1]:
            if address:
                yield starts[start], text[start:end], address
            start = end


def _find_in_tab(raw: dict[str, Any], tab: dict[str, Any], wanted: Sequence[str], mode: ChangeMode) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    tab_id = tab["tabProperties"]["tabId"]
    doc_tab = tab.get("documentTab") or {}
    body = doc_tab.get("body", {}).get("content", [])
    write_mode = resolve_write_mode(raw, mode, tab_id, True)[0]
    pending = _suggestion_spans(doc_tab)
    bullets = bulleted_paragraph_starts(body, doc_tab.get("lists") or {})
    hits: dict[tuple[int, int, str], dict[str, Any]] = {}
    links: dict[tuple[int, str], dict[str, Any]] = {}

    def look(*, skip_insertions: bool, skip_deletions: bool, is_what_a_change_sees: bool) -> None:
        text, starts, ends, containers, *_, link_of_char = _build_char_index_map_with_links(
            body, skip_suggested_insertions=skip_insertions, skip_suggested_deletions=skip_deletions
        )
        ranks: dict[str, dict[tuple[int, int], int]] = {}
        for start, end in _matches(text, wanted):
            words, span = text[start:end], (starts[start], ends[end - 1])
            if (*span, words) in hits:
                continue
            occurrence = None
            if is_what_a_change_sees and _is_contiguous_span(start, end - start, starts, ends, containers):  # no picture or the like in its middle
                if words not in ranks:
                    ranks[words] = {place: n for n, place in enumerate(find_needle_positions(text, starts, words, bullets), 1)}
                occurrence = ranks[words].get((start, end - start))
            paragraph_start = text.rfind("\n", 0, start) + 1
            paragraph_end = text.find("\n", start)
            addresses = {(link or {}).get("url") for link in link_of_char[start:end]}
            hits[*span, words] = {
                "text": words,
                "tab_id": tab_id,
                "write_mode": write_mode,
                "paragraph": text[paragraph_start : paragraph_end if paragraph_end >= 0 else len(text)],
                "start_in_paragraph": start - paragraph_start,
                "link": addresses.pop() if len(addresses) == 1 else None,
                "occurrence": occurrence,
                # What only another view of the doc shows is there, or not there, because of a pending suggestion.
                "overlaps_pending_suggestion": not is_what_a_change_sees or any(_overlaps(span, p) for p in pending),
            }
        for start, words, address in _links(text, starts, ends, link_of_char):
            if _matches(address, wanted) and not any(at <= start < at + len(link["words"]) and url == address for (at, url), link in links.items()):
                links[start, address] = {"tab_id": tab_id, "words": words, "address": address}

    is_edit = write_mode == "EDIT"
    look(skip_insertions=is_edit, skip_deletions=True, is_what_a_change_sees=True)
    # What a change can't reach, but the caller must hear of: the doc as it reads if pending suggestions are accepted, and if they are rejected.
    if is_edit:
        look(skip_insertions=False, skip_deletions=True, is_what_a_change_sees=False)
    look(skip_insertions=True, skip_deletions=False, is_what_a_change_sees=False)
    return [hit for _, hit in sorted(hits.items())], [link for _, link in sorted(links.items())]


def _find_in_doc(client: GoogleDocsClient, file: dict[str, Any], wanted: Sequence[str], mode: ChangeMode) -> dict[str, Any] | None:
    raw = client.get_raw_doc(file["id"], include_comments=False)
    title = str(raw.get("title") or file["name"])
    hits: list[dict[str, Any]] = []
    link_hits: list[dict[str, Any]] = []
    for tab in _flatten_tabs(raw.get("tabs") or []):
        more_hits, more_links = _find_in_tab(raw, tab, wanted, mode)
        hits, link_hits = hits + more_hits, link_hits + more_links
    title_matches = [text for text in wanted if _matches(title, [text])]
    if not (hits or link_hits or title_matches):
        return None
    write_mode = resolve_write_mode(raw, mode, None, False)[0]
    return {**_about(file), "title": title, "write_mode": write_mode, "title_matches": title_matches, "hits": hits, "link_hits": link_hits}


def _about(file: dict[str, Any]) -> dict[str, Any]:
    return {"document_id": file["id"], "title": file["name"], "url": doc_url(file["id"])}


def is_text_to_find(text: str) -> bool:
    return bool(text.strip()) and len(text.splitlines()) == 1 and text == text.rstrip("\r\n\v")


def find_text_in_docs(client: GoogleDocsClient, wanted: Sequence[str], *, mode: ChangeMode = "auto") -> dict[str, Any]:
    """Every place where one of these texts stands in the NN docs. A doc that can be neither exported nor read makes the state error."""
    if not wanted or not all(map(is_text_to_find, wanted)):
        raise ValueError("each TEXT must hold more than spaces, and no line break.")
    folder = nn_folder()
    if not folder:
        raise ValueError("No NN folder is set, so there are no docs to search.")

    def needs_a_read(file: dict[str, Any]) -> bool:
        if _matches(file["name"], wanted):
            return True
        try:
            return _may_hold(client.export_html(file["id"]), wanted)
        except (RuntimeError, httpx.HTTPError):  # Drive doesn't export a doc with big pictures
            return True

    def look(file: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        try:
            return _find_in_doc(client, file, wanted, mode), None
        except (RuntimeError, httpx.HTTPError) as exc:
            return None, {**_about(file), "why": " ".join(str(exc).split()) or type(exc).__name__}

    try:
        files = docs_to_search(client, folder)
    except ApiNotFoundError as exc:  # not as it is: a 404 would read as if no doc held the text
        raise RuntimeError(f"Nothing was searched, because the NN docs couldn't be listed: {exc}") from exc
    with ThreadPoolExecutor(EXPORTS_AT_ONCE) as pool:
        to_read = [file for file, needed in zip(files, pool.map(needs_a_read, files), strict=True) if needed]
    with ThreadPoolExecutor(_READS_AT_ONCE) as pool:
        looked = list(pool.map(look, to_read))
    docs = [doc for doc, _ in looked if doc]
    failed = [failure for _, failure in looked if failure]
    return {
        "output_state": "error" if failed else "found" if docs else "not_found",
        "docs": docs,
        "docs_failed": failed,
        "reasons": [f"couldn't read {doc['title']} ({doc['document_id']}): {doc['why']}" for doc in failed] or ([] if docs else [_NOT_FOUND]),
    }


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs docs_text_find --help\n")
    sys.exit(2)
