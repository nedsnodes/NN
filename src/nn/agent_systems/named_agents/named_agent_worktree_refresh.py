"""Move a named agent's worktree to origin/main before its session starts, so it loads main's current skills and AGENTS.md.

It moves only a worktree that is clean and whose commits all reached main, directly or in a merged pull request.
If a branch was checked out, the branch itself stays as it was. Any other worktree, and any failure of git or
GitHub (such as no network), leaves the worktree as it was, so the agent still starts.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

GIT_WORKTREE_REFRESH_COMMAND_TIMEOUT_S = 30
GITHUB_TIMEOUT_S = 10


def did_worktree_commits_reach_main(worktree: Path, run: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> bool:
    """Whether origin/main has worktree's HEAD, or a pull request merged into main does: a squash merge leaves the
    commits themselves out of main. False if git or GitHub can't tell."""
    git = ["git", "-C", str(worktree)]
    try:
        ancestor = run(
            [*git, "merge-base", "--is-ancestor", "HEAD", "origin/main"], capture_output=True, text=True, timeout=GIT_WORKTREE_REFRESH_COMMAND_TIMEOUT_S
        )
        if ancestor.returncode == 0:
            return True
        head = run([*git, "rev-parse", "HEAD"], capture_output=True, text=True, timeout=GIT_WORKTREE_REFRESH_COMMAND_TIMEOUT_S).stdout.strip()
        command = ["gh", "api", f"repos/{{owner}}/{{repo}}/commits/{head}/pulls"]
        answer = run(command, cwd=worktree, capture_output=True, text=True, timeout=GITHUB_TIMEOUT_S)
        if answer.returncode != 0:
            return False
        return any(pull_request["merged_at"] and pull_request["base"]["ref"] == "main" for pull_request in json.loads(answer.stdout))
    except (OSError, subprocess.TimeoutExpired):
        return False


def refresh_named_agent_worktree(worktree: Path, run: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> bool:
    """Fetch origin and detach worktree at origin/main if that loses nothing; return whether its commit changed."""

    def git(*arguments: str) -> subprocess.CompletedProcess:
        return run(["git", "-C", str(worktree), *arguments], capture_output=True, text=True, timeout=GIT_WORKTREE_REFRESH_COMMAND_TIMEOUT_S)

    try:
        status = git("status", "--porcelain")
        if status.returncode != 0 or status.stdout.strip():
            return False
        if git("fetch", "--quiet", "origin").returncode != 0:
            return False
        if git("merge-base", "--is-ancestor", "origin/main", "HEAD").returncode == 0:  # not behind
            return False
        if not did_worktree_commits_reach_main(worktree, run):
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
