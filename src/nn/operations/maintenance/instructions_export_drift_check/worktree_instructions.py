"""Find worktrees whose instruction files (AGENTS.md, CLAUDE.md, GEMINI.md and skills) are behind their repo's main.

An agent working in ~/NN-worktrees/NAME loads that worktree's AGENTS.md and skills, not main's, so a worktree cut
before a rule changed keeps running the old rule. A file is behind when main changed it after the worktree's
merge-base and the file on disk still differs from main's text, so a branch that edits such a file is flagged only
when main changed it too. A worktree isn't flagged if its agent's next start will move it to main
(named_agent_worktree_refresh.py), because it is clean with all its commits merged. On a branch, a
file is flagged only once main's first such change is BEHIND_GRACE old: syncing a branch voids its PR's approval, so a
fresh merge to main waits a day before every open branch is asked to take it. A detached worktree has no PR, so it is
flagged at once. Each worktree is compared with its own repo's origin/main (NN or nn-gdocs), fetched once per repo.
This never writes in a worktree: it belongs to another agent.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Collection
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from nn.agent_systems.named_agents.named_agent_worktree_refresh import did_worktree_commits_reach_main

INSTRUCTION_PATHS = ("AGENTS.md", "CLAUDE.md", "GEMINI.md", ".agents/skills", ".claude/skills")
# agy and codex work there only while Claude is out, and start by switching to the newest main (claude_down__runbook).
STAND_IN_WORKTREES = frozenset({"agy", "codex"})
GIT_TIMEOUT_S = 60
BEHIND_GRACE = timedelta(hours=24)

Runner = Callable[..., subprocess.CompletedProcess]


class _GitError(RuntimeError):
    pass


def _git(run: Runner, worktree: Path, *arguments: str) -> str:
    try:
        done = run(["git", "-C", str(worktree), *arguments], capture_output=True, text=True, timeout=GIT_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise _GitError(f"git {arguments[0]}: {type(error).__name__}: {error}") from error
    if done.returncode != 0:
        raise _GitError(f"git {arguments[0]} exited {done.returncode}: {done.stderr.strip()[-200:]}")
    return done.stdout


def worktree_owner(worktree: Path, branch: str) -> str:
    """The agent a worktree belongs to: its branch's prefix (AGENT/TASK), or the folder name when detached."""
    return branch.split("/")[0] if "/" in branch else worktree.name


def _will_refresh_at_start(worktree: Path, run: Runner) -> bool:
    """Whether refresh_named_agent_worktree will move this worktree, which is behind main."""
    if _git(run, worktree, "--no-optional-locks", "status", "--porcelain").strip():
        return False
    return did_worktree_commits_reach_main(worktree, run)


def find_behind_worktrees(
    worktrees_folder: Path, run: Runner, now: datetime, startable_agents: Collection[str] = ()
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """Findings for worktrees whose instruction files are behind origin/main, folders that aren't git worktrees, and
    worktrees where git failed (each "PATH (why)"). A worktree named after one of startable_agents (those the resume
    daemon starts) is left out when its next start will move it to main."""
    findings: list[dict[str, Any]] = []
    unchecked: list[str] = []
    errors: list[str] = []
    fetched: set[str] = set()
    paths = worktrees_folder.iterdir() if worktrees_folder.is_dir() else []
    folders = sorted(path for path in paths if path.is_dir() and path.name not in STAND_IN_WORKTREES)
    for worktree in folders:
        try:
            common_dir = _git(run, worktree, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
        except _GitError as error:
            if (worktree / ".git").exists():  # a real worktree git can't read (broken gitdir, dubious ownership, timeout)
                errors.append(f"{worktree} ({error})")
            else:
                unchecked.append(f"{worktree} (not a git worktree: {error})")
            continue
        try:
            if common_dir not in fetched:
                _git(run, worktree, "fetch", "--quiet", "origin", "main")
                fetched.add(common_dir)
            branch = _git(run, worktree, "rev-parse", "--abbrev-ref", "HEAD").strip()
            base = _git(run, worktree, "merge-base", "HEAD", "origin/main").strip()
            changed_on_main = set(_git(run, worktree, "diff", "--name-only", "--no-renames", base, "origin/main", "--", *INSTRUCTION_PATHS).split())
            differs_from_main = set(_git(run, worktree, "diff", "--name-only", "--no-renames", "origin/main", "--", *INSTRUCTION_PATHS).split())
        except _GitError as error:
            errors.append(f"{worktree} ({error})")
            continue
        grace = 0 if branch == "HEAD" else BEHIND_GRACE.total_seconds()
        try:
            behind = [
                path
                for path in sorted(changed_on_main & differs_from_main)
                if now.timestamp() - int(_git(run, worktree, "log", "--reverse", "--format=%ct", f"{base}..origin/main", "--", path).split()[0]) >= grace
            ]
        except (_GitError, IndexError, ValueError) as error:
            errors.append(f"{worktree} ({type(error).__name__}: {error})")
            continue
        if not behind:
            continue
        try:
            if worktree.name in startable_agents and _will_refresh_at_start(worktree, run):
                continue
            # main's latest change to these files, so a later change is posted as a new finding
            main_change = _git(run, worktree, "log", "-1", "--format=%h", "origin/main", "--", *behind).strip()
        except _GitError as error:
            errors.append(f"{worktree} ({error})")
            continue
        owner = worktree_owner(worktree, branch)
        findings.append(
            {
                "kind": "worktree_behind_main",
                "agent": owner,
                "machine": "ned-box",
                "file": str(worktree),
                "branch": branch,
                "paths": behind,
                "main_change": main_change,
            }
        )
    return findings, unchecked, errors
