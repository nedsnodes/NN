"""What only codex's tool promises: its GitHub token. The rest is in code_review/tests/pull_request_second_family_review__common__test.py."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from nn.design_to_main.code_review.pull_request_codex_review.pull_request_codex_review import (
    build_pull_request_codex_review_gh,
    run_pull_request_codex_review_cli,
)
from nn.design_to_main.code_review.pull_request_review.pull_request_review import PullRequestReviewError, PullRequestReviewResult, ReviewerOutcome
from nn.design_to_main.code_review.tests.code_review_test_helpers__common import GITHUB_TOKEN_NAMES, HEAD, FakeGitHub, run_command

TOKEN = "github_pat_of_nn_codex"


def approve(repo, number, **asked):
    outcome = ReviewerOutcome(family="gpt", model="gpt-6.3-astra", output_state="approve", summary="Fine.", findings=[])
    return PullRequestReviewResult("observed", repo, number, head_sha=HEAD, reviewers=[outcome])


@pytest.mark.parametrize("content", [None, b"", b" \n", b"one two", b"one\ntwo\n", b"\xff\xfe"])
def test_a_token_file_without_exactly_one_token_is_an_error_before_anything_is_read(tmp_path, capsys, content):
    file = tmp_path / "token"
    if content is not None:
        file.write_bytes(content)

    def unexpected(*args, **kwargs):
        raise AssertionError("nothing may be read or run")

    argv = ["7", "--token-file", str(file)]
    code, result = run_command(run_pull_request_codex_review_cli, argv, capsys, review=unexpected, build_gh=lambda token: unexpected)
    assert (code, result["changed"]) == (2, False)


def test_the_token_comes_from_the_users_config_folder_by_default(tmp_path):
    file = tmp_path / ".config" / "nn-codex" / "github-token"
    file.parent.mkdir(parents=True)
    file.write_text(f"{TOKEN}\n")
    program = f"""
from pathlib import Path
from nn.design_to_main.code_review.pull_request_codex_review.pull_request_codex_review import run_pull_request_codex_review_cli as run

def build_gh(token):
    Path({str(tmp_path / "seen")!r}).write_text(token)
    raise SystemExit(0)

run(["7"], build_gh=build_gh)
"""
    subprocess.run([sys.executable, "-c", program], check=False, capture_output=True, timeout=60, env={**os.environ, "HOME": str(tmp_path)})
    assert (tmp_path / "seen").read_text() == TOKEN


class FakeGhProgram:
    """The gh program, called as subprocess.run is."""

    def __init__(self, github: FakeGitHub) -> None:
        self.github, self.calls = github, []

    def __call__(self, cmd, **kwargs):
        self.calls.append((cmd, kwargs["env"]))
        try:
            return subprocess.CompletedProcess(cmd, 0, self.github(cmd[1:]), b"")
        except PullRequestReviewError as problem:
            return subprocess.CompletedProcess(cmd, 1, b"", f"{problem}\n".encode())


@pytest.mark.parametrize("github", [{}, {"refuse": "pulls/7"}, {"post_problem": "refused"}], ids=str)
def test_every_call_uses_only_the_files_token_which_is_never_shown(tmp_path, capsys, monkeypatch, github):
    for name in GITHUB_TOKEN_NAMES:
        monkeypatch.setenv(name, "the-callers-token")
    (tmp_path / "token").write_text(TOKEN)
    program = FakeGhProgram(FakeGitHub(**github))
    argv = ["7", "--token-file", str(tmp_path / "token")]
    code = run_pull_request_codex_review_cli(argv, review=approve, build_gh=lambda token: build_pull_request_codex_review_gh(token, run=program))
    out, err = capsys.readouterr()
    assert code == (2 if github else 0) and program.calls and TOKEN not in out + err
    for cmd, env in program.calls:
        assert cmd[0] == "gh" and TOKEN not in " ".join(cmd)
        assert env["GH_TOKEN"] == TOKEN and "the-callers-token" not in env.values()


@pytest.mark.parametrize("problem", [FileNotFoundError("gh"), subprocess.TimeoutExpired("gh", 60)])
def test_a_gh_that_cannot_run_or_is_too_slow_raises_the_review_error(problem):
    def run(cmd, **kwargs):
        raise problem

    with pytest.raises(PullRequestReviewError):
        build_pull_request_codex_review_gh(TOKEN, run=run)(["api", "user"])


def test_gh_has_at_most_5_minutes():
    limits = []

    def run(cmd, **kwargs):
        limits.append(kwargs["timeout"])
        return subprocess.CompletedProcess(cmd, 0, b"{}", b"")

    assert build_pull_request_codex_review_gh(TOKEN, run=run)(["api", "user"]) == b"{}"
    assert 0 < limits[0] <= 300
