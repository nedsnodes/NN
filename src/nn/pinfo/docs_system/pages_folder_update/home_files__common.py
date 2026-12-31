"""What pages_folder_update and page_change share: the pages whose home is a file, the lock of a pages folder, and how a file is put back.

The right text of a page whose home is a file is always that of HEAD, because page_change commits each change before it lets go of the lock.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from nn.common.file_lock__common import hold_lock
from nn.common.json_file__common import read_JSON_file

PAGES_WITH_FILE_AS_HOME = Path(__file__).parents[1] / "page_change" / "pages_with_file_as_home.json"
LOCK_WAIT_S = 30.0

RunGit = Callable[[list[str], Path], str]  # in this folder; raises CalledProcessError


class PagesFolderBusy(Exception):
    """Another program held the lock of the folder for too long."""


def read_pages_with_file_as_home(path: Path) -> dict[str, str]:
    """By title, the ID of the page's Google Doc."""
    pages = read_JSON_file(path, dict, "it has each page's title as key and the ID of its Google Doc as value")
    if not all(isinstance(doc_id, str) and doc_id for doc_id in pages.values()):
        raise ValueError(f"{path} has a page without the ID of its Google Doc")
    return pages


@contextmanager
def hold_folder_lock(folder: Path, wait_s: float = LOCK_WAIT_S) -> Iterator[None]:
    """Never ask Google while you hold it: page_change waits for it."""
    if not (folder / ".git" / "HEAD").is_file():  # the lock file would make a .git that looks like a repository
        raise FileNotFoundError(f"{folder} is no Git repository, so its pages are missing. Tell docs_manager")
    with hold_lock(folder / ".git" / "nn_pages_lock", wait_s) as held:
        if not held:
            raise PagesFolderBusy(f"another program has been changing {folder} for {wait_s:g} seconds")
        # Only programs that hold this lock commit here, so this one is left from a Git that was killed.
        (folder / ".git" / "index.lock").unlink(missing_ok=True)
        yield


def put_back(folder: Path, names: list[str], run_git: RunGit) -> str:
    """Give these files the text of HEAD, and keep what they had as a commit on a branch of its own, whose ID this returns. The caller holds the lock."""
    # HEAD stays, so if a step fails, the next run finds the change again.
    run_git(["read-tree", "HEAD"], folder)  # a run that was stopped can have left other files in the index
    run_git(["add", "--all", "--", *names], folder)
    tree = run_git(["write-tree"], folder).strip()
    commit = run_git(["commit-tree", tree, "-p", "HEAD", "-m", "Changed by someone else, and undone"], folder).strip()
    run_git(["update-ref", f"refs/heads/undone/{commit}", commit], folder)  # so that Git never deletes it
    run_git(["reset", "--quiet", "HEAD", "--", *names], folder)
    known = [name for name in run_git(["ls-tree", "-r", "-z", "--name-only", "HEAD", "--", *names], folder).split("\0") if name]
    if known:
        run_git(["checkout", "--quiet", "HEAD", "--", *known], folder)
    for name in names:
        if name in known:
            (folder / name).chmod(0o444)  # Git keeps no such right
        else:
            (folder / name).unlink(missing_ok=True)
    return commit


def list_changed_files(folder: Path, run_git: RunGit, *names: str) -> list[str]:
    """The files that differ from HEAD, of these or of all."""
    entries = run_git(["status", "--porcelain", "-z", "--untracked-files=all", "--no-renames", "--", *names], folder).split("\0")
    return [entry[3:] for entry in entries if entry]


def describe_put_back(folder: Path, names: list[str], commit: str) -> str:
    return (
        f"someone changed files in {folder}, which only programs write, so they were put back. The change is kept in the commit {commit} there: "
        f"git -C {folder} show {commit}. Files: {', '.join(str(folder / name) for name in names[:10])}. If the change is wanted, make it in the Google Doc or, "
        "for a page whose home is its file, with page_change, or ask the agent that made it to."
    )


if __name__ == "__main__":
    sys.stderr.write("home_files__common: Run python -m nn.pinfo.docs_system.page_change instead.\n")
    sys.exit(2)
