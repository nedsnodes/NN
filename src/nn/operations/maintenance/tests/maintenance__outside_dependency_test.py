"""outside_dependency_test: gh and tmux still print what section 8 of maintenance__contract says the maintenance tools read from
them (read-only). The GitHub records are those of nn-gdocs pull request 52, a finished workflow push that no longer changes."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from datetime import datetime
from typing import Any

import pytest

from nn.test_systems.outside_dependency_tests.outside_dependency_test__common import OutsideDependencyFailed, OutsideDependencyNoAnswer

REPO, NUMBER, BRANCH = "nedsnodes/nn-gdocs", 52, "code-review-manager/ci"
BEFORE, AFTER = "7f9c9876ead833f199e208805b4b0357d69a629f", "a717baf573a5c4ce631ef6c17282b7a1275e4fb2"
PR_FIELDS = "number,title,url,isDraft,headRefOid,author,commits,reviews"
SHA = re.compile(r"[0-9a-f]{40}")
UNREACHABLE = re.compile(
    r"HTTP (429|5\d\d)|rate limit|error connecting to|dial tcp|lookup .* on |timeout|timed out|connection (reset|refused)|no such host|\bEOF\b|TLS handshake",
    re.IGNORECASE,
)


def _require(condition: object, expected: str) -> None:
    if not condition:
        raise OutsideDependencyFailed(f"not as section 8 of maintenance__contract says: expected {expected}")


def _run_gh(*arguments: str) -> Any:
    what = f"gh {' '.join(arguments)}"
    try:
        done = subprocess.run(["gh", *arguments], capture_output=True, text=True, timeout=60, check=False)
    except OSError as error:
        raise OutsideDependencyFailed(f"gh doesn't run: {type(error).__name__}: {error}") from error
    except subprocess.TimeoutExpired as error:
        raise OutsideDependencyNoAnswer(f"{what} didn't finish in 60 seconds") from error
    if done.returncode:
        reason = f"{what} exited {done.returncode}: {done.stderr.strip()[:300]}"
        raise (OutsideDependencyNoAnswer if UNREACHABLE.search(done.stderr) else OutsideDependencyFailed)(reason)
    try:
        return json.loads(done.stdout)
    except json.JSONDecodeError as error:
        raise OutsideDependencyFailed(f"{what} printed no JSON: {done.stdout[:200]!r}") from error


def _read_pages(path: str) -> list[dict[str, Any]]:
    pages = _run_gh("api", "--paginate", "--slurp", path)
    _require(isinstance(pages, list) and pages and all(isinstance(page, list) for page in pages), f"{path} to be a list of pages, each a list")
    return [item for page in pages for item in page]


def _is_time(text: object) -> bool:
    try:
        return datetime.fromisoformat(str(text)).tzinfo is not None
    except ValueError:
        return False


def _is_SHA(value: object) -> bool:
    return isinstance(value, str) and SHA.fullmatch(value) is not None


def _has_login(user: object) -> bool:
    return isinstance(user, dict) and isinstance(user.get("login"), str)


def _check_pull_request(pr: dict[str, Any]) -> None:
    at = f"in pull request {pr.get('url')}: "
    _require(isinstance(pr.get("number"), int) and isinstance(pr.get("title"), str) and isinstance(pr.get("url"), str), at + "number, title and url")
    _require(
        isinstance(pr.get("isDraft"), bool) and _is_SHA(pr.get("headRefOid")) and _has_login(pr.get("author")), at + "isDraft, headRefOid and author.login"
    )
    times = [commit.get("committedDate") for commit in pr["commits"]]
    _require(all(map(_is_time, times)), at + "a committedDate with a time zone on every commit")
    if 0 < len(times) < 100:  # gh lists at most 100
        _require(pr["commits"][-1].get("oid") == pr["headRefOid"], at + "commits oldest first, so that the last is the head")
    _require(
        all(_has_login(review.get("author")) and "oid" in (review.get("commit") or {}) for review in pr["reviews"]),
        at + "author.login and commit.oid on every review",
    )


def test_gh_pr_fields_of_a_finished_pull_request() -> None:
    pr = _run_gh("pr", "view", str(NUMBER), "--repo", REPO, "--json", PR_FIELDS)
    _require(pr.get("commits") and pr.get("reviews"), "its commits and reviews")
    _check_pull_request(pr)


@pytest.mark.parametrize("repo", ["nedsnodes/NN", REPO])
def test_gh_pr_list(repo: str) -> None:
    open_prs = _run_gh("pr", "list", "--repo", repo, "--state", "open", "--limit", "45", "--json", PR_FIELDS)
    _require(isinstance(open_prs, list), "gh pr list to print a list")
    some_prs = _run_gh("pr", "list", "--repo", repo, "--state", "all", "--limit", "5", "--json", PR_FIELDS)  # in case none is open
    _require(some_prs, f"{repo} to have pull requests")
    for pr in [*open_prs, *some_prs]:
        _check_pull_request(pr)


def test_gh_repositories() -> None:
    names = [repo.get("full_name") for repo in _read_pages("orgs/nedsnodes/repos")]
    _require({"nedsnodes/NN", REPO} <= set(names), "the organization's repositories, each with full_name")


def test_gh_activity() -> None:
    _read_pages(f"repos/{REPO}/activity?actor=nn-tools%5Bbot%5D&time_period=week")  # may be empty
    activity = _read_pages(f"repos/{REPO}/activity?actor=nn-tools%5Bbot%5D")  # of all time
    pushes = [(item.get("activity_type"), item.get("before"), item.get("after")) for item in activity]
    _require(("push", BEFORE, AFTER) in pushes, "nn-tools' push of 2026-12-10, with activity_type push")
    for item in activity:
        _require(
            isinstance(item.get("id"), int) and isinstance(item.get("activity_type"), str) and isinstance(item.get("ref"), str), "id, activity_type and ref"
        )
        _require(_is_SHA(item.get("before")) and _is_SHA(item.get("after")) and _is_time(item.get("timestamp")), "before, after and timestamp")


def test_gh_commit_and_tree() -> None:
    commit = _run_gh("api", f"repos/{REPO}/git/commits/{AFTER}")
    _require([parent.get("sha") for parent in commit.get("parents", [])] == [BEFORE], "parents, each with sha")
    _require(_is_SHA(commit.get("tree", {}).get("sha")), "tree.sha")
    tree = _run_gh("api", f"repos/{REPO}/git/trees/{commit['tree']['sha']}?recursive=1")
    _require(tree.get("truncated") is False, "truncated to be false")
    entries = {entry.get("path"): entry for entry in tree.get("tree", [])}
    workflow = entries.get(".github/workflows/ci.yml", {})
    _require(workflow.get("type") == "blob" and _is_SHA(workflow.get("sha")), "tree to list each file with path, sha and type blob")


def test_gh_pull_requests_of_a_commit() -> None:
    pulls = _run_gh("api", f"repos/{REPO}/commits/{AFTER}/pulls")
    _require(isinstance(pulls, list) and [pull.get("number") for pull in pulls] == [NUMBER], "the commit's one pull request, with number")
    (pull,) = pulls
    _require(_has_login(pull.get("user")), "user.login")
    _require(
        (pull["head"]["ref"], pull["head"]["repo"]["full_name"], pull["base"]["ref"]) == (BRANCH, REPO, "main"), "head.ref, head.repo.full_name and base.ref"
    )


def test_gh_reviews_and_their_dismissals() -> None:
    reviews = _read_pages(f"repos/{REPO}/pulls/{NUMBER}/reviews")
    for review in reviews:
        _require(
            isinstance(review.get("id"), int) and _has_login(review.get("user")) and _is_time(review.get("submitted_at")), "id, user.login and submitted_at"
        )
    of_before = {review["user"]["login"]: review for review in reviews if review.get("commit_id") == BEFORE}
    _require({"nn-review1[bot]", "nn-agy"} <= set(of_before), "commit_id, and both reviews of the previous head")
    gate, family = of_before["nn-review1[bot]"], of_before["nn-agy"]
    _require((gate["user"].get("type"), gate.get("state")) == ("Bot", "DISMISSED"), "nn-review1[bot] to have type Bot and state DISMISSED")
    marker = f"<!-- pull_request_mini_agent_review sha={BEFORE} base=main verdict=approve -->"
    _require(str(gate.get("body")).strip().splitlines()[-1:] == [marker], "the approval marker as the last line of nn-review1's review")
    _require(family.get("author_association") in ("OWNER", "MEMBER", "COLLABORATOR"), "nn-agy's author_association to be OWNER, MEMBER or COLLABORATOR")
    timeline = _read_pages(f"repos/{REPO}/issues/{NUMBER}/timeline")
    _require(all("event" in item for item in timeline), "event on every item of the timeline")
    dismissed = {d.get("review_id"): d.get("state") for d in (item.get("dismissed_review", {}) for item in timeline if item["event"] == "review_dismissed")}
    _require(dismissed == {gate["id"]: "approved", family["id"]: "approved"}, "dismissed_review with review_id, and state approved for an approval")


def _run_tmux(*arguments: str, **environment: str) -> subprocess.CompletedProcess[str]:
    env = {name: value for name, value in os.environ.items() if name != "TMUX"} | environment
    try:
        return subprocess.run(["tmux", *arguments], capture_output=True, text=True, timeout=15, check=False, env=env)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise OutsideDependencyFailed(f"tmux doesn't run: {type(error).__name__}: {error}") from error


def test_tmux_says_whether_a_session_exists() -> None:
    absent = _run_tmux("has-session", "-t", "=nn-no-such-session")
    known = ("can't find session", "no server running", "No such file or directory")
    _require(absent.returncode == 1 and any(words in absent.stderr for words in known), f"exit 1 and one of {known}, but got {absent.stderr!r}")
    with tempfile.TemporaryDirectory(dir="/tmp") as folder:  # short, because tmux limits the length of its socket's path
        never_run = _run_tmux("has-session", "-t", "=nn-no-such-session", TMUX_TMPDIR=folder)
    form = r"error connecting to .+ \(No such file or directory\)"
    _require(never_run.returncode == 1 and re.search(form, never_run.stderr), f"exit 1 and {form!r} when no server has run, but got {never_run.stderr!r}")
    sessions = _run_tmux("list-sessions", "-F", "#{session_name}")
    if sessions.returncode:  # no session to ask about
        _require(any(words in sessions.stderr for words in known), f"one of {known}, but got {sessions.stderr!r}")
        return
    name = sessions.stdout.splitlines()[0]
    _require(_run_tmux("has-session", "-t", f"={name}").returncode == 0, "exit 0 for a session that exists")
