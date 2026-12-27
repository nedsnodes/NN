"""Claude Code PostToolUseFailure hook: after a shell command failed on a path that doesn't exist, say where the file is.

Usage (from .claude/settings.json, on the Bash tool; stdin is the hook's JSON input):
    python3 ~/NN/src/nn/tools/missing_path_hint/missing_path_hint_hook.py 2>/dev/null || true

For each path that the command's output calls missing ("PATH: No such file or directory"), it gives the agent one line:
- a relative path that exists from the session's folder or from the top of the NN checkout: its full path. The
  command probably ran in another folder, such as after "cd FOLDER && ...", but the hook isn't told which one
- another path in an NN checkout: the files and folders of that name that Git tracks there
- another path in the home folder: the nearest folder above it that exists
It says nothing about any other path, and gives only paths, never a file's content.

It is stdlib only and runs under the machine's own python3. If it fails, the agent sees the command's error alone.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path, PurePosixPath

MAX_HINTS = 5
MAX_PLACES = 5
MISSING_PATH_LINE = re.compile(
    r"(?:[\s:]'([^'\n]+)'|(?:^|: |can't read )([^\s:']+))(?: for reading)?: (?:\[Errno 2\] )?No such file or directory\.?$", re.MULTILINE
)


def find_missing_paths(error: str) -> list[str]:
    return list(dict.fromkeys(quoted or plain for quoted, plain in MISSING_PATH_LINE.findall(error)))


def list_tracked_paths(checkout: Path) -> list[str]:
    """Every file that Git tracks in the checkout, and every folder that holds one."""
    listed = subprocess.run(["git", "-C", str(checkout), "ls-files", "-z", "--deduplicate"], capture_output=True, text=True, timeout=5, check=True)
    files = [file for file in listed.stdout.split("\0") if file]
    folders = {str(folder) for file in files for folder in PurePosixPath(file).parents if str(folder) != "."}
    return sorted([*files, *folders])


def find_checkout(path: Path, home: Path) -> Path | None:
    """The NN checkout that holds this absolute path: ~/NN or a folder in ~/NN-worktrees."""
    for folder in (path, *path.parents):
        if folder == home / "NN" or folder.parent == home / "NN-worktrees":
            return folder if folder.is_dir() else None
    return None


def build_hint(missing: str, cwd: Path, home: Path, project: Path | None, tracked: Callable[[Path], list[str]]) -> str | None:
    path = Path(os.path.normpath(cwd / missing))
    checkout = find_checkout(path, home)
    if not os.path.isabs(missing):
        checkout = checkout or find_checkout(cwd, home) or project
        for folder in filter(None, (cwd, checkout)):
            if (folder / missing).exists():
                return f"{missing}: it is at {os.path.normpath(folder / missing)}; if the command ran in another folder, use that full path"
        if checkout is None:
            return None
    elif Path(missing).exists():  # something has made it since
        return None
    if checkout is None:
        nearest = next(folder for folder in path.parents if folder.is_dir())
        return f"{missing}: the nearest folder that exists is {nearest}" if home in nearest.parents else None
    places = [place for place in tracked(checkout) if PurePosixPath(place).name == path.name and (checkout / place).exists()]
    if not places or len(places) > MAX_PLACES:
        return None
    return f"{missing}: in {checkout}, that name is at {', '.join(places)}"


def main(stdin=sys.stdin, stdout=sys.stdout, home: Path | None = None, project: Path | None = None) -> int:
    hook_input = json.load(stdin)
    missing = find_missing_paths(hook_input["error"])
    if not missing:
        return 0
    home = home or Path.home()
    if project is None and "CLAUDE_PROJECT_DIR" in os.environ:
        project = find_checkout(Path(os.environ["CLAUDE_PROJECT_DIR"]), home)
    hints = [build_hint(path, Path(hook_input["cwd"]), home, project, list_tracked_paths) for path in missing[:MAX_HINTS]]
    if lines := [hint for hint in hints if hint]:
        text = "The missing paths, looked up on this machine:\n" + "\n".join(lines)
        stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUseFailure", "additionalContext": text}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
