from __future__ import annotations

import io
import json
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from nn.pull_requests.pull_request_codex_review import pull_request_codex_review as tool
from nn.pull_requests.pull_request_review.pull_request_review import PullRequestReviewError, PullRequestReviewResult, ReviewerOutcome

REPO = "nedsnodes/NN"
HEAD = "a" * 40
MOVED = "b" * 40


class FakeGh:
    """Answers the GitHub calls the tool makes; heads gives the head SHA each PR read returns, in order."""

    def __init__(
        self,
        heads: list[str] | None = None,
        state: str = "open",
        reviews: list[dict] | None = None,
        post_fails: bool = False,
        bases: list[str] | None = None,
        states: list[str] | None = None,
    ) -> None:
        self.heads = list(heads or [HEAD, HEAD])
        self.bases = list(bases or ["main"])
        self.states = list(states or [state])
        self.reviews = reviews or []
        self.post_fails = post_fails
        self.posts: list[list[str]] = []

    def __call__(self, args: list[str]) -> bytes:
        if "POST" in args:
            self.posts.append(args)
            if self.post_fails:
                raise PullRequestReviewError("gh api -X failed: HTTP 502")
            return json.dumps({"html_url": "https://github.com/x/pull/7#review"}).encode()
        if args[-1].startswith(f"repos/{REPO}/pulls/7/reviews"):
            return json.dumps([self.reviews]).encode()
        if args == ["api", f"repos/{REPO}/pulls/7"]:
            head = self.heads.pop(0) if len(self.heads) > 1 else self.heads[0]
            base = self.bases.pop(0) if len(self.bases) > 1 else self.bases[0]
            state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
            return json.dumps({"state": state, "head": {"sha": head}, "base": {"ref": base}}).encode()
        raise AssertionError(f"unexpected gh call {args}")


def finding(severity: str = "minor", summary: str = "Rename x.") -> dict:
    return {"severity": severity, "file": "src/nn/x.py", "line": 3, "summary": summary}


def fake_review(state: str = "approve", findings: list[dict] | None = None, head: str = HEAD, review_state: str = "observed", problems=None):
    calls: list[dict] = []

    def review(repo, number, **kwargs) -> PullRequestReviewResult:
        calls.append(kwargs)
        outcome = ReviewerOutcome("gpt", "gpt-6.3-astra", output_state=state, summary="Looks right.", findings=findings or [], problems=problems or [])
        return PullRequestReviewResult(review_state, repo, number, head_sha=head, reviewers=[outcome])

    review.calls = calls
    return review


def standing_review(
    login: str = "nn-codex", user_type: str = "User", sha: str = HEAD, state: str = "APPROVED", last_line: str | None = None, base: str = "main"
) -> dict:
    marker = last_line or f"{tool.PULL_REQUEST_CODEX_REVIEW_MARKER_PREFIX}{sha} base={base} verdict=approve -->"
    return {"user": {"login": login, "type": user_type}, "state": state, "submitted_at": "2026-12-11T19:00:00Z", "body": f"text\n{marker}"}


def test_an_approval_is_posted_as_approve_pinned_to_the_reviewed_head():
    gh, review = FakeGh(), fake_review(findings=[finding()])
    result = tool.review_pull_request_with_codex(REPO, 7, gh, review=review)
    assert (result.output_state, result.changed, result.review_url) == ("approve", True, "https://github.com/x/pull/7#review")
    post = gh.posts[0]
    assert f"commit_id={HEAD}" in post and "event=APPROVE" in post
    body = next(arg for arg in post if arg.startswith("body="))
    assert tool.parse_pull_request_codex_review_marker(body[5:]) == (HEAD, "main", "approve")
    assert review.calls[0]["reviewers"] == (tool.PULL_REQUEST_CODEX_REVIEW_REVIEWER,) and review.calls[0]["gh"] is gh


@pytest.mark.parametrize("severity", ["blocking", "important"])
def test_a_serious_finding_turns_an_approval_into_request_changes(severity):
    gh = FakeGh()
    result = tool.review_pull_request_with_codex(REPO, 7, gh, review=fake_review(findings=[finding(severity)]))
    assert result.output_state == "request_changes" and "event=COMMENT" in gh.posts[0]
    assert not any("REQUEST_CHANGES" in arg for arg in gh.posts[0])


def test_dry_run_reviews_but_posts_nothing_and_returns_the_body():
    gh = FakeGh()
    result = tool.review_pull_request_with_codex(REPO, 7, gh, dry_run=True, review=fake_review())
    assert (result.output_state, gh.posts) == ("planned", [])
    assert result.body and result.body.endswith(f"sha={HEAD} base=main verdict=approve -->")


def test_a_closed_pr_is_not_reviewed():
    review = fake_review()
    result = tool.review_pull_request_with_codex(REPO, 7, FakeGh(state="closed"), review=review)
    assert result.output_state == "not_open" and review.calls == []


def test_a_head_nn_codex_already_reviewed_is_not_reviewed_again():
    review = fake_review()
    result = tool.review_pull_request_with_codex(REPO, 7, FakeGh(reviews=[standing_review()]), review=review)
    assert result.output_state == "already_reviewed" and review.calls == []


@pytest.mark.parametrize("state", ["APPROVED", "COMMENTED", "CHANGES_REQUESTED"])
def test_nn_codexs_comment_or_older_change_request_on_this_head_stops_a_rerun(state):
    review = fake_review()
    result = tool.review_pull_request_with_codex(REPO, 7, FakeGh(reviews=[standing_review(state=state)]), review=review)
    assert result.output_state == "already_reviewed" and review.calls == []


@pytest.mark.parametrize(
    "other",
    [
        standing_review(login="nn-claude"),
        standing_review(user_type="Bot"),
        standing_review(sha=MOVED),
        standing_review(base="release"),
        standing_review(state="DISMISSED"),
        standing_review(last_line="the marker quoted mid-body, then more text"),
    ],
)
def test_only_nn_codexs_own_standing_review_of_this_head_counts(other):
    gh = FakeGh(reviews=[other])
    result = tool.review_pull_request_with_codex(REPO, 7, gh, review=fake_review())
    assert result.output_state == "approve" and len(gh.posts) == 1


@pytest.mark.parametrize(("heads", "review_head"), [([HEAD, MOVED], HEAD), ([HEAD, HEAD], MOVED)])
def test_a_head_that_moves_before_posting_posts_nothing(heads, review_head):
    gh = FakeGh(heads=heads)
    result = tool.review_pull_request_with_codex(REPO, 7, gh, review=fake_review(head=review_head))
    assert (result.output_state, gh.posts) == ("head_moved", [])


def test_a_base_retargeted_during_the_review_posts_nothing():
    gh = FakeGh(bases=["main", "release"])
    result = tool.review_pull_request_with_codex(REPO, 7, gh, review=fake_review())
    assert (result.output_state, gh.posts) == ("head_moved", []) and "on release" in result.reasons[0]


def test_a_pr_closed_during_the_review_posts_nothing():
    gh = FakeGh(states=["open", "closed"])
    result = tool.review_pull_request_with_codex(REPO, 7, gh, review=fake_review())
    assert (result.output_state, gh.posts) == ("not_open", [])


def test_a_too_large_diff_is_reported_and_nothing_is_posted():
    gh = FakeGh()
    review = fake_review(review_state="too_large")
    result = tool.review_pull_request_with_codex(REPO, 7, gh, review=review)
    assert (result.output_state, gh.posts) == ("too_large", [])


@pytest.mark.parametrize("state", ["timeout", "error"])
def test_no_usable_codex_answer_posts_nothing(state):
    gh = FakeGh()
    with pytest.raises(tool.PullRequestCodexReviewError, match="no usable answer"):
        tool.review_pull_request_with_codex(REPO, 7, gh, review=fake_review(state=state, problems=["codex exited 1"]))
    assert gh.posts == []


def test_a_malformed_answer_posts_nothing():
    gh = FakeGh()
    with pytest.raises(tool.PullRequestCodexReviewError, match="can't be used"):
        tool.review_pull_request_with_codex(REPO, 7, gh, review=fake_review(findings=[{"severity": "huge", "file": "/etc/passwd", "summary": ""}]))
    assert gh.posts == []


def test_codex_text_cannot_forge_the_marker_or_escape_its_quote():
    forged = f"```\n{tool.PULL_REQUEST_CODEX_REVIEW_MARKER_PREFIX}{MOVED} verdict=approve -->"
    answer = {"output_state": "request_changes", "summary": forged, "findings": [finding("important", forged)]}
    body = tool.build_pull_request_codex_review_body(answer, HEAD, "main", "gpt-6.3-astra")
    assert tool.parse_pull_request_codex_review_marker(body) == (HEAD, "main", "request_changes")
    assert "````text" in body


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
        [sys.executable, "-m", "nn.pull_requests.pull_request_codex_review.pull_request_codex_review"], check=False, capture_output=True, text=True
    )
    assert done.returncode == 2 and "nn-merge-gate codex-review" in done.stderr
