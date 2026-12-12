import subprocess

import pytest

from nn.named_agents.named_agent_worktree_move_to_main import move_named_agent_worktree_to_main


def git(folder, *arguments):
    command = ["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@example.com", *arguments]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout.strip()


def commit(folder, name):
    (folder / name).write_text(name)
    git(folder, "add", name)
    git(folder, "commit", "-q", "-m", name)
    return git(folder, "rev-parse", "HEAD")


@pytest.fixture
def origin(tmp_path):
    origin = tmp_path / "origin"
    origin.mkdir()
    git(origin, "init", "-q", "-b", "main")
    commit(origin, "first")
    return origin


@pytest.fixture
def worktree(tmp_path, origin):
    """A clone detached at main's first commit, which origin has since moved past."""
    worktree = tmp_path / "worktree"
    git(tmp_path, "clone", "-q", str(origin), str(worktree))
    git(worktree, "checkout", "-q", "--detach")
    commit(origin, "second")
    return worktree


def test_a_detached_clean_worktree_moves_to_main_once(worktree, origin):
    assert move_named_agent_worktree_to_main(worktree) is True
    assert git(worktree, "rev-parse", "HEAD") == git(origin, "rev-parse", "main")
    assert git(worktree, "branch", "--show-current") == ""
    assert move_named_agent_worktree_to_main(worktree) is False


def make_dirty(worktree):
    (worktree / "first").write_text("edited")


def make_untracked(worktree):
    (worktree / "new").write_text("new")


def make_unpushed(worktree):
    commit(worktree, "local")


def make_on_a_branch(worktree):
    git(worktree, "switch", "-q", "-c", "task")


def make_fetch_fail(worktree):
    git(worktree, "remote", "set-url", "origin", str(worktree / "missing"))


@pytest.mark.parametrize("change", [make_dirty, make_untracked, make_unpushed, make_on_a_branch, make_fetch_fail])
def test_any_other_worktree_stays_as_it_was(worktree, change):
    change(worktree)
    before = git(worktree, "rev-parse", "HEAD"), git(worktree, "status", "--porcelain", "--branch")
    assert move_named_agent_worktree_to_main(worktree) is False
    assert (git(worktree, "rev-parse", "HEAD"), git(worktree, "status", "--porcelain", "--branch")) == before


@pytest.mark.parametrize("error", [subprocess.TimeoutExpired("git", 30), FileNotFoundError("git")])
def test_a_fetch_that_hangs_or_cannot_run_leaves_the_worktree(worktree, error):
    def run(command, **options):
        if "fetch" in command:
            raise error
        return subprocess.run(command, check=False, **options)

    before = git(worktree, "rev-parse", "HEAD")
    assert move_named_agent_worktree_to_main(worktree, run) is False
    assert git(worktree, "rev-parse", "HEAD") == before
