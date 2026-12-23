import json
import subprocess
import sys

import pytest

from nn.agent_systems.named_agents.named_agent_worktree_git_author_write import (
    NamedAgentWorktreeGitAuthorError,
    write_named_agent_worktree_git_author,
)

GIT_ENVIRONMENT = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "PATH": "/usr/bin:/bin"}


class GitWithFakeGh:
    """Runs git for real (in a temporary repo, ignoring the user's global config) and answers gh api user itself."""

    def __init__(self, login="mac-claude", gh_returncode=0):
        self.login = login
        self.gh_returncode = gh_returncode
        self.gh_calls = []

    def __call__(self, command, **options):
        if command[0] == "gh":
            self.gh_calls.append(options["env"]["GH_TOKEN"])
            return subprocess.CompletedProcess(command, self.gh_returncode, json.dumps({"login": self.login, "id": 42}), "bad credentials")
        options["env"] = {**GIT_ENVIRONMENT, **(options.get("env") or {})}
        return subprocess.run(command, check=False, **options)


def git(folder, *arguments):
    return subprocess.run(["git", "-C", str(folder), *arguments], env=GIT_ENVIRONMENT, capture_output=True, text=True, check=False)


@pytest.fixture
def repo_and_worktree(tmp_path):
    repo = tmp_path / "NN"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.name", "ubuntu-claude")
    git(repo, "-c", "user.email=u@example.invalid", "commit", "-q", "--allow-empty", "-m", "first")
    worktree = tmp_path / "NN-worktrees" / "nn-trial"
    assert git(repo, "worktree", "add", "-q", "--detach", str(worktree)).returncode == 0
    return repo, worktree


def test_sets_the_author_in_this_worktree_only(repo_and_worktree):
    repo, worktree = repo_and_worktree
    run = GitWithFakeGh()
    assert write_named_agent_worktree_git_author(worktree, "mac-claude", "github_pat_secret", run=run, environment={}) is True
    assert git(worktree, "config", "user.name").stdout.strip() == "mac-claude"
    assert git(worktree, "config", "user.email").stdout.strip() == "42+mac-claude@users.noreply.github.com"
    assert git(repo, "config", "user.name").stdout.strip() == "ubuntu-claude"
    assert run.gh_calls == ["github_pat_secret"]


def test_second_run_writes_nothing_and_skips_github(repo_and_worktree):
    _, worktree = repo_and_worktree
    write_named_agent_worktree_git_author(worktree, "mac-claude", "t", run=GitWithFakeGh(), environment={})
    run = GitWithFakeGh()
    assert write_named_agent_worktree_git_author(worktree, "mac-claude", "t", run=run, environment={}) is False
    assert run.gh_calls == []


def test_dry_run_reports_the_need_and_writes_nothing(repo_and_worktree):
    repo, worktree = repo_and_worktree
    assert write_named_agent_worktree_git_author(worktree, "mac-claude", "t", run=GitWithFakeGh(), environment={}, dry_run=True) is True
    assert git(repo, "config", "--get", "extensions.worktreeConfig").returncode == 1
    assert git(worktree, "config", "user.name").stdout.strip() == "ubuntu-claude"


def test_token_of_another_account_is_refused_and_nothing_is_written(repo_and_worktree):
    repo, worktree = repo_and_worktree
    with pytest.raises(NamedAgentWorktreeGitAuthorError, match="signs in as 'ubuntu-claude', not mac-claude"):
        write_named_agent_worktree_git_author(worktree, "mac-claude", "t", run=GitWithFakeGh(login="ubuntu-claude"), environment={})
    assert git(repo, "config", "--get", "extensions.worktreeConfig").returncode == 1


def test_gh_failure_says_how_to_check_the_token(repo_and_worktree):
    _, worktree = repo_and_worktree
    with pytest.raises(NamedAgentWorktreeGitAuthorError, match=r"gh api user with the mac-claude token failed: bad credentials\. Check the token"):
        write_named_agent_worktree_git_author(worktree, "mac-claude", "t", run=GitWithFakeGh(gh_returncode=1), environment={})


def test_missing_gh_is_reported(repo_and_worktree):
    _, worktree = repo_and_worktree

    def run(command, **options):
        if command[0] == "gh":
            raise FileNotFoundError(2, "No such file", "gh")
        return GitWithFakeGh()(command, **options)

    with pytest.raises(NamedAgentWorktreeGitAuthorError, match="gh is not on PATH"):
        write_named_agent_worktree_git_author(worktree, "mac-claude", "t", run=run, environment={})


def test_a_folder_that_is_not_a_git_repo_is_reported(tmp_path):
    with pytest.raises(NamedAgentWorktreeGitAuthorError, match="git config .* failed"):
        write_named_agent_worktree_git_author(tmp_path, "mac-claude", "t", run=GitWithFakeGh(), environment={})


def test_running_the_helper_directly_refuses_with_exit_2():
    done = subprocess.run(
        [sys.executable, "-m", "nn.agent_systems.named_agents.named_agent_worktree_git_author_write"], check=False, capture_output=True, text=True, timeout=30
    )
    assert done.returncode == 2 and done.stdout == ""
    assert done.stderr.startswith("named_agent_start: this module is a helper; run the tool instead")


@pytest.mark.parametrize("stdout", ["not json", json.dumps({"login": "mac-claude"})])
def test_gh_output_without_a_user_id_is_reported(repo_and_worktree, stdout):
    _, worktree = repo_and_worktree

    def run(command, **options):
        if command[0] == "gh":
            return subprocess.CompletedProcess(command, 0, stdout, "")
        return GitWithFakeGh()(command, **options)

    with pytest.raises(NamedAgentWorktreeGitAuthorError, match="gh api user printed no user with an id"):
        write_named_agent_worktree_git_author(worktree, "mac-claude", "t", run=run, environment={})


def test_a_hung_gh_is_reported(repo_and_worktree):
    _, worktree = repo_and_worktree

    def run(command, **options):
        if command[0] == "gh":
            raise subprocess.TimeoutExpired(command, options["timeout"])
        return GitWithFakeGh()(command, **options)

    with pytest.raises(NamedAgentWorktreeGitAuthorError, match="gh api user timed out after 30s"):
        write_named_agent_worktree_git_author(worktree, "mac-claude", "t", run=run, environment={})


def test_a_hung_git_is_reported(repo_and_worktree):
    _, worktree = repo_and_worktree

    def run(command, **options):
        raise subprocess.TimeoutExpired(command, options["timeout"])

    with pytest.raises(NamedAgentWorktreeGitAuthorError, match="git config .* failed to run"):
        write_named_agent_worktree_git_author(worktree, "mac-claude", "t", run=run, environment={})
