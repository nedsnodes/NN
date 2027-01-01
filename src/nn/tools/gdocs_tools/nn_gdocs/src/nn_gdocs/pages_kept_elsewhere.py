"""Which pages are kept by another program than Google Docs. nn-gdocs doesn't change the Google Docs of these pages, and says which command changes the page.

The list is read anew at each call, because a page can get onto it while the MCP server runs.
"""

from __future__ import annotations

import json
import shlex
import sys
from dataclasses import dataclass
from pathlib import Path

from nn_gdocs.nn_gdocs_errors import FileHomeRefusedError

PAGES_KEPT_ELSEWHERE = Path.home() / ".config" / "nn-agents" / "pages_kept_elsewhere.json"
_KEPT_UP_TO_DATE, _FROZEN = "kept_up_to_date", "frozen"


class PageListError(RuntimeError):
    """A list of the pages whose docs nn-gdocs doesn't change can't be used, so nobody can tell whether a doc is on it (exit 2)."""


@dataclass(frozen=True)
class PageKeptElsewhere:
    title: str
    change_command: str  # with the title in it
    is_frozen: bool  # no program writes the Google Doc any more

    @property
    def why_doc_stays(self) -> str:
        return (
            f"the page {self.title!r} is kept by another program than Google Docs, so a change or a comment made in this Google Doc would not reach it. "
            f"Change the page with this command: {self.change_command}"
        )


def read_pages_kept_elsewhere() -> dict[str, PageKeptElsewhere]:
    """These pages, each by its doc's ID. Without the file there are none."""
    try:
        found = json.loads(PAGES_KEPT_ELSEWHERE.read_text(encoding="utf-8"))
        command, pages = found["change_command"], found["pages"]
        if not isinstance(command, str) or not all(isinstance(page["doc_id"], str) for page in pages.values()):
            raise TypeError("change_command and each doc_id must be texts")
        if unknown := [title for title, page in pages.items() if page["google_doc"] not in (_KEPT_UP_TO_DATE, _FROZEN)]:
            raise ValueError(f"google_doc must be {_KEPT_UP_TO_DATE} or {_FROZEN}, and isn't for {unknown[0]!r}")
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        why = f"{type(exc).__name__}: {' '.join(str(exc).split())}"
        raise PageListError(
            f"The list of the pages that are kept elsewhere, {PAGES_KEPT_ELSEWHERE}, can't be used ({why}). Tell docs_manager, whose program writes it"
        ) from exc
    return {
        page["doc_id"]: PageKeptElsewhere(title, command.replace("TITLE", shlex.quote(title)), page["google_doc"] == _FROZEN) for title, page in pages.items()
    }


def is_kept_elsewhere(doc_id: str) -> bool:
    """For what doesn't change the doc: there, a list that can't be used counts as empty."""
    try:
        return doc_id in read_pages_kept_elsewhere()
    except PageListError:
        return False


def refuse_if_kept_elsewhere(doc_id: str) -> None:
    """Refuse what is refused only for these docs, such as a comment or another title."""
    if page := read_pages_kept_elsewhere().get(doc_id):
        raise FileHomeRefusedError(f"Nothing was changed in {doc_id}: {page.why_doc_stays}")


def kept_elsewhere_warnings() -> list[str]:
    """The warning for a command that goes on although the list can't be used."""
    try:
        read_pages_kept_elsewhere()
    except PageListError as exc:
        return [f"{exc}. Until then, nn-gdocs changes no doc's text, and what it reads of a page that is kept elsewhere can be out of date."]
    return []


if __name__ == "__main__":
    sys.stderr.write("nn-gdocs: Run the CLI instead: nn-gdocs --help\n")
    sys.exit(2)
