"""Git hook: refuse a commit or push that breaks NN Git & GitHub Rules §1 or would publish a secret, and say what to run instead.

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
  - updates another agent's branch. Deleting a branch goes through, because merged branches are tidied that way;
  - publishes a private key or a GitHub, Google, Anthropic or OpenAI token (SECRET_PATTERNS). NN's repo is public, and GitHub keeps
    every pushed commit. It reads the message and the added lines of each commit that is on no remote branch fetched here, because
    a secret that a later commit removes is published too. It never prints the secret.

Whose branch or worktree: AGENT must be the agent running git. Claude Code passes its name to the commands it runs, in
CLAUDE_REMOTE_CONTROL_SESSION_NAME_PREFIX, because named_agent_start sets that flag. Without it (Codex, Antigravity,
a person), a commit in ~/NN-worktrees/FOLDER must be on a branch of the agent FOLDER is named for, and a push isn't
checked for whose branch it is. FOLDER is AGENT, or AGENT and a suffix; - and _ count as the same.

A commit made while git is rebasing isn't checked: commits not yet pushed may be rebased.
Exit 3 refuses, and any other code lets git go on: python itself exits 1 or 2 when this file can't start, and a bug here
must not stop work. If the check fails while it runs, it says so and exits 0. The search for secrets is the exception: if it
fails, the push is refused, because a push can wait and a published secret can't be taken back.
git's --no-verify skips these hooks, and git runs none of them for a clean cherry-pick or revert, or for git am. It is stdlib only and runs on the Mac's own python3 (3.9).
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Iterator
from itertools import chain
from pathlib import Path

AGENT_NAME_VARIABLE = "CLAUDE_REMOTE_CONTROL_SESSION_NAME_PREFIX"
BRANCH_REF_PREFIX = "refs/heads/"
REFUSED = 3  # as in the hooks that git_hooks_install writes
# Each is the shape of a real one, so that a short made-up token in a test doesn't match. It may follow a line break written as \n.
TOKEN_START = rb"(?:(?<![A-Za-z0-9])|(?<=\\[nrt]))"
TOKEN_SHAPES = (
    ("GitHub token", rb"(?:gh[pour]_[A-Za-z0-9]{36,}|ghs_[A-Za-z0-9_.-]{36,}|github_pat_[A-Za-z0-9_]{60,})"),
    ("Google key or token", rb"(?:AIza[\w-]{35,}|AQ\.[\w-]{40,}|ya29\.[\w.-]{30,}|1//0[\w-]{30,}|GOCSPX-[\w-]{24,})"),
    ("Anthropic key or token", rb"sk-ant-[\w-]{40,}"),
    ("OpenAI key", rb"sk-(?:(?:proj|svcacct|admin)-[\w-]{40,}|[A-Za-z0-9]{40,})"),
)
SECRET_PATTERNS = (
    ("private key", re.compile(rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----")),
    *((kind, re.compile(TOKEN_START + shape)) for kind, shape in TOKEN_SHAPES),
)
TOKEN_ANYWHERE = re.compile(b"|".join(shape for _, shape in TOKEN_SHAPES))
HUNK_HEADER = re.compile(rb"@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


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


def commit_bytes(commit: str, *command: str) -> bytes:
    """What a git command prints for the commit that a push would send, and not for a replacement of it (git replace)."""
    environment = {name: value for name, value in os.environ.items() if name != "GIT_DIFF_OPTS"}  # it would override --unified
    done = subprocess.run(["git", "--no-replace-objects", *command, commit], capture_output=True, check=False, env=environment)
    if done.returncode != 0:
        raise RuntimeError(f"git {' '.join(command)} {commit} failed: {done.stderr.decode(errors='replace').strip()}")
    return done.stdout


def added_lines(commit: str, parent_count: int) -> Iterator[tuple[str, bytes]]:
    """Each line that the commit adds, after its place, FILE:LINE. For a merge: the lines that git's own merge wouldn't have made."""
    merge_format = "remerge" if parent_count <= 2 else "first-parent"  # git can't remerge more, and then shows nothing
    what = ("--format=", "--unified=0", "--inter-hunk-context=0", "--text", "--no-relative", "--submodule=short", f"--diff-merges={merge_format}")
    settings = ("-c", "core.quotePath=false", "-c", "log.showRoot=true", "-c", "log.showSignature=false")
    patch = commit_bytes(commit, *settings, "show", *what, "--no-color", "--no-ext-diff", "--no-textconv", "--dst-prefix=b/")
    file, line_number, removed_left, added_left = "", 0, 0, 0
    for line in patch.split(b"\n"):
        if removed_left and line.startswith(b"-"):
            removed_left -= 1
        elif added_left and line.startswith(b"+"):
            yield f"{file}:{line_number}", line[1:]
            line_number += 1
            added_left -= 1
        elif line.startswith((b"+++ b/", b'+++ "b/')):  # git quotes a path that holds a quote, a backslash or a tab
            file = line[len(b"+++ ") :].rstrip(b"\t").decode(errors="replace").replace("b/", "", 1)
        elif hunk := HUNK_HEADER.match(line):
            removed_left, added_left = (int(count) if count is not None else 1 for count in hunk.group(1, 3))
            line_number = int(hunk[2])


def without_tokens(text: str) -> str:
    """The text with <secret> in place of each token, as in the name of a file or a branch."""
    return TOKEN_ANYWHERE.sub(b"<secret>", text.encode(errors="replace")).decode(errors="replace")


def is_ancestor(older: str, newer: str) -> bool:
    return git("--no-replace-objects", "merge-base", "--is-ancestor", older, newer).returncode == 0


def commit_before_secrets(secret_commits: list[str], updates: list[list[str]], already_there: list[str]) -> str:
    """Where to reset the pushed branch to: its last commit before any secret came in, by a commit or a merge, that has all of the remote branch."""
    for _, local_sha, _, remote_sha in updates:
        if not local_sha.strip("0"):
            continue
        own_line = git_output("--no-replace-objects", "rev-list", "--first-parent", "--reverse", local_sha, "--not", "--remotes", *already_there).split()
        for commit in own_line:
            if any(is_ancestor(secret_commit, commit) for secret_commit in secret_commits):
                before = git("--no-replace-objects", "rev-parse", "--verify", "--quiet", f"{commit}^").stdout.strip() or f"{commit}^"
                if remote_sha in already_there and is_ancestor(remote_sha, local_sha) and not is_ancestor(remote_sha, before):
                    return remote_sha
                return before
    raise RuntimeError("no pushed branch or tag has the commits that hold a secret")


def secret_refusal(updates: list[list[str]]) -> str | None:
    """Why this push would publish a secret, or None. The updates are push_refusal's."""
    pushed = [local_sha for _, local_sha, _, _ in updates if local_sha.strip("0")]
    if not pushed:
        return None
    already_there = [sha for _, _, _, sha in updates if sha.strip("0") and git("cat-file", "-e", sha).returncode == 0]
    found, secret_commits = [], []
    for commit in git_output("--no-replace-objects", "rev-list", "--reverse", *pushed, "--not", "--remotes", *already_there).split():
        stored = commit_bytes(commit, "cat-file", "commit").split(b"\n")  # as git stores it, so no setting for how to show it counts
        parent_count = sum(line.startswith(b"parent ") for line in stored[: stored.index(b"")])
        for place, line in chain((("its commit message", line) for line in stored), added_lines(commit, parent_count)):
            for kind, pattern in SECRET_PATTERNS:
                if pattern.search(line):
                    secret_commits.append(commit)
                    found.append(f"  {kind} in commit {commit[:10]}, {place}")
    if not found:
        return None
    before = commit_before_secrets(list(dict.fromkeys(secret_commits)), updates, already_there)
    return (
        "this push would publish what looks like a secret, and GitHub keeps every pushed commit, so it couldn't be taken back:\n"
        + "\n".join(dict.fromkeys(found))
        + "\nIf it is real, never repeat it anywhere. If it is made up, as in a test, build it from two strings in the code, so that no line holds all of it.\n"
        "Either way, a new commit that removes it isn't enough: take it out of every commit named above. On the branch you are pushing, with no uncommitted changes:\n"
        f"  git reset --soft {before}\n"
        "which undoes the commits after that one and keeps your files as they are, with every change staged. Take the secret out of the files, and rename a file that is named after it. Then\n"
        "(the second command only for files you renamed):\n"
        "  git add --update\n"
        "  git add -- NEW_NAMES\n"
        "  git commit\n"
        "with a message that doesn't hold it either. If you had merged origin/main after that commit, merge it again.\n"
        "Then push again. The git-and-github skill says more."
    )


def main() -> int:
    hook = sys.argv[1]
    try:
        agent_name = os.environ.get(AGENT_NAME_VARIABLE) or None
        if hook == "pre-push":
            updates: list[list[str]] = []
            try:
                updates = [os.fsdecode(line).rsplit(" ", 3) for line in sys.stdin.buffer.read().splitlines()]
                refusal = secret_refusal(updates)
            except Exception as error:  # noqa: BLE001 - fail closed: a published secret can't be taken back
                refusal = (
                    f"the search for secrets failed, so nothing was pushed: {error!r}. It needs git 2.36 or newer. If yours is, tell git_and_github_manager."
                )
            refusal = refusal or push_refusal(agent_name, sys.argv[2], updates)
            refusal = refusal and without_tokens(refusal)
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
