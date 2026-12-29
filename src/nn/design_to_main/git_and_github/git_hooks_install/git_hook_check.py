"""Git hook: refuse a commit or push that breaks NN Git & GitHub Rules §1 or would publish a secret or a private project's text, and say what to do.

git_hooks_install puts three hooks in ~/NN/.git/hooks, which every worktree of ~/NN shares. Each runs ~/NN's copy of
this file, so a branch can't change its own check:
    python3 git_hook_check.py pre-commit | pre-merge-commit | pre-push [REMOTE URL]

pre-commit and pre-merge-commit refuse a commit:
  - in ~/NN itself, which stays on main;
  - on a detached HEAD in a worktree under ~/NN-worktrees, where the commit would belong to no branch;
  - on a branch that isn't named AGENT/TASK.
pre-commit then runs ~/NN's changed_files_check on the staged files, and refuses a commit that makes a new mistake about where files go.
That check itself passes every commit while a merge, rebase, cherry-pick or revert is unfinished.
pre-push refuses a push that:
  - updates another agent's branch. Deleting a branch goes through, because merged branches are tidied that way. A force-push isn't checked here: GitHub's
    ruleset nn-all-branches-no-force-push refuses it;
  - publishes a private key or a GitHub, Google, Anthropic or OpenAI token (SECRET_PATTERNS). NN's repo is public, and GitHub keeps
    every pushed commit. It reads the message and the added lines of each commit that is on no remote branch fetched here, because
    a secret that a later commit removes is published too. It never prints the secret;
  - publishes text of one of the user's private projects, on a machine that has a list of them (private_project_check.py says where, and what
    counts). It checks the same lines, the name and the content of each file that those commits add or change, and the names of the branches.

Whose branch: named_agent_start puts the agent's name in NN_AGENT_NAME. Without it (nn-leader in the desktop app, Codex,
Antigravity, a person), the worktree's folder tells: ~/NN-worktrees/AGENT and ~/NN-worktrees/AGENT-TASK are AGENT's. Outside
~/NN-worktrees nothing tells, so the push goes on with a line that says so. In names, - and _ count as the same.

A commit made while git is rebasing isn't checked: commits not yet pushed may be rebased.
Exit 3 refuses, and any other code lets git go on: python itself exits 1 or 2 when this file can't start, and a bug here
must not stop work. If the check fails while it runs, it says so and exits 0. The searches for secrets and for private projects are the
exception: if one fails, the push is refused, because a push can wait and what was published can't be taken back.
git's --no-verify skips these hooks, and git runs none of them for a clean cherry-pick or revert, or for git am. It is stdlib only and runs on
the Mac's own python3 (3.9), so it starts changed_files_check as a program of its own, with the Python in ~/NN/.venv, and
private_project_check with the python3 that runs this file.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Iterator
from itertools import chain
from pathlib import Path

AGENT_NAME_VARIABLE = "NN_AGENT_NAME"  # named_agent_start sets it
BRANCH_REF_PREFIX = "refs/heads/"
REFUSED = 3  # as in the hooks that git_hooks_install writes
CHANGED_FILES_CHECK = "nn.tools.changed_files_check"  # started with -m, so that the log of program runs gets its name
CHANGED_FILES_CHECK_STATES = {0: "passed", 1: "findings"}  # the output_state that goes with each exit code
CHANGED_FILES_CHECK_LIMIT_S = 5
PRIVATE_PROJECTS_FILE = Path(".config") / "nn-agents" / "private_projects.json"  # under the home folder, as in private_project_check
PRIVATE_PROJECT_CHECK = Path(__file__).resolve().parents[3] / "identity_and_security" / "private_project_check" / "private_project_check.py"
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


def commit_refusal(agent_name: str | None, worktrees_folder: Path) -> str | None:
    """Why this commit must not be made, or None."""
    git_dir = git_path("--git-dir")
    if any((git_dir / state).exists() for state in ("rebase-merge", "rebase-apply")):
        return None
    top = git_path("--show-toplevel")
    me = agent_name or "AGENT"
    if git_dir == git_path("--git-common-dir"):
        return (
            f"{top} is the shared checkout, which stays on main and is never edited: other agents and running tools use its files.\n"
            f"Commit in your own worktree, {worktrees_folder}/{me}, on a branch named {me}/TASK.\n"
            f"To take the changes there: git -C {top} diff HEAD --binary | git -C {worktrees_folder}/{me} apply --index\n"
            f"Then, once they are in your worktree, clear them here: git -C {top} restore --staged --worktree FILES\n"
            f"If this is a merge, undo it instead: git -C {top} merge --abort"
        )
    is_worktree = worktrees_folder in top.parents
    branch = git("symbolic-ref", "--quiet", "--short", "HEAD").stdout.strip()
    if not branch:
        if not is_worktree:
            return None  # a scratch worktree
        return (
            f"{top} is on a detached HEAD, so this commit would be on no branch, and the worktree wouldn't move to the new main.\n"
            f"Make a branch here, which keeps your changes, then commit again: git switch --create {me}/TASK"
        )
    if branch_agent(branch) is None and (agent_name or is_worktree):
        return (
            f"the branch {branch} isn't named AGENT/TASK, so nobody can tell whose it is.\n"
            f"If you or your subagent made it for your own work, rename it, then commit again: git branch --move {branch} {me}/TASK\n"
            f"Otherwise, as when you checked out a branch that someone else pushed, or if you can't tell, don't rename it, because another agent "
            f"may need it under that name. Make your own from here, which keeps your changes, then commit again: git switch --create {me}/TASK"
        )
    return None


def run_changed_files_check() -> dict:
    """The output of ~/NN's changed_files_check for the staged files. Raises if it couldn't judge them."""
    python = git_path("--git-common-dir").parent / ".venv/bin/python"  # its nn is ~/NN's, unless PYTHONPATH names another
    environment = {name: value for name, value in os.environ.items() if name != "PYTHONPATH"}
    done = subprocess.run(
        [str(python), "-P", "-m", CHANGED_FILES_CHECK, "check_changes", "--staged"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
        env=environment,
        timeout=CHANGED_FILES_CHECK_LIMIT_S,
    )
    causes = [done.stderr.decode(errors="replace").strip().rpartition("\n")[2] or "with nothing on stderr"]
    try:
        output = json.loads(done.stdout)
        if output["output_state"] == CHANGED_FILES_CHECK_STATES.get(done.returncode):
            return output
        causes += [" ".join(warning.split()) for warning in output["warnings"]]  # if every rule set failed, only these say why
    except (ValueError, KeyError, TypeError, AttributeError):  # python exits 1 or 2, without this JSON, when the check can't start or crashes
        pass
    raise RuntimeError(f"exit {done.returncode}, {' '.join(causes).removesuffix('.')}")


def changed_files_refusal() -> str | None:
    """Why the staged files must not be committed, or None, also when changed_files_check fails."""
    try:
        output = run_changed_files_check()
        warnings, reasons = " ".join(output["warnings"]), "\n".join(output["reasons"])
    except Exception as error:  # noqa: BLE001 - fail open: a broken check must never stop a commit
        sys.stderr.write(f"git_hook_check: changed_files_check failed, so it judged no file and the commit goes on: {error}. Tell tools_manager.\n")
        return None
    if warnings:
        sys.stderr.write(f"git_hook_check: {warnings}\n")
    return f"changed_files_check found mistakes in the staged files:\n{reasons}" if reasons else None


def worktree_folder(worktrees_folder: Path) -> str | None:
    """The folder directly under ~/NN-worktrees that holds this worktree, or None."""
    top = git_path("--show-toplevel")
    return top.relative_to(worktrees_folder).parts[0] if worktrees_folder in top.parents else None


def is_folder_of(folder: str, agent: str) -> bool:
    """Whether a worktree's folder is AGENT or AGENT-TASK. AGENT-2 is another agent, AGENT_2."""
    before, name, suffix = (normalize_name(folder) + "_").partition(normalize_name(agent) + "_")
    return bool(name) and not before and not re.fullmatch(r"\d+_", suffix)


def push_refusal(agent_name: str | None, remote: str, updates: list[list[str]], worktrees_folder: Path) -> str | None:
    """Why this push must not be made, or None. Each update is git's LOCAL_REF LOCAL_SHA REMOTE_REF REMOTE_SHA."""
    for _, local_sha, remote_ref, _ in updates:
        if not remote_ref.startswith(BRANCH_REF_PREFIX) or not local_sha.strip("0"):  # a tag, or a deletion
            continue
        branch = remote_ref[len(BRANCH_REF_PREFIX) :]
        agent = branch_agent(branch)
        if agent is None:
            continue
        if agent_name:
            is_own, caller = normalize_name(agent) == normalize_name(agent_name), f"you are {agent_name}"
        elif folder := worktree_folder(worktrees_folder):
            is_own, caller = is_folder_of(folder, agent), f"you are in the worktree {folder}"
        else:
            sys.stderr.write(
                f"git_hook_check: didn't check whether the branch {without_tokens(branch)} is yours: "
                f"{AGENT_NAME_VARIABLE} isn't set, and this isn't a worktree under {worktrees_folder}. Only a branch's own agent pushes to it.\n"
            )
            continue
        if not is_own:
            return (
                f"the branch {branch} belongs to {agent}, and {caller}. Only a branch's own agent pushes to it.\n"
                f"Send {agent} the change, as the call-agent skill says, or push it to your own branch: "
                f"git push {remote} {local_sha}:refs/heads/{agent_name or 'AGENT'}/TASK"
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


def commits_already_there(updates: list[list[str]]) -> list[str]:
    """What the pushed branches already have on the remote, as far as it was fetched here."""
    return [sha for _, _, _, sha in updates if sha.strip("0") and git("cat-file", "-e", sha).returncode == 0]


def published_commits(updates: list[list[str]]) -> list[str]:
    """The commits that this push would publish, oldest first. The updates are push_refusal's."""
    pushed = [local_sha for _, local_sha, _, _ in updates if local_sha.strip("0")]
    if not pushed:
        return []
    return git_output("--no-replace-objects", "rev-list", "--reverse", *pushed, "--not", "--remotes", *commits_already_there(updates)).split()


def published_lines(commits: list[str]) -> Iterator[tuple[str, str, bytes]]:
    """Each line of these commits' messages and each line that they add: the commit, its place there, and the line."""
    for commit in commits:
        stored = commit_bytes(commit, "cat-file", "commit").split(b"\n")  # as git stores it, so no setting for how to show it counts
        parent_count = sum(line.startswith(b"parent ") for line in stored[: stored.index(b"")])
        for place, line in chain((("its commit message", line) for line in stored), added_lines(commit, parent_count)):
            yield commit, place, line


def commit_before(bad_commits: list[str], updates: list[list[str]]) -> str:
    """Where to reset the pushed branch to: its last commit before any bad one came in, by a commit or a merge, that has all of the remote branch."""
    already_there = commits_already_there(updates)
    for _, local_sha, _, remote_sha in updates:
        if not local_sha.strip("0"):
            continue
        own_line = git_output("--no-replace-objects", "rev-list", "--first-parent", "--reverse", local_sha, "--not", "--remotes", *already_there).split()
        for commit in own_line:
            if any(is_ancestor(bad_commit, commit) for bad_commit in bad_commits):
                before = git("--no-replace-objects", "rev-parse", "--verify", "--quiet", f"{commit}^").stdout.strip() or f"{commit}^"
                if remote_sha in already_there and is_ancestor(remote_sha, local_sha) and not is_ancestor(remote_sha, before):
                    return remote_sha
                return before
    raise RuntimeError("no pushed branch or tag has the commits that must not be published")


def steps_to_take_out(bad_commits: list[str], updates: list[list[str]], what: str) -> str:
    """How to take WHAT out of every commit that this push would publish."""
    return (
        "a new commit that removes it isn't enough: take it out of every commit named above. On the branch you are pushing, with no uncommitted changes:\n"
        f"  git reset --soft {commit_before(list(dict.fromkeys(bad_commits)), updates)}\n"
        "which undoes the commits after that one and keeps your files as they are, with every change staged. "
        f"Take {what} out of the files, and rename a file that is named after it. Then\n"
        "(the second command only for files you renamed):\n"
        "  git add --update\n"
        "  git add -- NEW_NAMES\n"
        "  git commit\n"
        "with a message that doesn't hold it either. If you had merged origin/main after that commit, merge it again.\n"
        "Then push again. The git-and-github skill says more."
    )


def secret_refusal(lines: list[tuple[str, str, bytes]], updates: list[list[str]]) -> str | None:
    """Why this push would publish a secret, or None. The lines are published_lines'."""
    found = [(commit, place, kind) for commit, place, line in lines for kind, pattern in SECRET_PATTERNS if pattern.search(line)]
    if not found:
        return None
    return (
        "this push would publish what looks like a secret, and GitHub keeps every pushed commit, so it couldn't be taken back:\n"
        + "\n".join(dict.fromkeys(f"  {kind} in commit {commit[:10]}, {place}" for commit, place, kind in found))
        + "\nIf it is real, never repeat it anywhere. If it is made up, as in a test, build it from two strings in the code, so that no line holds all of it.\n"
        "Either way, " + steps_to_take_out([commit for commit, _, _ in found], updates, "the secret")
    )


def published_files(commit: str) -> Iterator[tuple[str, str]]:
    """The path and the blob ID of each file that the commit adds, changes or renames. For a merge: those that differ from every parent."""
    listed = commit_bytes(commit, "diff-tree", "-r", "-c", "-z", "--root", "--no-commit-id", "--no-renames", "--diff-filter=d").split(b"\0")
    for entry, path in zip(listed[::2], listed[1::2]):  # :MODE MODE ID ID STATUS, with one more MODE and ID for each further parent
        yield path.decode(errors="replace"), entry.split()[-2].decode()


def private_project_refusal(commits: list[str], lines: list[tuple[str, str, bytes]], updates: list[list[str]]) -> str | None:
    """Why this push would publish text of one of the user's private projects, or None. The lines are published_lines'."""
    if not (Path.home() / PRIVATE_PROJECTS_FILE).exists():
        return None
    commit_of = {}
    ref_place = "the name of the branch or tag"
    records = [{"place": ref_place, "text": ref} for _, local_sha, ref, _ in updates if local_sha.strip("0")]
    if not records:  # the push only deletes, so it publishes nothing
        return None
    for commit, place, line in lines:
        records.append({"place": f"commit {commit[:10]}, {place}", "text": line.decode(errors="replace")})
        commit_of[records[-1]["place"]] = commit
    for commit in commits:
        for path, blob in published_files(commit):
            place = f"commit {commit[:10]}, {path}"
            records += [{"place": place, "text": path}, {"place": place, "blob": blob}]
            commit_of[place] = commit
    done = subprocess.run([sys.executable, str(PRIVATE_PROJECT_CHECK)], input="\n".join(map(json.dumps, records)), capture_output=True, text=True, check=False)
    try:
        output = json.loads(done.stdout)
        state, reasons, places = output["output_state"], "\n".join(output["reasons"]), output["places"]
    except (ValueError, KeyError, TypeError) as error:
        raise RuntimeError(f"private_project_check gave no answer, exit {done.returncode}") from error
    if state == "nothing_found" and done.returncode == 0:
        return None
    if state != "found":
        return f"the search for text of the user's private projects didn't finish, so nothing was pushed: {reasons}"
    bad_commits = [commit_of[place] for place in places if place in commit_of]
    steps = "\nPush under another name: the name of the branch or tag gives the project away." if ref_place in places else ""
    if bad_commits:
        steps += f"\nWhen you change {'the commits' if steps else 'it'}, {steps_to_take_out(bad_commits, updates, 'the text')}"
    return reasons + steps


def main() -> int:
    hook = sys.argv[1]
    try:
        worktrees_folder = (Path.home() / "NN-worktrees").resolve()
        agent_name = os.environ.get(AGENT_NAME_VARIABLE) or None
        if hook == "pre-push":
            updates: list[list[str]] = []
            try:
                updates = [os.fsdecode(line).rsplit(" ", 3) for line in sys.stdin.buffer.read().splitlines()]
                commits = published_commits(updates)
                lines = list(published_lines(commits))
                refusal = secret_refusal(lines, updates)
            except Exception as error:  # noqa: BLE001 - fail closed: a published secret can't be taken back
                refusal = (
                    f"the search for secrets failed, so nothing was pushed: {error!r}. It needs git 2.36 or newer. If yours is, tell git_and_github_manager."
                )
            if refusal is None:
                try:
                    refusal = private_project_refusal(commits, lines, updates)
                except Exception as error:  # noqa: BLE001 - fail closed, as above; the error's own text could give the project away
                    refusal = (
                        f"the search for text of the user's private projects failed ({type(error).__name__}), so nothing was pushed. "
                        "Run the push again once. If it fails the same way, tell identity_and_security_manager."
                    )
            refusal = refusal or push_refusal(agent_name, sys.argv[2], updates, worktrees_folder)
            refusal = refusal and without_tokens(refusal)
        else:
            refusal = commit_refusal(agent_name, worktrees_folder)
            if refusal is None and hook == "pre-commit":
                refusal = changed_files_refusal()
    except Exception as error:  # noqa: BLE001 - fail open: a broken check must never stop a commit or push
        sys.stderr.write(f"git_hook_check: the {hook} check failed, so nothing was checked and git goes on: {error!r}. Tell git_and_github_manager.\n")
        return 0
    if refusal is None:
        return 0
    sys.stderr.write(f"git_hook_check: refused by NN's {hook} hook: {refusal}\n")
    return REFUSED


if __name__ == "__main__":
    sys.exit(main())
