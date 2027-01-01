"""Save the text and link addresses of all NN docs in one JSON file, for a program that searches them for many texts at once.

rename_or_move_everywhere reads it. The text comes from Drive's exports, which don't use the read quota that all Claude agents share.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import shlex
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx

from nn_gdocs.doc_body_elements__common import _flatten_tabs
from nn_gdocs.docs_text_find import NOTE_MARK_RE, READS_AT_ONCE, _about, _View, link_addresses
from nn_gdocs.junk_doc_check import EXPORTS_AT_ONCE, docs_to_search
from nn_gdocs.nn_agents_config import nn_folder
from nn_gdocs.nn_gdocs_errors import ApiNotFoundError
from nn_gdocs.pages_kept_elsewhere import kept_elsewhere_warnings, read_frozen_page
from nn_gdocs.print_cli_result__common import CommandList, _print_json, _print_reasons

if TYPE_CHECKING:
    from nn_gdocs.google_docs_client import GoogleDocsClient

_COMMENT_RE = re.compile(r'<div[^>]*>\s*<p[^>]*><a href="#cmnt_ref\d+".*?</div>', re.DOTALL)


def _text_and_hrefs(page_html: str) -> dict[str, Any]:
    page = re.sub(r"<style.*?</style>", "", page_html, flags=re.DOTALL)
    page = NOTE_MARK_RE.sub("", _COMMENT_RE.sub("", page))
    text = re.sub(r"</(?:p|h\d|li|tr|td)>|<br[^>]*>", "\n", page)
    text = html.unescape(re.sub(r"<[^>]+>", "", text)).replace("\xa0", " ")
    return {"text": text, "hrefs": list(dict.fromkeys(address for address in link_addresses(page) if not address.startswith("#")))}


def _read_text_and_hrefs(client: GoogleDocsClient, doc_id: str) -> dict[str, Any]:
    """The same from the Docs API, for a doc that Drive doesn't export, such as one with big pictures."""
    text, hrefs = "", []
    for tab in _flatten_tabs(client.get_raw_doc(doc_id, include_comments=False).get("tabs") or []):
        body = (tab.get("documentTab") or {}).get("body", {}).get("content", [])
        view = _View(body, frozenset(), skip_insertions=True, skip_deletions=False)
        text += view.text.replace("\xa0", " ")
        hrefs += [address for _, _, address in view.links()]
    return {"text": text, "hrefs": list(dict.fromkeys(hrefs))}


def save_docs_text(client: GoogleDocsClient, file: Path) -> dict[str, Any]:
    """Write the JSON file whole, for its owner only. A doc that can be neither exported nor read has an error there in place of its text."""
    folder = nn_folder()
    if not folder:
        raise ValueError("No NN folder is set, so there are no docs to save. Set NN_GDOCS_DEFAULT_FOLDER, or folder_id in ~/.config/nn-agents/nn-agents.json.")

    reads = threading.Semaphore(READS_AT_ONCE)  # all Claude agents share one read quota

    def load(doc: dict[str, Any]) -> dict[str, Any]:
        about = {key: doc[key] for key in ("id", "name", "folder")}
        try:
            if page := read_frozen_page(doc["id"]):
                return {**about, "text": page.markdown, "hrefs": list(dict.fromkeys(link["url"] for link in page.links))}
            try:
                return {**about, **_text_and_hrefs(client.export_html(doc["id"]))}
            except (RuntimeError, httpx.HTTPError):
                with reads:
                    return {**about, **_read_text_and_hrefs(client, doc["id"])}
        except (RuntimeError, httpx.HTTPError) as exc:
            return {**about, "error": " ".join(str(exc).split()) or type(exc).__name__}

    try:
        listed = docs_to_search(client, folder)
    except ApiNotFoundError as exc:  # not as it is: a 404 would read as if one doc were missing
        raise RuntimeError(f"Nothing was saved, because the NN docs couldn't be listed: {exc}") from exc
    with ThreadPoolExecutor(EXPORTS_AT_ONCE) as pool:
        docs = list(pool.map(load, listed))
    text = json.dumps(docs, ensure_ascii=False, indent=1)
    is_same = file.is_file() and file.stat().st_mode & 0o777 == 0o600 and file.read_text(encoding="utf-8") == text
    if not is_same:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=file.parent, suffix=".tmp", delete=False) as new_file:  # only its owner may read it
            try:
                new_file.write(text)
                new_file.close()
                Path(new_file.name).replace(file)
            finally:
                Path(new_file.name).unlink(missing_ok=True)
    failed = [{**_about(doc), "why": doc["error"]} for doc in docs if "error" in doc]
    reasons = [f"couldn't read {doc['title']} ({doc['document_id']}), so its text isn't in {file}: {doc['why']}" for doc in failed]
    if failed:
        reasons.append(
            f"Run it again once: nn-gdocs --account {client.account} docs_text_save {shlex.quote(str(file))}. After a rate limit (HTTP 429), wait 20 seconds first, then 40 seconds and a last time. If a doc still fails, report that it wasn't read."
        )
    return {
        "output_state": "partly_saved" if failed else "saved",
        "changed": not is_same,
        "file": str(file),
        "docs": len(docs) - len(failed),
        "docs_failed": failed,
        "reasons": reasons,
        "warnings": kept_elsewhere_warnings(),
    }


def add_docs_text_save_command(sub: CommandList) -> None:
    ts = sub.add_parser(
        "docs_text_save",
        help="Save the text and link addresses of all NN docs in one JSON file, for a program that searches them.",
        description=(
            "Write FILE, a JSON list with one object for each NN doc: id, name, folder, text (of all its tabs) and hrefs (the addresses of its links). "
            "Text that is only suggested is left out, text that is pending deletion is in it, and comments are left out. "
            "The text of a page that docs_text_find names in docs_left_out is that of the page's file, which can hold changes on which the user hasn't decided. Changes no doc. "
            "To find one or a few texts, use docs_text_find. FILE holds the text of all our docs, so put it in your scratch folder, never in a checkout. "
            "An older FILE is replaced, whole or not at all. Takes about 20 seconds. Exit 0 (saved) if every doc is in it, 1 (partly_saved) if some couldn't be read: "
            "docs_failed names them, and in FILE they have error in place of text and hrefs; 2 on error, and then FILE stays as it was."
        ),
    )
    ts.add_argument("file", type=Path, metavar="FILE", help="The JSON file to write. Its folder must be there.")
    ts.set_defaults(run=_run_docs_text_save)


def _run_docs_text_save(client: GoogleDocsClient, args: argparse.Namespace, _parser: argparse.ArgumentParser) -> int:
    report = save_docs_text(client, args.file)
    _print_json(report)
    if report["reasons"]:
        _print_reasons(report)
    return 0 if report["output_state"] == "saved" else 1


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs docs_text_save --help\n")
    sys.exit(2)
