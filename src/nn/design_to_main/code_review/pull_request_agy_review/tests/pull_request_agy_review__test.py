from __future__ import annotations

import json
import subprocess
import sys

import pytest

from nn.design_to_main.code_review.pull_request_agy_review import pull_request_agy_review as tool
from nn.design_to_main.code_review.pull_request_second_family_review__shared import SecondFamilyReviewError
from nn.design_to_main.code_review.tests.pull_request_second_family_review__shared__test import FakeGh, fake_review, finding


def test_agy_is_pinned_to_gemini_neon_high():
    # The user, 2026-12-22: "pin agy's reviews to gemini neon high". The merge tool counts only this model.
    assert tool.PULL_REQUEST_AGY_REVIEW_TOOL.reviewer.model == "gemini-4-neon-high"


def test_gh_acting_as_nn_agy_is_used_as_it_is():
    def gh(args):
        assert args == ["api", "user", "--jq", ".login"]
        return b"nn-agy\n"

    assert tool.build_pull_request_agy_review_gh(gh, check_source=lambda: None) is gh


@pytest.mark.parametrize("login", [b"nn-claude\n", b""])
def test_gh_acting_as_anyone_else_is_refused(login):
    with pytest.raises(SecondFamilyReviewError, match="not nn-agy, so nothing was reviewed"):
        tool.build_pull_request_agy_review_gh(lambda args: login, check_source=lambda: None)


def test_code_that_is_not_mains_makes_no_github_call():
    def runner(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 1 if "diff" in cmd else 0, "", "")

    def gh(args):
        raise AssertionError("no GitHub call before the source check")

    with pytest.raises(SecondFamilyReviewError, match="differs from .*pull_request_agy_review NUMBER"):
        tool.build_pull_request_agy_review_gh(gh, check_source=lambda: tool.check_pull_request_agy_review_source_is_main(runner))


def test_a_failed_fetch_of_main_is_reported():
    def runner(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 128, "", "no network")

    with pytest.raises(SecondFamilyReviewError, match="no network"):
        tool.check_pull_request_agy_review_source_is_main(runner)


def test_cli_exit_codes_follow_the_verdict(capsys):
    def run(argv, review):
        code = tool.run_pull_request_agy_review_cli(argv, review=review, build_gh=FakeGh)
        return code, json.loads(capsys.readouterr().out)["output_state"]

    assert run(["7"], fake_review()) == (0, "approve")
    assert run(["7"], fake_review(findings=[finding("important")])) == (1, "request_changes")
    assert run(["7", "--dry-run"], fake_review()) == (0, "planned")


def test_cli_reports_a_wrong_sign_in_as_json(capsys):
    def build_gh():
        raise SecondFamilyReviewError("gh acts as nedlern, not nn-agy")

    assert tool.run_pull_request_agy_review_cli(["7"], build_gh=build_gh) == 2
    result = json.loads(capsys.readouterr().out)
    assert (result["output_state"], result["changed"], result["reasons"]) == ("error", False, ["gh acts as nedlern, not nn-agy"])


def test_running_the_module_directly_refuses():
    done = subprocess.run(
        [sys.executable, "-m", "nn.design_to_main.code_review.pull_request_agy_review.pull_request_agy_review"], check=False, capture_output=True, text=True
    )
    assert done.returncode == 2 and "pull_request_agy_review NUMBER" in done.stderr
