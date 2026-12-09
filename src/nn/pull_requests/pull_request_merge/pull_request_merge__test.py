import json
import subprocess
import sys

import pytest

from nn.pull_requests.pull_request_merge import pull_request_merge as node
from nn.pull_requests.pull_request_merge.pull_request_merge import (
    GhError,
    GhTimeoutError,
    find_merge_blockers,
    merge_pull_request,
)

REPO = "nedsnodes/NN"
HEAD = "a" * 40


def pr(state="open", draft=False, author="mac-claude", head_repo=REPO):
    return {
        "state": state,
        "changed_files": 1,
        "draft": draft,
        "base": {"ref": "main", "sha": "b" * 40},
        "user": {"login": author},
        "head": {"sha": HEAD, "ref": "claude/topic", "repo": None if head_repo is None else {"full_name": head_repo}},
    }


def review(login, state, commit=HEAD, at="2026-12-08T10:00:00Z", association="COLLABORATOR"):
    return {"user": {"login": login}, "state": state, "commit_id": commit, "submitted_at": at, "author_association": association}


def check(name="lint-and-test", status="completed", conclusion="success"):
    return {"name": name, "status": status, "conclusion": conclusion}


def test_approved_by_another_account_with_green_checks_is_ready():
    assert find_merge_blockers(pr(), [review("mac-codex", "APPROVED")], [check()]) == []


@pytest.mark.parametrize(
    "the_pr, reviews, checks, expected",
    [
        (pr(state="closed"), [review("mac-codex", "APPROVED")], [check()], "PR is closed, not open"),
        (pr(draft=True), [review("mac-codex", "APPROVED")], [check()], "PR is a draft"),
        (pr(), [], [check()], "no approval from an account other than the author (mac-claude)"),
        (pr(), [review("mac-claude", "APPROVED")], [check()], "no approval from an account other than the author"),
        (pr(), [review("mac-codex", "APPROVED", commit="b" * 40)], [check()], "is for an older commit"),
        (pr(), [review("mac-codex", "APPROVED")], [], "no status checks ran"),
        (pr(), [review("mac-codex", "APPROVED")], [check(status="in_progress", conclusion=None)], "is still in_progress"),
        (pr(), [review("mac-codex", "APPROVED")], [check(conclusion="failure")], "concluded failure"),
        (
            pr(),
            [review("mac-codex", "APPROVED"), review("ubuntu-claude", "CHANGES_REQUESTED")],
            [check()],
            "ubuntu-claude requested changes",
        ),
    ],
)
def test_each_reason_to_wait_is_reported(the_pr, reviews, checks, expected):
    blockers = find_merge_blockers(the_pr, reviews, checks)
    assert any(expected in b for b in blockers), blockers


def test_a_later_approval_replaces_an_earlier_change_request():
    reviews = [
        review("mac-codex", "CHANGES_REQUESTED", at="2026-12-08T09:00:00Z"),
        review("mac-codex", "APPROVED", at="2026-12-08T10:00:00Z"),
    ]
    assert find_merge_blockers(pr(), reviews, [check()]) == []


def test_comment_only_reviews_neither_approve_nor_block():
    reviews = [review("mac-codex", "APPROVED"), review("mac-codex", "COMMENTED", at="2026-12-08T11:00:00Z")]
    assert find_merge_blockers(pr(), reviews, [check()]) == []


def test_repo_without_ci_can_skip_the_checks_requirement():
    assert find_merge_blockers(pr(), [review("mac-codex", "APPROVED")], [], checks_required=False) == []


class FakeGh:
    def __init__(self, the_pr, reviews, checks, fail_on=None, error=None):
        self.responses = {
            f"repos/{REPO}/pulls/7": the_pr,
            f"repos/{REPO}/pulls/7/reviews": [reviews],
            f"repos/{REPO}/pulls/7/files?per_page=100": [[{"filename": "src/nn/ordinary.py"}]],
            f"repos/{REPO}/commits/{HEAD}/check-runs": {"check_runs": checks},
            f"repos/{REPO}/pulls/7/merge": {"sha": "c" * 40, "merged": True},
            f"repos/{REPO}/git/refs/heads/claude/topic": {},
        }
        self.calls = []
        self.fail_on = fail_on
        self.error = error or GhError("HTTP 405")

    def __call__(self, args, env):
        path = next(a for a in args if a.startswith("repos/"))
        self.calls.append((args, env.get("GH_TOKEN")))
        if self.fail_on and self.fail_on in path:
            raise type(self.error)(f"gh api {path} failed: {self.error}")
        return json.dumps(self.responses[path])


def test_ready_pr_is_squash_merged_with_the_head_pinned_and_its_branch_deleted():
    gh = FakeGh(pr(), [review("mac-codex", "APPROVED")], [check()])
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
    gh = FakeGh(pr(head_repo="someone/NN"), [review("mac-codex", "APPROVED")], [check()])
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.output_state == "merged"
    assert not result.branch_deleted
    assert not any("DELETE" in args for args, _ in gh.calls)


def test_merge_refused_by_github_is_an_error():
    gh = FakeGh(pr(), [review("mac-codex", "APPROVED")], [check()], fail_on="/merge")
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.output_state == "error"
    assert "HTTP 405" in result.reasons[0]


def test_failed_branch_delete_keeps_the_merge_and_says_so():
    gh = FakeGh(pr(), [review("mac-codex", "APPROVED")], [check()], fail_on="git/refs")
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.output_state == "merged"
    assert not result.branch_deleted
    assert result.reasons == []
    assert "wasn't deleted" in result.warnings[0]
    assert "gh api -X DELETE repos/nedsnodes/NN/git/refs/heads/claude/topic" in result.warnings[0]


EXIT_CODE_FOR_OUTPUT_STATE = {"merged": 0, "blocked": 1, "error": 2}


def run_cli(capsys, argv, gh=None):
    """Run the CLI and check the contract every call keeps: one JSON object on stdout whose
    output_state agrees with the exit code, and every stderr line starting with the tool's name."""
    code = node.run_pull_request_merge_cli(argv, gh=gh)
    captured = capsys.readouterr()
    output = json.loads(captured.out)
    assert code == EXIT_CODE_FOR_OUTPUT_STATE[output["output_state"]]
    assert all(line.startswith("pull_request_merge: ") for line in captured.err.splitlines())
    return code, output, captured.err


@pytest.fixture
def token_file(tmp_path):
    token = tmp_path / "merge.token"
    token.write_text("merge-token\n", encoding="utf-8")
    return str(token)


def test_cli_rejects_a_missing_empty_or_non_utf8_token_file(tmp_path, capsys):
    code, output, err = run_cli(capsys, [REPO, "7", "--token-file", str(tmp_path / "none")])
    assert code == 2 and "can't read token file" in output["reasons"][0]
    assert err.startswith("pull_request_merge: error: can't read token file")
    empty = tmp_path / "empty.token"
    empty.write_text("\n", encoding="utf-8")
    code, output, _ = run_cli(capsys, [REPO, "7", "--token-file", str(empty)])
    assert code == 2 and "is empty" in output["reasons"][0]
    binary = tmp_path / "binary.token"
    binary.write_bytes(b"\xff\xfe")
    code, output, _ = run_cli(capsys, [REPO, "7", "--token-file", str(binary)])
    assert code == 2 and "can't read token file" in output["reasons"][0]


def test_cli_blocked_exits_1_with_the_reasons_in_json_and_a_summary_on_stderr(token_file, capsys):
    code, output, err = run_cli(capsys, [REPO, "7", "--token-file", token_file], gh=FakeGh(pr(), [], [check()]))
    assert code == 1
    assert output["output_state"] == "blocked" and output["changed"] is False
    assert "no approval from an account other than the author" in output["reasons"][0]
    assert err.startswith("pull_request_merge: blocked: no approval")


def test_cli_merged_exits_0_with_nothing_on_stderr(token_file, capsys):
    gh = FakeGh(pr(), [review("mac-codex", "APPROVED")], [check()])
    code, output, err = run_cli(capsys, [REPO, "7", "--token-file", token_file], gh=gh)
    assert code == 0
    assert output["output_state"] == "merged" and output["changed"] is True and output["dry_run"] is False
    assert output["merged_sha"] == "c" * 40 and output["branch_deleted"] is True
    assert err == ""


def test_cli_merged_with_branch_left_warns_on_stderr_and_still_exits_0(token_file, capsys):
    gh = FakeGh(pr(), [review("mac-codex", "APPROVED")], [check()], fail_on="git/refs")
    code, output, err = run_cli(capsys, [REPO, "7", "--token-file", token_file], gh=gh)
    assert code == 0 and output["warnings"]
    assert err.startswith("pull_request_merge: warning: merged, but the branch wasn't deleted")


def test_cli_refused_merge_is_an_error_on_stdout_and_stderr(token_file, capsys):
    gh = FakeGh(pr(), [review("mac-codex", "APPROVED")], [check()], fail_on="/merge")
    code, output, err = run_cli(capsys, [REPO, "7", "--token-file", token_file], gh=gh)
    assert code == 2 and "HTTP 405" in output["reasons"][0]
    assert output["changed"] is False
    assert err.startswith("pull_request_merge: error: gh api") and len(err.splitlines()) == 1


def test_merge_that_times_out_says_it_may_have_happened_and_how_to_check(token_file, capsys):
    gh = FakeGh(pr(), [review("mac-codex", "APPROVED")], [check()], fail_on="/merge", error=GhTimeoutError("timed out"))
    code, output, _ = run_cli(capsys, [REPO, "7", "--token-file", token_file], gh=gh)
    assert code == 2
    assert output["changed"] is None
    assert "may already have happened" in output["reasons"][0]
    assert "gh pr view 7 --repo nedsnodes/NN --json state" in output["reasons"][0]
    assert not any("DELETE" in args for args, _ in gh.calls)


def test_a_check_that_times_out_does_not_claim_a_merge_may_have_happened(token_file, capsys):
    gh = FakeGh(pr(), [review("mac-codex", "APPROVED")], [check()], fail_on="check-runs", error=GhTimeoutError("timed out"))
    code, output, _ = run_cli(capsys, [REPO, "7", "--token-file", token_file], gh=gh)
    assert code == 2 and output["changed"] is False
    assert "may already have happened" not in output["reasons"][0]


def test_dry_run_of_a_ready_pr_lists_the_merge_and_delete_and_writes_nothing(token_file, capsys):
    gh = FakeGh(pr(), [review("mac-codex", "APPROVED")], [check()])
    code, output, err = run_cli(capsys, [REPO, "7", "--token-file", token_file, "--dry-run"], gh=gh)
    assert code == 0
    assert output["output_state"] == "merged"
    assert output["dry_run"] is True and output["changed"] is True
    assert output["merged_sha"] is None and output["branch_deleted"] is False
    assert output["planned_actions"] == [
        f"squash-merge PR 7 in {REPO} at head {HEAD}",
        f"delete branch claude/topic in {REPO}",
    ]
    assert not any("PUT" in args or "DELETE" in args for args, _ in gh.calls)
    assert err == ""


def test_dry_run_of_a_blocked_pr_exits_1_like_the_real_run(token_file, capsys):
    gh = FakeGh(pr(draft=True), [review("mac-codex", "APPROVED")], [check()])
    code, output, _ = run_cli(capsys, [REPO, "7", "--token-file", token_file, "--dry-run"], gh=gh)
    assert code == 1
    assert output["dry_run"] is True and output["changed"] is False and output["planned_actions"] == []
    assert "PR is a draft" in output["reasons"]


def test_dry_run_of_a_fork_pr_plans_no_branch_delete():
    gh = FakeGh(pr(head_repo="someone/NN"), [review("mac-codex", "APPROVED")], [check()])
    result = merge_pull_request(REPO, 7, "merge-token", dry_run=True, gh=gh)
    assert result.planned_actions == [f"squash-merge PR 7 in {REPO} at head {HEAD}"]


def test_unexpected_exception_is_caught_reported_and_exits_2(token_file, capsys):
    def broken_gh(args, env):
        raise RuntimeError("something nobody planned for")

    code, output, err = run_cli(capsys, [REPO, "7", "--token-file", token_file], gh=broken_gh)
    assert code == 2
    assert output["output_state"] == "error"
    assert output["changed"] is None
    assert output["reasons"][0].startswith("unexpected RuntimeError: something nobody planned for. ")
    assert "gh pr view 7 --repo nedsnodes/NN --json state" in output["reasons"][0]
    assert err.startswith("pull_request_merge: error: unexpected RuntimeError: something nobody planned for")
    assert len(err.splitlines()) == 1


def test_unexpected_exception_in_a_dry_run_says_nothing_changed(token_file, capsys):
    def broken_gh(args, env):
        raise RuntimeError("boom")

    code, output, _ = run_cli(capsys, [REPO, "7", "--token-file", token_file, "--dry-run"], gh=broken_gh)
    assert code == 2 and output["changed"] is False and output["reasons"] == ["unexpected RuntimeError: boom"]


def test_run_gh_turns_a_timeout_into_gh_timeout_error(monkeypatch):
    def timing_out_run(command, **options):
        raise subprocess.TimeoutExpired(command, 60)

    monkeypatch.setattr(node.subprocess, "run", timing_out_run)
    with pytest.raises(GhTimeoutError, match="timed out"):
        node.run_gh(["api", "-X", "PUT", "repos/x/pulls/1/merge"], {})


def test_merge_put_timing_out_in_real_run_gh_reports_it_may_have_merged(monkeypatch):
    responses = FakeGh(pr(), [review("mac-codex", "APPROVED")], [check()]).responses

    def fake_run(command, **options):
        path = next(a for a in command if a.startswith("repos/"))
        if path.endswith("/merge"):
            raise subprocess.TimeoutExpired(command, 60)
        return subprocess.CompletedProcess(command, 0, json.dumps(responses[path]), "")

    monkeypatch.setattr(node.subprocess, "run", fake_run)
    result = merge_pull_request(REPO, 7, "merge-token")
    assert result.output_state == "error" and result.changed is None
    assert "may already have happened" in result.reasons[0]
    assert "gh pr view 7 --repo nedsnodes/NN --json state" in result.reasons[0]


def test_help_prints_the_exit_question_on_stdout_and_exits_0(capsys):
    with pytest.raises(SystemExit) as exit_info:
        node.run_pull_request_merge_cli(["--help"])
    captured = capsys.readouterr()
    assert exit_info.value.code == 0
    assert "Exit 0 if merged" in " ".join(captured.out.split())
    assert "--dry-run" in captured.out
    assert captured.err == ""


@pytest.mark.parametrize("argv", [[], [REPO, "seven", "--token-file", "t"], [REPO, "7"]])
def test_usage_error_prints_nothing_on_stdout_and_exits_2(argv, capsys):
    with pytest.raises(SystemExit) as exit_info:
        node.run_pull_request_merge_cli(argv)
    captured = capsys.readouterr()
    assert exit_info.value.code == 2
    assert captured.out == ""
    assert captured.err.startswith("usage: uv run python -m nn.pull_requests.pull_request_merge")
    assert captured.err.splitlines()[-1].startswith("pull_request_merge: error: ")


def test_an_outsiders_approval_does_not_count():
    blockers = find_merge_blockers(pr(), [review("passerby", "APPROVED", association="NONE")], [check()])
    assert any("no approval from an account other than the author" in b for b in blockers)


def test_pr_from_a_deleted_fork_merges_without_deleting_a_branch():
    gh = FakeGh(pr(head_repo=None), [review("mac-codex", "APPROVED")], [check()])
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
    assert direct.stderr == ("pull_request_merge: Run the package instead: uv run python -m nn.pull_requests.pull_request_merge\n")

    pkg = subprocess.run(
        [sys.executable, "-m", "nn.pull_requests.pull_request_merge", "--help"],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert pkg.returncode == 0
    assert "uv run python -m nn.pull_requests.pull_request_merge" in pkg.stdout


@pytest.mark.parametrize(
    ("owner_reviews", "expected"),
    [
        ([], "blocked"),
        ([review("nedlern", "APPROVED", commit="b" * 40)], "blocked"),
        ([review("nedlern", "APPROVED", association="NONE")], "blocked"),
        ([review("nedlern", "APPROVED"), review("nedlern", "DISMISSED", at="2026-12-08T11:00:00Z")], "blocked"),
        ([review("nedlern", "APPROVED", association="OWNER")], "merged"),
    ],
)
def test_gate_changes_require_nedlerns_current_approval(owner_reviews, expected):
    files = [".github/workflows/ci.yml", "src/nn/pull_requests/pull_request_merge/__main__.py"]
    gh = FakeGh({**pr(), "changed_files": 2}, [review("mac-codex", "APPROVED"), *owner_reviews], [check()])
    gh.responses[f"repos/{REPO}/pulls/7/files?per_page=100"] = [[{"filename": "moved.yml", "previous_filename": files[0]}], [{"filename": files[1]}]]

    result = merge_pull_request(REPO, 7, "merge-token", gh=gh, dry_run=True)

    assert result.output_state == expected
    assert any("--paginate" in args and "files?per_page=100" in args[-1] for args, _ in gh.calls)
    if expected == "blocked":
        assert not result.changed
        assert "nedlern must approve head" in result.reasons[0]
        assert all(path in result.reasons[0] for path in files)


@pytest.mark.parametrize("current_pr", [{**pr(), "changed_files": 2}, {**pr(), "head": {"sha": "b" * 40}}])
def test_unknown_gate_files_prevent_merge(current_pr):
    fake = FakeGh(pr(), [review("mac-codex", "APPROVED")], [check()])

    def gh(args, env):
        response = fake(args, env)
        if args[-1].endswith("/pulls/7"):
            fake.responses[args[-1]] = current_pr
        return response

    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)

    assert result.output_state == "error"
    assert "gate files" in result.reasons[0] or "incomplete changed-file list" in result.reasons[0]
    assert not result.changed
    assert not any("PUT" in args for args, _ in fake.calls)


def test_failed_changed_file_lookup_prevents_merge():
    gh = FakeGh(pr(), [review("mac-codex", "APPROVED")], [check()], fail_on="/files?")

    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)

    assert result.output_state == "error"
    assert "/files?" in result.reasons[0]
    assert not any("PUT" in args for args, _ in gh.calls)


@pytest.mark.parametrize(
    ("author", "reviews", "expected"),
    [
        ("mac-codex", [review("ubuntu-codex", "APPROVED")], "from the author's own model family (codex)"),
        ("mac-codex", [review("Ubuntu-Codex", "APPROVED")], "from the author's own model family (codex)"),
        ("mac-claude", [review("MAC-CLAUDE", "APPROVED")], "no approval from an account other than the author"),
        ("mac-claude", [review("new-bot", "APPROVED")], "new-bot doesn't count: no model family"),
        ("stranger", [review("mac-codex", "APPROVED")], "author stranger has no model family"),
        ("mac-codex", [review("ubuntu-codex", "APPROVED"), review("mac-claude", "APPROVED", commit="b" * 40)], "mac-claude is for an older commit"),
    ],
)
def test_approval_from_the_authors_family_or_an_unmapped_account_does_not_count(author, reviews, expected):
    blockers = find_merge_blockers(pr(author=author), reviews, [check()])
    assert any(expected in b for b in blockers), blockers


@pytest.mark.parametrize(
    ("author", "approver"),
    [
        ("mac-claude", "mac-codex"),
        ("MAC-CODEX", "mac-claude"),
        ("mac-claude", "ubuntu-claude"),
        ("ubuntu-claude", "mac-codex"),
        ("mac-claude", "nedlern"),
        ("stranger", "nedlern"),
    ],
)
def test_approval_from_another_family_or_a_human_counts(author, approver):
    assert find_merge_blockers(pr(author=author), [review(approver, "APPROVED")], [check()]) == []


def test_a_same_family_change_request_still_blocks_a_cross_family_approval():
    reviews = [review("mac-codex", "APPROVED"), review("ubuntu-claude", "CHANGES_REQUESTED")]
    assert find_merge_blockers(pr(), reviews, [check()]) == ["ubuntu-claude requested changes"]


def test_gate_change_with_same_family_approver_needs_nedlern_and_nedlern_alone_suffices():
    blockers = find_merge_blockers(pr(author="mac-codex"), [review("ubuntu-codex", "APPROVED")], [check()], gate_files=(".github/x.yml",))
    assert any("own model family" in b for b in blockers) and any("nedlern must approve" in b for b in blockers)
    for login in ("nedlern", "Nedlern"):
        ned = [review(login, "APPROVED", association="OWNER")]
        assert find_merge_blockers(pr(author="mac-codex"), ned, [check()], gate_files=(".github/x.yml",)) == []


def test_the_family_map_is_lowercase_and_has_a_human():
    assert all(login == login.lower() for login in node.ACCOUNT_MODEL_FAMILIES)
    assert node.ACCOUNT_MODEL_FAMILIES["nedlern"] == node.HUMAN_MODEL_FAMILY
