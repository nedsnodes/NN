"""Move a named agent's worktree to origin/main before its session starts, so it loads main's current skills and AGENTS.md.

It moves only a worktree that is detached, clean and has no commit missing from
origin/main. Any other worktree, and any git failure (such as a fetch without a
network), leaves the worktree as it was, so the agent still starts.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

GIT_WORKTREE_REFRESH_COMMAND_TIMEOUT_S = 30


def refresh_named_agent_worktree(worktree: Path, run: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> bool:
    """Fetch origin and detach worktree at origin/main if that loses nothing; return whether its commit changed."""

    def git(*arguments: str) -> subprocess.CompletedProcess:
        return run(["git", "-C", str(worktree), *arguments], capture_output=True, text=True, timeout=GIT_WORKTREE_REFRESH_COMMAND_TIMEOUT_S)

    try:
        if git("symbolic-ref", "-q", "HEAD").returncode == 0:  # on a branch
            return False
        status = git("status", "--porcelain")
        if status.returncode != 0 or status.stdout.strip():
            return False
        if git("fetch", "--quiet", "origin").returncode != 0:
            return False
        if git("merge-base", "--is-ancestor", "HEAD", "origin/main").returncode != 0:  # it has a commit main lacks
            return False
        if git("merge-base", "--is-ancestor", "origin/main", "HEAD").returncode == 0:  # already there
            return False
        return git("checkout", "--quiet", "--detach", "origin/main").returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


if __name__ == "__main__":
    sys.stderr.write(
        "named_agent_start: this module is a helper; run the tool instead: "
        "uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start NAME GITHUB_ACCOUNT\n"
    )
    sys.exit(2)
