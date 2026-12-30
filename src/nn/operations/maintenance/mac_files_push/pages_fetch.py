"""Fetch NN's pages from ned-box to the Mac: each folder is a Git repository whose only other copies are ned-box's own backups.

The Mac only fetches, so nothing here can change ned-box. The Mac's copy follows ned-box, but loses nothing with it: a branch that
ned-box no longer has stays, and before a branch is set to a version that lacks some of its commits, all branches are kept
as kept/TIME/BRANCH. Every command may be run again after a run that stopped partway.
--no-prune, because with git's own setting fetch.prune a fetch would delete the branches that ned-box doesn't have, also the kept ones.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

from nn.common.command_run__common import Runner, run_command

PAGES_FOLDERS = ("NN-pages", "NN-closed-pages")  # in the home folder, on both machines
BRANCH = "master"  # the one whose files are shown
GIT_TIMEOUT_S = 60


def _find_stamp(home: Path, name: str) -> Path:
    return home / name / ".git" / "last_good_fetch"


def _fetch_folder(folder: Path, source: str, ssh: str, run: Runner, now: datetime) -> None:
    def git(*arguments: str) -> str:
        return run_command(["git", "-C", str(folder), *arguments], run, timeout=GIT_TIMEOUT_S, error=OSError, errors="replace").stdout

    folder.mkdir(mode=0o700, exist_ok=True)  # the pages are private
    git("-c", f"init.defaultBranch={BRANCH}", "init", "--quiet")
    # BRANCH by its name too, so that the fetch fails if ned-box has lost it.
    branches = (f"+refs/heads/{name}:refs/remotes/ned-box/{name}" for name in (BRANCH, "*"))
    git("-c", f"core.sshCommand={ssh}", "fetch", "--quiet", "--no-prune", source, *branches)
    if git("rev-list", "--max-count=1", "--exclude=kept/*", "--branches", "--not", "--remotes=ned-box", "--branches=kept/*"):
        git("fetch", "--quiet", "--no-prune", ".", f"refs/heads/*:refs/heads/kept/{now:%Y-%m-%dT%H%M%S}/*", "^refs/heads/kept/*")
    git("fetch", "--quiet", "--no-prune", "--update-head-ok", ".", "+refs/remotes/ned-box/*:refs/heads/*")
    git("checkout", "--quiet", "--force", BRANCH)


def fetch_pages(home: Path, source: str, ssh: str, run: Runner, now: datetime) -> list[str]:
    """Fetch each folder from source, such as "ned-box:", and return what failed."""
    problems = []
    for name in PAGES_FOLDERS:
        try:
            _fetch_folder(home / name, f"{source}{name}", ssh, run, now)
            _find_stamp(home, name).touch()
        except OSError as error:
            problems.append(f"couldn't fetch {name} ({type(error).__name__}: {error}); the next run tries again")
    return problems


def list_last_fetches(home: Path) -> Iterator[str]:
    """A line for each folder that was ever fetched: "fetched NAME: DATE TIME ZONE"."""
    for name in PAGES_FOLDERS:
        stamp = _find_stamp(home, name)
        if stamp.exists():
            yield f"fetched {name}: {datetime.fromtimestamp(stamp.stat().st_mtime).astimezone():%F %T %Z}"


if __name__ == "__main__":
    sys.stderr.write("mac_files_push: Run the package instead: uv run python -m nn.operations.maintenance.mac_files_push\n")
    sys.exit(2)
