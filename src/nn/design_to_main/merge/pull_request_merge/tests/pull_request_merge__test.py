import json
import re
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from nn.design_to_main.merge.pull_request_merge import pull_request_merge as node
from nn.design_to_main.merge.pull_request_merge.pull_request_combined_test import CombinedTestNotRunError, CombinedTestResult
from nn.design_to_main.merge.pull_request_merge.pull_request_merge import (
    GhError,
    GhTimeoutError,
    merge_pull_request,
)

REPO = "nedsnodes/NN"
HEAD = "a" * 40
MAIN = "b" * 40
PULLS = f"repos/{REPO}/pulls"
DELETE_TOPIC = f"gh api -X DELETE repos/{REPO}/git/refs/heads/claude/topic"


@pytest.fixture(autouse=True)
def combined_tests(monkeypatch, tmp_path):
    """Every test's combined test passes at once, under its own home; a test can queue other results. Holds each call."""
    calls = []
    calls_and_results = {"calls": calls, "results": []}

    def run(repo, number, head, base, limit_s):
        calls.append((repo, number, head, base))
        return calls_and_results["results"].pop(0) if calls_and_results["results"] else CombinedTestResult("passed", MAIN)

    monkeypatch.setattr(node, "run_pull_request_combined_test", run)
    monkeypatch.setattr(node, "find_newer_nn_files", lambda _folder, _prefixes: [])
    monkeypatch.setenv("HOME", str(tmp_path))
    return calls_and_results


def pr(state="open", draft=False, author="mac-claude", head_repo=REPO):
    return {
        "number": 7,
        "state": state,
        "changed_files": 1,
        "draft": draft,
        "base": {"ref": "main", "sha": "b" * 40, "repo": {"full_name": REPO}},
        "user": {"login": author},
        "head": {"sha": HEAD, "ref": "claude/topic", "repo": None if head_repo is None else {"full_name": head_repo}},
    }


BOT = "nn-review1[bot]"


def marker(sha=HEAD, base="main", verdict="approve"):
    return f"<!-- pull_request_mini_agent_review sha={sha} base={base} verdict={verdict} -->"


def agy_marker(sha=HEAD, base="main", verdict="approve", model="gemini-4-neon-high"):
    return f"**Agy review.**\n<!-- pull_request_agy_review sha={sha} base={base} verdict={verdict} model={model} -->"


def review(login, state, commit=HEAD, at="2026-12-08T10:00:00Z", association="COLLABORATOR", body=None):
    user = {"login": login, "type": "Bot" if login.endswith("[bot]") else "User"}
    if login.endswith("[bot]"):
        association = "NONE"  # GitHub gives an App's review no repo association
        body = f"**Mini-agent first review.**\n\n{marker(commit)}" if body is None else body
    return {"user": user, "state": state, "commit_id": commit, "submitted_at": at, "author_association": association, "body": body or ""}


def check(name="lint-and-test", status="completed", conclusion="success"):
    return {"name": name, "status": status, "conclusion": conclusion}


def find_reasons(the_pr, reviews, checks):
    """Why the PR isn't ready. An empty list means that a dry run would merge it."""
    result = merge_pull_request(REPO, 7, "merge-token", gh=FakeGh(the_pr, reviews, checks), dry_run=True)
    assert result.output_state == ("blocked" if result.reasons else "merged"), result.reasons
    return result.reasons


def test_approved_by_the_review_app_with_green_checks_is_ready():
    assert find_reasons(pr(), [review(BOT, "APPROVED")], [check()]) == []


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (f"ok\n{marker(base='agent-ops-manager/stack-base')}", "approval was made against agent-ops-manager/stack-base, not the current base main"),
        ("ok, no marker", "approval has no readable marker"),
        (f"quoted {marker()} in the summary\n_footer_", "approval has no readable marker"),
        (f"ok\n{marker(sha='c' * 40)}", "naming another commit or verdict"),
        (f"ok\n{marker(verdict='request_changes')}", "naming another commit or verdict"),
    ],
)
def test_the_review_apps_approval_must_name_the_head_and_current_base(body, expected):
    """A stacked PR approved against its old base and then retargeted to main keeps its head, not its approval."""
    blockers = find_reasons(pr(), [review(BOT, "APPROVED", body=body)], [check()])
    assert len(blockers) == 1 and expected in blockers[0] and "run pull_request_mini_agent_review" in blockers[0]


@pytest.mark.parametrize(
    "the_pr, reviews, checks, expected",
    [
        (pr(state="closed"), [review(BOT, "APPROVED")], [check()], "PR is closed, not open"),
        (pr(draft=True), [review(BOT, "APPROVED")], [check()], "PR is a draft"),
        (pr(), [], [check()], "no approval from nn-review1[bot]"),
        (pr(), [review("mac-claude", "APPROVED")], [check()], "no approval from nn-review1[bot]"),
        (pr(), [review("nn-agy", "APPROVED")], [check()], "no approval from nn-review1[bot]"),
        (pr(), [review(BOT, "APPROVED"), review(BOT, "DISMISSED", at="2026-12-08T11:00:00Z")], [check()], "review was dismissed"),
        (pr(), [review(BOT, "APPROVED", commit="b" * 40)], [check()], "is for an older commit"),
        (pr(), [review(BOT, "APPROVED")], [], "no status checks ran"),
        (pr(), [review(BOT, "APPROVED")], [check(status="in_progress", conclusion=None)], "is still in_progress"),
        (pr(), [review(BOT, "APPROVED")], [check(conclusion="failure")], "concluded failure"),
        (
            pr(),
            [review(BOT, "APPROVED"), review("mac-codex", "CHANGES_REQUESTED")],
            [check()],
            "mac-codex requested changes",
        ),
    ],
)
def test_each_reason_to_wait_is_reported(the_pr, reviews, checks, expected):
    blockers = find_reasons(the_pr, reviews, checks)
    assert any(expected in b for b in blockers), blockers


class FakeGh:
    """open_prs maps the number of each other open PR to its base branch. pulls_error is raised when asked which open
    PRs have a given base."""

    def __init__(self, the_pr, reviews, checks, fail_on=None, error=None, open_prs=None, pulls_error=None):
        self.open_prs = open_prs or {}
        self.pulls_error = pulls_error
        self.responses = {
            f"repos/{REPO}/pulls/7": the_pr,
            f"repos/{REPO}/pulls/7/reviews": [reviews],
            f"repos/{REPO}/pulls/7/files?per_page=100": [[{"filename": "src/nn/ordinary.py"}]],
            f"repos/{REPO}/commits/{HEAD}/check-runs": {"check_runs": checks},
            f"repos/{REPO}/pulls/7/merge": {"sha": "c" * 40, "merged": True},
            f"repos/{REPO}/git/refs/heads/claude/topic": {},
            f"repos/{REPO}/git/ref/heads/main": {"object": {"sha": MAIN}},
        }
        self.calls = []
        self.envs = []
        self.fail_on = fail_on
        self.error = error or GhError("(HTTP 405)")

    def __call__(self, args, env):
        self.envs.append(env)
        path = next(a for a in args if a.startswith("repos/"))
        self.calls.append((args, env.get("GH_TOKEN")))
        if self.fail_on and self.fail_on in path:
            raise type(self.error)(f"gh api {path} failed: {self.error}")
        if path == PULLS:
            return self.list_open_prs(args)
        return json.dumps(self.responses[path])

    def list_open_prs(self, args):
        assert "GET" in args and "state=open" in args, args  # without GET, gh would post the fields and open a PR
        if self.pulls_error:
            raise self.pulls_error
        base = next(a.removeprefix("base=") for a in args if a.startswith("base="))
        return json.dumps([{"number": number} for number, its_base in self.open_prs.items() if its_base == base])


def test_ready_pr_is_squash_merged_with_the_head_pinned_and_its_branch_deleted():
    gh = FakeGh(pr(), [review(BOT, "APPROVED")], [check()])
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.output_state == "merged"
    assert result.merged_sha == "c" * 40
    assert result.branch_deleted
    merge_call = next(args for args, _ in gh.calls if "PUT" in args)
    assert "merge_method=squash" in merge_call and f"sha={HEAD}" in merge_call
    assert all(token == "merge-token" for _, token in gh.calls)


def test_blocked_pr_is_not_merged_or_tested(combined_tests):
    gh = FakeGh(pr(), [], [check()])
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.output_state == "blocked"
    assert combined_tests["calls"] == []
    assert not any("PUT" in args for args, _ in gh.calls)


def is_merge_called(gh):
    return any("PUT" in args for args, _ in gh.calls)


@pytest.mark.parametrize("state", ["failed", "not_run"])
@pytest.mark.parametrize("dry_run", [False, True])
def test_only_a_passed_combined_test_lets_a_pr_merge(combined_tests, state, dry_run):
    combined_tests["results"] = [CombinedTestResult(state, MAIN, ["why it did not pass"])]
    gh = FakeGh(pr(), [review(BOT, "APPROVED")], [check()])
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh, dry_run=dry_run)
    assert result.output_state == "blocked" and result.reasons == ["why it did not pass"] and result.changed is False
    assert combined_tests["calls"] == [(REPO, 7, HEAD, "main")]
    assert not is_merge_called(gh)


def test_a_run_whose_gate_rules_are_out_of_date_is_blocked(monkeypatch, combined_tests):
    monkeypatch.setattr(node, "find_newer_nn_files", lambda _folder, prefixes: ["AGENTS.md"] if "AGENTS.md" in prefixes else [])
    gh = FakeGh(pr(), [review(BOT, "APPROVED")], [check()])
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.output_state == "blocked" and "own files changed on NN's main since this run started (AGENTS.md)" in result.reasons[0]
    assert combined_tests["calls"] == [] and not is_merge_called(gh)


def is_delete_called(gh):
    return any("DELETE" in args for args, _ in gh.calls)


def assert_says_to_list_again_before_deleting(warning):
    """Another PR may have been based on the branch since, and deleting the branch would close it."""
    in_order = ["gh pr edit", f"gh pr list --repo {REPO} --base claude/topic", DELETE_TOPIC]
    assert re.search(".*".join(re.escape(command) for command in in_order), warning), warning
    assert warning.count(DELETE_TOPIC) == 1


def find_parts(command):
    """The PR number and the options, each with its value, of a gh pr edit command in a sentence."""
    return set(re.findall(r"--\w+ [\w./-]*\w|\b\d+\b", command))


def is_asked_for_open_prs(gh):
    return any(PULLS in args for args, _ in gh.calls)


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("base", ["main", "release"])
@pytest.mark.parametrize("dependents", [[8], [8, 9123]])
def test_a_branch_that_other_open_prs_are_based_on_is_kept(dependents, base, dry_run):
    """GitHub closes an open PR when its base branch is deleted."""
    the_pr = pr()
    the_pr["base"]["ref"] = base
    reviews = [review(BOT, "APPROVED", body=marker(base=base))]
    gh = FakeGh(the_pr, reviews, [check()], open_prs={number: "claude/topic" for number in dependents} | {5555: base})
    gh.responses[f"repos/{REPO}/git/ref/heads/{base}"] = {"object": {"sha": MAIN}}
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh, dry_run=dry_run)
    assert result.output_state == "merged" and result.changed is True and result.reasons == []
    assert result.branch_deleted is False and not is_delete_called(gh)
    assert is_merge_called(gh) is not dry_run
    warning = next(w for w in result.warnings if "claude/topic" in w)
    assert all(str(number) in warning for number in dependents) and "5555" not in warning
    # Each command must be complete, because whoever merged copies it.
    commands = re.findall(r"gh pr edit (?:(?!gh ).)*", warning)
    assert all(any({str(number), f"--repo {REPO}", f"--base {base}"} <= find_parts(command) for command in commands) for number in dependents), warning
    assert_says_to_list_again_before_deleting(warning)
    assert result.planned_actions == ([f"squash-merge PR 7 in {REPO} at head {HEAD}"] if dry_run else [])


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("error", [GhError("HTTP 502"), GhTimeoutError("timed out")])
def test_a_branch_is_kept_when_github_cannot_say_which_prs_are_based_on_it(error, dry_run):
    gh = FakeGh(pr(), [review(BOT, "APPROVED")], [check()], pulls_error=error)
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh, dry_run=dry_run)
    assert result.output_state == "merged" and result.changed is True and result.reasons == []
    assert result.branch_deleted is False and not is_delete_called(gh)
    assert is_merge_called(gh) is not dry_run
    warning = next(w for w in result.warnings if "claude/topic" in w)
    assert "gh pr edit" in warning and "--base main" in warning
    assert_says_to_list_again_before_deleting(warning)
    assert len(result.planned_actions) == (1 if dry_run else 0)


@pytest.mark.parametrize("dry_run", [False, True])
def test_a_pr_based_on_the_branch_while_the_tests_run_keeps_it_too(monkeypatch, dry_run):
    gh = FakeGh(pr(), [review(BOT, "APPROVED")], [check()])

    def open_a_pr_meanwhile(*_args, **_options):
        gh.open_prs[8] = "claude/topic"
        return CombinedTestResult("passed", MAIN)

    monkeypatch.setattr(node, "run_pull_request_combined_test", open_a_pr_meanwhile)
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh, dry_run=dry_run)
    assert result.output_state == "merged" and not result.branch_deleted and not is_delete_called(gh)
    assert any("8" in warning and "claude/topic" in warning for warning in result.warnings)
    assert not any("delete" in action for action in result.planned_actions)


def test_open_prs_with_other_bases_do_not_keep_the_branch():
    gh = FakeGh(pr(), [review(BOT, "APPROVED")], [check()], open_prs={8: "main", 9: "claude/topic-2"})
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.branch_deleted is True and is_delete_called(gh) and result.warnings == []


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("head_repo", ["someone/NN", None])
def test_a_forks_branch_is_left_alone_without_asking_or_warning(head_repo, dry_run):
    """Our own repo may have a branch of the same name, with PRs based on it. It has nothing to do with this PR."""
    gh = FakeGh(pr(head_repo=head_repo), [review(BOT, "APPROVED")], [check()], open_prs={8: "claude/topic"})
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh, dry_run=dry_run)
    assert result.output_state == "merged" and result.warnings == [] and result.branch_deleted is False
    assert len(result.planned_actions) == (1 if dry_run else 0)
    assert not is_asked_for_open_prs(gh) and not is_delete_called(gh)


EXIT_CODE_FOR_OUTPUT_STATE = {"merged": 0, "blocked": 1, "error": 2}


def mint_fake_token(_role, *_narrowing):
    return SimpleNamespace(token="merge-token")


def run_cli(capsys, argv, gh=None, mint_token=mint_fake_token):
    """Run the CLI and check the contract every call keeps: one JSON object on stdout whose
    output_state agrees with the exit code, and every stderr line starting with the tool's name."""
    code = node.run_pull_request_merge_cli(argv, gh=gh, mint_token=mint_token)
    captured = capsys.readouterr()
    output = json.loads(captured.out)
    assert code == EXIT_CODE_FOR_OUTPUT_STATE[output["output_state"]]
    assert all(line.startswith("pull_request_merge: ") for line in captured.err.splitlines())
    return code, output, captured.err


def test_cli_merged_exits_0_with_nothing_on_stderr(capsys):
    gh = FakeGh(pr(), [review(BOT, "APPROVED")], [check()])
    code, output, err = run_cli(capsys, [REPO, "7", "--app", "nn-merge"], gh=gh)
    assert code == 0
    assert output["output_state"] == "merged" and output["changed"] is True and output["dry_run"] is False
    assert output["merged_sha"] == "c" * 40 and output["branch_deleted"] is True
    assert err == ""


@pytest.mark.parametrize("why", [{"fail_on": "git/refs"}, {"open_prs": {8: "claude/topic"}}, {"pulls_error": GhError("HTTP 502")}])
def test_cli_merged_with_branch_left_warns_on_stderr_and_still_exits_0(capsys, why):
    gh = FakeGh(pr(), [review(BOT, "APPROVED")], [check()], **why)
    code, output, err = run_cli(capsys, [REPO, "7", "--app", "nn-merge"], gh=gh)
    assert code == 0 and output["changed"] is True and output["branch_deleted"] is False and output["reasons"] == []
    assert any(DELETE_TOPIC in warning for warning in output["warnings"])
    assert len(err.splitlines()) == len(output["warnings"]) and DELETE_TOPIC in err


def test_a_check_that_times_out_does_not_claim_a_merge_may_have_happened(capsys):
    gh = FakeGh(pr(), [review(BOT, "APPROVED")], [check()], fail_on="check-runs", error=GhTimeoutError("timed out"))
    code, output, _ = run_cli(capsys, [REPO, "7", "--app", "nn-merge"], gh=gh)
    assert code == 2 and output["changed"] is False
    assert "may have merged" not in output["reasons"][0]


def test_dry_run_of_a_ready_pr_lists_the_merge_and_delete_and_writes_nothing(capsys):
    gh = FakeGh(pr(), [review(BOT, "APPROVED")], [check()])
    code, output, err = run_cli(capsys, [REPO, "7", "--app", "nn-merge", "--dry-run"], gh=gh)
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


def test_unexpected_exception_is_caught_reported_and_exits_2(capsys):
    def broken_gh(args, env):
        raise RuntimeError("something nobody planned for")

    code, output, err = run_cli(capsys, [REPO, "7", "--app", "nn-merge"], gh=broken_gh)
    assert code == 2
    assert output["output_state"] == "error"
    assert output["changed"] is None
    assert output["reasons"][0].startswith("unexpected RuntimeError: something nobody planned for. ")
    assert "gh pr view 7 --repo nedsnodes/NN --json state" in output["reasons"][0]
    assert err.startswith("pull_request_merge: error: unexpected RuntimeError: something nobody planned for")
    assert len(err.splitlines()) == 1


def test_unexpected_exception_in_a_dry_run_says_nothing_changed(capsys):
    def broken_gh(args, env):
        raise RuntimeError("boom")

    code, output, _ = run_cli(capsys, [REPO, "7", "--app", "nn-merge", "--dry-run"], gh=broken_gh)
    assert code == 2 and output["changed"] is False and output["reasons"] == ["unexpected RuntimeError: boom"]


class FailingMergeGh(FakeGh):
    """Raises error at the merge call."""

    def __init__(self, error):
        super().__init__(pr(), [review(BOT, "APPROVED")], [check()], error=error)

    def __call__(self, args, env):
        if "PUT" not in args:
            return super().__call__(args, env)
        self.calls.append((args, env.get("GH_TOKEN")))
        raise self.error


@pytest.mark.parametrize(
    "error",
    [
        GhTimeoutError("gh api timed out"),
        GhError("gh: Server Error (HTTP 500)"),
        GhError("gh: Bad Gateway (HTTP 502)"),
        GhError("gh: pull request 405 couldn't be merged now (HTTP 504)"),
        GhError("error connecting to api.github.com"),
    ],
)
def test_a_merge_call_without_a_clear_answer_says_that_the_pr_may_have_merged(capsys, error):
    gh = FailingMergeGh(error)
    code, output, _ = run_cli(capsys, [REPO, "7", "--app", "nn-merge"], gh=gh)
    assert code == 2 and output["output_state"] == "error" and output["changed"] is None
    assert output["merged_sha"] is None and output["branch_deleted"] is False
    assert any("may have merged" in reason for reason in output["reasons"])
    assert any("gh pr view 7 --repo nedsnodes/NN --json state" in reason for reason in output["reasons"])
    assert not any("DELETE" in args for args, _ in gh.calls)


@pytest.mark.parametrize("status", [403, 405, 409])
def test_a_merge_call_that_github_refused_changed_nothing(capsys, status):
    gh = FailingMergeGh(GhError(f"gh: Base branch was modified, 502 (HTTP {status})"))
    code, output, _ = run_cli(capsys, [REPO, "7", "--app", "nn-merge"], gh=gh)
    assert code == 2 and output["output_state"] == "error" and output["changed"] is False
    assert f"HTTP {status}" in output["reasons"][0]
    assert not any("DELETE" in args for args, _ in gh.calls)


def test_merge_put_timing_out_in_real_run_gh_reports_it_may_have_merged(monkeypatch):
    responses = FakeGh(pr(), [review(BOT, "APPROVED")], [check()]).responses

    def fake_run(command, **options):
        path = next(a for a in command if a.startswith("repos/"))
        if path.endswith("/merge"):
            raise subprocess.TimeoutExpired(command, 60)
        return subprocess.CompletedProcess(command, 0, json.dumps(responses[path]), "")

    monkeypatch.setattr(node.subprocess, "run", fake_run)
    result = merge_pull_request(REPO, 7, "merge-token")
    assert result.output_state == "error" and result.changed is None
    assert "may have merged" in result.reasons[0]
    assert "gh pr view 7 --repo nedsnodes/NN --json state" in result.reasons[0]


def test_help_prints_the_exit_question_on_stdout_and_exits_0(capsys):
    with pytest.raises(SystemExit) as exit_info:
        node.run_pull_request_merge_cli(["--help"])
    captured = capsys.readouterr()
    assert exit_info.value.code == 0
    assert "Exit 0 if merged" in " ".join(captured.out.split())
    assert "--dry-run" in captured.out
    assert captured.err == ""


@pytest.mark.parametrize("argv", [[], [REPO, "seven", "--app", "nn-merge"], [REPO, "7"]])
def test_usage_error_prints_nothing_on_stdout_and_exits_2(argv, capsys):
    with pytest.raises(SystemExit) as exit_info:
        node.run_pull_request_merge_cli(argv)
    captured = capsys.readouterr()
    assert exit_info.value.code == 2
    assert captured.out == ""
    assert captured.err.startswith("usage: uv run python -m nn.design_to_main.merge.pull_request_merge")
    assert captured.err.splitlines()[-1].startswith("pull_request_merge: error: ")


def test_only_the_review_app_itself_counts_not_a_user_with_its_login():
    impostor = {**review(BOT, "APPROVED"), "user": {"login": BOT, "type": "User"}}
    assert any("no approval from nn-review1[bot]" in b for b in find_reasons(pr(), [impostor], [check()]))


def test_a_review_app_change_request_blocks_until_it_approves_the_new_head():
    reviews = [review(BOT, "CHANGES_REQUESTED", commit="b" * 40, at="2026-12-08T09:00:00Z")]
    assert any(f"{BOT} requested changes" in b for b in find_reasons(pr(), reviews, [check()]))
    reviews.append(review(BOT, "APPROVED", at="2026-12-08T10:00:00Z"))
    assert find_reasons(pr(), reviews, [check()]) == []


def test_cli_app_mints_the_merge_token_and_passes_it_to_gh(capsys, monkeypatch):
    for variable in ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN"):
        monkeypatch.setenv(variable, f"inherited-{variable}")  # an agent's own token must never reach the merge's gh
    minted = []

    def mint(role, repositories, permissions):
        minted.append((role, repositories, permissions))
        return node.GitHubToken(role=role, token="token-of-nn-merge", expires_at="", permissions={}, repository_selection="all", repositories=None)

    gh = FakeGh(pr(), [review(BOT, "APPROVED")], [check()])
    code, output, err = run_cli(capsys, [REPO, "7", "--app", "nn-merge"], gh=gh, mint_token=mint)
    assert (
        code == 0 and output["output_state"] == "merged" and minted == [("nn-merge", ["NN"], {"checks": "read", "contents": "write", "pull_requests": "write"})]
    )
    assert {call_env["GH_TOKEN"] for call_env in gh.envs} == {"token-of-nn-merge"}
    assert not [call_env for call_env in gh.envs if any("inherited" in value for value in call_env.values())]
    assert "token-of-nn-merge" not in json.dumps(output) + err + json.dumps([args for args, _ in gh.calls])


def test_cli_app_mint_failure_is_an_error_and_calls_no_gh(capsys):
    def mint(role, *_narrowing):
        raise node.GitHubTokenMintError(f"no key for {role}")

    gh = FakeGh(pr(), [review(BOT, "APPROVED")], [check()])
    code, output, err = run_cli(capsys, [REPO, "7", "--app", "nn-merge"], gh=gh, mint_token=mint)
    assert code == 2 and "can't mint a token for the GitHub App nn-merge: no key for nn-merge" in output["reasons"][0]
    assert gh.envs == [] and err.startswith("pull_request_merge: error:")


def test_the_command_runs_as_a_module():
    pkg = subprocess.run(
        [sys.executable, "-m", "nn.design_to_main.merge.pull_request_merge", "--help"],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert pkg.returncode == 0
    assert "uv run python -m nn.design_to_main.merge.pull_request_merge" in pkg.stdout


@pytest.mark.parametrize(
    ("owner_reviews", "expected"),
    [
        ([], "blocked"),
        ([review("nedlern", "APPROVED", association="OWNER")], "blocked"),  # no person approves by hand
        ([review("nn-claude", "APPROVED")], "blocked"),  # the same model family as nn-review1
        ([review("nn-agy", "APPROVED", commit="b" * 40, body=agy_marker())], "blocked"),
        ([review("nn-agy", "APPROVED", association="NONE", body=agy_marker())], "blocked"),
        ([review("nn-agy", "APPROVED"), review("nn-agy", "DISMISSED", at="2026-12-08T11:00:00Z")], "blocked"),
        ([review("nn-agy", "APPROVED")], "blocked"),  # no marker: not posted by pull_request_agy_review
        ([review("nn-agy", "APPROVED", body=agy_marker())], "merged"),
        ([review("nn-agy", "APPROVED", body=agy_marker(sha="b" * 40))], "blocked"),
        ([review("nn-agy", "APPROVED", body=agy_marker(base="release"))], "blocked"),
        ([review("nn-agy", "APPROVED", body=agy_marker(verdict="request_changes"))], "blocked"),
        ([review("nn-agy", "APPROVED", body=agy_marker(model="gemini-4-neon-low"))], "blocked"),
        ([review("nn-agy", "APPROVED", body=agy_marker().replace(" model=gemini-4-neon-high", ""))], "blocked"),
        ([review("nn-agy", "APPROVED"), review("nn-codex", "APPROVED")], "merged"),
        ([review("nn-codex", "APPROVED")], "merged"),
    ],
)
def test_gate_changes_need_a_current_approval_from_another_model_family(owner_reviews, expected):
    files = [".github/workflows/ci.yml", "src/nn/design_to_main/merge/pull_request_merge/__main__.py"]
    gh = FakeGh({**pr(), "changed_files": 2}, [review(BOT, "APPROVED"), *owner_reviews], [check()])
    gh.responses[f"repos/{REPO}/pulls/7/files?per_page=100"] = [[{"filename": "moved.yml", "previous_filename": files[0]}], [{"filename": files[1]}]]

    result = merge_pull_request(REPO, 7, "merge-token", gh=gh, dry_run=True)

    assert result.output_state == expected
    assert any("--paginate" in args and "files?per_page=100" in args[-1] for args, _ in gh.calls)
    if expected == "blocked":
        assert not result.changed
        assert "from another model family" in result.reasons[0]
        assert all(path in result.reasons[0] for path in files)


@pytest.mark.parametrize("current_pr", [{**pr(), "changed_files": 2}, {**pr(), "head": {"sha": "b" * 40}}])
def test_unknown_gate_files_prevent_merge(current_pr):
    fake = FakeGh(pr(), [review(BOT, "APPROVED")], [check()])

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
    gh = FakeGh(pr(), [review(BOT, "APPROVED")], [check()], fail_on="/files?")

    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)

    assert result.output_state == "error"
    assert "/files?" in result.reasons[0]
    assert not any("PUT" in args for args, _ in gh.calls)


def test_every_nn_module_the_gate_tools_import_is_a_gate_file():
    # A change to anything the merge or review tool runs needs another model family's approval, so this list must stay complete.
    code = (
        "import sys, pathlib\n"
        "import nn.design_to_main.merge.pull_request_merge.pull_request_merge, nn.design_to_main.code_review.pull_request_mini_agent_review.pull_request_mini_agent_review\n"
        "import nn.design_to_main.merge.merge_gate.merge_gate_app_keys_validate, nn.design_to_main.code_review.pull_request_codex_review.pull_request_codex_review\n"
        "import nn.design_to_main.git_and_github.pull_request_workflow_push.pull_request_workflow_push\n"
        "import nn.design_to_main.code_review.pull_request_agy_review.pull_request_agy_review\n"
        "import nn.identity_and_security.github_account_token_store.github_account_token_store\n"
        "src = pathlib.Path(sys.modules['nn'].__file__).resolve().parents[1]\n"
        "for m in list(sys.modules.values()):\n"
        "    f = getattr(m, '__file__', None)\n"
        "    if f and pathlib.Path(f).resolve().is_relative_to(src): print(pathlib.Path(f).resolve().relative_to(src.parent).as_posix())\n"
    )
    done = subprocess.run([sys.executable, "-P", "-c", code], capture_output=True, text=True, check=True, timeout=60)
    imported = done.stdout.split()
    assert imported and all(path.startswith(node.GATE_FILE_PREFIXES) for path in imported), [p for p in imported if not p.startswith(node.GATE_FILE_PREFIXES)]


def test_a_named_agents_app_can_block_but_never_approve_in_nn_review1s_place():
    # A switched agent reviews as nn-NAME[bot], which GitHub marks NONE: its change request must still block.
    blocked = find_reasons(pr(), [review(BOT, "APPROVED"), review("nn-tools-manager[bot]", "CHANGES_REQUESTED")], [check()])
    assert blocked == ["nn-tools-manager[bot] requested changes"]
    assert "no approval from nn-review1[bot]" in find_reasons(pr(), [review("nn-tools-manager[bot]", "APPROVED")], [check()])[0]
    # Some other App, or a User named like one, still doesn't count.
    assert find_reasons(pr(), [review(BOT, "APPROVED"), review("other-app[bot]", "CHANGES_REQUESTED")], [check()]) == []


def test_a_deleted_accounts_review_neither_approves_nor_blocks():
    ghost_block = review("someone", "CHANGES_REQUESTED", at="2026-12-08T11:00:00Z") | {"user": None}
    assert find_reasons(pr(), [review(BOT, "APPROVED"), ghost_block], [check()]) == []
    blockers = find_reasons(pr(), [review(BOT, "APPROVED") | {"user": None}], [check()])
    assert any("no approval from" in b for b in blockers)


def test_a_pr_by_a_deleted_account_is_still_judged():
    assert find_reasons(pr() | {"user": None}, [review(BOT, "APPROVED")], [check()]) == []


class PagingGh(FakeGh):
    """Gives check runs in pages, as GitHub does: 30 per page, or as many as per_page asks, up to 100."""

    def __init__(self, the_pr, reviews, checks, total_count=None):
        super().__init__(the_pr, reviews, checks)
        self.checks = checks
        self.total_count = len(checks) if total_count is None else total_count

    def __call__(self, args, env):
        path = next(a for a in args if a.startswith("repos/"))
        if "/check-runs" not in path:
            return super().__call__(args, env)
        self.calls.append((args, env.get("GH_TOKEN")))
        asked = " ".join(args)
        size = min(int(found[1]) if (found := re.search(r"\bper_page=(\d+)", asked)) else 30, 100)
        first = int(found[1]) if (found := re.search(r"\bpage=(\d+)", asked)) else 1
        last = max(first, -(-len(self.checks) // size)) if "--paginate" in args else first
        pages = [{"total_count": self.total_count, "check_runs": self.checks[(n - 1) * size : n * size]} for n in range(first, last + 1)]
        return json.dumps(pages) if "--slurp" in args else "".join(json.dumps(page) for page in pages)


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("base", ["main", "release"])
def test_a_pr_that_conflicts_with_its_base_is_blocked_and_told_to_merge_it(combined_tests, base, dry_run):
    the_pr = pr() | {"mergeable": False}
    the_pr["base"]["ref"] = base
    gh = FakeGh(the_pr, [review(BOT, "APPROVED", body=marker(base=base))], [check()])
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh, dry_run=dry_run)
    assert result.output_state == "blocked" and result.changed is False
    assert len(result.reasons) == 1 and base in result.reasons[0] and "merge" in result.reasons[0] and "into the branch" in result.reasons[0]
    assert combined_tests["calls"] == [] and not is_merge_called(gh)


def test_a_conflict_is_named_too_when_github_started_no_checks_for_it():
    """GitHub starts no checks for a PR that conflicts. The missing checks alone would send its author the wrong way."""
    gh = FakeGh(pr() | {"mergeable": False}, [review(BOT, "APPROVED")], [])
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.output_state == "blocked"
    assert any("main" in reason and "into the branch" in reason for reason in result.reasons)
    assert any("check" in reason for reason in result.reasons)


@pytest.mark.parametrize("mergeable", [True, None])
def test_a_pr_that_github_does_not_say_conflicts_goes_on_to_the_combined_test(combined_tests, mergeable):
    gh = FakeGh(pr() | {"mergeable": mergeable}, [review(BOT, "APPROVED")], [check()])
    assert merge_pull_request(REPO, 7, "merge-token", gh=gh).output_state == "merged"
    assert len(combined_tests["calls"]) == 1


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("base", ["main", "release"])
def test_without_checks_a_pr_that_may_conflict_is_told_so(combined_tests, base, dry_run):
    """GitHub starts no checks for a PR that conflicts, and may not know yet that it does."""
    the_pr = pr() | {"mergeable": None}
    the_pr["base"]["ref"] = base
    gh = FakeGh(the_pr, [review(BOT, "APPROVED", body=marker(base=base))], [])
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh, dry_run=dry_run)
    assert result.output_state == "blocked" and result.changed is False
    assert any("check" in reason for reason in result.reasons)
    assert any("conflict" in reason and base in reason for reason in result.reasons)
    assert combined_tests["calls"] == [] and not is_merge_called(gh)


@pytest.mark.parametrize(("first", "second", "conflicts"), [(None, False, True), (True, False, True), (False, True, False)])
def test_the_second_reading_of_the_pr_decides_whether_it_conflicts(combined_tests, first, second, conflicts):
    """GitHub often works out whether a PR conflicts only after the first question."""

    class TwoReadingsGh(FakeGh):
        def __call__(self, args, env):
            answer = super().__call__(args, env)
            if f"repos/{REPO}/pulls/7" in args:
                self.responses[f"repos/{REPO}/pulls/7"] = pr() | {"mergeable": second}
            return answer

    gh = TwoReadingsGh(pr() | {"mergeable": first}, [review(BOT, "APPROVED")], [check()])
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.output_state == ("blocked" if conflicts else "merged")
    assert any("main" in reason and "into the branch" in reason for reason in result.reasons) is conflicts
    assert len(combined_tests["calls"]) == (0 if conflicts else 1)


def run_of(run_id, conclusion="success", app=1, name="lint-and-test"):
    """One of several runs of a check. Without a conclusion it is still running. app is its GitHub App's id, or None."""
    status = "completed" if conclusion else "in_progress"
    return check(name, status, conclusion) | {"id": run_id, "app": None if app is None else {"id": app}}


@pytest.mark.parametrize("newest_first", [False, True])
@pytest.mark.parametrize("runs_between", [0, 100])
@pytest.mark.parametrize(
    ("runs", "blocked_by"),
    [
        ([run_of(9, "failure"), run_of(10)], None),
        ([run_of(9, "cancelled"), run_of(10, "skipped")], None),
        ([run_of(9, None), run_of(10)], None),
        ([run_of(8), run_of(9, "failure"), run_of(10)], None),
        ([run_of(9), run_of(10, "failure")], "failure"),
        ([run_of(9), run_of(10, None)], "in_progress"),
        ([run_of(9, "failure"), run_of(10, None)], "in_progress"),
        ([run_of(8, "failure"), run_of(9), run_of(10, "cancelled")], "cancelled"),
    ],
)
def test_only_the_latest_run_of_a_repeated_check_counts(runs, blocked_by, runs_between, newest_first):
    """After a PR is closed and reopened, GitHub lists the runs of both check suites. They can be on different pages."""
    others = [run_of(1000 + n, name=f"passed-{n}") for n in range(runs_between)]
    checks = [runs[0], *others, *runs[1:]]
    gh = PagingGh(pr(), [review(BOT, "APPROVED")], checks[::-1] if newest_first else checks)
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.output_state == ("blocked" if blocked_by else "merged"), result.reasons
    assert is_merge_called(gh) is (blocked_by is None)
    if blocked_by:
        assert len(result.reasons) == 1 and "lint-and-test" in result.reasons[0] and blocked_by in result.reasons[0]


@pytest.mark.parametrize("newest_first", [False, True])
@pytest.mark.parametrize("newer", [run_of(10, app=2), run_of(10, app=None), run_of(10, name="lint")])
def test_a_newer_run_of_another_app_or_name_does_not_replace_a_failed_run(newer, newest_first):
    checks = [run_of(9, "failure"), newer]
    reasons = find_reasons(pr(), [review(BOT, "APPROVED")], checks[::-1] if newest_first else checks)
    assert len(reasons) == 1 and "lint-and-test" in reasons[0] and "failure" in reasons[0]


@pytest.mark.parametrize("bad", [{"conclusion": "failure"}, {"conclusion": "cancelled"}, {"status": "in_progress", "conclusion": None}])
@pytest.mark.parametrize("passed_before", [30, 100])
def test_a_check_run_on_a_later_page_blocks(combined_tests, passed_before, bad):
    checks = [*(check(f"passed-{n}") for n in range(passed_before)), check("the-late-one", **bad)]
    gh = PagingGh(pr(), [review(BOT, "APPROVED")], checks)
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.output_state == "blocked" and result.changed is False
    assert len(result.reasons) == 1 and "the-late-one" in result.reasons[0] and (bad["conclusion"] or bad["status"]) in result.reasons[0]
    assert combined_tests["calls"] == [] and not is_merge_called(gh)


def test_a_pr_with_many_passed_check_runs_merges():
    gh = PagingGh(pr(), [review(BOT, "APPROVED")], [check(f"passed-{n}") for n in range(250)])
    assert merge_pull_request(REPO, 7, "merge-token", gh=gh).output_state == "merged"


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize(("listed", "total_count"), [(1, 2), (0, 1), (100, 101)])
def test_fewer_check_runs_than_github_counts_is_an_error(capsys, listed, total_count, dry_run):
    gh = PagingGh(pr(), [review(BOT, "APPROVED")], [check(f"passed-{n}") for n in range(listed)], total_count=total_count)
    argv = [REPO, "7", "--app", "nn-merge", *(["--dry-run"] if dry_run else [])]
    code, output, _ = run_cli(capsys, argv, gh=gh)
    assert code == 2 and output["output_state"] == "error" and output["changed"] is False and output["reasons"]
    assert not is_merge_called(gh)


def codex_marker(sha=HEAD, base="main", verdict="approve", model=" model=some-model"):
    return f"**Codex review.**\n<!-- pull_request_codex_review sha={sha} base={base} verdict={verdict}{model} -->"


@pytest.mark.parametrize(
    ("approval", "expected"),
    [
        ({"body": codex_marker()}, "merged"),
        ({"body": codex_marker(model="")}, "merged"),
        ({"body": "Looks good, no marker."}, "merged"),
        ({"body": codex_marker(sha="b" * 40)}, "merged"),  # only the marker's base matters
        ({"body": codex_marker(verdict="request_changes")}, "merged"),
        ({"body": codex_marker(base="design_to_main_manager/stack-base")}, "blocked"),
        ({"body": codex_marker(base="design_to_main_manager/stack-base", model="")}, "blocked"),
        ({"body": codex_marker(base="main-2")}, "blocked"),
        ({"body": codex_marker(), "commit": "b" * 40}, "blocked"),
    ],
)
def test_codexs_approval_of_a_gate_file_counts_only_for_this_head_and_base(approval, expected):
    """An approval given while the PR was based on another branch covered other changes."""
    gh = FakeGh(pr(), [review(BOT, "APPROVED"), review("nn-codex", "APPROVED", **approval)], [check()])
    gh.responses[f"repos/{REPO}/pulls/7/files?per_page=100"] = [[{"filename": "uv.lock"}]]
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.output_state == expected and is_merge_called(gh) is (expected == "merged")
    if expected == "blocked":
        assert len(result.reasons) == 1 and all(name in result.reasons[0] for name in ("uv.lock", "nn-agy", "nn-codex"))


def test_codexs_approval_against_another_base_does_not_hide_agys():
    reviews = [review(BOT, "APPROVED"), review("nn-codex", "APPROVED", body=codex_marker(base="old")), review("nn-agy", "APPROVED", body=agy_marker())]
    gh = FakeGh(pr(), reviews, [check()])
    gh.responses[f"repos/{REPO}/pulls/7/files?per_page=100"] = [[{"filename": "uv.lock"}]]
    assert merge_pull_request(REPO, 7, "merge-token", gh=gh).output_state == "merged"


@pytest.mark.parametrize(
    ("state", "expected"),
    [("success", True), ("skipped", True), ("neutral", True), ("cancelled", False), ("timed_out", False), ("action_required", False), ("stale", False)],
)
def test_only_success_skipped_and_neutral_checks_pass(state, expected):
    reasons = find_reasons(pr(), [review(BOT, "APPROVED")], [check(), check("the-other", conclusion=state)])
    assert (reasons == []) is expected
    assert expected or (len(reasons) == 1 and "the-other" in reasons[0] and state in reasons[0])


def test_every_reason_is_listed_at_once():
    reviews = [review(BOT, "APPROVED", commit="b" * 40), review("nn-agy", "CHANGES_REQUESTED", commit="b" * 40)]
    checks = [check("unit", conclusion="failure"), check("lint", status="queued", conclusion=None)]
    reasons = "\n".join(find_reasons(pr(draft=True) | {"mergeable": False}, reviews, checks))
    for expected in ("draft", "unit", "failure", "lint", "queued", "nn-agy", BOT, HEAD[:7], "into the branch"):
        assert expected in reasons


@pytest.mark.parametrize("association", ["OWNER", "MEMBER", "COLLABORATOR"])
def test_our_own_peoples_change_request_blocks_even_on_an_older_commit(association):
    objection = review("someone", "CHANGES_REQUESTED", commit="b" * 40, association=association)
    assert any("someone" in reason for reason in find_reasons(pr(), [review(BOT, "APPROVED"), objection], [check()]))


@pytest.mark.parametrize("association", ["NONE", "CONTRIBUTOR", "FIRST_TIME_CONTRIBUTOR", "FIRST_TIMER", "MANNEQUIN"])
def test_everyone_elses_change_request_is_ignored(association):
    objection = review("someone", "CHANGES_REQUESTED", association=association)
    assert find_reasons(pr(), [review(BOT, "APPROVED"), objection], [check()]) == []


@pytest.mark.parametrize("login", ["nn-agy", BOT])
@pytest.mark.parametrize(
    ("states", "blocks"),
    [
        (["CHANGES_REQUESTED", "APPROVED"], False),
        (["APPROVED", "CHANGES_REQUESTED"], True),
        (["CHANGES_REQUESTED", "COMMENTED"], True),
        (["CHANGES_REQUESTED", "APPROVED", "COMMENTED"], False),
    ],
)
def test_a_reviewers_latest_verdict_by_time_counts_whatever_the_order(login, states, blocks):
    reviews = [review(login, state, at=f"2026-12-08T1{hour}:00:00Z") for hour, state in enumerate(states)]
    others = [] if login == BOT else [review(BOT, "APPROVED")]
    for listed in (reviews, reviews[::-1]):
        assert any(login in reason for reason in find_reasons(pr(), [*others, *listed], [check()])) is blocks


def test_a_dismissed_change_request_no_longer_blocks():
    dismissed = [review("nn-agy", "CHANGES_REQUESTED"), review("nn-agy", "DISMISSED", at="2026-12-08T11:00:00Z")]
    assert find_reasons(pr(), [review(BOT, "APPROVED"), *dismissed], [check()]) == []


def test_reviews_on_a_later_page_count():
    gh = FakeGh(pr(), [], [check()])
    gh.responses[f"repos/{REPO}/pulls/7/reviews"] = [[review(BOT, "APPROVED")], [review("nn-agy", "CHANGES_REQUESTED")]]
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.output_state == "blocked" and any("nn-agy" in reason for reason in result.reasons)


@pytest.mark.parametrize("author", ["nn-codex", "nn-agy"])
def test_the_authors_own_approval_of_a_protected_file_does_not_count(author):
    approval = review(author, "APPROVED", body=agy_marker() if author == "nn-agy" else "")
    for the_author, expected in ((author, "blocked"), ("mac-claude", "merged")):
        gh = FakeGh(pr(author=the_author), [review(BOT, "APPROVED"), approval], [check()])
        gh.responses[f"repos/{REPO}/pulls/7/files?per_page=100"] = [[{"filename": "uv.lock"}]]
        assert merge_pull_request(REPO, 7, "merge-token", gh=gh, dry_run=True).output_state == expected


def test_an_agy_approval_without_a_marker_names_the_command_that_agy_must_run():
    gh = FakeGh(pr(), [review(BOT, "APPROVED"), review("nn-agy", "APPROVED")], [check()])
    gh.responses[f"repos/{REPO}/pulls/7/files?per_page=100"] = [[{"filename": "uv.lock"}]]
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh, dry_run=True)
    assert result.output_state == "blocked"
    assert any(f"pull_request_agy_review 7 --repo {REPO}" in reason for reason in result.reasons)


PROTECTED = [
    "AGENTS.md",
    "pyproject.toml",
    "uv.lock",
    ".github/workflows/new.yml",
    ".agents/skills/merge/new.md",
    "src/nn/design_to_main/merge/pull_request_merge/new.py",
    "src/nn/design_to_main/merge/merge_gate/new.py",
    "src/nn/design_to_main/git_and_github/pull_request_workflow_push/new.py",
    "src/nn/design_to_main/code_review/pull_request_mini_agent_review/new.py",
    "src/nn/design_to_main/code_review/pull_request_codex_review/new.py",
    "src/nn/design_to_main/code_review/pull_request_agy_review/new.py",
    "src/nn/design_to_main/code_review/pull_request_review/new.py",
    "src/nn/design_to_main/code_review/pull_request_second_family_review__common.py",
    "src/nn/design_to_main/code_review/code_review__mini_agent_setup.json",
    "src/nn/identity_and_security/github_token_mint/new.py",
    "src/nn/identity_and_security/github_account_token_store/new.py",
    "src/nn/identity_and_security/mac_requests/new.py",
    "src/nn/identity_and_security/github_tokens__common.py",
    "src/nn/agent_systems/mini_agents/mini_agent_start/new.py",
    "src/nn/operations/maintenance/mac_files_push/new.py",
    "src/nn/operations/maintenance/ned_box_records_fetch/new.py",
    "src/nn/operations/__init__.py",
    "src/nn/operations/maintenance/__init__.py",
    "src/nn/common/claude_api_price__common.py",
    "src/nn/common/prompt_file__common.py",
    "src/nn/__init__.py",
    "src/nn/pull_requests/new.py",
    "src/nn/merge_gate/new.py",
    "src/nn/github_tokens/new.py",
    "src/nn/mac_requests/new.py",
    "src/nn/mini_agents/new.py",
    "src/nn/claude_api_price__shared.py",
    "src/nn/prompt_file__shared.py",
    "src/nn/design_to_main/code_review/pull_request_second_family_review__shared.py",
    "src/nn/identity_and_security/github_tokens__shared.py",
]


@pytest.mark.parametrize("how", ["changed", "renamed away", "renamed to it"])
def test_every_protected_path_needs_a_second_family_under_its_old_or_new_name(how):
    missed = []
    for path in PROTECTED:
        file = {
            "changed": {"filename": path},
            "renamed away": {"filename": "src/nn/ordinary.py", "previous_filename": path},
            "renamed to it": {"filename": path, "previous_filename": "src/nn/ordinary.py"},
        }[how]
        gh = FakeGh(pr() | {"changed_files": 101}, [review(BOT, "APPROVED")], [check()])
        # The protected file is the last of 101, on GitHub's second page.
        gh.responses[f"repos/{REPO}/pulls/7/files?per_page=100"] = [[{"filename": f"docs/{n}.md"} for n in range(100)], [file]]
        result = merge_pull_request(REPO, 7, "merge-token", gh=gh, dry_run=True)
        if result.output_state != "blocked" or not all(name in result.reasons[0] for name in (path, "nn-agy", "nn-codex")):
            missed.append(path)
    assert missed == []


@pytest.mark.parametrize(
    "path",
    ["docs/AGENTS.md", "src/pyproject.toml", "src/nn/design_to_main/merge/docs/notes.md", "src/nn/operations/uv.lock", "src/nn/operations/maintenance/new.py"],
)
def test_an_ordinary_file_needs_no_second_family(path):
    gh = FakeGh(pr(), [review(BOT, "APPROVED")], [check()])
    gh.responses[f"repos/{REPO}/pulls/7/files?per_page=100"] = [[{"filename": path}]]
    assert merge_pull_request(REPO, 7, "merge-token", gh=gh, dry_run=True).output_state == "merged"


def ready_gh(**changes):
    return FakeGh(pr() | changes, [review(BOT, "APPROVED")], [check()])


@pytest.mark.parametrize("dry_run", [False, True])
def test_a_conflict_found_by_the_combined_test_blocks(combined_tests, dry_run):
    combined_tests["results"] = [CombinedTestResult("conflict", MAIN, ["conflicts in a.py"])]
    gh = ready_gh()
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh, dry_run=dry_run)
    assert (result.output_state, result.changed, result.reasons) == ("blocked", False, ["conflicts in a.py"]) and not is_merge_called(gh)


def move_head(gh):
    gh.responses[f"repos/{REPO}/pulls/7"] = pr() | {"head": pr()["head"] | {"sha": "9" * 40}}
    gh.responses[f"repos/{REPO}/pulls/7/reviews"] = [[review(BOT, "APPROVED", commit="9" * 40)]]
    gh.responses[f"repos/{REPO}/commits/{'9' * 40}/check-runs"] = gh.responses[f"repos/{REPO}/commits/{HEAD}/check-runs"]


def make_draft(gh):
    gh.responses[f"repos/{REPO}/pulls/7"] = pr(draft=True)


def close(gh):
    gh.responses[f"repos/{REPO}/pulls/7"] = pr(state="closed")


def dismiss_approval(gh):
    gh.responses[f"repos/{REPO}/pulls/7/reviews"] = [[review(BOT, "APPROVED"), review(BOT, "DISMISSED", at="2026-12-08T11:00:00Z")]]


def fail_check(gh):
    gh.responses[f"repos/{REPO}/commits/{HEAD}/check-runs"] = {"total_count": 1, "check_runs": [check(conclusion="failure")]}


def request_changes(gh):
    gh.responses[f"repos/{REPO}/pulls/7/reviews"] = [[review(BOT, "APPROVED"), review("nn-agy", "CHANGES_REQUESTED")]]


def start_to_conflict(gh):
    gh.responses[f"repos/{REPO}/pulls/7"] = pr() | {"mergeable": False}


def move_base(gh):
    gh.responses[f"repos/{REPO}/git/ref/heads/main"] = {"object": {"sha": "e" * 40}}


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("change", [move_head, make_draft, close, dismiss_approval, fail_check, request_changes, start_to_conflict, move_base])
def test_a_pr_that_changes_while_it_is_tested_is_not_merged(monkeypatch, change, dry_run):
    """An approved and green new head was still not the one that was tested."""
    gh, tests = ready_gh(), []

    def test_then_change(*_args, **_options):
        tests.append(change(gh))
        return CombinedTestResult("passed", MAIN)

    monkeypatch.setattr(node, "run_pull_request_combined_test", test_then_change)
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh, dry_run=dry_run)
    assert result.output_state == "blocked" and result.changed is False and result.reasons and result.planned_actions == []
    assert len(tests) == 1 and not is_merge_called(gh)


def set_wait_limit(monkeypatch, wait=30):
    """Wait this many seconds for the lock."""
    monkeypatch.setattr(node, "PULL_REQUEST_MERGE_WAIT_LIMIT_S", wait)
    # A waiting run then tries for the lock again after 0.02 seconds, not 1 (section 7.1 of the contract).
    monkeypatch.setattr(node, "time", SimpleNamespace(monotonic=time.monotonic, sleep=lambda _seconds: time.sleep(0.02)))


@pytest.mark.parametrize("second_is_dry_run", [False, True])
def test_only_one_pr_is_tested_and_merged_at_a_time(monkeypatch, tmp_path, second_is_dry_run):
    second, tested = {}, []

    def start_others(_repo, number, *_args, **_options):
        tested.append(number)
        if not second:
            second["waiting"] = None
            with monkeypatch.context() as short_wait:
                set_wait_limit(short_wait, wait=0.2)
                second["waiting"] = merge_pull_request(REPO, 8, "merge-token", gh=second_gh, dry_run=second_is_dry_run)
            second["not ready"] = merge_pull_request(REPO, 7, "merge-token", gh=FakeGh(pr(draft=True), [], []))
        return CombinedTestResult("passed", MAIN)

    monkeypatch.setattr(node, "run_pull_request_combined_test", start_others)
    second_gh = ready_gh(number=8)
    second_gh.responses = {path.replace("/pulls/7", "/pulls/8"): answer for path, answer in second_gh.responses.items()}
    assert merge_pull_request(REPO, 7, "merge-token", gh=ready_gh()).output_state == "merged"
    assert second["waiting"].output_state == "blocked" and second["waiting"].changed is False and not is_merge_called(second_gh)
    assert any("draft" in reason for reason in second["not ready"].reasons)  # it doesn't wait to say so
    assert tested == [7]  # PR 8 wasn't tested while PR 7 held the lock
    # The lock file stays, and doesn't stop the next run.
    assert (tmp_path / ".local/state/pull_request_merge/nedsnodes-NN.lock").exists()
    assert merge_pull_request(REPO, 7, "merge-token", gh=ready_gh()).output_state == "merged"


def test_a_run_that_waited_for_the_lock_goes_on_with_all_of_its_test_time(monkeypatch):
    set_wait_limit(monkeypatch)
    results, started, lock_held_until, second_test = [], threading.Event(), [], []

    def test(_repo, _number, _head, _base, limit_s):
        if started.is_set():
            second_test.append((time.monotonic(), limit_s))
        else:
            started.set()
            thread.start()
            thread.join(0.2)
            assert thread.is_alive() and results == []
            lock_held_until.append(time.monotonic())
        return CombinedTestResult("passed", MAIN)

    monkeypatch.setattr(node, "run_pull_request_combined_test", test)
    thread = threading.Thread(target=lambda: results.append(merge_pull_request(REPO, 7, "merge-token", gh=ready_gh()).output_state))
    assert merge_pull_request(REPO, 7, "merge-token", gh=ready_gh()).output_state == "merged"
    thread.join(20)
    assert results == ["merged"]
    # The second run got the lock after lock_held_until, so its test may lack only the time since then, not the wait.
    [(began, limit_s)] = second_test
    assert node.PULL_REQUEST_MERGE_TEST_LIMIT_S - (began - lock_held_until[0]) <= limit_s <= node.PULL_REQUEST_MERGE_TEST_LIMIT_S


def test_the_wait_for_the_lock_is_counted_from_its_own_start(monkeypatch):
    """Slow answers from GitHub before the wait must not shorten it."""
    set_wait_limit(monkeypatch)
    second = {}

    class SlowGh(FakeGh):
        def __call__(self, args, env):
            if not self.calls:
                time.sleep(0.3)
            answer = super().__call__(args, env)
            second["last answer"] = time.monotonic()
            return answer

    def start_second(*_args, **_options):
        with monkeypatch.context() as short_wait:
            set_wait_limit(short_wait, wait=0.2)
            second["result"] = merge_pull_request(REPO, 7, "merge-token", gh=SlowGh(pr(), [review(BOT, "APPROVED")], [check()]))
            second["gave up"] = time.monotonic()
        return CombinedTestResult("passed", MAIN)

    monkeypatch.setattr(node, "run_pull_request_combined_test", start_second)
    assert merge_pull_request(REPO, 7, "merge-token", gh=ready_gh()).output_state == "merged"
    assert second["result"].output_state == "blocked" and second["result"].changed is False
    assert second["gave up"] - second["last answer"] >= 0.2


def test_the_test_time_starts_after_the_protected_files_are_compared(monkeypatch):
    compared, tests = [], []

    def compare_slowly(_folder, _prefixes):
        time.sleep(0.2)
        compared.append(time.monotonic())
        return []

    def test(_repo, _number, _head, _base, limit_s):
        tests.append((time.monotonic(), limit_s))
        return CombinedTestResult("passed", MAIN)

    monkeypatch.setattr(node, "find_newer_nn_files", compare_slowly)
    monkeypatch.setattr(node, "run_pull_request_combined_test", test)
    assert merge_pull_request(REPO, 7, "merge-token", gh=ready_gh()).output_state == "merged"
    [(began, limit_s)] = tests
    assert node.PULL_REQUEST_MERGE_TEST_LIMIT_S - (began - compared[0]) <= limit_s <= node.PULL_REQUEST_MERGE_TEST_LIMIT_S


def test_the_time_limits_are_those_of_the_contract():
    assert (node.PULL_REQUEST_MERGE_WAIT_LIMIT_S, node.PULL_REQUEST_MERGE_TEST_LIMIT_S) == (1800, 480)


FIELDS = {"output_state", "repo", "number", "reasons", "warnings", "dry_run", "changed", "planned_actions", "merged_sha", "branch_deleted"}


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("state", ["merged", "blocked", "error"])
def test_stdout_always_has_every_field(capsys, state, dry_run):
    gh = {"merged": ready_gh(), "blocked": ready_gh(draft=True), "error": FakeGh(pr(), [], [], fail_on="/reviews")}[state]
    _, output, err = run_cli(capsys, [REPO, "7", "--app", "nn-merge", *(["--dry-run"] if dry_run else [])], gh=gh)
    assert set(output) >= FIELDS and (output["output_state"], output["repo"], output["number"], output["dry_run"]) == (state, REPO, 7, dry_run)
    assert all(isinstance(text, str) for name in ("reasons", "warnings", "planned_actions") for text in output[name])
    assert bool(output["planned_actions"]) is (state == "merged" and dry_run)
    if state != "merged":
        assert output["reasons"] and output["merged_sha"] is None and output["branch_deleted"] is False and output["changed"] is False
        assert len(err.splitlines()) == 1 and state in err and output["reasons"][0] in err


def test_protected_files_that_cannot_be_compared_are_an_error(monkeypatch, capsys, combined_tests):
    def cannot_tell(_folder, _prefixes):
        raise CombinedTestNotRunError("that commit isn't on GitHub")

    monkeypatch.setattr(node, "find_newer_nn_files", cannot_tell)
    gh = ready_gh()
    code, output, _ = run_cli(capsys, [REPO, "7", "--app", "nn-merge"], gh=gh)
    assert code == 2 and output["changed"] is False and "that commit isn't on GitHub" in output["reasons"][0]
    assert combined_tests["calls"] == [] and not is_merge_called(gh)


def test_a_base_that_changes_while_the_pr_is_read_is_an_error():
    class RetargetedGh(FakeGh):
        def __call__(self, args, env):
            answer = super().__call__(args, env)
            if f"repos/{REPO}/pulls/7" in args:
                self.responses[f"repos/{REPO}/pulls/7"] = pr() | {"base": pr()["base"] | {"ref": "release"}}
            return answer

    gh = RetargetedGh(pr(), [review(BOT, "APPROVED")], [check()])
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.output_state == "error" and result.changed is False and result.reasons and not is_merge_called(gh)
