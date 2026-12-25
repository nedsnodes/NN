"""Git hook: refuse a commit or push that breaks NN Git & GitHub Rules §1, and say what to run instead.

git_hooks_install puts three hooks in ~/NN/.git/hooks, which every worktree of ~/NN shares. Each runs ~/NN's copy of
this file, so a branch can't change its own check:
    python3 git_hook_check.py pre-commit | pre-merge-commit | pre-push [REMOTE URL]

pre-commit and pre-merge-commit refuse a commit:
  - in ~/NN itself, which stays on main;
  - in another agent's worktree, whatever the branch;
  - on a detached HEAD in a worktree under ~/NN-worktrees, where the commit would belong to no branch;
  - on a branch that isn't AGENT/TASK, or whose AGENT is another agent.
pre-push refuses a push that:
  - drops commits the remote branch has, which takes a force-push (git itself rejects a plain one, usually before this hook);
  - updates another agent's branch. Deleting a branch goes through, because merged branches are tidied that way.

Whose branch or worktree: AGENT must be the agent running git. Claude Code passes its name to the commands it runs, in
CLAUDE_REMOTE_CONTROL_SESSION_NAME_PREFIX, because named_agent_start sets that flag. Without it (Codex, Antigravity,
a person), a commit in ~/NN-worktrees/FOLDER must be on a branch of the agent FOLDER is named for, and a push isn't
checked for whose branch it is. FOLDER is AGENT, or AGENT and a suffix; - and _ count as the same.

A commit made while git is rebasing isn't checked: commits not yet pushed may be rebased.
Exit 3 refuses, and any other code lets git go on: python itself exits 1 or 2 when this file can't start, and a bug here
must not stop work. If the check fails while it runs, it says so and exits 0.
git's --no-verify skips these hooks, and git runs none of them for a clean cherry-pick or revert, or for git am. It is stdlib only and runs on the Mac's own python3 (3.9).
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

AGENT_NAME_VARIABLE = "CLAUDE_REMOTE_CONTROL_SESSION_NAME_PREFIX"
BRANCH_REF_PREFIX = "refs/heads/"
REFUSED = 3  # as in the hooks that git_hooks_install writes


def git(*arguments: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *arguments], capture_output=True, text=True, check=False)


def git_output(*arguments: str) -> str:
    done = git(*arguments)
    if done.returncode != 0:
        raise RuntimeError(f"git {' '.join(arguments)} failed: {done.stderr.strip()}")
    return done.stdout.strip()


def git_path(option: str) -> Path:
    return Path(git_output("rev-parse", "--path-format=absolute", option)).resolve()


def normalize_name(name: str) -> str:
    return name.replace("-", "_")


def branch_agent(branch: str) -> str | None:
    """The AGENT of a branch named AGENT/TASK, else None."""
    agent, slash, task = branch.partition("/")
    return agent if agent and slash and task else None


def folder_belongs_to(folder: str, agent: str) -> bool:
    before, name, suffix = (normalize_name(folder) + "_").partition(normalize_name(agent) + "_")
    return before == "" and name != "" and not re.fullmatch(r"\d+_", suffix)  # AGENT_2 is another agent; AGENT-297-fix is AGENT's


def commit_refusal(hook: str, agent_name: str | None, worktrees_folder: Path) -> str | None:
    """Why this commit must not be made, or None."""
    git_dir = git_path("--git-dir")
    if any((git_dir / state).exists() for state in ("rebase-merge", "rebase-apply")):
        return None
    top = git_path("--show-toplevel")
    me = agent_name or "AGENT"
    if git_dir == git_path("--git-common-dir"):
        if hook == "pre-merge-commit" or (git_dir / "MERGE_HEAD").exists():  # git writes MERGE_HEAD only after pre-merge-commit
            return (
                f"{top} is the shared checkout, which stays on main, so no merge commit is made there.\n"
                f"Undo the merge, or later pulls there fail: git -C {top} merge --abort\n"
                f"Then merge in your own worktree, {worktrees_folder}/{me}, on a branch named {me}/TASK."
            )
        return (
            f"{top} is the shared checkout, which stays on main and is never edited: other agents and running tools use its files.\n"
            f"Commit in your own worktree, {worktrees_folder}/{me}, on a branch named {me}/TASK.\n"
            f"To take the changes there: git -C {top} diff HEAD --binary | git -C {worktrees_folder}/{me} apply --index\n"
            f"Then, once they are in your worktree, clear them here: git -C {top} restore --staged --worktree FILES"
        )
    folder = top.relative_to(worktrees_folder).parts[0] if worktrees_folder in top.parents else None
    if folder and agent_name and not folder_belongs_to(folder, agent_name):
        return (
            f"{top} is another agent's worktree, and you are {agent_name}. Its owner may have work there that you can't see.\n"
            f"If its owner should make this change, send it to them with SendMessage.\n"
            f"Otherwise make it in your own worktree, {worktrees_folder}/{me}, on a branch named {me}/TASK."
        )
    branch = git("symbolic-ref", "--quiet", "--short", "HEAD").stdout.strip()
    if not branch:
        if folder is None:
            return None  # a scratch worktree
        return (
            f"{top} is on a detached HEAD, so this commit would be on no branch, and the worktree wouldn't move to the new main.\n"
            f"Make a branch here, which keeps your changes, then commit again: git switch --create {me}/TASK"
        )
    agent = branch_agent(branch)
    if agent is None:
        if agent_name is None and folder is None:
            return None
        return (
            f"the branch {branch} isn't named AGENT/TASK, so nobody can tell whose it is.\n"
            f"If you made it, rename it, then commit again: git branch --move {branch} {me}/TASK\n"
            f"If you didn't, make your own from here, which keeps your changes: git switch --create {me}/TASK"
        )
    if agent_name is not None:
        is_own = normalize_name(agent) == normalize_name(agent_name)
    else:
        is_own = folder is None or folder_belongs_to(folder, agent)
    if is_own:
        return None
    who = f"you are {agent_name}" if agent_name else f"{top} is another agent's worktree"
    return (
        f"the branch {branch} belongs to {agent}, but {who}. Only a branch's own agent commits to it.\n"
        f"If {agent} should make this change, send it to {agent} with SendMessage.\n"
        f"If the change is yours, work in your own worktree, on your own branch: git switch --create {me}/TASK"
    )


def push_refusal(agent_name: str | None, remote: str, updates: list[list[str]]) -> str | None:
    """Why this push must not be made, or None. Each update is git's LOCAL_REF LOCAL_SHA REMOTE_REF REMOTE_SHA."""
    me = agent_name or "AGENT"
    for local_ref, local_sha, remote_ref, remote_sha in updates:
        if not remote_ref.startswith(BRANCH_REF_PREFIX) or not local_sha.strip("0"):  # a tag, or a deletion
            continue
        branch = remote_ref[len(BRANCH_REF_PREFIX) :]
        agent = branch_agent(branch)
        if agent_name and agent and normalize_name(agent) != normalize_name(agent_name):
            return (
                f"the branch {branch} belongs to {agent}, and you are {agent_name}. Only a branch's own agent pushes to it.\n"
                f"Send {agent} the change with SendMessage, or push it to your own branch: git push {remote} {local_sha}:refs/heads/{agent_name}/TASK"
            )
        if not remote_sha.strip("0"):  # a new branch
            continue
        if git("merge-base", "--is-ancestor", remote_sha, local_sha).returncode == 0:
            continue
        rule = "A pushed commit is never rewritten: no amend, rebase or force-push."
        if local_ref == "HEAD":
            local_ref = git("symbolic-ref", "--quiet", "HEAD").stdout.strip()
        local_branch = (
            local_ref[len(BRANCH_REF_PREFIX) :]
            if git("show-ref", "--verify", "--quiet", local_ref).returncode == 0 and local_ref.startswith(BRANCH_REF_PREFIX)
            else ""
        )
        once_mine = local_branch and remote_sha in git("reflog", "show", "--format=%H", local_branch).stdout.split()
        if once_mine:
            return (
                f"this push would drop commits already pushed to {branch}, up to {remote_sha[:10]}. {rule}\n"
                f"You amended, rebased or reset {local_branch} after pushing it. To put the pushed commits back into its history, keeping your files\n"
                f"exactly as {local_branch} has them now, run this on {local_branch}, then push without force:\n"
                f'  git merge --strategy=ours {remote_sha} --message "Keep the pushed commits of {branch}"\n'
                f"  git push {remote} {local_branch}:{branch}\n"
                "From now on, fix a pushed commit with a new commit."
            )
        source = local_branch or f"{me}/TASK"
        first = f"on {source}" if local_branch else f"on a branch made at {local_sha[:10]} (git switch --create {me}/TASK {local_sha[:10]})"
        return (
            f"{remote}'s {branch} has commits, up to {remote_sha[:10]}, that {local_branch or 'what you are pushing'} doesn't have, so this push would drop them "
            f"or be rejected. {rule}\n"
            f"Bring those commits in, {first}: resolve any conflict, then push without force:\n"
            f"  git fetch {remote} {branch}\n"
            "  git merge FETCH_HEAD\n"
            f"  git push {remote} {source}:{branch}"
        )
    return None


def main() -> int:
    hook = sys.argv[1]
    try:
        agent_name = os.environ.get(AGENT_NAME_VARIABLE) or None
        if hook == "pre-push":
            refusal = push_refusal(agent_name, sys.argv[2], [line.rsplit(" ", 3) for line in sys.stdin.read().splitlines()])
        else:
            refusal = commit_refusal(hook, agent_name, (Path.home() / "NN-worktrees").resolve())
    except Exception as error:  # noqa: BLE001 - fail open: a broken check must never stop a commit or push
        sys.stderr.write(f"git_hook_check: the {hook} check failed, so nothing was checked and git goes on: {error!r}. Tell git_and_github_manager.\n")
        return 0
    if refusal is None:
        return 0
    sys.stderr.write(f"git_hook_check: refused by NN's {hook} hook: {refusal}\n")
    return REFUSED


if __name__ == "__main__":
    sys.exit(main())
