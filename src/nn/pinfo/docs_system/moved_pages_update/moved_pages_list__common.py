"""The list of the pages whose home is a page server: reading it, and the lock under which page_home_move writes it. docs_system__contract, section 16.1."""

from __future__ import annotations

import json
import shlex
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path

from nn.common.file_lock__common import hold_lock
from nn.common.json_file__common import read_JSON_file, write_state_file

MOVING, MOVED = "moving", "moved"
KEPT_UP_TO_DATE, FROZEN = "kept_up_to_date", "frozen"
LIST_LOCK_WAIT_S = 30.0


class MovedPagesListError(ValueError):
    """The list is there, but can't be used, so nobody knows where the home of a page is."""


@dataclass(frozen=True)
class MovedPage:
    doc_id: str
    server_page: str
    state: str
    google_doc: str


@dataclass(frozen=True)
class MovedPages:
    server: str = ""
    change_command: str = ""
    pages: Mapping[str, MovedPage] = field(default_factory=dict)  # by title

    def describe_change(self, title: str) -> str:
        """The command that changes the page."""
        return self.change_command.replace("TITLE", shlex.quote(title))


def find_moved_pages_list() -> Path:
    return Path.home() / ".config/nn-agents/pages_kept_elsewhere.json"


def read_moved_pages(path: Path) -> MovedPages:
    """Without a file, no page has moved. Raises MovedPagesListError."""
    try:
        data = read_JSON_file(path, dict, "tell docs_manager, whose list it is")
        pages = {title: MovedPage(**{name: page[name] for name in MovedPage.__dataclass_fields__ if name in page}) for title, page in data["pages"].items()}
        moved = MovedPages(data["server"], data["change_command"], pages)
        texts = [moved.server, moved.change_command, *(text for page in pages.values() for text in (page.doc_id, page.server_page))]
        is_usable = all(isinstance(text, str) and text for text in texts) and all(
            page.state in (MOVING, MOVED) and page.google_doc in (KEPT_UP_TO_DATE, FROZEN) for page in pages.values()
        )
    except FileNotFoundError:
        return MovedPages()
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        raise MovedPagesListError(f"the list of moved pages, {path}, can't be used ({type(error).__name__}: {error})") from error
    if not is_usable:
        raise MovedPagesListError(f"the list of moved pages, {path}, has an empty or unknown value; tell docs_manager, whose list it is")
    return moved


@contextmanager
def hold_moved_pages_list(path: Path) -> Iterator[None]:
    with hold_lock(path.with_suffix(".lock"), LIST_LOCK_WAIT_S) as held:
        if not held:
            raise MovedPagesListError(f"another program has held {path} for {LIST_LOCK_WAIT_S:g} seconds")
        yield


def write_moved_page(path: Path, title: str, page: MovedPage | None) -> None:
    """Put the page on the list in this form, or with None take it off. Everything else in the file stays."""
    with hold_moved_pages_list(path):
        read_moved_pages(path)  # never write over a list that can't be used
        data = json.loads(path.read_text(encoding="utf-8"))
        if page is None:
            data["pages"].pop(title, None)
        else:
            data["pages"][title] = {**data["pages"].get(title, {}), **asdict(page)}
        write_state_file(path, data)


if __name__ == "__main__":
    sys.stderr.write("moved_pages_list__common: Run python -m nn.pinfo.docs_system.page_home_move instead.\n")
    sys.exit(2)
