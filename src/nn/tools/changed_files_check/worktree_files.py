"""What Git and the folder say about an agent's worktree: its new files, what a commit changes, and the text of a file here, in Git and on main."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Collection
from functools import cached_property
from pathlib import Path

from nn.tools.changed_files_check.rule_set_types import Change

GIT_TIME_LIMIT_S = 3
MAX_FILE_BYTES = 1_000_000
WRONG_PLACE_FOLDER = "temp/wrong_place"  # Git ignores temp/
UNFINISHED = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply")  # what Git keeps in its folder meanwhile


class GitError(RuntimeError):
    """Git failed; the message holds what it said."""


def run_git(worktree: Path, *arguments: str) -> bytes:
    done = subprocess.run(
        ["git", "--no-optional-locks", "-C", str(worktree), *arguments],
        capture_output=True,
        timeout=GIT_TIME_LIMIT_S,
        check=False,
        env=os.environ | {"LC_ALL": "C"},
    )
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

    main = "origin/main"

    def __init__(self, worktree: Path):
        self.worktree = worktree

    def exists(self, path: str) -> bool:
        return (self.worktree / path).exists()

    def is_inside(self, path: str) -> bool:
        """Whether path really is in the worktree. A link, .. or an absolute path could lead out of it."""
        return (self.worktree / path).parent.resolve().is_relative_to(self.worktree.resolve())

    def read(self, path: str) -> str | None:
        file = self.worktree / path
        return read_text(file.read_bytes()) if file.is_file() and file.stat().st_size <= MAX_FILE_BYTES else None

    def read_on_main(self, path: str) -> str | None:
        try:
            return read_text(run_git(self.worktree, "show", f"{self.main}:{path}"))
        except GitError as error:
            if "does not exist in" in str(error) or "exists on disk, but not in" in str(error):
                return None
            raise


def move_file(old: Path, new: Path) -> bool:
    """False, with nothing changed, if new exists or can't be made. A hard link fails then, where a rename would overwrite."""
    try:
        new.parent.mkdir(parents=True, exist_ok=True)
        os.link(old, new)
    except OSError:
        return False
    old.unlink()
    return True


def get_branch(worktree: Path) -> str:
    """ "" on a detached HEAD."""
    return run_git(worktree, "branch", "--show-current").decode("utf-8", "surrogateescape").strip()


class GitFiles(WorktreeFiles):
    """The FileLookup of a commit, or of Git's index (commit "")."""

    def __init__(self, worktree: Path, commit: str, main: str = WorktreeFiles.main):
        super().__init__(worktree)
        self.commit = commit
        self.main = main

    @cached_property
    def paths(self) -> frozenset[str]:
        arguments = ("ls-tree", "-r", "--name-only", self.commit) if self.commit else ("ls-files",)
        return frozenset(list_paths(self.worktree, *arguments))

    def exists(self, path: str) -> bool:
        return path in self.paths or any(name.startswith(f"{path}/") for name in self.paths)

    def read(self, path: str) -> str | None:
        return read_text(run_git(self.worktree, "show", f"{self.commit}:{path}")) if path in self.paths else None


def list_changes(worktree: Path, base: str, commit: str) -> list[Change] | None:
    """What the commit, or the index (commit ""), changes against base. None if the index has a conflict, as git merge --squash can leave it.

    A file that is new in one folder and gone from another counts as moved, also if it was changed too much for Git to see that.
    """
    between = (base, commit) if commit else ("--cached", base)
    fields = iter(list_paths(worktree, "diff", "--name-status", "--find-renames", *between))
    changes = []
    for status in fields:
        path = next(fields)
        if status[0] == "U":
            return None
        if status[0] == "R":
            changes.append(Change(next(fields), "moved", path))
        else:
            changes.append(Change(path, {"A": "new", "D": "deleted"}.get(status[0], "changed")))
    by_name: dict[str, list[Change]] = {}
    for change in changes:
        if change.kind in ("new", "deleted"):
            by_name.setdefault(change.path.rpartition("/")[2], []).append(change)
    for pair in by_name.values():
        if sorted(change.kind for change in pair) == ["deleted", "new"]:
            old, new = sorted(pair, key=lambda change: change.kind)
            changes.remove(old)
            changes[changes.index(new)] = Change(new.path, "moved", old.path)
    return changes


def list_on_main(worktree: Path, paths: Collection[str], untracked: Collection[str]) -> set[str]:
    """Those of the paths that aren't new, because main has the file: an untracked one only if its content is the same, such as a copy.

    After a squash merge, a branch's files still look added until it takes in main.
    """
    on_main = set(list_paths(worktree, "ls-tree", "-r", "--name-only", "origin/main")).intersection(paths) if paths else set()

    def is_same(path: str) -> bool:
        return (worktree / path).is_file() and (worktree / path).read_bytes() == run_git(worktree, "show", f"origin/main:{path}")

    return {path for path in on_main if path not in untracked or is_same(path)}


def is_unfinished(worktree: Path) -> bool:
    """Whether a merge, rebase, cherry-pick or revert is waiting to be finished. Files of other branches look new then."""
    git = worktree / ".git"
    folder = worktree / git.read_text(encoding="utf-8").removeprefix("gitdir:").strip() if git.is_file() else git
    return any((folder / name).exists() for name in UNFINISHED)


def list_new_files(worktree: Path, known: Collection[str]) -> tuple[set[str], set[str], set[str]] | None:
    """All untracked files; the new files: untracked ones and those that the branch adds, without moved ones; and the files whose text the branch changes.

    One that was moved and changed too much for Git to see the move is among the last.

    known: the paths where this session has seen a file. A file counts as moved if one of the same name is gone from there,
    from the last commit or from main. None while a merge or the like is unfinished.
    """
    if is_unfinished(worktree):
        return None
    fields = list_paths(worktree, "diff-files", "--name-status", "--diff-filter=DU")
    if "U" in fields[::2]:  # a conflict, also of git merge --squash, which leaves no other sign
        return None
    gone_names = {path.rpartition("/")[2] for path in fields[1::2]}
    untracked = set(list_paths(worktree, "ls-files", "--others", "--exclude-standard"))
    added, changed = set(), set()
    gone_names |= {path.rpartition("/")[2] for path in known if not (worktree / path).exists()}
    fields = iter(list_paths(worktree, "diff", "--name-status", "--find-renames", "--diff-filter=ADMR", "--merge-base", "origin/main"))
    for status in fields:
        path = next(fields)
        if status == "A":
            added.add(path)
        elif status == "D":
            gone_names.add(path.rpartition("/")[2])
        elif status == "M":
            changed.add(path)
        else:
            new_path = next(fields)
            if status != "R100":  # moved, with the same text
                changed.add(new_path)
    new = {path for path in untracked | added if path.rpartition("/")[2] not in gone_names}
    return untracked, new, changed | (added - new)


if __name__ == "__main__":
    sys.stderr.write("changed_files_check: run the package instead: uv run python -m nn.tools.changed_files_check --help\n")
    sys.exit(2)
