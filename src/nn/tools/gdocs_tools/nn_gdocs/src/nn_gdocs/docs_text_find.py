"""Find texts in all NN docs, in any letter case, with what doc_change_list_apply needs to change each of them. Writes nothing.

Drive's exports, which don't use the read quota that all Claude agents share, tell which docs may hold a text; only those are read.
"""

from __future__ import annotations

import argparse
import html
import re
import sys
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, unquote, urlsplit

import httpx

from nn_gdocs.doc_and_folder_ids__common import doc_url
from nn_gdocs.doc_body_elements__common import _flatten_tabs, _iter_container_elements
from nn_gdocs.doc_change_parts__common import _overlaps
from nn_gdocs.doc_header_lines__common import resolve_write_mode
from nn_gdocs.doc_paragraph_marks__common import shown_marks
from nn_gdocs.doc_text_index import _build_char_index_map_with_links, _is_contiguous_span, find_needle_positions
from nn_gdocs.find_new_suggestions__common import _suggestion_spans
from nn_gdocs.junk_doc_check import EXPORTS_AT_ONCE, docs_to_search
from nn_gdocs.nn_agents_config import nn_folder
from nn_gdocs.nn_gdocs_errors import ApiNotFoundError
from nn_gdocs.pages_kept_elsewhere import leave_out_frozen
from nn_gdocs.print_cli_result__common import CommandList, _print_json, _print_reasons
from nn_gdocs.rename_docs import _spans_with_suggestion

if TYPE_CHECKING:
    from nn_gdocs.doc_header_lines__common import ChangeMode
    from nn_gdocs.google_docs_client import GoogleDocsClient

READS_AT_ONCE = 2
_NOT_FOUND = "No NN doc holds any of these texts, apart from what --help says is left out."


def _plain_spaces(text: str) -> str:
    return text.replace("\xa0", " ")


def _matches(text: str, wanted: Sequence[str]) -> list[tuple[int, int]]:
    """Where each of these texts stands, as (start, end), in any letter case, overlaps included."""
    plain = _plain_spaces(text)
    lower = plain.lower()  # most texts stand in few docs, and this look costs far less than the search
    likely = [w for w in map(_plain_spaces, wanted) if not w.isascii() or w.lower() in lower]  # a capital Σ has two small forms
    return sorted({(m.start(), m.start() + len(m[1])) for w in likely for m in re.finditer(f"(?=({re.escape(w)}))", plain, re.IGNORECASE)})


# The mark of a comment or footnote in Drive's HTML export, such as [a], which can stand inside a name.
NOTE_MARK_RE = re.compile(r'<a href="#(?:cmnt|ftnt)[^>]*>.*?</a>', re.DOTALL)


def _may_hold(page_html: str, wanted: Sequence[str]) -> bool:
    page = re.sub(r"<style.*?</style>", "", page_html, flags=re.DOTALL)
    page = NOTE_MARK_RE.sub("", page)
    text = html.unescape(re.sub(r"<[^>]+>", "", page))  # bold on part of a word puts tags inside it
    return bool(_matches(text, wanted)) or any(_matches(address, wanted) for address in _addresses(page))


def _addresses(page_html: str) -> Iterator[str]:
    """The address of each link, both as written and with %20 and the like as characters."""
    for address in link_addresses(page_html):
        yield address
        yield unquote(address)


def link_addresses(page_html: str) -> Iterator[str]:
    """The address of each link in Drive's HTML export of a doc."""
    for written in re.findall(r'href="([^"]*)"', page_html):
        address = html.unescape(written)
        if address.startswith("https://www.google.com/url?"):  # Drive wraps addresses in this one, with parameters of its own
            address = parse_qs(urlsplit(address).query).get("q", [address])[0]
        yield address


class _View:
    """One reading of a tab's text: with or without the text that pending suggestions insert or delete."""

    def __init__(self, body: list[dict[str, Any]], marks: dict[int, frozenset[str]], *, skip_insertions: bool, skip_deletions: bool) -> None:
        self.text, self.starts, self.ends, self.containers, *_, self.link_of_char = _build_char_index_map_with_links(
            body, skip_suggested_insertions=skip_insertions, skip_suggested_deletions=skip_deletions
        )
        self._marks = marks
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
            self._ranks[words] = {place: n for n, place in enumerate(find_needle_positions(self.text, self.starts, words, self._marks), 1)}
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


def _find_in_tab(raw: dict[str, Any], tab: dict[str, Any], wanted: Sequence[str], mode: ChangeMode) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    tab_id = tab["tabProperties"]["tabId"]
    doc_tab = tab.get("documentTab") or {}
    body = doc_tab.get("body", {}).get("content", [])
    write_mode = resolve_write_mode(raw, mode, tab_id, True)[0]
    marks = shown_marks(body, doc_tab.get("lists") or {})
    without_suggestions = _View(body, marks, skip_insertions=True, skip_deletions=True)  # what a direct edit and edit-link see
    if_accepted = _View(body, marks, skip_insertions=False, skip_deletions=True)  # and what a suggestion sees
    if_rejected = _View(body, marks, skip_insertions=True, skip_deletions=False)
    seen_by_a_change = without_suggestions if write_mode == "EDIT" else if_accepted
    restyled = [(start, end) for start, end, _ in _spans_with_suggestion(body, "suggestedTextStyleChanges")]
    return (
        _hits(seen_by_a_change, if_accepted, if_rejected, wanted, _suggestion_spans(doc_tab), restyled, {"tab_id": tab_id, "write_mode": write_mode}),
        _link_hits(without_suggestions, (if_accepted, if_rejected), _suggested_links(body), wanted, tab_id),
    )


def _hits(
    seen_by_a_change: _View,
    if_accepted: _View,
    if_rejected: _View,
    wanted: Sequence[str],
    pending: Sequence[tuple[int, int]],
    restyled: Sequence[tuple[int, int]],
    about_tab: dict[str, Any],
) -> list[dict[str, Any]]:
    accepted, rejected = if_accepted.matches(wanted), if_rejected.matches(wanted)
    hits: dict[tuple[int, int, str], dict[str, Any]] = {}
    for view in (seen_by_a_change, if_accepted, if_rejected):
        for key, (start, end) in view.matches(wanted).items():
            if key in hits or not (key in accepted or key in rejected):  # leaving out both halves of a replacement can join words that never stand together
                continue
            paragraph_start = view.text.rfind("\n", 0, start) + 1
            paragraph_end = view.text.find("\n", start)
            links = view.link_of_char[start:end]
            addresses = {(link or {}).get("url") for link in links}
            overlaps = not (key in accepted and key in rejected) or any(_overlaps(key[:2], p) for p in pending)
            hits[key] = {
                "text": key[2],
                **about_tab,
                "paragraph": view.text[paragraph_start : paragraph_end if paragraph_end >= 0 else len(view.text)],
                "start_in_paragraph": start - paragraph_start,
                "link": addresses.pop() if len(addresses) == 1 else None,
                "holds_link": any(links),
                "occurrence": view.occurrence(start, end) if view is seen_by_a_change else None,
                "overlaps_pending_suggestion": overlaps,
                "beside_suggestion": overlaps or any(key[0] <= last and first <= key[1] for first, last in [*pending, *restyled]),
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
    return {
        **_about(file),
        "title": title,
        "revision_id": raw.get("revisionId"),
        "write_mode": write_mode,
        "title_matches": title_matches,
        "hits": hits,
        "link_hits": link_hits,
    }


def _about(file: dict[str, Any]) -> dict[str, Any]:
    return {"document_id": file["id"], "title": file["name"], "url": doc_url(file["id"])}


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
        files, left_out, warnings = leave_out_frozen(docs_to_search(client, folder))
    except ApiNotFoundError as exc:  # not as it is: a 404 would read as if no doc held the text
        raise RuntimeError(f"Nothing was searched, because the NN docs couldn't be listed: {exc}") from exc
    with ThreadPoolExecutor(EXPORTS_AT_ONCE) as pool:
        to_read = [file for file, needed in zip(files, pool.map(needs_a_read, files), strict=True) if needed]
    with ThreadPoolExecutor(READS_AT_ONCE) as pool:
        looked = list(pool.map(look, to_read))
    docs = [doc for doc, _ in looked if doc]
    failed = [failure for _, failure in looked if failure]
    return {
        "output_state": "error" if failed else "found" if docs else "not_found",
        "docs": docs,
        "docs_failed": failed,
        "docs_left_out": left_out,
        "reasons": [f"couldn't read {doc['title']} ({doc['document_id']}), so search again once: {doc['why']}" for doc in failed]
        or ([] if docs else [_NOT_FOUND]),
        "warnings": warnings,
    }


def add_docs_text_find_command(sub: CommandList) -> None:
    tf = sub.add_parser(
        "docs_text_find",
        help="Find texts in all NN docs, with what doc_change_list_apply needs to change them.",
        description=(
            "Find texts in every tab of the docs in the NN folder, in any letter case. Writes nothing. Leaves out docs in a folder named archived, comments, "
            "footnotes, page headers, page footers, tab titles, smart chips and tables of contents. docs has one object for each doc with a match; give its revision_id to doc_change_list_apply as --expected-revision-id, so that nothing is written if the doc has changed since. In its hits, occurrence is the number to give "
            "doc_change_list_apply for that text with the same --mode, or null for text that no change can reach: it is pending deletion, only suggested (in a direct edit), or has a picture in its middle; one with overlaps_pending_suggestion true can be changed only once that suggestion is settled, even if it has a number; beside_suggestion is true also if a suggestion of a link or format is on the hit, which a change would drop, or if one ends right beside it, as in red_car with a deleted _manager; start_in_paragraph "
            "tells a whole name from a part of a longer one; link is the address that all of it leads to, and holds_link is true with link null if only a part of it is a link, or it leads to a heading, bookmark or tab of the same doc. link_hits has the links whose address holds a TEXT; change those with edit-link, whose --occurrence is their occurrence, or null for a link it can't reach, because it is pending deletion or only suggested. write_mode says how a hit's tab is changed; in a #suggest doc, doc_change_list_apply still edits the header directly. A doc whose only "
            "match is in text that is only suggested isn't found, because Drive's exports, which this searches first, leave such text out. "
            "docs_left_out names the docs whose text is in the page's file, which this doesn't search: search those files too before you conclude that a text is nowhere, or that you have found every place, but ask test_systems_manager to search a test plan or a list of risky cases that you may not read, or not yet. A link to an NN page is [[TITLE]] there, without its address. "
            "This takes about half a minute. Exit 0 if found, 1 if not found, 2 on error, also when a doc couldn't be read (docs_failed names it)."
        ),
    )
    tf.add_argument("text", nargs="+", metavar="TEXT", help="A text to find; give several to search for all of them at once.")
    tf.add_argument(
        "--mode", choices=("auto", "edit"), default="auto", help="As in doc_change_list_apply: edit counts occurrence for direct edits, also in #suggest docs."
    )
    tf.set_defaults(run=_run_docs_text_find, check=_check_texts_to_find)


def _check_texts_to_find(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    if not all(map(is_text_to_find, args.text)):
        parser.error("a TEXT must hold more than spaces, and no line break.")


def _run_docs_text_find(client: GoogleDocsClient, args: argparse.Namespace, _parser: argparse.ArgumentParser) -> int:
    report = find_text_in_docs(client, args.text, mode=args.mode)
    _print_json(report)
    if report["reasons"]:
        _print_reasons(report)
    return {"found": 0, "not_found": 1}.get(report["output_state"], 2)


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs docs_text_find --help\n")
    sys.exit(2)
