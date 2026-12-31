"""Which Google Docs are written from a file: the pages whose home is a file in ~/NN-pages. nn-gdocs doesn't change the text of these docs.

A program of docs_manager's writes them from their files, so a change that is made only in the doc would never reach the page. The list is read
anew at each call, because a page can move to a file while the MCP server runs.
"""

from __future__ import annotations

import json
import shlex
import sys
from pathlib import Path

from nn_gdocs.nn_gdocs_errors import FileHomeRefusedError

PAGES_WITH_FILE_AS_HOME = Path(__file__).resolve().parents[5] / "pinfo" / "docs_system" / "page_change" / "pages_with_file_as_home.json"  # title: doc ID


class PageListError(RuntimeError):
    """The list of the pages whose home is a file can't be used, so nobody can tell whether a doc is on it (exit 2)."""


def read_pages_by_doc() -> dict[str, str]:
    """The title of each page whose home is a file, by its doc's ID."""
    try:
        pages = json.loads(PAGES_WITH_FILE_AS_HOME.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        why = f"{type(exc).__name__}: {' '.join(str(exc).split())}"
    else:
        if isinstance(pages, dict) and all(isinstance(doc_id, str) for doc_id in pages.values()):
            return {doc_id: title for title, doc_id in pages.items()}
        why = "it isn't a JSON object whose values are texts"
    raise PageListError(f"The list of the pages whose home is a file, {PAGES_WITH_FILE_AS_HOME}, can't be used ({why}). Tell docs_manager, whose list it is")


def why_home_is_file(title: str) -> str:
    """Why the text of this page's doc isn't changed here, and what to do instead."""
    return (
        f"the home of the page {title!r} is a file, and a program writes this Google Doc from it, so a change made only here would not reach the page. "
        "Change the page with the command below. Its FILE is a JSON list of changes with the op replace, insert_after, insert_before or append, "
        "and only the fields op, find and text; find is text of the page's file that stands there exactly once, and append has none. "
        f"The command: uv run --project ~/NN python -m nn.pinfo.docs_system.page_change {shlex.quote(title)} --changes FILE"
    )


def refuse_if_home_is_file(doc_id: str, *, from_home_file: bool = False) -> None:
    """Refuse to change the text of a doc on the list or, for the program that writes these docs from their files, of any other doc."""
    title = read_pages_by_doc().get(doc_id)
    if from_home_file and title is None:
        raise FileHomeRefusedError(
            f"Nothing was written in {doc_id}, because it isn't on the list of the docs that are written from a file ({PAGES_WITH_FILE_AS_HOME.name}), "
            "and --from_home_file is only for these."
        )
    if title is not None and not from_home_file:
        raise FileHomeRefusedError(f"Nothing was written in {doc_id}: {why_home_is_file(title)}")


def why_home_is_file_if_listed(doc_id: str) -> str | None:
    """``why_home_is_file`` for a doc on the list, else None. For what doesn't change a doc's text: there, a list that can't be used counts as empty."""
    try:
        title = read_pages_by_doc().get(doc_id)
    except PageListError:
        return None
    return None if title is None else why_home_is_file(title)


def why_text_stays(doc_id: str) -> str | None:
    """Why a command whose main job is another one leaves the doc's text alone: the page's home is a file, or the list can't say. Else None."""
    try:
        title = read_pages_by_doc().get(doc_id)
    except PageListError as exc:
        return str(exc)
    return None if title is None else why_home_is_file(title)


def page_list_warnings() -> list[str]:
    """The warning for a command that goes on although the list can't be used."""
    try:
        read_pages_by_doc()
    except PageListError as exc:
        return [f"{exc}. Until then, nn-gdocs changes no doc's text."]
    return []


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
