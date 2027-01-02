"""Save agents' files in compressed tar files, for tests that reopen old sessions. agent_temp_files_delete deletes the old tar files."""

from __future__ import annotations

import io
import os
import re
import stat
import tarfile
from collections.abc import Set as AbstractSet
from pathlib import Path

from nn.common.file_lock__common import refuse_second_writer

# In ~/.local/state/nn-agents: temporary files and the tar files of them, what the Mac sent, and sign-in files, which can be made again.
AGENT_STATE_LEFT_OUT = frozenset({"claude_tmp", "agent_temp_files_kept", "mac-transcripts", "mac-codex-sessions", "mac-state", "github-app"})
FOLDERS_NOT_KEPT = {".git", "node_modules", "__pycache__", ".cache", ".pytest_cache", ".ruff_cache"}
_SIGN_IN_FILE = re.compile(r"\.credentials\.json|auth\.json|\.?claude\.json.*|.*\.(pem|key)")
# Compressed at level 1: 5 to 10 times as fast as the default, 9, for files about 20% larger. An agent's call waits for session_state_save_hook.
KEPT_TAR_NAME = "%Y-%m-%dT%H%M%SZ.tar.gz"


def is_not_kept(folder: str, names: set[str]) -> bool:
    """Whether the folder, which holds these names, can be made again: a cache, a virtual environment, Git's own files or a copy of the repo."""
    name = os.path.basename(folder)
    return (
        name in FOLDERS_NOT_KEPT
        or name.startswith("pytest-of-")
        or "pyvenv.cfg" in names
        or {"HEAD", "objects", "refs"} <= names
        or ("pyproject.toml" in names and os.path.isdir(os.path.join(folder, "src", "nn")))
    )


def select_files_to_keep(paths: list[str], max_bytes: int, changed_since: float) -> tuple[list[str], list[str]]:
    """The files among the paths that are small enough, changed since then and aren't for signing in, and those of them that can't be read."""
    to_keep: list[str] = []
    unreadable: list[str] = []
    for path in paths:
        try:
            status = os.lstat(path)
        except FileNotFoundError:  # agents may be working in the folder
            continue
        if not stat.S_ISREG(status.st_mode) or status.st_size > max_bytes or status.st_ctime < changed_since or _SIGN_IN_FILE.fullmatch(os.path.basename(path)):
            continue
        if os.access(path, os.R_OK):
            to_keep.append(path)
        elif os.path.lexists(path):  # not one that has gone since lstat
            unreadable.append(path)
    return to_keep, unreadable


def list_files_to_keep(folder: Path, max_bytes: int, changed_since: float = 0.0, left_out: AbstractSet[str] = frozenset()) -> tuple[list[str], list[str]]:
    """The folder's files that can't be made again, and those files and folders that can't be read.
    changed_since is in seconds since 1970, and left_out names files and folders directly in the folder."""
    to_keep: list[str] = []
    unreadable: list[str] = []

    def note_unreadable_folder(error: OSError) -> None:
        # Not a folder that has gone since its parent was read, nor one without any permission: an overlay mount leaves an empty one like that.
        if isinstance(error, PermissionError) and stat.S_IMODE(os.lstat(error.filename).st_mode):
            unreadable.append(error.filename)

    for parent, folders, files in os.walk(folder, onerror=note_unreadable_folder):
        if not os.access(parent, os.X_OK) and os.path.lexists(parent):  # it can be listed, but not entered
            unreadable.append(parent)
            folders.clear()
            continue
        if parent == str(folder):
            folders[:] = [name for name in folders if name not in left_out]
            files = [name for name in files if name not in left_out]
        if is_not_kept(parent, {*folders, *files}):
            folders.clear()
            continue
        for found, more in zip(
            (to_keep, unreadable), select_files_to_keep([os.path.join(parent, file) for file in files], max_bytes, changed_since), strict=True
        ):
            found += more
    return sorted(to_keep), sorted(unreadable)


def save_kept_files(folder: Path, files: list[str], target: Path) -> set[str]:
    """Save the files, with their paths inside the folder, as the tar file target. A file that has gone meanwhile is left out.
    Returns the files that were saved."""
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    saved: set[str] = set()
    with refuse_second_writer(target.parent):
        unfinished = target.parent / "unfinished"
        try:
            with (
                open(os.open(unfinished, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as file,
                tarfile.open(fileobj=file, mode="w:gz", compresslevel=1) as tar,
            ):
                for path in files:
                    try:
                        entry = tar.gettarinfo(path, arcname=os.path.relpath(path, folder))
                        content = Path(path).read_bytes()
                    except FileNotFoundError:
                        continue
                    entry.type, entry.linkname, entry.size = tarfile.REGTYPE, "", len(content)  # it may have grown, or be a hard link
                    tar.addfile(entry, io.BytesIO(content))
                    saved.add(path)
            unfinished.rename(target)
        finally:
            unfinished.unlink(missing_ok=True)
    return saved
