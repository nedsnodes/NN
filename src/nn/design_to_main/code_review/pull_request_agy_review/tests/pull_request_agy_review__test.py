"""What only agy's tool promises: it needs a token file, and checks whose token it is first. The rest is in
code_review/tests/pull_request_second_family_review__common__test.py."""

from __future__ import annotations

from nn.design_to_main.code_review.pull_request_agy_review.pull_request_agy_review import run_pull_request_agy_review_cli
from nn.design_to_main.code_review.tests.code_review_test_helpers__common import (
    FakeGitHub,
    assert_bad_argument,
    assert_reasons_say,
    run_command,
)


def refuse(*args, **kwargs):
    raise AssertionError("this may not be called")


def test_leaving_out_the_token_file_is_a_bad_argument(capsys):
    assert_bad_argument(run_pull_request_agy_review_cli, ["7"], capsys, review=refuse, build_gh=refuse)


def test_another_users_token_is_an_error_before_the_pr_is_read(tmp_path, capsys):
    (tmp_path / "token").write_text("github_pat_made_up")
    github = FakeGitHub(login="nn-codex")
    argv = ["7", "--token-file", str(tmp_path / "token")]
    code, result = run_command(run_pull_request_agy_review_cli, argv, capsys, review=refuse, build_gh=lambda token: github)
    assert (code, result["changed"]) == (2, False) and [call[:2] for call in github.calls] == [["api", "user"]]
    assert_reasons_say(result, "nn-agy")
