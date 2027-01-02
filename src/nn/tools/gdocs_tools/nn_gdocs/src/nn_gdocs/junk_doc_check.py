"""Say why a doc that an agent calls junk may not be trashed without the user's approval of that very doc."""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from nn_gdocs.doc_activity__common import list_thread_posts
from nn_gdocs.doc_read_trim import threads_awaiting_agent
from nn_gdocs.pages_kept_elsewhere import read_frozen_page

if TYPE_CHECKING:
    from nn_gdocs.google_docs_client import GoogleDocsClient
    from nn_gdocs.ignored_accounts__common import IgnoredAccounts

QUIET_DAYS = 7  # a person's edit or comment within this time means that they may still want the doc
ARCHIVE_FOLDER = "archived"
EXPORTS_AT_ONCE = 8


def docs_to_search(client: GoogleDocsClient, folder_id: str) -> list[dict[str, Any]]:
    """The folder's docs in which a link to another doc counts: not what is in a folder named archived."""
    return [
        file
        for file in client.list_folder(folder_id)
        if file["mimeType"] == "application/vnd.google-apps.document" and ARCHIVE_FOLDER not in file["folder"].split("/")
    ]


def titles_of_docs_linking_to(client: GoogleDocsClient, doc_id: str, folder_id: str) -> list[str]:
    """The titles of the folder's docs that link to this doc, in any tab.

    Reads Drive's exports, because reading every doc with the Docs API uses up the quota that all the Claude agents share.
    An export leaves out a link that is only a pending suggestion.
    Of a frozen doc, whose text in Google is out of date, it reads the page's file, where a link to a page is [[TITLE]].
    Leaves out what is in a folder named archived. A doc that can be neither exported nor read raises, so that no link is missed.
    """
    in_address = re.compile(rf'href="[^"]*{re.escape(doc_id)}')  # an export also holds the text of open comments, which don't count
    listed = docs_to_search(client, folder_id)
    docs = [file for file in listed if file["id"] != doc_id]
    own_titles = [file["name"] for file in listed if file["id"] == doc_id]

    def links_to_it(file: dict[str, Any]) -> bool:
        if page := read_frozen_page(file["id"]):
            return doc_id in page.markdown or any(f"[[{title}]]" in page.markdown for title in own_titles)
        try:
            return in_address.search(client.export_html(file["id"])) is not None
        except RuntimeError:  # Drive doesn't export a doc with big pictures
            pass
        try:
            return doc_id in json.dumps(client.get_raw_doc(file["id"], include_comments=False))
        except RuntimeError as exc:  # not as it is: a 404 would read as if the junk doc were missing
            raise RuntimeError(f"Nothing was trashed: couldn't look for links in {file['name']!r} ({file['id']}): {exc}") from exc

    with ThreadPoolExecutor(EXPORTS_AT_ONCE) as pool:
        return [file["name"] for file, found in zip(docs, pool.map(links_to_it, docs), strict=True) if found]


def _holds_pending_suggestion(node: Any) -> bool:
    """Whether Google's JSON for a doc has a suggested insertion, deletion or style in any tab."""
    if isinstance(node, dict):
        return any((key.startswith("suggested") and bool(value)) or _holds_pending_suggestion(value) for key, value in node.items())
    return isinstance(node, list) and any(map(_holds_pending_suggestion, node))


def _times_of_people(client: GoogleDocsClient, doc_id: str, suggestion_threads: list[dict[str, Any]], agents: IgnoredAccounts) -> Iterator[datetime]:
    """When anyone but an agent edited the doc, suggested something or posted a comment or a reply, in settled threads too."""
    revisions = client.list_revisions(doc_id)
    if not revisions:
        raise RuntimeError(f"Nothing was trashed: Drive gives no history for {doc_id}, so nobody can tell who edited it.")
    posts = [(rev.get("lastModifyingUser"), rev["modifiedTime"]) for rev in revisions]
    posts += list_thread_posts(client, doc_id, suggestion_threads)
    return (datetime.fromisoformat(time) for author, time in posts if not agents.matches(author))


def junk_refusals(client: GoogleDocsClient, doc_id: str, folder_id: str, agents: IgnoredAccounts) -> list[str]:
    """Every reason not to trash the doc as junk, each a sentence; none if it may go.

    The doc's own threads and history are read last, because looking through the other docs takes about half a minute.
    """
    reasons = []
    if titles := titles_of_docs_linking_to(client, doc_id, folder_id):
        reasons.append(
            f"These docs still link to it: {', '.join(sorted(titles))}. In each, point the link elsewhere or take it out with the linked words, "
            "because a program links the title of a doc again wherever it stands; then run this trash command again."
        )
    raw = client.get_raw_doc(doc_id, include_comments=True)
    if waiting := threads_awaiting_agent({"comments": raw.get("comments")}, agents.matches):
        reasons.append(f"{len(waiting)} open comment thread(s) have no agent's answer yet, so answer them first.")
    suggestion_threads = raw.get("suggestions") or []
    if _holds_pending_suggestion(raw.get("tabs")) or any(thread.get("status", "OPEN") == "OPEN" for thread in suggestion_threads):
        reasons.append("It has a pending suggestion, which must be accepted or rejected first.")
    since = datetime.now(UTC) - timedelta(days=QUIET_DAYS)
    if times := [time for time in _times_of_people(client, doc_id, suggestion_threads, agents) if time > since]:
        free_from = max(times) + timedelta(days=QUIET_DAYS, minutes=1, microseconds=-1)  # shown to the minute, so rounded up
        reasons.append(
            f"A person edited or commented on it in the last {QUIET_DAYS} days. If the user has already said that this very doc may go, use "
            '--approved-by-user "THE USER\'S WORDS" in place of --junk. Otherwise wait: from '
            f"{free_from:%Y-%m-%dT%H:%MZ} on, these edits and comments no longer stand in the way."
        )
    return reasons


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
