from __future__ import annotations

import io
import json
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from nn.design_to_main.code_review.pull_request_codex_review import pull_request_codex_review as tool
from nn.design_to_main.code_review.pull_request_review.pull_request_review import PullRequestReviewError
from nn.design_to_main.code_review.tests.pull_request_second_family_review__common__test import FakeGh, fake_review, finding


def run_cli(tmp_path: Path, argv: list[str], gh: FakeGh, review=None, token: str | None = "github_pat_x\n") -> tuple[int, dict]:
    token_file = tmp_path / "github-token"
    if token is not None:
        token_file.write_text(token)
    seen: list[str] = []

    def build_gh(value: str):
        seen.append(value)
        return gh

    out = io.StringIO()
    with redirect_stdout(out):
        code = tool.run_pull_request_codex_review_cli([*argv, "--token-file", str(token_file)], review=review or fake_review(), build_gh=build_gh)
    result = json.loads(out.getvalue())
    if token is not None and seen:
        assert seen == [token.strip()]
    return code, result


def test_cli_exit_codes_follow_the_verdict(tmp_path):
    assert run_cli(tmp_path, ["7"], FakeGh())[0] == 0
    assert run_cli(tmp_path, ["7"], FakeGh(), review=fake_review(findings=[finding("blocking")]))[0] == 1
    assert run_cli(tmp_path, ["7", "--dry-run"], FakeGh())[0] == 0


@pytest.mark.parametrize(("token", "needle"), [(None, "can't read the nn-codex token"), ("", "doesn't hold one token"), ("a b", "doesn't hold one token")])
def test_cli_without_a_usable_token_makes_no_call(tmp_path, token, needle):
    gh = FakeGh()
    code, result = run_cli(tmp_path, ["7"], gh, token=token)
    assert (code, result["output_state"], gh.posts) == (2, "error", [])
    assert needle in result["reasons"][0]


def test_cli_reports_a_failed_post_as_maybe_saved(tmp_path):
    code, result = run_cli(tmp_path, ["7"], FakeGh(post_fails=True))
    assert (code, result["output_state"], result["changed"]) == (2, "error", None)
    assert "may have saved it" in result["reasons"][0]


def test_cli_refuses_a_non_positive_pr_number(tmp_path):
    code, result = run_cli(tmp_path, ["0"], FakeGh())
    assert code == 2 and "not a positive number" in result["reasons"][0]


def test_cli_turns_an_unexpected_exception_into_json(tmp_path):
    def review(*args, **kwargs):
        raise ValueError("boom")

    code, result = run_cli(tmp_path, ["7"], FakeGh(), review=review)
    assert code == 2 and result["reasons"] == ["unexpected ValueError: boom"]


def test_the_gh_runner_carries_only_the_nn_codex_token(monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "caller-token")
    monkeypatch.setenv("GITHUB_TOKEN", "caller-token")
    seen: list[dict] = []

    def run(cmd, **kwargs):
        seen.append(kwargs["env"])
        return subprocess.CompletedProcess(cmd, 0, b"{}", b"")

    assert tool.build_pull_request_codex_review_gh("codex-token", run=run)(["api", "user"]) == b"{}"
    assert seen[0]["GH_TOKEN"] == "codex-token" and "GITHUB_TOKEN" not in seen[0]


def test_the_gh_runner_raises_with_gh_s_last_line():
    def run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 1, b"", b"warning\nHTTP 404: Not Found\n")

    with pytest.raises(PullRequestReviewError, match="HTTP 404"):
        tool.build_pull_request_codex_review_gh("t", run=run)(["api", "x"])


def test_running_the_module_directly_refuses():
    done = subprocess.run(
        [sys.executable, "-m", "nn.design_to_main.code_review.pull_request_codex_review.pull_request_codex_review"], check=False, capture_output=True, text=True
    )
    assert done.returncode == 2 and "nn-merge-gate codex-review" in done.stderr
