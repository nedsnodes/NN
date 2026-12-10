"""Runs NN's branch rule (NN Git & GitHub Rules §1) end to end in scratch clones.

The rule under test ("forward-only"): once a commit is pushed it is never rewritten; a branch syncs with main
only when it must (a conflict, or it needs something from main) and then by `git merge origin/main`; fix
rounds are new commits; a subagent commits on its own local branch and the parent merges it; a stacked PR
merges its base branch to stay current and merges origin/main once the base lands.

Each case also runs the old AGENTS.md rule ("rebase": `git rebase origin/main` + `git push --force-with-lease`
at any time) and asserts where it breaks, so a change to either rule shows up here as a failing assertion.

Main moves only by squash merge, as pull_request_merge does, and a PR's content is `git diff main...head`,
as pull_request_mini_agent_review reads it. GitHub-side behaviour (approvals pinned to the head SHA, a
stacked PR closed when its base branch is deleted) is outside a local clone; §1 cites it separately.
"""

import os
import subprocess
from pathlib import Path

import pytest

GIT_ENV = {
    **os.environ,
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
}


def git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(["git", "-c", "init.defaultBranch=main", *args], check=False, cwd=cwd, env=GIT_ENV, capture_output=True, text=True)
    if check and result.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed in {cwd}:\n{result.stdout}{result.stderr}")
    return result


def head(cwd: Path, ref: str = "HEAD") -> str:
    return git(cwd, "rev-parse", ref).stdout.strip()


def commit_file(cwd: Path, name: str, text: str, message: str) -> str:
    (cwd / name).write_text(text)
    git(cwd, "add", name)
    git(cwd, "commit", "-q", "-m", message)
    return head(cwd)


def is_ancestor(cwd: Path, older: str, newer: str) -> bool:
    return git(cwd, "merge-base", "--is-ancestor", older, newer, check=False).returncode == 0


def pr_diff_files(cwd: Path, branch: str) -> set[str]:
    """The files a PR changes, as the review tool sees them: main...head."""
    git(cwd, "fetch", "-q", "origin")
    out = git(cwd, "diff", "--name-only", f"origin/main...origin/{branch}").stdout
    return set(out.split())


def squash_merge(maintainer: Path, branch: str) -> bool:
    """Squash-merge origin/<branch> into main and push, as pull_request_merge does; False on a conflict."""
    git(maintainer, "fetch", "-q", "origin")
    git(maintainer, "checkout", "-q", "main")
    git(maintainer, "reset", "-q", "--hard", "origin/main")
    if git(maintainer, "merge", "--squash", f"origin/{branch}", check=False).returncode != 0:
        git(maintainer, "reset", "-q", "--hard", "origin/main")
        return False
    git(maintainer, "commit", "-q", "-m", f"squash {branch}")
    git(maintainer, "push", "-q", "origin", "main")
    return True


@pytest.fixture
def repo(tmp_path: Path):
    """A bare origin with a.txt and b.txt on main, plus clones for the author and the merge job."""
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", str(origin))
    author = tmp_path / "author"
    git(tmp_path, "clone", "-q", str(origin), str(author))
    commit_file(author, "a.txt", "a1\na2\na3\n", "a")
    commit_file(author, "b.txt", "b1\nb2\nb3\n", "b")
    git(author, "push", "-q", "origin", "HEAD:main")
    maintainer = tmp_path / "maintainer"
    git(tmp_path, "clone", "-q", str(origin), str(maintainer))
    return tmp_path, author, maintainer


def open_pr(author: Path, branch: str, name: str = "a.txt", text: str = "a1 pr\na2\na3\n") -> str:
    git(author, "fetch", "-q", "origin")
    git(author, "checkout", "-q", "-b", branch, "origin/main")
    sha = commit_file(author, name, text, f"{branch} work")
    git(author, "push", "-q", "-u", "origin", branch)
    return sha


def land_on_main(maintainer: Path, branch: str, name: str, text: str) -> None:
    git(maintainer, "fetch", "-q", "origin")
    git(maintainer, "checkout", "-q", "-B", branch, "origin/main")
    commit_file(maintainer, name, text, f"{branch} work")
    git(maintainer, "push", "-q", "origin", branch)
    assert squash_merge(maintainer, branch)


# Case 1: a PR under review that main moves under.


def test_main_moves_without_conflict_needs_no_sync(repo):
    _, author, maintainer = repo
    reviewed = open_pr(author, "claude/one")
    land_on_main(maintainer, "other/b", "b.txt", "b1 main\nb2\nb3\n")

    assert pr_diff_files(author, "claude/one") == {"a.txt"}
    assert head(author, "origin/claude/one") == reviewed  # no push, so the reviewed head and its approval stand
    assert squash_merge(maintainer, "claude/one")
    git(maintainer, "fetch", "-q", "origin")
    assert git(maintainer, "show", "origin/main:a.txt").stdout.startswith("a1 pr")
    assert git(maintainer, "show", "origin/main:b.txt").stdout.startswith("b1 main")


def test_main_moves_with_conflict_forward_only_keeps_reviewed_head(repo):
    _, author, maintainer = repo
    reviewed = open_pr(author, "claude/one")
    land_on_main(maintainer, "other/a", "a.txt", "a1 main\na2\na3\n")
    assert not squash_merge(maintainer, "claude/one")  # the merge tool can't land it; the author must sync

    git(author, "fetch", "-q", "origin")
    assert git(author, "merge", "origin/main", check=False).returncode != 0
    (author / "a.txt").write_text("a1 pr+main\na2\na3\n")
    git(author, "commit", "-q", "-am", "hand-merge origin/main")
    git(author, "push", "-q", "origin", "claude/one")  # a plain push: no force needed

    new = head(author)
    assert is_ancestor(author, reviewed, new)
    # The reviewer sees only the hand resolution, not all of main's changes.
    remerge = git(author, "show", "--remerge-diff", "--format=", new).stdout
    assert "a1 pr+main" in remerge and "b.txt" not in remerge
    assert pr_diff_files(author, "claude/one") == {"a.txt"}
    assert squash_merge(maintainer, "claude/one")


def test_main_moves_with_conflict_rebase_loses_reviewed_head(repo):
    _, author, maintainer = repo
    reviewed = open_pr(author, "claude/one")
    land_on_main(maintainer, "other/a", "a.txt", "a1 main\na2\na3\n")

    git(author, "fetch", "-q", "origin")
    assert git(author, "rebase", "origin/main", check=False).returncode != 0
    (author / "a.txt").write_text("a1 pr+main\na2\na3\n")
    git(author, "add", "a.txt")
    git(author, "-c", "core.editor=true", "rebase", "--continue")
    assert git(author, "push", "-q", "origin", "claude/one", check=False).returncode != 0  # needs force
    git(author, "push", "-q", "--force-with-lease", "origin", "claude/one")

    assert not is_ancestor(author, reviewed, head(author))  # the reviewer can't diff from what they approved


# Case 2: a review round after a fix.


def test_fix_round_forward_only_delta_is_the_fix(repo):
    _, author, _ = repo
    reviewed = open_pr(author, "claude/one")
    commit_file(author, "a.txt", "a1 pr fixed\na2\na3\n", "fix review note")
    git(author, "push", "-q", "origin", "claude/one")

    assert is_ancestor(author, reviewed, head(author))
    delta = git(author, "diff", f"{reviewed}..origin/claude/one").stdout
    assert "+a1 pr fixed" in delta and delta.count("\n+") == 2  # the +++ header and the one fixed line


def test_fix_round_rebase_mixes_main_into_delta(repo):
    _, author, maintainer = repo
    reviewed = open_pr(author, "claude/one")
    land_on_main(maintainer, "other/b", "b.txt", "b1 main\nb2\nb3\n")
    git(author, "fetch", "-q", "origin")
    git(author, "rebase", "-q", "origin/main")
    commit_file(author, "a.txt", "a1 pr fixed\na2\na3\n", "fix review note")
    git(author, "push", "-q", "--force-with-lease", "origin", "claude/one")

    assert not is_ancestor(author, reviewed, head(author))
    delta = git(author, "diff", reviewed, "origin/claude/one").stdout
    assert "b1 main" in delta  # main's unrelated change shows up as part of the fix round


# Case 3: a subagent working in its own worktree on the same branch.


def test_second_worktree_cannot_check_out_the_pr_branch(repo):
    tmp_path, author, _ = repo
    open_pr(author, "claude/one")
    refused = git(author, "worktree", "add", str(tmp_path / "sub"), "claude/one", check=False)
    assert refused.returncode != 0 and "already" in refused.stderr


def test_subagent_forward_only_parent_merges_local_branch(repo):
    tmp_path, author, maintainer = repo
    open_pr(author, "claude/one")
    sub = tmp_path / "sub"
    git(author, "worktree", "add", "-q", "-b", "claude/one-tests", str(sub), "claude/one")
    sub_sha = commit_file(sub, "b.txt", "b1\nb2\nb3 sub\n", "subagent: tests")
    commit_file(author, "a.txt", "a1 pr\na2 parent\na3\n", "parent keeps working")

    git(author, "merge", "-q", "--no-edit", "claude/one-tests")  # shared repo: no push by the subagent
    git(author, "push", "-q", "origin", "claude/one")
    git(author, "worktree", "remove", str(sub))
    git(author, "branch", "-q", "-d", "claude/one-tests")

    assert is_ancestor(author, sub_sha, head(author, "origin/claude/one"))
    assert pr_diff_files(author, "claude/one") == {"a.txt", "b.txt"}
    assert squash_merge(maintainer, "claude/one")


def test_subagent_push_lost_to_parent_force_with_lease(repo):
    tmp_path, author, maintainer = repo
    open_pr(author, "claude/one")
    sub = tmp_path / "sub"
    git(author, "worktree", "add", "-q", "--detach", str(sub), "claude/one")
    sub_sha = commit_file(sub, "b.txt", "b1\nb2\nb3 sub\n", "subagent: tests")
    git(sub, "push", "-q", "origin", "HEAD:claude/one")  # updates the shared refs/remotes/origin/claude/one

    land_on_main(maintainer, "other/c", "c.txt", "c\n")
    git(author, "fetch", "-q", "origin", "main")
    git(author, "rebase", "-q", "origin/main")  # the parent's checkout never had the subagent's commit
    pushed = git(author, "push", "-q", "--force-with-lease", "origin", "claude/one", check=False)

    assert pushed.returncode == 0  # the lease passed, because the subagent's push moved the shared tracking ref
    assert not is_ancestor(author, sub_sha, head(author, "origin/claude/one"))  # and its commit is gone


# Case 4: a stacked PR.


def stack(author: Path, maintainer: Path) -> str:
    """claude/base and claude/child stacked on it; then the base takes a fix round after the child forked."""
    open_pr(author, "claude/base", "a.txt", "a1 base\na2\na3\n")
    git(author, "checkout", "-q", "-b", "claude/child")
    commit_file(author, "b.txt", "b1 child\nb2\nb3\n", "child work")
    git(author, "push", "-q", "-u", "origin", "claude/child")
    fork_point = head(author, "claude/base")
    git(author, "checkout", "-q", "claude/base")
    commit_file(author, "a.txt", "a1 base fixed\na2\na3\n", "base fix round")
    git(author, "push", "-q", "origin", "claude/base")
    git(author, "checkout", "-q", "claude/child")
    return fork_point


def test_stacked_forward_only_child_kept_current_merges_main_cleanly(repo):
    _, author, maintainer = repo
    stack(author, maintainer)
    git(author, "merge", "-q", "--no-edit", "origin/claude/base")  # child follows its base's fix round
    git(author, "push", "-q", "origin", "claude/child")
    assert squash_merge(maintainer, "claude/base")

    git(author, "fetch", "-q", "origin")
    assert git(author, "merge", "-q", "--no-edit", "origin/main", check=False).returncode == 0
    git(author, "push", "-q", "origin", "claude/child")
    assert pr_diff_files(author, "claude/child") == {"b.txt"}
    assert squash_merge(maintainer, "claude/child")


def test_stacked_child_left_behind_its_base_conflicts_with_main(repo):
    _, author, maintainer = repo
    stack(author, maintainer)
    assert squash_merge(maintainer, "claude/base")

    git(author, "fetch", "-q", "origin")
    assert git(author, "merge", "origin/main", check=False).returncode != 0  # why the child must follow its base


def test_stacked_rebase_onto_works_only_by_rewriting_the_child(repo):
    _, author, maintainer = repo
    fork_point = stack(author, maintainer)
    child_reviewed = head(author, "origin/claude/child")
    assert squash_merge(maintainer, "claude/base")

    git(author, "fetch", "-q", "origin")
    git(author, "rebase", "-q", "--onto", "origin/main", fork_point)
    assert git(author, "push", "-q", "origin", "claude/child", check=False).returncode != 0
    git(author, "push", "-q", "--force-with-lease", "origin", "claude/child")
    assert pr_diff_files(author, "claude/child") == {"b.txt"}
    assert not is_ancestor(author, child_reviewed, head(author))
