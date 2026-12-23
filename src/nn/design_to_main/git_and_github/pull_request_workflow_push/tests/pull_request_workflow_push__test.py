import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from nn.design_to_main.git_and_github.pull_request_workflow_push import pull_request_workflow_push as node
from nn.design_to_main.git_and_github.pull_request_workflow_push.pull_request_workflow_push import (
    GitError,
    GitTimeoutError,
    plan_workflow_moves,
    push_pull_request_workflows,
    run_git,
    run_pull_request_workflow_push_cli,
)
from nn.design_to_main.merge.pull_request_merge.pull_request_merge import GhError
from nn.identity_and_security.github_token_mint.github_token_mint import GitHubToken, GitHubTokenMintError

REPO = "nedsnodes/NN"
BRANCH = "claude/ci"


SESSION_IDENTITY = {
    "GIT_AUTHOR_NAME": "session-agent[bot]",
    "GIT_AUTHOR_EMAIL": "session@example.com",
    "GIT_COMMITTER_NAME": "session-agent[bot]",
    "GIT_COMMITTER_EMAIL": "session@example.com",
}


def git(cwd: Path, *args: str) -> str:
    """Run git as the fixture's configured user, whatever GIT_* variables the session running the tests sets."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def origin(tmp_path):
    """A bare origin whose PR branch adds a staged workflow, changes another file and keeps an old workflow."""
    work, bare = tmp_path / "work", tmp_path / "origin.git"
    work.mkdir()
    git(work, "init", "-q", "-b", "main")
    git(work, "config", "user.name", "nn-claude")
    git(work, "config", "user.email", "1+nn-claude@users.noreply.github.com")
    (work / ".github" / "workflows").mkdir(parents=True)
    (work / ".github" / "workflows" / "ci.yml").write_text("name: old\n")
    (work / ".github" / "workflows" / "keep.yml").write_text("name: keep\n")
    (work / "README.md").write_text("one\n")
    git(work, "add", ".")
    git(work, "commit", "-qm", "base")
    git(work, "checkout", "-qb", BRANCH)
    (work / ".github" / "workflows-staged").mkdir()
    (work / ".github" / "workflows-staged" / "ci.yml").write_text("name: new\n")
    (work / "README.md").write_text("two\n")
    git(work, "add", ".")
    git(work, "commit", "-qm", "stage ci.yml")
    git(tmp_path, "clone", "-q", "--bare", str(work), str(bare))
    git(bare, "config", "uploadpack.allowAnySHA1InWant", "true")
    return bare, git(work, "rev-parse", "HEAD")


def pr_json(head, head_repo=REPO):
    return {"head": {"sha": head, "ref": BRANCH, "repo": {"full_name": head_repo}}}


def fake_gh(head, head_repo=REPO, heads=None):
    """A gh that answers the PR lookups; merge readiness is faked separately."""
    heads = iter(heads or [])

    def gh(args, env):
        assert env["GH_TOKEN"] == "tok"
        return json.dumps(pr_json(next(heads, head), head_repo))

    return gh


@pytest.fixture
def ready(monkeypatch):
    calls = []

    def readiness(repo, number, token, *, checks_required, dry_run, gh):
        calls.append({"checks_required": checks_required, "dry_run": dry_run})
        return SimpleNamespace(output_state="merged", reasons=[])

    monkeypatch.setattr(node, "merge_pull_request", readiness)
    return calls


def run(origin, tmp_path, **kwargs):
    bare, head = origin
    return push_pull_request_workflows(REPO, 7, "tok", gh=kwargs.pop("gh", fake_gh(head)), log_path=tmp_path / "log.jsonl", remote_url=str(bare), **kwargs)


def test_push_moves_only_the_staged_workflows_onto_the_reviewed_head(origin, tmp_path, ready):
    bare, head = origin
    result = run(origin, tmp_path)
    assert result.output_state == "pushed" and result.changed is True, result.reasons
    assert result.moved == [".github/workflows/ci.yml"] and result.reviewed_head == head
    new = git(bare, "rev-parse", BRANCH)
    assert new == result.pushed_head and git(bare, "rev-parse", f"{new}^") == head
    assert git(bare, "diff", "--name-status", head, new).splitlines() == ["D\t.github/workflows-staged/ci.yml", "M\t.github/workflows/ci.yml"]
    assert git(bare, "show", f"{new}:.github/workflows/ci.yml") == "name: new"
    assert git(bare, "show", f"{new}:.github/workflows/keep.yml") == "name: keep"
    assert git(bare, "log", "-1", "--format=%an", new) == "nn-claude"
    assert ready == [{"checks_required": True, "dry_run": True}]
    logged = json.loads((tmp_path / "log.jsonl").read_text())
    assert logged["output_state"] == "pushed" and logged["pushed_head"] == new


def test_a_session_s_git_variables_do_not_change_the_pushed_commit(origin, tmp_path, ready, monkeypatch):
    for key, value in SESSION_IDENTITY.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "session.git"))
    bare, _ = origin
    result = run(origin, tmp_path)
    assert result.output_state == "pushed" and result.changed is True, result.reasons
    who = "nn-claude <1+nn-claude@users.noreply.github.com>"
    assert git(bare, "log", "-1", "--format=%an <%ae>%n%cn <%ce>", result.pushed_head).splitlines() == [who, who]
    assert not (tmp_path / "session.git").exists()


def test_dry_run_builds_the_commit_but_pushes_and_logs_nothing(origin, tmp_path, ready):
    bare, head = origin
    result = run(origin, tmp_path, dry_run=True)
    assert result.output_state == "pushed" and result.pushed_head and result.pushed_head != head
    assert git(bare, "rev-parse", BRANCH) == head
    assert not (tmp_path / "log.jsonl").exists()


def test_a_pr_that_would_not_merge_is_blocked_and_nothing_is_fetched(origin, tmp_path, monkeypatch):
    blocked = SimpleNamespace(output_state="blocked", reasons=["no approval from nn-review1[bot]"])
    monkeypatch.setattr(node, "merge_pull_request", lambda *a, **k: blocked)
    result = run(origin, tmp_path)
    assert result.output_state == "blocked" and result.changed is False and result.pushed_head is None
    assert result.reasons == ["the PR would not merge as it stands: no approval from nn-review1[bot]"]


def test_a_branch_from_a_fork_is_blocked(origin, tmp_path, ready):
    result = run(origin, tmp_path, gh=fake_gh(origin[1], head_repo="someone/NN"))
    assert result.output_state == "blocked" and "same-repo" in result.reasons[0] and ready == []


def test_a_head_that_moves_during_the_check_is_an_error(origin, tmp_path, ready):
    result = run(origin, tmp_path, gh=fake_gh(origin[1], heads=[origin[1], "f" * 40]))
    assert result.output_state == "error" and "moved" in result.reasons[0]


def test_a_branch_that_moved_after_the_check_refuses_the_push_and_is_logged(origin, tmp_path, ready):
    bare, _ = origin
    clone = tmp_path / "other"
    git(tmp_path, "clone", "-q", "-b", BRANCH, str(bare), str(clone))
    git(clone, "-c", "user.name=x", "-c", "user.email=x@x", "commit", "-q", "--allow-empty", "-m", "later")
    git(clone, "push", "-q", "origin", BRANCH)
    moved = git(bare, "rev-parse", BRANCH)
    result = run(origin, tmp_path)
    assert result.output_state == "error" and result.changed is False and "fast-forwards" in result.reasons[0]
    assert git(bare, "rev-parse", BRANCH) == moved
    assert json.loads((tmp_path / "log.jsonl").read_text())["output_state"] == "error"


def test_a_pr_with_nothing_staged_is_an_error(origin, tmp_path, ready):
    bare, _ = origin
    base = git(bare, "rev-parse", "main")
    result = push_pull_request_workflows(REPO, 7, "tok", gh=fake_gh(base), log_path=tmp_path / "log.jsonl", remote_url=str(bare))
    assert result.output_state == "error" and "stages no files" in result.reasons[0]


def test_plan_moves_keeps_subfolders_and_refuses_links():
    listing = "100644 blob aaa\t.github/workflows-staged/ci.yml\x00100644 blob bbb\tREADME.md\x00100755 blob ccc\t.github/workflows-staged/sub/x.yml\x00"
    assert plan_workflow_moves(listing) == [
        ("100644", "aaa", ".github/workflows-staged/ci.yml", ".github/workflows/ci.yml"),
        ("100755", "ccc", ".github/workflows-staged/sub/x.yml", ".github/workflows/sub/x.yml"),
    ]
    with pytest.raises(GitError, match="not a plain file"):
        plan_workflow_moves("120000 blob ddd\t.github/workflows-staged/link.yml\x00")


def test_run_git_reports_failure(tmp_path):
    with pytest.raises(GitError, match="git rev-parse failed"):
        run_git(["rev-parse", "HEAD"], {"PATH": "/usr/bin:/bin"}, tmp_path)


def test_gh_failure_is_an_error(origin, tmp_path, ready):
    def gh(args, env):
        raise GhError("gh api failed: 404")

    result = run(origin, tmp_path, gh=gh)
    assert result.output_state == "error" and result.reasons == ["gh api failed: 404"]


def test_cli_mints_a_narrowed_nn_tools_token_and_reports_json(capsys, monkeypatch):
    seen = {}

    def mint(role, repos, permissions):
        seen.update(role=role, repos=repos, permissions=permissions)
        return GitHubToken(role, "tok", "2026-12-10T00:00:00Z", permissions, "selected", tuple(repos))

    def push(repo, number, token, **kwargs):
        seen.update(token=token, checks_required=kwargs["checks_required"])
        return node.PullRequestWorkflowPushResult("blocked", repo, number, reasons=["not approved"])

    monkeypatch.setattr(node, "push_pull_request_workflows", push)
    assert run_pull_request_workflow_push_cli(["nedsnodes/nn-gdocs", "3", "--no-checks-required"], mint_token=mint) == 1
    assert seen == {
        "role": "nn-tools",
        "repos": ["nn-gdocs"],
        "permissions": {"contents": "write", "workflows": "write", "pull_requests": "read"},
        "token": "tok",
        "checks_required": False,
    }
    out = capsys.readouterr()
    assert json.loads(out.out)["output_state"] == "blocked" and "not approved" in out.err


def test_cli_reports_a_mint_failure_as_an_error(capsys):
    def mint(*args):
        raise GitHubTokenMintError("no key")

    assert run_pull_request_workflow_push_cli(["nedsnodes/NN", "3"], mint_token=mint) == 2
    assert "no key" in json.loads(capsys.readouterr().out)["reasons"][0]


def test_cli_turns_an_unexpected_exception_into_json(capsys, monkeypatch):
    monkeypatch.setattr(node, "push_pull_request_workflows", lambda *a, **k: 1 / 0)
    mint = lambda *a: GitHubToken("nn-tools", "tok", "", {}, "selected", None)
    assert run_pull_request_workflow_push_cli(["nedsnodes/NN", "3"], mint_token=mint) == 2
    result = json.loads(capsys.readouterr().out)
    assert result["changed"] is None and "ZeroDivisionError" in result["reasons"][0]


def test_a_rerun_after_the_push_reports_the_move_as_done_without_checking_approval(origin, tmp_path, ready):
    bare, head = origin
    first = run(origin, tmp_path)
    ready.clear()
    again = push_pull_request_workflows(REPO, 7, "tok", gh=fake_gh(first.pushed_head), log_path=tmp_path / "log.jsonl", remote_url=str(bare))
    assert again.output_state == "pushed" and again.changed is False and ready == []
    assert again.reviewed_head == head and again.pushed_head == first.pushed_head and again.moved == [".github/workflows/ci.yml"]
    assert len((tmp_path / "log.jsonl").read_text().splitlines()) == 1


def test_a_later_commit_on_the_moved_head_is_not_mistaken_for_the_move(origin, tmp_path, ready):
    bare, _ = origin
    first = run(origin, tmp_path)
    clone = tmp_path / "later"
    git(tmp_path, "clone", "-q", "-b", BRANCH, str(bare), str(clone))
    (clone / "README.md").write_text("three\n")
    git(clone, "-c", "user.name=x", "-c", "user.email=x@x", "commit", "-qam", "later")
    git(clone, "push", "-q", "origin", BRANCH)
    later = git(bare, "rev-parse", BRANCH)
    assert later != first.pushed_head
    result = push_pull_request_workflows(REPO, 7, "tok", gh=fake_gh(later), log_path=tmp_path / "log.jsonl", remote_url=str(bare))
    assert result.output_state == "error" and "stages no files" in result.reasons[0]


def test_a_push_timeout_reports_an_unknown_outcome_and_how_to_check(origin, tmp_path, ready):
    def git_timing_out_on_push(args, env, cwd):
        if "push" in args:
            raise GitTimeoutError("git push timed out")
        return run_git(args, env, cwd)

    result = run(origin, tmp_path, git=git_timing_out_on_push)
    assert result.output_state == "error" and result.changed is None
    assert f"git ls-remote {origin[0]} refs/heads/{BRANCH} prints {result.pushed_head}" in result.reasons[0]
    assert json.loads((tmp_path / "log.jsonl").read_text())["changed"] is None


def test_run_git_names_the_subcommand_and_keeps_a_refused_push_s_cause(tmp_path):
    bare = tmp_path / "refusing.git"
    git(tmp_path, "init", "-q", "--bare", str(bare))
    hook = bare / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho 'refusing to allow a GitHub App to create or update workflow' >&2\nexit 1\n")
    hook.chmod(0o755)
    work = tmp_path / "w"
    git(tmp_path, "init", "-q", str(work))
    git(work, "-c", "user.name=x", "-c", "user.email=x@x", "commit", "-q", "--allow-empty", "-m", "c")
    with pytest.raises(GitError) as raised:
        run_git(["-c", "credential.helper=", "push", "-q", str(bare), "HEAD:refs/heads/x"], dict(os.environ), work)
    message = str(raised.value)
    assert message.startswith("git push failed:") and "refusing to allow a GitHub App" in message and "remote rejected" in message


def test_running_the_module_directly_refuses():
    done = subprocess.run(
        [sys.executable, "-m", "nn.design_to_main.git_and_github.pull_request_workflow_push.pull_request_workflow_push"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 2 and "Run the package instead:" in done.stderr
