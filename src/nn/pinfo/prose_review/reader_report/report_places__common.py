"""What a report of reader_report is about, a Google Doc or a file of the repo, and who owns that file."""

from __future__ import annotations

import ast
import json
import re
import sys
from dataclasses import dataclass
from functools import partial
from pathlib import Path, PurePosixPath

from nn.common.nn_agents_config__common import nn_agents_config_path, read_nn_agents_config
from nn.common.page_owner_find__common import find_header_owner, find_owner

PAGE, CODE = "page", "code"
CODE_FOLDER = PurePosixPath("src/nn")
SHARED_CODE_FOLDER, SHARED_CODE_OWNER = CODE_FOLDER / "common", "nn-leader"
OWNER_OUTSIDE_SUBSYSTEMS = "misc_manager"
DEFAULT_TEST_OWNER = "test_systems_manager"
WORKTREE_TEMP_FOLDER = "temp"  # at the top of a checkout; Git ignores it
EXPORT_MANIFEST = "src/nn/pinfo/docs_system/docs_export/docs_export_manifest.json"
MASTERS_MANIFEST = "src/nn/pinfo/docs_system/plain_text_masters_export/plain_text_masters_export_manifest.json"  # of prompts and skills
RULES_FILE = "src/nn/design_to_main/git_and_github/task_to_pull_request/code_writer_rules_trial.py"
RULES_OWNER = "code_review_system_manager"
MIN_WORDS_IN_RULES = 8  # shorter quotes can stand in another page too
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


def find_place_owner(place: Place, quote: str, home: Path) -> str:
    """The agent that owns the text, or "" if nobody does or only nn-gdocs knows."""
    checkout = home / "NN"
    rules = normalize_text(_read_rules(checkout / RULES_FILE))
    if rules and (place.where == RULES_FILE or (len(quote.split()) >= MIN_WORDS_IN_RULES and normalize_text(quote) in rules)):
        return RULES_OWNER
    if place.file is None:
        return ""
    read_page = partial(Path.read_text, encoding="utf-8", errors="replace")
    if place.kind == PAGE:
        on_main = checkout / place.where
        if owner := find_header_owner(read_page(on_main if on_main.is_file() else place.file)):
            return owner
    path = PurePosixPath(place.where)
    folders = [folder for folder in path.parents if folder.is_relative_to(CODE_FOLDER)]
    pages = [page.relative_to(checkout).as_posix() for folder in folders for page in (checkout / folder).glob("*__AA.md")]
    if not pages:
        return SHARED_CODE_OWNER if path.is_relative_to(SHARED_CODE_FOLDER) else OWNER_OUTSIDE_SUBSYSTEMS
    owners = [find_owner(str(folder / path.name), pages, lambda page: read_page(checkout / page)) or "" for folder in folders]  # the nearest first
    return _find_test_owner(owners, home) if "tests" in path.parent.parts else owners[0]


def _find_test_owner(managers: list[str], home: Path) -> str:
    """The test manager of the lowest subsystem that has one. The managers themselves may not see tests."""
    config = nn_agents_config_path(home)
    agents = read_nn_agents_config(config).get("agents", {}) if config.is_file() else {}
    test_managers = [f"{manager.removesuffix('_manager')}_test_manager" for manager in managers if manager.endswith("_manager")]
    return next((test_manager for test_manager in test_managers if test_manager in agents), DEFAULT_TEST_OWNER)


def _read_rules(file: Path) -> str:
    """The text that the file gives to the name RULES, or "". The file is parsed and never run, because it belongs to another trial."""
    try:
        statements = ast.parse(file.read_text(encoding="utf-8")).body
    except (OSError, SyntaxError, ValueError):
        return ""
    for statement in statements:
        targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target] if isinstance(statement, ast.AnnAssign) else []
        if any(isinstance(target, ast.Name) and target.id == "RULES" for target in targets):
            value = getattr(statement, "value", None)
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                return value.value
    return ""


def normalize_text(text: str) -> str:
    """The text as reports are compared: without spaces, capital letters and Markdown's backslashes before underscores."""
    return re.sub(r"\\(?=_)|\s", "", text).casefold()


if __name__ == "__main__":
    print("reader_report: Run the package instead: uv run --project ~/NN python -m nn.pinfo.prose_review.reader_report", file=sys.stderr)
    sys.exit(2)
