"""List the old versions of a doc that Google Drive keeps, and read the text of one of them.

The text comes from the version's .docx export, the only format that tells pending suggestions apart from the text.
"""

from __future__ import annotations

import argparse
import datetime as dt
import io
import os
import re
import sys
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

from nn_gdocs.doc_and_folder_ids__common import doc_url, extract_doc_and_tab
from nn_gdocs.google_docs_client import GoogleDocsClient
from nn_gdocs.nn_gdocs_errors import ExportTargetExistsError, TargetNotFoundError
from nn_gdocs.pages_kept_elsewhere import old_versions_warnings

ABOUT_THE_LIST = (
    "Google joins edits that are close together into one version, whose time is that of its last edit. It can leave versions out of this list, "
    "above all for a doc that is edited often, and the first one listed may not be the oldest. The version history in Google Docs itself may show more."
)
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_HEADING_RE = re.compile(r"Heading([1-6])")
_NOT_TEXT = {f"{_W}pPr", f"{_W}rPr", f"{_W}drawing", f"{_W}pict", f"{_W}object"}


def _child(element: ElementTree.Element | None, *path: str) -> ElementTree.Element | None:
    return None if element is None else element.find("/".join(_W + name for name in path))


class _DocxText:
    """The text of a .docx, without its pending suggestions or with all of them accepted."""

    def __init__(self, docx: bytes, *, suggestions_accepted: bool) -> None:
        with zipfile.ZipFile(io.BytesIO(docx)) as parts:
            self._body = ElementTree.fromstring(parts.read("word/document.xml")).find(f"{_W}body")
        self._accepted = suggestions_accepted
        self._gone = "del" if suggestions_accepted else "ins"  # the suggestions whose words and line breaks this text doesn't have

    @property
    def has_pending_suggestions(self) -> bool:
        kinds = {_W + kind for kind in ("ins", "del", "cellIns", "cellDel", "pPrChange", "rPrChange")}
        return self._body is not None and any(element.tag in kinds for element in self._body.iter())

    def __str__(self) -> str:
        return "\n".join(self._lines(self._body))

    def _lines(self, parent: ElementTree.Element | None) -> Iterator[str]:
        """One line for each paragraph and each table row. A paragraph whose line break this text doesn't have goes on in the next one."""
        words = ""
        for block in () if parent is None else parent:
            if block.tag == f"{_W}p":
                words += self._words(block)
                if _child(block, "pPr", "rPr", self._gone) is None:
                    yield self._mark(block) + words
                    words = ""
            elif block.tag == f"{_W}tbl":
                for row in block.findall(f"{_W}tr"):
                    if _child(row, "trPr", self._gone) is None:
                        cells = [cell for cell in row.findall(f"{_W}tc") if _child(cell, "tcPr", f"cell{self._gone.title()}") is None]
                        yield " | ".join(" ".join(filter(None, self._lines(cell))) for cell in cells)
            elif block.tag == f"{_W}sdt":
                yield from self._lines(_child(block, "sdtContent"))
        if words:
            yield words

    def _words(self, element: ElementTree.Element) -> str:
        words = ""
        for part in element:
            if part.tag in (f"{_W}t", f"{_W}delText"):
                words += part.text or ""
            elif part.tag == f"{_W}tab":
                words += "\t"
            elif part.tag == f"{_W}br":
                words += " "
            elif part.tag not in _NOT_TEXT and part.tag != _W + self._gone:
                words += self._words(part)
        return words

    def _mark(self, paragraph: ElementTree.Element) -> str:
        style = _child(paragraph, "pPr")
        if not self._accepted and _child(style, "pPrChange") is not None:
            style = _child(style, "pPrChange", "pPr")
        named = _child(style, "pStyle")
        if named is not None and (heading := _HEADING_RE.fullmatch(named.get(f"{_W}val", ""))):
            return "#" * int(heading[1]) + " "
        return "" if _child(style, "numPr") is None else "- "


def list_versions(client: GoogleDocsClient, doc_id: str) -> dict[str, Any]:
    versions = [{"version_id": version["id"], "time": version["modifiedTime"]} for version in client.list_revisions(doc_id)]
    return {"output_state": "ok", "document_id": doc_id, "url": doc_url(doc_id), "versions": versions, "about_the_list": ABOUT_THE_LIST, **_warnings(doc_id)}


def _warnings(doc_id: str) -> dict[str, list[str]]:
    return {"warnings": warnings} if (warnings := old_versions_warnings(doc_id)) else {}


def read_version(client: GoogleDocsClient, doc_id: str, *, as_of: dt.datetime, suggestions_accepted: bool, output: Path | None) -> dict[str, Any]:
    """The text of the newest listed version whose time is not after as_of."""
    versions = client.list_revisions(doc_id, with_export_links=True)
    count = sum(dt.datetime.fromisoformat(version["modifiedTime"]) <= as_of for version in versions)
    if not count:
        oldest = f"the oldest one that it lists is of {versions[0]['modifiedTime']}" if versions else "it lists none at all"
        raise TargetNotFoundError(
            f"Google lists no version of the doc as old as {as_of.isoformat()}: {oldest}. The version history in Google Docs itself may show more."
        )
    version = versions[count - 1]
    text = _DocxText(client.export_revision_docx(doc_id, version), suggestions_accepted=suggestions_accepted)
    result = {
        "output_state": "ok",
        "document_id": doc_id,
        "url": doc_url(doc_id),
        "version_id": version["id"],
        "time": version["modifiedTime"],
        "next_version_time": versions[count]["modifiedTime"] if count < len(versions) else None,
        "has_pending_suggestions": text.has_pending_suggestions,
        **_warnings(doc_id),
    }
    if output is None:
        return {**result, "text": str(text)}
    try:
        new_file = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise ExportTargetExistsError(f"{output} is there already, so nothing was written. Give --output a new file.") from exc
    with os.fdopen(new_file, "w", encoding="utf-8") as file:
        file.write(str(text))
    return {**result, "output_path": str(output)}


def _pacific_or_zoned_time(value: str) -> dt.datetime:
    try:
        time = dt.datetime.fromisoformat(value)
    except ValueError:
        time = None
    if time is None or re.fullmatch(r"[\dW-]+", value):
        raise argparse.ArgumentTypeError(f"{value!r} isn't a date with a time, such as 2026-12-26T14:00 (Pacific time) or 2026-12-26T22:00:00Z")
    return time if time.tzinfo else time.replace(tzinfo=ZoneInfo("America/Los_Angeles"))


def add_version_commands(sub: Any, *, doc_help: str) -> None:
    listing = sub.add_parser(
        "doc_versions_list",
        help="List a doc's old versions, for doc_version_read.",
        description=(
            "List the versions of a doc that Google keeps, oldest first, each with version_id and time (UTC). A busy doc has a few a day, "
            "not one for each edit, and Google can leave some out: about_the_list says more. Exit 0 if listed, 1 if the doc isn't found, 2 on error."
        ),
    )
    listing.add_argument("doc", help=doc_help)
    reading = sub.add_parser(
        "doc_version_read",
        help="Read the text of a doc as it was at a time in the past.",
        description=(
            "Give the text of the newest listed version whose time is not after TIME, from all tabs, without the suggestions that were pending then. "
            "Each paragraph is one line: a heading starts with its # marks, a list item with '- ', and a table row has | between its cells. "
            "An edit made between time and next_version_time isn't in the text, even if it was made before TIME. "
            "In a doc with several tabs, Google doesn't say which formatting was only suggested: a suggested heading or list item then has its mark in the text, "
            "and has_pending_suggestions can be false although formatting was suggested. "
            "Exit 0 if read, 1 if the doc isn't found, Google lists no version that old, or FILE exists, 2 on error."
        ),
    )
    reading.add_argument("doc", help=doc_help)
    reading.add_argument(
        "--as_of",
        required=True,
        metavar="TIME",
        type=_pacific_or_zoned_time,
        help="A date with a time, such as 2026-12-26T14:00: Pacific time, or with Z or an offset at its end. A time from doc_versions_list reads that very version.",
    )
    reading.add_argument("--pending_suggestions", choices=["apply"], help="apply: give the text with all suggestions accepted that were pending then.")
    reading.add_argument("--output", type=Path, metavar="FILE", help="Write the text to this new file. The result then has output_path and no text.")


def run_version_command(client: GoogleDocsClient, args: argparse.Namespace) -> dict[str, Any]:
    doc_id, _ = extract_doc_and_tab(args.doc)
    if args.command == "doc_versions_list":
        return list_versions(client, doc_id)
    return read_version(client, doc_id, as_of=args.as_of, suggestions_accepted=args.pending_suggestions == "apply", output=args.output)


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs doc_versions_list --help, or nn-gdocs doc_version_read --help\n")
    sys.exit(2)
