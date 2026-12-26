"""What only agy's tool promises: it checks its sign-in first and, without --token-file, its own code. The rest is in
code_review/tests/pull_request_second_family_review__common__test.py."""

from __future__ import annotations

import subprocess

import pytest

from nn.design_to_main.code_review.pull_request_agy_review.pull_request_agy_review import (
    build_pull_request_agy_review_gh,
    check_pull_request_agy_review_source_is_main,
    run_pull_request_agy_review_cli,
)
from nn.design_to_main.code_review.pull_request_review.pull_request_review import PullRequestReviewResult, ReviewerOutcome
from nn.design_to_main.code_review.pull_request_second_family_review__common import SecondFamilyReviewError
from nn.design_to_main.code_review.tests.code_review_test_helpers__common import (
    CODE_THAT_IS_MAINS,
    CODE_THAT_IS_NOT_MAINS,
    HEAD,
    FakeGitHub,
    assert_reasons_say,
    load_a_module_from,
    make_nn_checkout,
    run_command,
)


def run(capsys, github: FakeGitHub, check_source=lambda: None):
    def review(*args, **kwargs):
        raise AssertionError("nothing may be reviewed")

    return run_command(
        run_pull_request_agy_review_cli, ["7"], capsys, review=review, build_gh=lambda: build_pull_request_agy_review_gh(gh=github, check_source=check_source)
    )


def run_with_a_token(capsys, tmp_path, github: FakeGitHub, review):
    """Run the tool with --token-file. The gh made from the token is github, and the other gh may not be made."""

    def build_gh():
        raise AssertionError("with --token-file, only the token's gh may be used")

    (tmp_path / "token").write_text("github_pat_made_up")
    argv = ["7", "--token-file", str(tmp_path / "token")]
    return run_command(run_pull_request_agy_review_cli, argv, capsys, review=review, build_gh=build_gh, build_token_gh=lambda token: github)


@pytest.mark.parametrize("token", [False, True], ids=["own sign-in", "token file"])
@pytest.mark.parametrize("who", [{"login": "nn-codex"}, {"login": "nn-agy-2"}, {"login": ""}, {"login": "nn-agy", "refuse": "user"}], ids=str)
def test_a_gh_that_does_not_answer_nn_agy_is_an_error_before_the_pr_is_read(tmp_path, capsys, who, token):
    def review(*args, **kwargs):
        raise AssertionError("nothing may be reviewed")

    github = FakeGitHub(**who)
    code, result = run_with_a_token(capsys, tmp_path, github, review) if token else run(capsys, github)
    assert (code, result["changed"]) == (2, False) and [call[:2] for call in github.calls] == [["api", "user"]]
    if "refuse" not in who:
        assert_reasons_say(result, "nn-agy")


def test_a_gh_signed_in_as_nn_agy_is_used():
    github = FakeGitHub(login="nn-agy")
    assert build_pull_request_agy_review_gh(gh=github, check_source=lambda: None)(["api", "user", "--jq", ".login"]) == b"nn-agy\n"


def test_code_that_is_refused_is_an_error_before_the_pr_is_read(capsys):
    def refuse():
        raise SecondFamilyReviewError("the code is not main's")

    github = FakeGitHub(login="nn-agy")
    code, result = run(capsys, github, refuse)
    assert (code, result["changed"]) == (2, False) and not any("repos/" in arg for call in github.calls for arg in call)


def test_with_a_token_file_the_tokens_gh_posts_and_the_code_is_not_checked(tmp_path, capsys):
    def review(repo, number, **asked):
        outcome = ReviewerOutcome(family="gemini", model="gemini-4-neon-high", output_state="approve", summary="Fine.", findings=[])
        return PullRequestReviewResult("observed", repo, number, head_sha=HEAD, reviewers=[outcome])

    github = FakeGitHub(login="nn-agy")
    code, _ = run_with_a_token(capsys, tmp_path, github, review)
    assert (code, len(github.posts)) == (0, 1)


def git_in(checkout):
    """The real git, run in checkout instead of the folder this test runs from."""

    def runner(cmd, **kwargs):
        assert cmd[:2] == ["git", "-C"], cmd
        assert 0 < kwargs["timeout"] <= 300
        return subprocess.run([*cmd[:2], str(checkout), *cmd[3:]], check=kwargs.pop("check", False), **kwargs)

    return runner


@pytest.mark.parametrize("how", CODE_THAT_IS_NOT_MAINS)
def test_code_that_differs_from_origin_main_is_refused(tmp_path, capsys, how):
    checkout = make_nn_checkout(tmp_path)
    CODE_THAT_IS_NOT_MAINS[how](checkout)
    code, result = run(capsys, FakeGitHub(login="nn-agy"), lambda: check_pull_request_agy_review_source_is_main(git_in(checkout)))
    assert code == 2
    assert_reasons_say(result, "pull --ff-only", "python -P")


def test_a_module_from_the_current_folder_is_refused(tmp_path, capsys, monkeypatch):
    checkout = make_nn_checkout(tmp_path)
    load_a_module_from(tmp_path / "somewhere", monkeypatch)
    monkeypatch.chdir(tmp_path / "somewhere")
    code, result = run(capsys, FakeGitHub(login="nn-agy"), lambda: check_pull_request_agy_review_source_is_main(git_in(checkout)))
    assert code == 2
    assert_reasons_say(result, "python -P")


def test_a_main_that_cannot_be_fetched_is_refused(tmp_path):
    checkout = make_nn_checkout(tmp_path)
    (tmp_path / "nn-origin").rename(tmp_path / "gone")
    with pytest.raises(SecondFamilyReviewError):
        check_pull_request_agy_review_source_is_main(git_in(checkout))


@pytest.mark.parametrize("how", CODE_THAT_IS_MAINS)
def test_code_that_is_mains_is_accepted(tmp_path, how):
    checkout = make_nn_checkout(tmp_path)
    CODE_THAT_IS_MAINS[how](checkout)
    check_pull_request_agy_review_source_is_main(git_in(checkout))


@pytest.mark.parametrize("problem", [FileNotFoundError("git"), subprocess.TimeoutExpired("git", 60)])
def test_a_git_that_cannot_run_or_is_too_slow_is_refused(problem):
    def runner(cmd, **kwargs):
        raise problem

    with pytest.raises(SecondFamilyReviewError):
        check_pull_request_agy_review_source_is_main(runner)
