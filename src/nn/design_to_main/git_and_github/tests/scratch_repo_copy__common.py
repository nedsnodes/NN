"""Copy a folder of scratch Git repos, which is much quicker than building them again for each test."""

import shutil
from pathlib import Path


def copy_scratch_repos(source: Path, target: Path) -> None:
    """Copy source's content into target, and make remotes and linked worktrees point into the copy."""
    shutil.copytree(source, target, symlinks=True, dirs_exist_ok=True)
    for pattern in (".git", "config", "gitdir"):
        for path in target.rglob(pattern):
            if path.is_file():
                path.write_text(path.read_text().replace(f"{source}/", f"{target}/"))
