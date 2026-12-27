"""What Git and the folder say about an agent's worktree: its new files, and the text of a file here and on main."""

from __future__ import annotations

import subprocess
from collections.abc import Collection
from pathlib import Path

GIT_TIME_LIMIT_S = 3
MAX_FILE_BYTES = 1_000_000
UNFINISHED = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply")  # what Git keeps in its folder meanwhile


class GitError(RuntimeError):
    """Git failed; the message holds what it said."""


def run_git(worktree: Path, *arguments: str) -> bytes:
    done = subprocess.run(["git", "--no-optional-locks", "-C", str(worktree), *arguments], capture_output=True, timeout=GIT_TIME_LIMIT_S, check=False)
    if done.returncode:
        raise GitError(f"git {arguments[0]}: {done.stderr.decode('utf-8', 'replace').strip()[:200]}")
    return done.stdout


def list_paths(worktree: Path, *arguments: str) -> list[str]:
    return [field for field in run_git(worktree, *arguments, "-z").decode("utf-8", "surrogateescape").split("\0") if field]


def read_text(data: bytes) -> str | None:
    try:
        return data.decode("utf-8") if len(data) <= MAX_FILE_BYTES else None
    except UnicodeDecodeError:
        return None


class WorktreeFiles:
    """The FileLookup of a worktree."""

    def __init__(self, worktree: Path):
        self.worktree = worktree

    def exists(self, path: str) -> bool:
        return (self.worktree / path).exists()

    def read(self, path: str) -> str | None:
        file = self.worktree / path
        return read_text(file.read_bytes()) if file.is_file() and file.stat().st_size <= MAX_FILE_BYTES else None

    def read_on_main(self, path: str) -> str | None:
        try:
            return read_text(run_git(self.worktree, "show", f"origin/main:{path}"))
        except GitError:
            return None


def list_same_on_main(worktree: Path, paths: Collection[str]) -> set[str]:
    """Those of the paths where main has a file with the same content, such as one copied from there."""
    on_main = set(list_paths(worktree, "ls-tree", "-r", "--name-only", "origin/main")).intersection(paths) if paths else set()
    return {path for path in on_main if (worktree / path).is_file() and (worktree / path).read_bytes() == run_git(worktree, "show", f"origin/main:{path}")}


def is_unfinished(worktree: Path) -> bool:
    """Whether a merge, rebase, cherry-pick or revert is waiting to be finished. Files of other branches look new then."""
    git = worktree / ".git"
    folder = worktree / git.read_text(encoding="utf-8").removeprefix("gitdir:").strip() if git.is_file() else git
    return any((folder / name).exists() for name in UNFINISHED)


def list_new_files(worktree: Path, known: Collection[str]) -> tuple[set[str], set[str]]:
    """The new untracked files, and all new files: those and the files that the branch adds. Moved files are in neither.

    known: the paths where this session has seen a file. A file counts as moved if one of the same name is gone from there,
    from the last commit or from main.
    """
    if is_unfinished(worktree):
        return set(), set()
    untracked = set(list_paths(worktree, "ls-files", "--others", "--exclude-standard"))
    added = set()
    gone_names = {path.rpartition("/")[2] for path in list_paths(worktree, "ls-files", "--deleted")}
    gone_names |= {path.rpartition("/")[2] for path in known if not (worktree / path).exists()}
    fields = iter(list_paths(worktree, "diff", "--name-status", "--find-renames", "--diff-filter=ADR", "--merge-base", "origin/main"))
    for status in fields:
        path = next(fields)
        if status == "A":
            added.add(path)
        elif status == "D":
            gone_names.add(path.rpartition("/")[2])
        else:
            next(fields)  # a rename's new path
    new = {path for path in untracked | added if path.rpartition("/")[2] not in gone_names}
    return new & untracked, new
