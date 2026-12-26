"""pull_request_needed_reviews: section 9 of the contract. GitHub and the merge gate's launcher are fakes."""

from __future__ import annotations

import json
import subprocess
import threading
from collections.abc import Callable

import pytest

from nn.design_to_main.code_review.pull_request_needed_reviews.pull_request_needed_reviews import run_pull_request_needed_reviews_cli
from nn.design_to_main.code_review.tests.code_review_test_helpers__common import (
    HEAD,
    NUMBER,
    OTHER_SHA,
    REPO,
    FakeGitHub,
    finding,
    github_review,
    run_command,
)

LAUNCHER = "/usr/local/bin/nn-merge-gate"
COMMANDS = {"review": "claude", "codex-review": "codex", "agy-review": "agy"}
ACCOUNTS = {"claude": ("nn-review1[bot]", "Bot"), "codex": ("nn-codex", "User"), "agy": ("nn-agy", "User")}
MARKERS = {
    "claude": "<!-- pull_request_mini_agent_review sha={} base={} verdict={} -->",
    "codex": "<!-- pull_request_codex_review sha={} base={} verdict={} model=gpt-6.3-astra -->",
    "agy": "<!-- pull_request_agy_review sha={} base={} verdict={} model=gemini-4-neon-high -->",
}
OLD, OLDER = OTHER_SHA, "c" * 40
YES, NO = "approve", "request_changes"
FAILS = "fails"  # exit 2
STILL_GOING = "still going"  # exit 2, because another run of the same review holds the lock
SILENT = "silent"  # says that it approved, but GitHub has no such review


def posted(reviewer: str, verdict: str, sha: str = HEAD, *, base: str = "main", account: str | None = None, state: str | None = None) -> dict:
    """A review on GitHub as reviewer's tool posts it. account is the reviewer whose account it is posted by, if another."""
    refused = "CHANGES_REQUESTED" if reviewer == "claude" else "COMMENTED"
    state = state or ("APPROVED" if verdict == YES else refused)
    review = github_review(*ACCOUNTS[account or reviewer], state, f"Text.\n\n{MARKERS[reviewer].format(sha, base, verdict)}")
    return review | {"html_url": f"https://github.com/{REPO}/pull/{NUMBER}#{reviewer}-{sha[0]}"}


class FakeLauncher:
    """The merge gate's launcher, given as run. Each reviewer does the same in every run, or a list with one thing for each run.

    during(reviewer) runs while the review does.
    """

    def __init__(self, github: FakeGitHub, during: Callable[[str], None] | None = None, **does) -> None:
        self.github, self.during, self.lock = github, during, threading.Lock()
        self.does = {reviewer: list(given) if isinstance(given, list) else given for reviewer, given in does.items()}
        self.ran: list[str] = []

    def __call__(self, argv, **options):
        assert [argv[0], *argv[2:]] == [LAUNCHER, str(NUMBER), "--repo", REPO]
        reviewer = COMMANDS[argv[1]]
        with self.lock:
            self.ran.append(reviewer)
            does = self.does.get(reviewer, YES)
            if isinstance(does, list):
                does = does.pop(0)
        if self.during:
            self.during(reviewer)
        code, result = self.review(reviewer, does)
        out = json.dumps(result)
        is_text = options.get("text") or options.get("encoding") or options.get("universal_newlines")
        return subprocess.CompletedProcess(argv, code, out if is_text else out.encode(), "" if is_text else b"")

    def review(self, reviewer: str, does: str) -> tuple[int, dict]:
        result = {"output_state": does, "repo": REPO, "number": NUMBER, "head_sha": HEAD, "base_ref": "main", "changed": False}
        result |= {"summary": None, "findings": [], "review_url": None, "body": None, "reasons": [], "dry_run": False}
        if does in (YES, NO, SILENT):
            verdict = NO if does == NO else YES
            review = posted(reviewer, verdict)
            if does != SILENT:
                with self.lock:
                    self.github.reviews.append(review)
            found = [finding("important", summary=f"Found by {reviewer}.")] if does == NO else []
            result |= {"output_state": verdict, "changed": True, "summary": f"Summary of {reviewer}.", "findings": found, "review_url": review["html_url"]}
            code = 1 if does == NO else 0
        elif does in (FAILS, STILL_GOING):
            reason = f"{reviewer} gave no usable answer" if does == FAILS else f"A review of PR {NUMBER} by {reviewer} is still going"
            code, result = 2, result | {"output_state": "error", "reasons": [reason]}
        else:
            code, result = 1, result | {"reasons": [f"The PR is {does}"]}
        if reviewer == "claude":  # its tool leaves out what is null or empty, and has no base_ref, body or dry_run
            result = {
                name: value for name, value in result.items() if name == "changed" or (value not in (None, []) and name not in ("base_ref", "body", "dry_run"))
            }
        return code, result


@pytest.fixture
def run(capsys):
    """Runs the command, and returns its exit code, its result and the fake launcher."""

    def run_it(*reviews: dict, argv: tuple[str, ...] = (), during=None, github: FakeGitHub | None = None, **does):
        github = github or FakeGitHub()
        github.reviews = list(reviews)
        launcher = FakeLauncher(github, during, **does)
        code, result = run_command(run_pull_request_needed_reviews_cli, [str(NUMBER), *argv], capsys, build_gh=lambda: github, run=launcher)
        github.assert_only_read()
        return code, result, launcher

    return run_it


# Who must review


WHO_MUST_REVIEW = {
    "first round": ([], ["claude", "codex", "agy"]),
    "first round, partly done": ([posted("claude", YES), posted("codex", NO)], ["agy"]),
    "new commit, nobody had requested changes": ([posted("claude", YES, OLD), posted("codex", YES, OLD), posted("agy", YES, OLD)], ["claude", "codex"]),
    "new commit, only claude had": ([posted("claude", NO, OLD), posted("codex", YES, OLD), posted("agy", YES, OLD)], ["claude", "codex"]),
    "new commit, codex had": ([posted("claude", YES, OLD), posted("codex", NO, OLD), posted("agy", YES, OLD)], ["claude", "codex"]),
    "new commit, agy had": ([posted("claude", YES, OLD), posted("codex", YES, OLD), posted("agy", NO, OLD)], ["claude", "agy"]),
    "new commit, both had": ([posted("claude", YES, OLD), posted("codex", NO, OLD), posted("agy", NO, OLD)], ["claude", "codex", "agy"]),
    "agy requested changes, then approved": ([posted("agy", NO, OLDER), posted("agy", YES, OLD)], ["claude", "codex"]),
    "agy approved, then requested changes": ([posted("agy", YES, OLDER), posted("agy", NO, OLD)], ["claude", "agy"]),
    "new commit, partly done": ([posted("agy", NO, OLD), posted("claude", YES)], ["agy"]),
    "all done": ([posted("claude", YES, OLD), posted("claude", YES), posted("codex", YES)], []),
    "codex repeats its request": ([posted("codex", NO, OLD), posted("claude", YES), posted("codex", NO)], ["agy"]),
    "agy repeats its request": ([posted("agy", NO, OLD), posted("claude", YES), posted("agy", NO)], ["codex"]),
    "a first request on the head": ([posted("codex", YES, OLD), posted("claude", YES), posted("codex", NO)], []),
    "a request, an approval and a new request": (
        [posted("codex", NO, OLDER), posted("codex", YES, OLD), posted("claude", YES), posted("codex", NO)],
        [],
    ),
    "tie-break done": ([posted("codex", NO, OLD), posted("claude", YES), posted("codex", NO), posted("agy", YES)], []),
}


@pytest.mark.parametrize("case", WHO_MUST_REVIEW)
def test_who_must_review(run, case):
    reviews, wanted = WHO_MUST_REVIEW[case]
    code, result, launcher = run(*reviews, argv=("--dry-run",))
    assert (code, result["output_state"], result["changed"], result["dry_run"]) == (0, "planned", False, True)
    assert sorted(result["planned"]) == sorted(wanted) and launcher.ran == []
    assert (result["repo"], result["number"], result["head_sha"]) == (REPO, NUMBER, HEAD)


@pytest.mark.parametrize("pr", [{"opened_by": "nn-{}"}, {"branch": "{}/a-task"}], ids=["opened by", "branch"])
@pytest.mark.parametrize(("author", "other"), [("codex", "agy"), ("agy", "codex")])
def test_codex_and_agy_never_review_their_own_pr(run, pr, author, other):
    def planned(*reviews: dict) -> list[str]:
        github = FakeGitHub(**{name: value.format(author) for name, value in pr.items()})
        return sorted(run(*reviews, github=github, argv=("--dry-run",))[1]["planned"])

    assert planned() == sorted(["claude", other])
    assert planned(posted("claude", YES, OLD), posted(other, YES, OLD)) == sorted(["claude", other])
    assert planned(posted(other, NO, OLD), posted("claude", YES), posted(other, NO)) == []


NOT_STANDING = {
    "dismissed": {"state": "DISMISSED"},
    "against another base": {"base": "other"},
    "by another account": {"account": "agy"},
}


@pytest.mark.parametrize("why", NOT_STANDING)
def test_a_review_that_does_not_stand_does_not_count(run, why):
    not_standing = posted("claude", YES, **NOT_STANDING[why])
    others = [posted("codex", YES), posted("agy", YES)]
    assert run(not_standing, *others, argv=("--dry-run",))[1]["planned"] == ["claude"]
    code, result, _ = run(not_standing, *others, claude=FAILS)
    assert (code, result["output_state"]) == (1, "incomplete")


def test_reviews_on_later_pages_count(run):
    reviews = [posted("claude", YES), posted("codex", YES), posted("agy", YES)]
    assert run(*reviews, github=FakeGitHub(page_size=1), argv=("--dry-run",))[1]["planned"] == []


# How it runs them


def test_the_reviews_run_at_the_same_time_and_one_answer_holds_them_all(run):
    all_started = threading.Barrier(3, timeout=20)
    code, result, launcher = run(during=lambda _: all_started.wait(), codex=NO)
    assert (code, result["output_state"], result["changed"], result["dry_run"]) == (1, NO, True, False)
    assert sorted(launcher.ran) == ["agy", "claude", "codex"]
    reviews = {review["reviewer"]: review for review in result["reviews"]}
    assert len(result["reviews"]) == 3
    for reviewer, verdict in {"claude": YES, "codex": NO, "agy": YES}.items():
        url = posted(reviewer, verdict)["html_url"]
        wanted = {"reviewer": reviewer, "verdict": verdict, "summary": f"Summary of {reviewer}.", "review_url": url}
        assert reviews[reviewer].items() >= wanted.items()
    (found,) = result["findings"]
    assert found.items() >= {**finding("important", summary="Found by codex."), "reviewer": "codex"}.items()


def test_a_review_that_stood_already_is_listed_without_a_summary(run):
    code, result, launcher = run(posted("claude", YES), posted("codex", YES), posted("agy", YES))
    assert (code, result["output_state"], result["changed"], launcher.ran) == (0, YES, False, [])
    assert sorted(review["reviewer"] for review in result["reviews"]) == ["agy", "claude", "codex"]
    assert all(review["summary"] is None and review["verdict"] == YES and review["review_url"] for review in result["reviews"])


@pytest.mark.parametrize("reviewer", ["claude", "codex", "agy"])
def test_a_review_that_fails_is_run_once_more(run, reviewer):
    code, result, launcher = run(**{reviewer: [FAILS, YES]})
    assert (code, result["output_state"], launcher.ran.count(reviewer), len(launcher.ran)) == (0, YES, 2, 4)
    assert not result["couldnt_review"]


@pytest.mark.parametrize(("fails", "other"), [("codex", "agy"), ("agy", "codex")])
def test_the_other_reviewer_replaces_one_that_fails_twice(run, fails, other):
    earlier = [posted("claude", YES, OLD), posted(fails, NO, OLD)]
    code, result, launcher = run(*earlier, **{fails: FAILS})
    assert (code, result["output_state"]) == (0, YES) and sorted(launcher.ran) == sorted(["claude", fails, fails, other])
    (failed,) = result["couldnt_review"]
    assert failed["reviewer"] == fails and any("no usable answer" in reason for reason in failed["reasons"])


def test_when_both_codex_and_agy_fail_the_result_is_incomplete(run):
    for earlier in ([], [posted("claude", YES, OLD), posted("codex", YES, OLD)]):
        code, result, launcher = run(*earlier, codex=FAILS, agy=FAILS)
        assert (code, result["output_state"]) == (1, "incomplete") and result["reasons"] and result["next_step"]
        assert sorted(launcher.ran) == ["agy", "agy", "claude", "codex", "codex"]
        assert sorted(failed["reviewer"] for failed in result["couldnt_review"]) == ["agy", "codex"]


def test_nobody_replaces_claude(run):
    code, result, launcher = run(claude=FAILS)
    assert (code, result["output_state"]) == (1, "incomplete") and sorted(launcher.ran) == ["agy", "claude", "claude", "codex"]


def test_the_author_does_not_replace_a_reviewer_that_fails_twice(run):
    code, result, launcher = run(github=FakeGitHub(branch="codex/a-task"), agy=FAILS)
    assert (code, result["output_state"]) == (1, "incomplete") and sorted(launcher.ran) == ["agy", "agy", "claude"]


def test_a_reviewer_that_has_reviewed_the_head_does_not_replace_the_other(run):
    earlier = [posted("codex", NO, OLD), posted("agy", NO, OLD), posted("agy", YES)]
    _, _, launcher = run(*earlier, codex=FAILS)
    assert sorted(launcher.ran) == ["claude", "codex", "codex"]


@pytest.mark.parametrize("reviewer", ["claude", "codex"])
def test_a_review_that_is_still_going_is_not_run_again_or_replaced(run, reviewer):
    code, result, launcher = run(posted("claude", YES, OLD), posted("codex", YES, OLD), **{reviewer: STILL_GOING})
    assert (code, result["output_state"], result["still_running"]) == (1, "incomplete", [reviewer])
    assert sorted(launcher.ran) == ["claude", "codex"] and not result["couldnt_review"]


# The verdict


@pytest.mark.parametrize("asks", ["claude", "codex", "agy"])
def test_one_request_for_changes_on_the_head_is_open(run, asks):
    code, result, _ = run(**{asks: NO})
    assert (code, result["output_state"]) == (1, NO) and result["next_step"]
    standing = [posted(reviewer, NO if reviewer == asks else YES) for reviewer in ACCOUNTS]
    code, result, launcher = run(*standing)
    assert (code, result["output_state"], launcher.ran) == (1, NO, [])


@pytest.mark.parametrize(("verdict", "code"), [(YES, 0), (NO, 1)])
@pytest.mark.parametrize(("repeats", "other"), [("codex", "agy"), ("agy", "codex")])
def test_the_other_reviewer_decides_when_one_had_repeated_its_request(run, repeats, other, verdict, code):
    reviews = [posted(repeats, NO, OLD), posted("claude", YES), posted(repeats, NO)]
    exit_code, result, launcher = run(*reviews, **{other: verdict})
    assert (exit_code, result["output_state"], launcher.ran) == (code, verdict, [other])


@pytest.mark.parametrize("repeats", ["codex", "agy"])
def test_the_tie_break_does_not_start_in_the_run_that_repeats_the_request(run, repeats):
    code, result, launcher = run(posted(repeats, NO, OLD), **{repeats: NO})
    assert (code, result["output_state"]) == (1, NO) and sorted(launcher.ran) == sorted(["claude", repeats])


@pytest.mark.parametrize(("does", "code", "state"), [(FAILS, 0, YES), (STILL_GOING, 1, "incomplete")])
@pytest.mark.parametrize("reviewer", ["codex", "agy"])
def test_one_approval_of_codex_and_agy_is_enough_if_the_other_failed_but_not_if_it_still_runs(run, reviewer, does, code, state):
    exit_code, result, _ = run(**{reviewer: does})
    assert (exit_code, result["output_state"]) == (code, state)
    assert [failed["reviewer"] for failed in result["couldnt_review"]] == ([reviewer] if does == FAILS else [])
    assert result["still_running"] == ([reviewer] if does == STILL_GOING else [])


def test_an_approval_of_the_other_does_not_close_claudes_request(run):
    code, result, _ = run(posted("claude", NO, OLD), posted("codex", NO, OLD), claude=NO, codex=NO)
    assert (code, result["output_state"]) == (1, NO)


def test_an_approval_that_is_not_on_github_does_not_count(run):
    code, result, _ = run(claude=SILENT)
    assert (code, result["output_state"]) == (1, "incomplete")


@pytest.mark.parametrize("author", ["codex", "agy"])
def test_an_approval_by_the_author_does_not_count(run, author):
    other = {"codex": "agy", "agy": "codex"}[author]
    code, result, _ = run(posted("claude", YES), posted(author, YES), github=FakeGitHub(branch=f"{author}/a-task"), **{other: FAILS})
    assert (code, result["output_state"]) == (1, "incomplete")


@pytest.mark.parametrize(
    ("change", "state"),
    [({"head": "d" * 40}, "incomplete"), ({"base": "other"}, "incomplete"), ({"state": "closed"}, "not_open")],
    ids=["head", "base", "closed"],
)
def test_a_pr_that_changes_during_the_reviews_is_not_approved(run, change, state):
    github = FakeGitHub()

    def change_pr(_):
        for name, value in change.items():
            setattr(github, name, value)

    code, result, _ = run(github=github, during=change_pr)
    assert (code, result["output_state"]) == (1, state)


def test_a_closed_pr_gets_no_review(run):
    code, result, launcher = run(github=FakeGitHub(state="closed"))
    assert (code, result["output_state"], result["changed"], launcher.ran) == (1, "not_open", False, [])


def test_a_diff_that_is_too_large_for_the_reviewers_is_too_large(run):
    code, result, _ = run(claude="too_large", codex="too_large", agy="too_large")
    assert (code, result["output_state"], result["changed"]) == (1, "too_large", False)


def test_when_github_cannot_be_read_the_result_is_an_error(run):
    code, _, launcher = run(github=FakeGitHub(refuse="pulls"))
    assert code == 2 and launcher.ran == []
    github = FakeGitHub()
    code, _, _ = run(github=github, during=lambda _: setattr(github, "refuse", "pulls"))
    assert code == 2
