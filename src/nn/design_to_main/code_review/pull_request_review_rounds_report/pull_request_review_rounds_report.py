"""Report, for each PR merged in a date range, its turnaround, head updates and reviews: how many rounds review took.

Usage:
    uv run python -m nn.design_to_main.code_review.pull_request_review_rounds_report --merged-since YYYY-MM-DD --merged-until YYYY-MM-DD
        [--repo OWNER/REPO] [--output FILE.jsonl]

Read-only: it only queries GitHub (gh api graphql, as the caller's account). One JSON line per merged PR goes to
--output (atomically replaced), and stdout is one JSON object with totals and medians. The per-PR fields:
  turnaround_hours   PR opened to merged.
  head_updates       commits dated after the PR opened, plus force-pushes: each is a revision of the PR, usually
                     a review round. This is the measure that compares across repos, because review in
                     nedsnodes/nedsnodes mostly happened off GitHub and its fixes were force-pushed.
  reviewed_commits   distinct head commits that got a GitHub review from an account other than the author and the
                     merge account: review rounds as GitHub saw them.
  reviewers          those accounts; mini_agent_reviews counts pull_request_mini_agent_review's reviews.

Exit 0 if at least one merged PR was found, 1 if none, 2 on error.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import tempfile
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import NoReturn

PULL_REQUEST_REVIEW_ROUNDS_REPORT_TOOL_NAME = "pull_request_review_rounds_report"
PULL_REQUEST_REVIEW_ROUNDS_REPORT_COMMAND = "uv run python -m nn.design_to_main.code_review.pull_request_review_rounds_report"
PULL_REQUEST_REVIEW_ROUNDS_REPORT_EXIT_CODES = {"found": 0, "none": 1, "error": 2}
PULL_REQUEST_REVIEW_ROUNDS_REPORT_MERGE_ACCOUNT = "ned-review-merge"
PULL_REQUEST_REVIEW_ROUNDS_REPORT_MARKER = "<!-- pull_request_mini_agent_review sha="
# GitHub search returns at most 1,000 results per query, so each query covers one day.
PULL_REQUEST_REVIEW_ROUNDS_REPORT_QUERY = """
query($q: String!, $cursor: String) {
  search(query: $q, type: ISSUE, first: 50, after: $cursor) {
    issueCount
    pageInfo { hasNextPage endCursor }
    nodes { ... on PullRequest {
      number headRefName createdAt mergedAt author { login }
      commits(first: 100) { totalCount nodes { commit { committedDate } } }
      timelineItems(first: 1, itemTypes: [HEAD_REF_FORCE_PUSHED_EVENT]) { filteredCount }
      reviews(first: 100) { totalCount nodes { author { login } state body commit { oid } } }
    } }
  }
}
"""

Runner = Callable[..., subprocess.CompletedProcess]


class PullRequestReviewRoundsReportError(RuntimeError):
    """A GitHub query failed or returned something unexpected; the message says which and what to do."""


def parse_github_time(value: str) -> datetime:
    return datetime.fromisoformat(value)


def summarize_pull_request_review_rounds(pr: dict, repo: str) -> dict:
    """One report row from a GraphQL PullRequest node."""
    author = (pr.get("author") or {}).get("login")
    opened, merged = parse_github_time(pr["createdAt"]), parse_github_time(pr["mergedAt"])
    commits = pr["commits"]
    late_commits = sum(parse_github_time(n["commit"]["committedDate"]) > opened for n in commits["nodes"])
    # GitHub gives a null author once the account is deleted. Such a review counts, though nobody can say who wrote it.
    reviewed = [((r.get("author") or {}).get("login"), r) for r in pr["reviews"]["nodes"]]
    reviewed = [(login, r) for login, r in reviewed if login is None or login not in (author, PULL_REQUEST_REVIEW_ROUNDS_REPORT_MERGE_ACCOUNT)]
    reviews = [r for _, r in reviewed]
    row = {
        "repo": repo,
        "number": pr["number"],
        "author": author,
        "branch": pr["headRefName"],
        "created_at": pr["createdAt"],
        "merged_at": pr["mergedAt"],
        "turnaround_hours": round((merged - opened).total_seconds() / 3600, 2),
        "commits": commits["totalCount"],
        # filteredCount, not totalCount: totalCount counts every timeline item, ignoring itemTypes.
        "force_pushes": pr["timelineItems"]["filteredCount"],
        "head_updates": late_commits + pr["timelineItems"]["filteredCount"],
        "reviews": len(reviews),
        "reviewed_commits": len({(r.get("commit") or {}).get("oid") for r in reviews} - {None}),
        "reviewers": sorted({login for login, _ in reviewed if login}),
        # The mini-agent posts as the caller's account, often the PR's author, so count it over every review.
        "mini_agent_reviews": sum(PULL_REQUEST_REVIEW_ROUNDS_REPORT_MARKER in (r.get("body") or "") for r in pr["reviews"]["nodes"]),
    }
    if commits["totalCount"] > len(commits["nodes"]) or pr["reviews"]["totalCount"] > len(pr["reviews"]["nodes"]):
        row["truncated"] = True  # over 100 commits or reviews: counts are lower bounds
    return row


def fetch_pull_requests_merged_on(repo: str, day: date, runner: Runner) -> list[dict]:
    """Every PR in repo merged on day (UTC), following pagination."""
    query = f"repo:{repo} is:pr is:merged merged:{day.isoformat()}"
    nodes, cursor = [], None
    while True:
        cmd = ["gh", "api", "graphql", "-f", f"query={PULL_REQUEST_REVIEW_ROUNDS_REPORT_QUERY}", "-f", f"q={query}"]
        if cursor:
            cmd += ["-f", f"cursor={cursor}"]
        try:
            proc = runner(cmd, capture_output=True, text=True, check=False, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise PullRequestReviewRoundsReportError(f"gh api graphql for {day} could not run: {exc}; run this again") from exc
        if proc.returncode != 0:
            raise PullRequestReviewRoundsReportError(
                f"gh api graphql for {day} exited {proc.returncode}: {proc.stderr.strip()[:300]}; if it is a rate limit, wait an hour and run this again"
            )
        search = json.loads(proc.stdout)["data"]["search"]
        if search["issueCount"] > 1000:
            raise PullRequestReviewRoundsReportError(f"{search['issueCount']} PRs merged on {day} is over GitHub search's 1,000-result cap")
        nodes += [n for n in search["nodes"] if n]
        if not search["pageInfo"]["hasNextPage"]:
            return nodes
        cursor = search["pageInfo"]["endCursor"]


def build_pull_request_review_rounds_totals(rows: list[dict]) -> dict:
    def stats(key: str) -> dict:
        values = [r[key] for r in rows]
        return {"mean": round(statistics.fmean(values), 2), "median": statistics.median(values), "max": max(values)}

    return {key: stats(key) for key in ("turnaround_hours", "head_updates", "reviewed_commits", "reviews")} | {
        "with_mini_agent_review": sum(r["mini_agent_reviews"] > 0 for r in rows),
        "truncated": sum(bool(r.get("truncated")) for r in rows),
    }


def write_pull_request_review_rounds_rows(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=f".{path.name}.", delete=False, encoding="utf-8") as tf:
        tf.write("".join(json.dumps(r) + "\n" for r in rows))
    os.replace(tf.name, path)


class PullRequestReviewRoundsReportArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, f"{PULL_REQUEST_REVIEW_ROUNDS_REPORT_TOOL_NAME}: error: {message}\n")


def run_pull_request_review_rounds_report_cli(argv: list[str] | None = None, *, runner: Runner = subprocess.run) -> int:
    parser = PullRequestReviewRoundsReportArgumentParser(
        prog=PULL_REQUEST_REVIEW_ROUNDS_REPORT_COMMAND,
        description="Exit 0 if at least one merged PR was found, 1 if none, 2 on error. "
        "Reports each merged PR's turnaround, head updates and reviews, to measure review rounds per PR. Read-only.",
        allow_abbrev=False,
    )
    parser.add_argument("--repo", default="nedsnodes/NN", help="owner/repo (default nedsnodes/NN)")
    parser.add_argument("--merged-since", type=date.fromisoformat, required=True, help="first merge day, YYYY-MM-DD (UTC)")
    parser.add_argument("--merged-until", type=date.fromisoformat, required=True, help="last merge day, YYYY-MM-DD (UTC), inclusive")
    parser.add_argument("--output", type=Path, help="write one JSON line per PR here (replaced atomically)")
    args = parser.parse_args(argv)
    if args.merged_until < args.merged_since:
        parser.error("--merged-until is before --merged-since")
    result: dict = {"output_state": "error", "repo": args.repo, "merged_since": str(args.merged_since), "merged_until": str(args.merged_until)}
    try:
        rows, day = [], args.merged_since
        while day <= args.merged_until:
            print(f"{PULL_REQUEST_REVIEW_ROUNDS_REPORT_TOOL_NAME}: {day}", file=sys.stderr)
            rows += [summarize_pull_request_review_rounds(pr, args.repo) for pr in fetch_pull_requests_merged_on(args.repo, day, runner)]
            day += timedelta(days=1)
        rows.sort(key=lambda r: r["number"])
        result["pull_requests"] = len(rows)
        if args.output:
            write_pull_request_review_rounds_rows(args.output, rows)
            result["output"] = str(args.output)
        elif rows:
            result["rows"] = rows
        result["output_state"] = "found" if rows else "none"
        if rows:
            result["totals"] = build_pull_request_review_rounds_totals(rows)
    except (PullRequestReviewRoundsReportError, OSError, json.JSONDecodeError, KeyError, TypeError) as exc:
        result["reasons"] = [f"{type(exc).__name__}: {exc}" if not isinstance(exc, PullRequestReviewRoundsReportError) else str(exc)]
    except Exception as exc:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        result["reasons"] = [f"unexpected {type(exc).__name__}: {exc}"]
    if result["output_state"] == "error":
        print(f"{PULL_REQUEST_REVIEW_ROUNDS_REPORT_TOOL_NAME}: error: {' '.join(result['reasons'][0].split())}", file=sys.stderr)
    print(json.dumps(result, indent=2))
    return PULL_REQUEST_REVIEW_ROUNDS_REPORT_EXIT_CODES[result["output_state"]]


if __name__ == "__main__":
    print(f"{PULL_REQUEST_REVIEW_ROUNDS_REPORT_TOOL_NAME}: run it as: {PULL_REQUEST_REVIEW_ROUNDS_REPORT_COMMAND}", file=sys.stderr)
    sys.exit(2)
