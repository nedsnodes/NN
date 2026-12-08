import json
import subprocess
import sys

import pytest

from nn.pull_requests.pull_request_merge import pull_request_merge as node
from nn.pull_requests.pull_request_merge.pull_request_merge import (
    GhError,
    find_merge_blockers,
    merge_pull_request,
)

REPO = "nedsnodes/NN"
HEAD = "a" * 40


def pr(state="open", draft=False, author="mac-claude", head_repo=REPO):
    return {
        "state": state,
        "draft": draft,
        "user": {"login": author},
        "head": {"sha": HEAD, "ref": "claude/topic", "repo": None if head_repo is None else {"full_name": head_repo}},
    }


def review(login, state, commit=HEAD, at="2026-12-08T10:00:00Z", association="COLLABORATOR"):
    return {"user": {"login": login}, "state": state, "commit_id": commit, "submitted_at": at, "author_association": association}


def check(name="lint-and-test", status="completed", conclusion="success"):
    return {"name": name, "status": status, "conclusion": conclusion}


def test_approved_by_another_account_with_green_checks_is_ready():
    assert find_merge_blockers(pr(), [review("ubuntu-claude", "APPROVED")], [check()]) == []


@pytest.mark.parametrize(
    "the_pr, reviews, checks, expected",
    [
        (pr(state="closed"), [review("ubuntu-claude", "APPROVED")], [check()], "PR is closed, not open"),
        (pr(draft=True), [review("ubuntu-claude", "APPROVED")], [check()], "PR is a draft"),
        (pr(), [], [check()], "no approval from an account other than the author (mac-claude)"),
        (pr(), [review("mac-claude", "APPROVED")], [check()], "no approval from an account other than the author"),
        (pr(), [review("ubuntu-claude", "APPROVED", commit="b" * 40)], [check()], "is for an older commit"),
        (pr(), [review("ubuntu-claude", "APPROVED")], [], "no status checks ran"),
        (pr(), [review("ubuntu-claude", "APPROVED")], [check(status="in_progress", conclusion=None)], "is still in_progress"),
        (pr(), [review("ubuntu-claude", "APPROVED")], [check(conclusion="failure")], "concluded failure"),
        (
            pr(),
            [review("ubuntu-claude", "APPROVED"), review("mac-codex", "CHANGES_REQUESTED")],
            [check()],
            "mac-codex requested changes",
        ),
    ],
)
def test_each_reason_to_wait_is_reported(the_pr, reviews, checks, expected):
    blockers = find_merge_blockers(the_pr, reviews, checks)
    assert any(expected in b for b in blockers), blockers


def test_a_later_approval_replaces_an_earlier_change_request():
    reviews = [
        review("ubuntu-claude", "CHANGES_REQUESTED", at="2026-12-08T09:00:00Z"),
        review("ubuntu-claude", "APPROVED", at="2026-12-08T10:00:00Z"),
    ]
    assert find_merge_blockers(pr(), reviews, [check()]) == []


def test_comment_only_reviews_neither_approve_nor_block():
    reviews = [review("ubuntu-claude", "APPROVED"), review("ubuntu-claude", "COMMENTED", at="2026-12-08T11:00:00Z")]
    assert find_merge_blockers(pr(), reviews, [check()]) == []


def test_repo_without_ci_can_skip_the_checks_requirement():
    assert find_merge_blockers(pr(), [review("ubuntu-claude", "APPROVED")], [], checks_required=False) == []


class FakeGh:
    def __init__(self, the_pr, reviews, checks, fail_on=None):
        self.responses = {
            f"repos/{REPO}/pulls/7": the_pr,
            f"repos/{REPO}/pulls/7/reviews": [reviews],
            f"repos/{REPO}/commits/{HEAD}/check-runs": {"check_runs": checks},
            f"repos/{REPO}/pulls/7/merge": {"sha": "c" * 40, "merged": True},
            f"repos/{REPO}/git/refs/heads/claude/topic": {},
        }
        self.calls = []
        self.fail_on = fail_on

    def __call__(self, args, env):
        path = next(a for a in args if a.startswith("repos/"))
        self.calls.append((args, env.get("GH_TOKEN")))
        if self.fail_on and self.fail_on in path:
            raise GhError(f"gh api {path} failed: HTTP 405")
        return json.dumps(self.responses[path])


def test_ready_pr_is_squash_merged_with_the_head_pinned_and_its_branch_deleted():
    gh = FakeGh(pr(), [review("ubuntu-claude", "APPROVED")], [check()])
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.output_state == "merged"
    assert result.merged_sha == "c" * 40
    assert result.branch_deleted
    merge_call = next(args for args, _ in gh.calls if "PUT" in args)
    assert "merge_method=squash" in merge_call and f"sha={HEAD}" in merge_call
    assert all(token == "merge-token" for _, token in gh.calls)


def test_blocked_pr_is_not_merged():
    gh = FakeGh(pr(), [], [check()])
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.output_state == "blocked"
    assert not any("PUT" in args for args, _ in gh.calls)


def test_branch_from_a_fork_is_not_deleted():
    gh = FakeGh(pr(head_repo="someone/NN"), [review("ubuntu-claude", "APPROVED")], [check()])
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.output_state == "merged"
    assert not result.branch_deleted
    assert not any("DELETE" in args for args, _ in gh.calls)


def test_merge_refused_by_github_is_an_error():
    gh = FakeGh(pr(), [review("ubuntu-claude", "APPROVED")], [check()], fail_on="/merge")
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.output_state == "error"
    assert "HTTP 405" in result.reasons[0]


def test_failed_branch_delete_keeps_the_merge_and_says_so():
    gh = FakeGh(pr(), [review("ubuntu-claude", "APPROVED")], [check()], fail_on="git/refs")
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.output_state == "merged"
    assert not result.branch_deleted
    assert "wasn't deleted" in result.reasons[0]


def test_cli_rejects_a_missing_or_empty_token_file(tmp_path, capsys):
    assert node.run_pull_request_merge_cli([REPO, "7", "--token-file", str(tmp_path / "none")]) == 2
    assert "can't read token file" in capsys.readouterr().out
    empty = tmp_path / "empty.token"
    empty.write_text("\n", encoding="utf-8")
    assert node.run_pull_request_merge_cli([REPO, "7", "--token-file", str(empty)]) == 2
    assert "is empty" in capsys.readouterr().out


def test_cli_exit_codes_follow_the_output_state(tmp_path, monkeypatch, capsys):
    token = tmp_path / "merge.token"
    token.write_text("merge-token\n", encoding="utf-8")
    monkeypatch.setattr(node, "run_gh", FakeGh(pr(), [], [check()]))
    assert node.run_pull_request_merge_cli([REPO, "7", "--token-file", str(token)]) == 1
    assert json.loads(capsys.readouterr().out)["output_state"] == "blocked"


def test_an_outsiders_approval_does_not_count():
    blockers = find_merge_blockers(pr(), [review("passerby", "APPROVED", association="NONE")], [check()])
    assert any("no approval from an account other than the author" in b for b in blockers)


def test_pr_from_a_deleted_fork_merges_without_deleting_a_branch():
    gh = FakeGh(pr(head_repo=None), [review("ubuntu-claude", "APPROVED")], [check()])
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.output_state == "merged"
    assert not result.branch_deleted


def test_running_inner_module_directly_refuses_with_exit_2_and_points_to_package():
    direct = subprocess.run(
        [sys.executable, "-m", "nn.pull_requests.pull_request_merge.pull_request_merge"],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert direct.returncode == 2
    assert direct.stdout == ""
    assert direct.stderr == "Run the package instead: uv run python -m nn.pull_requests.pull_request_merge\n"

    pkg = subprocess.run(
        [sys.executable, "-m", "nn.pull_requests.pull_request_merge", "--help"],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert pkg.returncode == 0
    assert "uv run python -m nn.pull_requests.pull_request_merge" in pkg.stdout
