"""outside_dependency_test: gh and tmux still print what section 8 of maintenance__contract says the maintenance tools read from
them (read-only). The GitHub records are those of nn-gdocs pull request 52, which is merged and no longer changes."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from datetime import datetime
from typing import Any

from nn.test_systems.outside_dependency_tests.outside_dependency_test__common import OutsideDependencyFailed, OutsideDependencyStepMalfunctioned

REPO, NUMBER, COMMIT = "nedsnodes/nn-gdocs", 52, "a717baf573a5c4ce631ef6c17282b7a1275e4fb2"
PR_FIELDS = "number,title,url,isDraft,headRefName,headRefOid,author,reviews"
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
        raise OutsideDependencyStepMalfunctioned(f"{what} didn't finish in 60 seconds") from error
    if done.returncode:
        reason = f"{what} exited {done.returncode}: {done.stderr.strip()[:300]}"
        raise (OutsideDependencyStepMalfunctioned if UNREACHABLE.search(done.stderr) else OutsideDependencyFailed)(reason)
    try:
        return json.loads(done.stdout)
    except json.JSONDecodeError as error:
        raise OutsideDependencyFailed(f"{what} printed no JSON: {done.stdout[:200]!r}") from error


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
    _require(isinstance(pr.get("headRefName"), str) and pr["headRefName"], at + "headRefName, the branch")
    _require(
        all(_has_login(review.get("author")) and "oid" in (review.get("commit") or {}) for review in pr["reviews"]),
        at + "author.login and commit.oid on every review",
    )


def test_gh_pr_fields_of_a_finished_pull_request() -> None:
    pr = _run_gh("pr", "view", str(NUMBER), "--repo", REPO, "--json", PR_FIELDS)
    _require(pr.get("reviews"), "its reviews")
    _check_pull_request(pr)


def test_gh_pr_list() -> None:
    repo = "nedsnodes/NN"
    open_prs = _run_gh("pr", "list", "--repo", repo, "--state", "open", "--limit", "100", "--json", PR_FIELDS)
    _require(isinstance(open_prs, list), "gh pr list to print a list")
    some_prs = _run_gh("pr", "list", "--repo", repo, "--state", "all", "--limit", "5", "--json", PR_FIELDS)  # in case none is open
    _require(some_prs, f"{repo} to have pull requests")
    for pr in [*open_prs, *some_prs]:
        _check_pull_request(pr)


def test_gh_date_of_a_commit() -> None:
    commit = _run_gh("api", f"repos/{REPO}/commits/{COMMIT}")
    _require(_is_time(commit.get("commit", {}).get("committer", {}).get("date")), "commit.committer.date with a time zone")


def test_gh_pull_requests_of_a_commit() -> None:
    pulls = _run_gh("api", f"repos/{REPO}/commits/{COMMIT}/pulls")
    _require(isinstance(pulls, list) and len(pulls) == 1, "a list of the commit's one pull request")
    _require(_is_time(pulls[0].get("merged_at")), "merged_at, a time, on a merged pull request")
    _require(pulls[0].get("base", {}).get("ref") == "main", "base.ref")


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
