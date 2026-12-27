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
<<<<<<< HEAD
from urllib.parse import unquote
=======
from urllib.parse import parse_qs, unquote, urlsplit
>>>>>>> origin/main

import httpx

from nn_gdocs.doc_change_list_apply import _overlaps, _suggestion_spans
from nn_gdocs.doc_text_index import (
    _build_char_index_map_with_links,
    _flatten_tabs,
    _is_contiguous_span,
<<<<<<< HEAD
=======
    _iter_container_elements,
>>>>>>> origin/main
    bulleted_paragraph_starts,
    find_needle_positions,
    resolve_write_mode,
)
from nn_gdocs.google_docs_client import doc_url
from nn_gdocs.junk_doc_check import EXPORTS_AT_ONCE, docs_to_search
from nn_gdocs.nn_agents_config import nn_folder
<<<<<<< HEAD
=======
from nn_gdocs.nn_gdocs_errors import ApiNotFoundError
>>>>>>> origin/main

if TYPE_CHECKING:
    from nn_gdocs.doc_change_list_apply import ChangeMode
    from nn_gdocs.google_docs_client import GoogleDocsClient

_READS_AT_ONCE = 2
<<<<<<< HEAD
=======
_NOT_FOUND = "No NN doc holds any of these texts, apart from what --help says is left out."
>>>>>>> origin/main


def _plain_spaces(text: str) -> str:
    return text.replace("\xa0", " ")


def _matches(text: str, wanted: Sequence[str]) -> list[tuple[int, int]]:
    """Where each of these texts stands, as (start, end), in any letter case, overlaps included."""
    plain = _plain_spaces(text)
    return sorted({(m.start(), m.start() + len(m[1])) for w in wanted for m in re.finditer(f"(?=({re.escape(_plain_spaces(w))}))", plain, re.IGNORECASE)})


def _may_hold(page_html: str, wanted: Sequence[str]) -> bool:
<<<<<<< HEAD
    text = html.unescape(re.sub(r"<[^>]+>", "", page_html))  # bold on part of a word puts tags inside it
    addresses = (unquote(html.unescape(address)) for address in re.findall(r'href="([^"]*)"', page_html))
    return bool(_matches(text, wanted)) or any(_matches(address, wanted) for address in addresses)


def _links(text: str, link_of_char: Sequence[dict[str, Any] | None]) -> Iterator[tuple[str, str]]:
    """The words and the address of each link."""
    start = 0
    for end in range(1, len(text) + 1):
        address = (link_of_char[start] or {}).get("url")
        if end == len(text) or (link_of_char[end] or {}).get("url") != address:
            if address:
                yield text[start:end], address
            start = end
=======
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


class _View:
    """One reading of a tab's text: with or without the text that pending suggestions insert or delete."""

    def __init__(self, body: list[dict[str, Any]], bullets: frozenset[int], *, skip_insertions: bool, skip_deletions: bool) -> None:
        self.text, self.starts, self.ends, self.containers, *_, self.link_of_char = _build_char_index_map_with_links(
            body, skip_suggested_insertions=skip_insertions, skip_suggested_deletions=skip_deletions
        )
        self._bullets = bullets
        self._ranks: dict[str, dict[tuple[int, int], int]] = {}

    def matches(self, wanted: Sequence[str]) -> dict[tuple[int, int, str], tuple[int, int]]:
        """Where each match starts and ends in the text, by its place in the doc and its words."""
        return {(self.starts[start], self.ends[end - 1], self.text[start:end]): (start, end) for start, end in _matches(self.text, wanted)}

    def occurrence(self, start: int, end: int) -> int | None:
        """The number that a command which sees this view gives these words; None if it can't change them, as with a picture in their middle."""
        if not _is_contiguous_span(start, end - start, self.starts, self.ends, self.containers):
            return None
        words = self.text[start:end]
        if words not in self._ranks:
            self._ranks[words] = {place: n for n, place in enumerate(find_needle_positions(self.text, self.starts, words, self._bullets), 1)}
        return self._ranks[words].get((start, end - start))

    def links(self) -> Iterator[tuple[int, int, str]]:
        """Where each link starts and ends in the text, and its address. A picture between two links parts them."""
        start = 0
        for end in range(1, len(self.text) + 1):
            address = (self.link_of_char[start] or {}).get("url")
            if end == len(self.text) or (self.link_of_char[end] or {}).get("url") != address or self.starts[end] != self.ends[end - 1]:
                if address:
                    yield start, end, address
                start = end


def _suggested_links(body: list[dict[str, Any]]) -> Iterator[tuple[int, int, str, str]]:
    """Each link that is only suggested on words that are there already: its place in the doc, its words and its address."""
    for element, *_ in _iter_container_elements(body, container_id="body", segment_end=None, skip_suggested_deletions=True):
        run = element.get("textRun") or {}
        for change in (run.get("suggestedTextStyleChanges") or {}).values():
            address = ((change.get("textStyle") or {}).get("link") or {}).get("url")
            if address and (change.get("textStyleSuggestionState") or {}).get("linkSuggested"):
                yield element["startIndex"], element["endIndex"], run.get("content", ""), address
>>>>>>> origin/main


def _find_in_tab(raw: dict[str, Any], tab: dict[str, Any], wanted: Sequence[str], mode: ChangeMode) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    tab_id = tab["tabProperties"]["tabId"]
    doc_tab = tab.get("documentTab") or {}
    body = doc_tab.get("body", {}).get("content", [])
<<<<<<< HEAD
    is_edit = resolve_write_mode(raw, mode, tab_id, True)[0] == "EDIT"
    pending = _suggestion_spans(doc_tab)
    bullets = bulleted_paragraph_starts(body, doc_tab.get("lists") or {})

    def hits_in(*, skip_insertions: bool, skip_deletions: bool = True) -> tuple[dict[tuple[int, int], dict[str, Any]], str, Sequence[dict[str, Any] | None]]:
        """Each match by its doc indexes."""
        text, starts, ends, containers, *_, links = _build_char_index_map_with_links(
            body, skip_suggested_insertions=skip_insertions, skip_suggested_deletions=skip_deletions
        )
        found = {}
        for start, end in _matches(text, wanted):
            span = starts[start], ends[end - 1]
            paragraph_start = text.rfind("\n", 0, start) + 1
            paragraph_end = text.find("\n", start)
            same = [pos for pos, _ in find_needle_positions(text, starts, text[start:end], bullets)]
            can_change = start in same and _is_contiguous_span(start, end - start, starts, ends, containers)  # no picture or the like in its middle
            found[span] = {
                "text": text[start:end],
                "tab_id": tab_id,
                "paragraph": text[paragraph_start : paragraph_end if paragraph_end >= 0 else len(text)],
                "start_in_paragraph": start - paragraph_start,
                "link": (links[start] or {}).get("url"),
                "occurrence": same.index(start) + 1 if can_change else None,
                "overlaps_pending_suggestion": any(_overlaps(span, p) for p in pending),
            }
        return found, text, links

    hits, text, links = hits_in(skip_insertions=is_edit)
    # What a change can't reach, but the caller must hear of: text that is pending deletion, as it stands if that is rejected, and in a direct edit
    # also text that is only suggested.
    for skip_insertions in (True, False):
        for span, hit in hits_in(skip_insertions=skip_insertions, skip_deletions=False)[0].items():
            if span not in hits and hit["overlaps_pending_suggestion"]:
                hits[span] = {**hit, "occurrence": None}
    hits = dict(sorted(hits.items()))
    link_hits = [{"tab_id": tab_id, "words": words, "address": address} for words, address in _links(text, links) if _matches(address, wanted)]
    return list(hits.values()), link_hits
=======
    write_mode = resolve_write_mode(raw, mode, tab_id, True)[0]
    bullets = bulleted_paragraph_starts(body, doc_tab.get("lists") or {})
    without_suggestions = _View(body, bullets, skip_insertions=True, skip_deletions=True)  # what a direct edit and edit-link see
    if_accepted = _View(body, bullets, skip_insertions=False, skip_deletions=True)  # and what a suggestion sees
    if_rejected = _View(body, bullets, skip_insertions=True, skip_deletions=False)
    seen_by_a_change = without_suggestions if write_mode == "EDIT" else if_accepted
    return (
        _hits(seen_by_a_change, if_accepted, if_rejected, wanted, _suggestion_spans(doc_tab), {"tab_id": tab_id, "write_mode": write_mode}),
        _link_hits(without_suggestions, (if_accepted, if_rejected), _suggested_links(body), wanted, tab_id),
    )


def _hits(
    seen_by_a_change: _View, if_accepted: _View, if_rejected: _View, wanted: Sequence[str], pending: Sequence[tuple[int, int]], about_tab: dict[str, Any]
) -> list[dict[str, Any]]:
    accepted, rejected = if_accepted.matches(wanted), if_rejected.matches(wanted)
    hits: dict[tuple[int, int, str], dict[str, Any]] = {}
    for view in (seen_by_a_change, if_accepted, if_rejected):
        for key, (start, end) in view.matches(wanted).items():
            if key in hits or not (key in accepted or key in rejected):  # leaving out both halves of a replacement can join words that never stand together
                continue
            paragraph_start = view.text.rfind("\n", 0, start) + 1
            paragraph_end = view.text.find("\n", start)
            addresses = {(link or {}).get("url") for link in view.link_of_char[start:end]}
            hits[key] = {
                "text": key[2],
                **about_tab,
                "paragraph": view.text[paragraph_start : paragraph_end if paragraph_end >= 0 else len(view.text)],
                "start_in_paragraph": start - paragraph_start,
                "link": addresses.pop() if len(addresses) == 1 else None,
                "occurrence": view.occurrence(start, end) if view is seen_by_a_change else None,
                "overlaps_pending_suggestion": not (key in accepted and key in rejected) or any(_overlaps(key[:2], p) for p in pending),
            }
    return [hit for _, hit in sorted(hits.items())]


def _link_hits(
    seen_by_edit_link: _View, others: Sequence[_View], suggested: Iterator[tuple[int, int, str, str]], wanted: Sequence[str], tab_id: str
) -> list[dict[str, Any]]:
    found: list[tuple[int, int, str, str, int | None]] = []

    def add(start: int, end: int, words: str, address: str, occurrence: int | None) -> None:
        if _matches(address, wanted) and not any(address == other and start < other_end and other_start < end for other_start, other_end, _, other, _ in found):
            found.append((start, end, words, address, occurrence))

    for view in (seen_by_edit_link, *others):
        for start, end, address in view.links():
            occurrence = view.occurrence(start, end) if view is seen_by_edit_link and _matches(address, wanted) else None
            add(view.starts[start], view.ends[end - 1], view.text[start:end], address, occurrence)
    for link in suggested:
        add(*link, None)
    return [
        {"tab_id": tab_id, "words": words, "address": address, "occurrence": occurrence}
        for _, _, words, address, occurrence in sorted(found, key=lambda link: link[:2])
    ]
>>>>>>> origin/main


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


<<<<<<< HEAD
def find_text_in_docs(client: GoogleDocsClient, wanted: Sequence[str], *, mode: ChangeMode = "auto") -> dict[str, Any]:
    """Every place where one of these texts stands in the NN docs. A doc that can be neither exported nor read makes the state error."""
    if not wanted or not all(text.strip() and "\n" not in text for text in wanted):
        raise ValueError("each TEXT must hold more than spaces, and no line break.")
    folder = nn_folder()
    if not folder:
        raise ValueError("No NN folder is set, so there are no docs to search.")
=======
def is_text_to_find(text: str) -> bool:
    return bool(text.strip()) and text.splitlines() == [text]


def find_text_in_docs(client: GoogleDocsClient, wanted: Sequence[str], *, mode: ChangeMode = "auto") -> dict[str, Any]:
    """Every place where one of these texts stands in the NN docs. A doc that can be neither exported nor read makes the state error."""
    if not wanted or not all(map(is_text_to_find, wanted)):
        raise ValueError("each TEXT must hold more than spaces, and no line break.")
    folder = nn_folder()
    if not folder:
        raise ValueError(
            "No NN folder is set, so there are no docs to search. Set NN_GDOCS_DEFAULT_FOLDER, or folder_id in ~/.config/nn-agents/nn-agents.json."
        )
>>>>>>> origin/main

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
<<<<<<< HEAD
            return None, {**_about(file), "why": " ".join(str(exc).split())}

    files = docs_to_search(client, folder)
=======
            return None, {**_about(file), "why": " ".join(str(exc).split()) or type(exc).__name__}

    try:
        files = docs_to_search(client, folder)
    except ApiNotFoundError as exc:  # not as it is: a 404 would read as if no doc held the text
        raise RuntimeError(f"Nothing was searched, because the NN docs couldn't be listed: {exc}") from exc
>>>>>>> origin/main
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
<<<<<<< HEAD
        "reasons": [f"couldn't read {doc['title']} ({doc['document_id']}): {doc['why']}" for doc in failed],
=======
        "reasons": [f"couldn't read {doc['title']} ({doc['document_id']}), so search again once: {doc['why']}" for doc in failed]
        or ([] if docs else [_NOT_FOUND]),
>>>>>>> origin/main
    }


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs docs_text_find --help\n")
    sys.exit(2)
