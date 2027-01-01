"""Bring the versions that a page got on the page server into its file, each as a commit under its author's name. docs_system__contract, section 16.2."""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nn.pinfo.docs_system.moved_pages_update.moved_pages_list__common import MovedPage, MovedPages, read_moved_pages
from nn.pinfo.docs_system.moved_pages_update.page_server__common import PageServer, PageServerError
from nn.pinfo.docs_system.page_change.page_change import save
from nn.pinfo.docs_system.pages_folder_update.home_files__common import RunGit, describe_put_back, hold_folder_lock, list_changed_files, put_back
from nn.pinfo.docs_system.pages_folder_update.page_text import build_server_notice, read_server_version, remove_copy_notice
from nn.pinfo.docs_system.pages_folder_update.pages_folder_update import find_closed_kind, find_page_path

Json = dict[str, Any]


class TextMayBeLost(Exception):
    """The file and the server don't fit together, so nothing more is copied until somebody has looked."""


class PageIsMoving(Exception):
    """The list changed while the page was being copied."""


def changes_text(entry: Json) -> bool:
    return entry.get("result") == "applied" and ("edits" in entry or "move" in entry)


def name_author(entry: Json, server_page: str, server: PageServer) -> str:
    """Whose words the entry brought into the text. One that lets a suggestion in names the suggestion, and at most who kept it."""
    suggestion = entry.get("of")
    if entry.get("kind") in ("taken", "keep") and isinstance(suggestion, int):
        entry = server.list_entries(server_page, suggestion - 1, suggestion)[0]
    return (entry.get("by") or {}).get("name") or "outside"


def list_editors(entry: Json, server_page: str, server: PageServer) -> list[str]:
    """Who changed the suggestion before it went in."""
    numbers = entry.get("edited_by") or []
    return list(dict.fromkeys(name_author(server.list_entries(server_page, number - 1, number)[0], server_page, server) for number in numbers))


@dataclass(frozen=True)
class PagesFolders:
    """The two folders with the pages' files, and how to work in them."""

    open_folder: Path
    closed_folder: Path
    list_path: Path
    run_git: RunGit
    lock_wait_s: float
    tell_put_back: Callable[[str], None]

    def find(self, title: str) -> tuple[Path, Path]:
        """The page's file and the folder, a Git repository, that it is in."""
        path = find_page_path(title, self.open_folder, self.closed_folder)
        return path, self.open_folder if path.is_relative_to(self.open_folder) else self.closed_folder

    def read(self, title: str) -> str:
        """The page's file in HEAD."""
        path, folder = self.find(title)
        return self.run_git(["show", f"HEAD:{path.relative_to(folder)}"], folder)

    def put_back(self, title: str) -> None:
        """Undo a change by hand, which is kept in a commit of its own. The caller holds the lock."""
        path, folder = self.find(title)
        name = str(path.relative_to(folder))
        if list_changed_files(folder, self.run_git, name):
            self.tell_put_back(describe_put_back(folder, [name], put_back(folder, [name], self.run_git)))

    def write_first_line(self, title: str, first_line: str, author: str, more: str = "") -> None:
        """Give the page another first line, and commit that. The caller holds the lock."""
        path, folder = self.find(title)
        old = self.read(title)
        if (new := f"{first_line}\n\n{remove_copy_notice(old)}") != old:
            save(path, folder, title, new, author, self.run_git, more)


def describe_readers(title: str) -> str:
    kind = find_closed_kind(title)
    return kind.readers if kind else ""


def build_first_line(title: str, version: int, moved: MovedPages) -> str:
    return build_server_notice(title, version, moved.describe_change(title), describe_readers(title))


def compare_with_server(title: str, page: MovedPage, folders: PagesFolders, server: PageServer) -> int:
    """The version of the file, whose text is the server's text of this version. Raises TextMayBeLost."""
    path, folder = folders.find(title)
    text = folders.read(title)
    version = read_server_version(text)
    where = f"The file: git -C {folder} show HEAD:{path.relative_to(folder)}. The page server's page: {page.server_page}"
    if version is None:
        raise TextMayBeLost(f"{title}: the first line of its file names no version, so nothing more is copied. {where}")
    on_server = server.read_version(page.server_page, version)
    if on_server is None:
        raise TextMayBeLost(
            f"{title}: its file has version {version}, which the page server doesn't have, so text may be lost there. Nothing more is copied. {where}"
        )
    if on_server["text"] != remove_copy_notice(text):
        raise TextMayBeLost(
            f"{title}: its file and the page server have different texts for version {version}, so text may be lost. Nothing more is copied. {where}"
        )
    return version


def copy_new_versions(title: str, page: MovedPage, moved: MovedPages, folders: PagesFolders, server: PageServer, copied: list[int]) -> int:
    """Bring the file up to the server's newest version, which it returns. copied gets each version right after its commit.

    Raises TextMayBeLost, PageServerError, and PageIsMoving if the list has another state for the page by now."""
    newest = server.read_page(page.server_page)
    try:
        version = compare_with_server(title, page, folders, server)
    except TextMayBeLost:
        if newest is None or not newest["text"] or newest["text"] != remove_copy_notice(folders.read(title)):
            raise
        # The server has the file's text under another number, as after it came back from an archive and somebody put the lost text in: go on from there.
        _, folder = folders.find(title)
        with hold_folder_lock(folder, folders.lock_wait_s):
            if read_moved_pages(folders.list_path).pages.get(title) != page:
                raise PageIsMoving(title) from None
            folders.put_back(title)
            first_line = build_first_line(title, newest["version"], moved)
            folders.write_first_line(title, first_line, "moved_pages_update", f", version {newest['version']}")
        copied.append(newest["version"])
        return newest["version"]
    if newest is None or newest["version"] < version:
        raise TextMayBeLost(
            f"{title}: its file has version {version}, but the page server only {newest['version'] if newest else 'none'}. Nothing more is copied"
        )
    if not newest["text"]:
        raise TextMayBeLost(
            f"{title}: its text on the page server is empty since version {newest['version']}, and its file has version {version}. Nothing more is copied"
        )
    path, folder = folders.find(title)
    for entry in server.list_entries(page.server_page, version, newest["version"]):
        if not changes_text(entry):
            continue
        number = entry["entry"]
        text = server.read_version(page.server_page, number)
        if text is None:
            raise PageServerError(f"the page server gave entry {number} of {title}, but not its text")
        author = name_author(entry, page.server_page, server)
        editors = list_editors(entry, page.server_page, server)
        more = f", version {number}" + (f", edited by {', '.join(editors)}" if editors else "")
        with hold_folder_lock(folder, folders.lock_wait_s):
            if read_moved_pages(folders.list_path).pages.get(title) != page:
                raise PageIsMoving(title)
            folders.put_back(title)
            if read_server_version(folders.read(title)) != (copied[-1] if copied else version):
                raise PageIsMoving(title)  # page_home_move was faster
            save(path, folder, title, f"{build_first_line(title, number, moved)}\n\n{text['text']}", author, folders.run_git, more)
        copied.append(number)
    return newest["version"]


if __name__ == "__main__":
    sys.stderr.write("moved_page_copy: Run python -m nn.pinfo.docs_system.moved_pages_update instead.\n")
    sys.exit(2)
