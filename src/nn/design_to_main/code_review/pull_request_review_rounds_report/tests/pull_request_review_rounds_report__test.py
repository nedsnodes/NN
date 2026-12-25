import json
import subprocess

import pytest

from nn.design_to_main.code_review.pull_request_review_rounds_report.pull_request_review_rounds_report import (
    run_pull_request_review_rounds_report_cli,
    summarize_pull_request_review_rounds,
)


def pr_node(number=1, *, commits=("2026-12-08T09:00:00Z", "2026-12-08T11:00:00Z"), force_pushes=1, reviews=None):
    reviews = (
        reviews
        if reviews is not None
        else [
            {"author": {"login": "ubuntu-claude"}, "state": "CHANGES_REQUESTED", "body": "fix", "commit": {"oid": "c1"}},
            {
                "author": {"login": "mac-claude"},
                "state": "COMMENTED",
                "body": "x <!-- pull_request_mini_agent_review sha=abc verdict=approve -->",
                "commit": {"oid": "c1"},
            },
            {"author": {"login": "ubuntu-claude"}, "state": "APPROVED", "body": "", "commit": {"oid": "c2"}},
            {"author": {"login": "agent-author"}, "state": "COMMENTED", "body": "self", "commit": {"oid": "c2"}},
            {
                "author": {"login": "agent-author"},
                "state": "COMMENTED",
                "body": "<!-- pull_request_mini_agent_review sha=def verdict=approve -->",
                "commit": {"oid": "c2"},
            },
            {"author": {"login": "ned-review-merge"}, "state": "APPROVED", "body": "", "commit": {"oid": "c3"}},
        ]
    )
    return {
        "number": number,
        "headRefName": "tools_manager/x",
        "createdAt": "2026-12-08T10:00:00Z",
        "mergedAt": "2026-12-08T13:30:00Z",
        "author": {"login": "agent-author"},
        "commits": {"totalCount": len(commits), "nodes": [{"commit": {"committedDate": c}} for c in commits]},
        "timelineItems": {"totalCount": 40, "filteredCount": force_pushes},
        "reviews": {"totalCount": len(reviews), "nodes": reviews},
    }


def page(nodes, *, next_cursor=None, count=None):
    search = {
        "issueCount": count if count is not None else len(nodes),
        "pageInfo": {"hasNextPage": bool(next_cursor), "endCursor": next_cursor},
        "nodes": nodes,
    }
    return json.dumps({"data": {"search": search}})


class FakeGh:
    def __init__(self, pages_by_day, *, fail=False):
        self.pages_by_day, self.fail, self.calls = pages_by_day, fail, []

    def __call__(self, cmd, **kwargs):
        self.calls.append(cmd)
        if self.fail:
            return subprocess.CompletedProcess(cmd, 1, "", "API rate limit exceeded")
        q = next(a for a in cmd if a.startswith("q="))
        day = q.rsplit("merged:", 1)[1]
        cursor = next((a[7:] for a in cmd if a.startswith("cursor=")), None)
        return subprocess.CompletedProcess(cmd, 0, self.pages_by_day[day][cursor], "")


def test_summary_counts_rounds_excluding_author_and_merge_account():
    row = summarize_pull_request_review_rounds(pr_node(), "nedsnodes/NN")
    assert row["turnaround_hours"] == 3.5
    assert row["head_updates"] == 2  # one commit after opening plus one force-push
    assert row["reviews"] == 3 and row["reviewed_commits"] == 2
    assert row["reviewers"] == ["mac-claude", "ubuntu-claude"] and row["mini_agent_reviews"] == 2  # the author's own counts too
    assert "truncated" not in row


def test_summary_marks_truncated_counts():
    node = pr_node()
    node["commits"]["totalCount"] = 250
    assert summarize_pull_request_review_rounds(node, "r")["truncated"] is True


def test_report_pages_through_days_and_writes_rows(tmp_path, capsys):
    gh = FakeGh(
        {
            "2026-12-07": {None: page([pr_node(2)], next_cursor="p2"), "p2": page([pr_node(1, reviews=[])])},
            "2026-12-08": {None: page([pr_node(3, force_pushes=0)])},
        }
    )
    out_file = tmp_path / "rows.jsonl"
    code = run_pull_request_review_rounds_report_cli(["--merged-since", "2026-12-07", "--merged-until", "2026-12-08", "--output", str(out_file)], runner=gh)
    out = json.loads(capsys.readouterr().out)
    assert code == 0 and out["output_state"] == "found" and out["pull_requests"] == 3
    rows = [json.loads(line) for line in out_file.read_text().splitlines()]
    assert [r["number"] for r in rows] == [1, 2, 3]
    assert out["totals"]["head_updates"]["median"] == 2 and out["totals"]["with_mini_agent_review"] == 2
    assert len(gh.calls) == 3


def test_no_merged_prs_exits_1(capsys):
    code = run_pull_request_review_rounds_report_cli(
        ["--merged-since", "2026-12-08", "--merged-until", "2026-12-08"], runner=FakeGh({"2026-12-08": {None: page([])}})
    )
    out = json.loads(capsys.readouterr().out)
    assert code == 1 and out["output_state"] == "none" and out["pull_requests"] == 0


def test_rows_go_to_stdout_without_output(capsys):
    code = run_pull_request_review_rounds_report_cli(
        ["--merged-since", "2026-12-08", "--merged-until", "2026-12-08"], runner=FakeGh({"2026-12-08": {None: page([pr_node()])}})
    )
    assert code == 0 and json.loads(capsys.readouterr().out)["rows"][0]["number"] == 1


def test_gh_failure_is_an_error_with_a_retry_hint(capsys):
    code = run_pull_request_review_rounds_report_cli(["--merged-since", "2026-12-08", "--merged-until", "2026-12-08"], runner=FakeGh({}, fail=True))
    out = json.loads(capsys.readouterr().out)
    assert code == 2 and "rate limit" in out["reasons"][0] and "run this again" in out["reasons"][0]


def test_over_search_cap_is_an_error(capsys):
    gh = FakeGh({"2026-12-08": {None: page([pr_node()], count=1001)}})
    code = run_pull_request_review_rounds_report_cli(["--merged-since", "2026-12-08", "--merged-until", "2026-12-08"], runner=gh)
    assert code == 2 and "1,000-result cap" in json.loads(capsys.readouterr().out)["reasons"][0]


def test_unexpected_shape_is_an_error(capsys):
    gh = FakeGh({"2026-12-08": {None: json.dumps({"errors": [{"message": "bad"}]})}})
    code = run_pull_request_review_rounds_report_cli(["--merged-since", "2026-12-08", "--merged-until", "2026-12-08"], runner=gh)
    assert code == 2 and "KeyError" in json.loads(capsys.readouterr().out)["reasons"][0]


def test_unexpected_exception_is_an_error(capsys):
    def boom(cmd, **kwargs):
        raise ZeroDivisionError("x")

    code = run_pull_request_review_rounds_report_cli(["--merged-since", "2026-12-08", "--merged-until", "2026-12-08"], runner=boom)
    assert code == 2 and "unexpected ZeroDivisionError" in json.loads(capsys.readouterr().out)["reasons"][0]


def test_reversed_dates_are_a_usage_error(capsys):
    with pytest.raises(SystemExit) as exc:
        run_pull_request_review_rounds_report_cli(["--merged-since", "2026-12-08", "--merged-until", "2026-12-07"], runner=FakeGh({}))
    assert exc.value.code == 2 and "before --merged-since" in capsys.readouterr().err


@pytest.mark.parametrize("exc", [FileNotFoundError("gh"), subprocess.TimeoutExpired("gh", 120)])
def test_gh_that_cannot_run_is_an_error_with_a_retry_hint(exc, capsys):
    def raises(cmd, **kwargs):
        raise exc

    code = run_pull_request_review_rounds_report_cli(["--merged-since", "2026-12-08", "--merged-until", "2026-12-08"], runner=raises)
    out = json.loads(capsys.readouterr().out)
    assert code == 2 and "could not run" in out["reasons"][0] and "run this again" in out["reasons"][0]


def test_unwritable_output_is_an_error(tmp_path, capsys):
    blocker = tmp_path / "file"
    blocker.write_text("")
    gh = FakeGh({"2026-12-08": {None: page([pr_node()])}})
    argv = ["--merged-since", "2026-12-08", "--merged-until", "2026-12-08", "--output", str(blocker / "rows.jsonl")]
    code = run_pull_request_review_rounds_report_cli(argv, runner=gh)
    out = json.loads(capsys.readouterr().out)
    assert code == 2 and out["output_state"] == "error" and str(blocker) in out["reasons"][0]


@pytest.mark.parametrize("author", [{"login": "agent-author"}, None])
def test_a_review_by_a_deleted_account_counts_but_is_not_named(author, capsys):
    reviews = [
        {"author": None, "state": "COMMENTED", "body": "", "commit": {"oid": "c1"}},
        {"author": {"login": "amy"}, "state": "APPROVED", "body": "", "commit": {"oid": "c2"}},
        {"author": None, "state": "COMMENTED", "body": "", "commit": {"oid": "c3"}},
    ]
    gh = FakeGh({"2026-12-08": {None: page([pr_node(reviews=reviews) | {"author": author}])}})
    code = run_pull_request_review_rounds_report_cli(["--merged-since", "2026-12-08", "--merged-until", "2026-12-08"], runner=gh)
    row = json.loads(capsys.readouterr().out)["rows"][0]
    assert code == 0 and (row["reviews"], row["reviewed_commits"], row["reviewers"]) == (3, 3, ["amy"])
    assert row["author"] == (author and "agent-author")
