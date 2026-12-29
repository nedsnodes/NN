"""What a report of reader_report is about: a Google Doc or a file of the repo."""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

PAGE, CODE = "page", "code"
WORKTREE_TEMP_FOLDER = "temp"  # at the top of a checkout; Git ignores it
EXPORT_MANIFEST = "src/nn/pinfo/docs_system/docs_export/docs_export_manifest.json"
MASTERS_MANIFEST = "src/nn/pinfo/docs_system/plain_text_masters_export/plain_text_masters_export_manifest.json"  # of prompts and skills
_DOC_URL = re.compile(r"(?:https?://)?docs\.google\.com/")
_FILE_ENDING = re.compile(r"\.[A-Za-z]\w*$")


class NoSuchFileError(Exception):
    """WHERE is a path, but leads to no file of the repo."""


@dataclass(frozen=True)
class Place:
    where: str  # a file's path from the top of the repo, or a Google Doc's title, ID or URL
    file: Path | None  # None for a Google Doc

    @property
    def kind(self) -> str:
        return PAGE if self.file is None or self.where.endswith(".md") else CODE


def find_place(where: str, home: Path, cwd: Path) -> Place:
    if _DOC_URL.match(where):
        return Place(where, None)
    found = _find_file(where, home, cwd)
    if found is None:
        if "/" not in where and not _FILE_ENDING.search(where):
            return Place(where, None)
        raise NoSuchFileError(
            f"{where} is no file in ~/NN or in a worktree in ~/NN-worktrees. Give --where the file's path without a line number, or a Google Doc's title, ID or URL."
        )
    file, path = found
    if PurePosixPath(path).parts[0] == WORKTREE_TEMP_FOLDER:
        raise NoSuchFileError(
            f"{where} is a working file of one worktree and not in the repo, so it can't be reported here. Tell the agent who wrote it instead."
        )
    title = _find_doc_title(path, home / "NN")
    return Place(title, None) if title else Place(path, file)


def _find_doc_title(path: str, checkout: Path) -> str | None:
    """The title of the Google Doc that the file is an export of, if it is one."""
    exported, masters = (
        json.loads(manifest.read_text(encoding="utf-8")) if manifest.is_file() else {} for manifest in (checkout / EXPORT_MANIFEST, checkout / MASTERS_MANIFEST)
    )
    if path == "AGENTS.md" or path in exported.get("files", {}):
        return PurePosixPath(path).name.removesuffix(".md")
    return next((title for title, exported_to in masters.items() if exported_to == path), None)


def _find_file(where: str, home: Path, cwd: Path) -> tuple[Path, str] | None:
    """The file and its path from the top of the repo, also if it was named through a link."""
    where = where.replace("~", str(home), 1) if where.startswith("~/") else where
    checkout, worktrees = (home / "NN").resolve(), (home / "NN-worktrees").resolve()
    for folder in (cwd, checkout):
        file = (folder / where).resolve()
        if not file.is_file():
            continue
        if file.is_relative_to(checkout):
            return file, file.relative_to(checkout).as_posix()
        if file.is_relative_to(worktrees) and len(parts := file.relative_to(worktrees).parts) > 1:
            return file, "/".join(parts[1:])
    return None


def normalize_text(text: str) -> str:
    """The text as reports are compared: without spaces, capital letters and Markdown's backslashes before underscores."""
    return re.sub(r"\\(?=_)|\s", "", text).casefold()


if __name__ == "__main__":
    print("reader_report: Run the package instead: uv run --project ~/NN python -m nn.pinfo.prose_review.reader_report", file=sys.stderr)
    sys.exit(2)
