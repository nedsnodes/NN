"""pull_request_review_rounds_report, section 8 of the contract."""

from __future__ import annotations

import json
import re
import subprocess

import pytest

from nn.design_to_main.code_review.pull_request_review_rounds_report.pull_request_review_rounds_report import run_pull_request_review_rounds_report_cli
from nn.design_to_main.code_review.tests.code_review_test_helpers__common import assert_bad_argument, run_command

DAY = "2026-12-08"
ONE_DAY = ["--merged-since", DAY, "--merged-until", DAY]
MINI_AGENT_MARKER = f"<!-- pull_request_mini_agent_review sha={'a' * 40} base=main verdict=approve -->"


def review(login: str, commit: str = "c1", body: str = "", state: str = "COMMENTED") -> dict:
    return {"author": {"login": login}, "state": state, "body": body, "commit": {"oid": commit}}


def pull_request(number: int = 1, *, created=f"{DAY}T10:00:00Z", merged=f"{DAY}T13:30:00Z", author: str = "author", commits=(), force_pushes=0, reviews=()):
    return {
        "number": number,
        "headRefName": f"author/task-{number}",
        "createdAt": created,
        "mergedAt": merged,
        "author": {"login": author},
        "commits": {"totalCount": len(commits), "nodes": [{"commit": {"committedDate": date}} for date in commits]},
        "timelineItems": {"totalCount": 40, "filteredCount": force_pushes},
        "reviews": {"totalCount": len(reviews), "nodes": list(reviews)},
    }


class FakeGitHub:
    """Answers a search with the PRs merged on the UTC day its text names, page_size to a page."""

    def __init__(self, *pull_requests: dict, page_size: int = 100) -> None:
        self.pull_requests, self.page_size = pull_requests, page_size
        self.calls: list[list[str]] = []
        self.searches: list[tuple[str, str]] = []  # (repo, day)

    def __call__(self, cmd, **kwargs):
        self.calls.append(cmd)
        search = next(arg for arg in cmd if arg.startswith("q="))
        asked = re.fullmatch(r"q=repo:(\S+/\S+) is:pr is:merged merged:(\d{4}-\d\d-\d\d)", search)
        assert asked, search
        self.searches.append(asked.groups())
        found = [pr for pr in self.pull_requests if pr["mergedAt"][:10] == asked[2]]
        start = int(next((arg.removeprefix("cursor=") for arg in cmd if arg.startswith("cursor=")), 0))
        end = start + self.page_size
        page = {"hasNextPage": end < len(found), "endCursor": str(end) if end < len(found) else None}
        return subprocess.CompletedProcess(
            cmd, 0, json.dumps({"data": {"search": {"issueCount": len(found), "pageInfo": page, "nodes": found[start:end]}}}), ""
        )


@pytest.fixture
def report(capsys):
    def run(github, *argv: str) -> tuple[int, dict]:
        return run_command(run_pull_request_review_rounds_report_cli, list(argv or ONE_DAY), capsys, runner=github)

    return run


def only_row(report, pr: dict) -> dict:
    code, result = report(FakeGitHub(pr))
    assert code == 0 and len(result["rows"]) == 1
    return result["rows"][0]


# Cases, exit codes and the days


def test_found_exits_0_with_the_rows_and_totals(report):
    code, result = report(FakeGitHub(pull_request(5)))
    assert (code, result["output_state"], result["pull_requests"]) == (0, "found", 1)
    assert (result["repo"], result["merged_since"], result["merged_until"]) == ("nedsnodes/NN", DAY, DAY)
    assert [row["number"] for row in result["rows"]] == [5] and "output" not in result and result["totals"]


def test_no_merged_pr_exits_1_without_totals(report):
    code, result = report(FakeGitHub())
    assert (code, result["output_state"], result["pull_requests"]) == (1, "none", 0)
    assert result["rows"] == [] and "totals" not in result


def test_repo_is_searched_and_named(report):
    github = FakeGitHub(pull_request())
    _, result = report(github, *ONE_DAY, "--repo", "someone/else")
    assert result["repo"] == result["rows"][0]["repo"] == "someone/else"
    assert github.searches == [("someone/else", DAY)]


def test_both_days_are_included_to_the_last_second_and_no_others(report):
    merged = ["2026-12-06T23:59:59Z", "2026-12-07T00:00:00Z", "2026-12-08T12:00:00Z", "2026-12-09T23:59:59Z", "2026-12-10T00:00:00Z"]
    github = FakeGitHub(*(pull_request(number, created="2026-12-01T00:00:00Z", merged=at) for number, at in enumerate(merged)))
    code, result = report(github, "--merged-since", "2026-12-07", "--merged-until", "2026-12-09")
    assert code == 0 and [row["number"] for row in result["rows"]] == [1, 2, 3]
    assert [day for _, day in github.searches] == ["2026-12-07", "2026-12-08", "2026-12-09"]


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["--merged-since", DAY],
        ["--merged-until", DAY],
        ["--merged-since", DAY, "--merged-until", "2026-12-07"],
        ["--merged-since", "yesterday", "--merged-until", DAY],
    ],
)
def test_a_missing_reversed_or_invalid_day_is_a_bad_argument(argv, capsys):
    github = FakeGitHub()
    assert_bad_argument(run_pull_request_review_rounds_report_cli, argv, capsys, runner=github)
    assert github.calls == []


def test_all_pages_of_a_day_are_read_and_the_rows_are_sorted_by_number(report):
    github = FakeGitHub(*(pull_request(number) for number in (30, 4, 100, 7, 12)), page_size=2)
    code, result = report(github)
    assert code == 0 and [row["number"] for row in result["rows"]] == [4, 7, 12, 30, 100] and result["pull_requests"] == 5


def test_it_only_reads_github(report):
    github = FakeGitHub(*(pull_request(number) for number in range(1, 4)), page_size=1)
    report(github)
    for call in github.calls:
        assert call[:3] == ["gh", "api", "graphql"] and "mutation" not in " ".join(call)


# --output FILE


def test_output_gets_one_json_object_per_line_and_replaces_the_file(report, tmp_path):
    file = tmp_path / "rows.jsonl"
    file.write_text("an old line\n" * 50)
    github = FakeGitHub(pull_request(2), pull_request(1, reviews=[review("reviewer")]))
    code, result = report(github, *ONE_DAY, "--output", str(file))
    assert code == 0 and result["output"] == str(file) and "rows" not in result and result["totals"]
    assert [json.loads(line) for line in file.read_text().splitlines()] == report(github)[1]["rows"]


def test_output_is_written_empty_when_there_are_no_prs(report, tmp_path):
    file = tmp_path / "rows.jsonl"
    file.write_text("an old line\n")
    assert report(FakeGitHub(), *ONE_DAY, "--output", str(file))[0] == 1
    assert file.read_text() == ""


# The fields of a row


def test_a_row_names_the_pr(report):
    row = only_row(report, pull_request(7))
    assert (row["repo"], row["number"], row["author"], row["branch"]) == ("nedsnodes/NN", 7, "author", "author/task-7")
    assert (row["created_at"], row["merged_at"]) == (f"{DAY}T10:00:00Z", f"{DAY}T13:30:00Z")


@pytest.mark.parametrize(("merged", "hours"), [(f"{DAY}T13:30:00Z", 3.5), (f"{DAY}T10:20:00Z", 0.33), (f"{DAY}T10:40:00Z", 0.67)])
def test_turnaround_is_in_hours_to_2_decimals(report, merged, hours):
    assert only_row(report, pull_request(merged=merged))["turnaround_hours"] == hours


def test_head_updates_are_commits_after_opening_plus_force_pushes(report):
    commits = [f"{DAY}T09:00:00Z", f"{DAY}T09:59:59Z", f"{DAY}T10:00:01Z", f"{DAY}T12:00:00Z"]
    row = only_row(report, pull_request(commits=commits, force_pushes=3))
    assert (row["commits"], row["force_pushes"], row["head_updates"]) == (4, 3, 5)


def test_reviews_leave_out_the_author_and_the_old_merge_account(report):
    reviews = [review("zed", "c1"), review("amy", "c1"), review("zed", "c2"), review("author", "c3"), review("ned-review-merge", "c4")]
    row = only_row(report, pull_request(reviews=reviews))
    assert (row["reviews"], row["reviewed_commits"], row["reviewers"]) == (3, 2, ["amy", "zed"])


def test_mini_agent_reviews_are_counted_by_marker_whoever_posted_them(report):
    bodies = [("nn-review1", f"Fine.\n{MINI_AGENT_MARKER}"), ("author", f"{MINI_AGENT_MARKER}\nMore text."), ("amy", "No marker.")]
    row = only_row(report, pull_request(reviews=[review(login, body=body) for login, body in bodies]))
    assert row["mini_agent_reviews"] == 2 and row["reviews"] == 2


def test_totals_are_worked_out_over_all_prs(report):
    marked = review("amy", "c1", MINI_AGENT_MARKER)
    github = FakeGitHub(
        pull_request(1, merged=f"{DAY}T11:00:00Z"),
        pull_request(2, merged=f"{DAY}T12:00:00Z", force_pushes=1, reviews=[marked, review("amy", "c1")]),
        pull_request(3, merged=f"{DAY}T19:00:00Z", force_pushes=5, reviews=[review("amy", f"c{i}") for i in range(4)]),
    )
    totals = report(github)[1]["totals"]
    assert totals["turnaround_hours"] == {"mean": 4, "median": 2, "max": 9}
    assert totals["head_updates"] == {"mean": 2, "median": 1, "max": 5}
    assert totals["reviews"] == {"mean": 2, "median": 2, "max": 4}
    assert totals["reviewed_commits"] == {"mean": pytest.approx(5 / 3, abs=0.01), "median": 1, "max": 4}
    assert totals["with_mini_agent_review"] == 1
