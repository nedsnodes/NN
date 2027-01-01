import itertools
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from nn.design_to_main.merge.pull_request_merge import pull_request_merge as node
from nn.design_to_main.merge.pull_request_merge.pull_request_combined_test import CombinedTestResult
from nn.design_to_main.merge.pull_request_merge.pull_request_merge import merge_pull_request
from nn.design_to_main.merge.pull_request_merge.pull_request_merge_blockers__common import GhError, GhTimeoutError
from nn.design_to_main.merge.pull_request_merge.tests.pull_request_merge_fakes__common import (
    APPROVALS,
    BOT,
    HEAD,
    MAIN,
    MERGE_SETTINGS,
    NN_GDOCS_FILE,
    PULLS,
    REPO,
    SECOND_APPROVAL,
    FakeGh,
    agy_marker,
    answer_in_pages,
    changed_file,
    check,
    comment,
    find_path,
    marker,
    move_base,
    nn_gdocs_line,
    nn_gdocs_result,
    pr,
    review,
)

pytestmark = pytest.mark.usefixtures("combined_tests")


def find_reasons(the_pr, reviews, checks):
    """Why the PR isn't ready. An empty list means that a dry run would merge it."""
    result = merge_pull_request(REPO, 7, "merge-token", gh=FakeGh(the_pr, reviews, checks), dry_run=True)
    assert result.output_state == ("blocked" if result.reasons else "merged"), result.reasons
    return result.reasons


def test_approved_by_the_review_app_with_green_checks_is_ready():
    assert find_reasons(pr(), APPROVALS, [check()]) == []


@pytest.mark.parametrize(
    "body",
    [
        f"ok\n{marker(base='agent-ops-manager/stack-base')}",
        "ok, no marker",
        f"quoted {marker()} in the summary\n_footer_",
        f"ok\n{marker(sha='c' * 40)}",
        f"ok\n{marker(verdict='request_changes')}",
    ],
)
def test_the_review_apps_approval_must_name_the_head_and_current_base(body):
    """A stacked PR approved against its old base and then retargeted to main keeps its head, not its approval."""
    [reason] = find_reasons(pr(), [review(BOT, "APPROVED", body=body), SECOND_APPROVAL], [check()])
    assert all(named in reason for named in (BOT, HEAD[:7], f"nn-merge-gate run_reviews 7 --repo {REPO}")), reason


@pytest.mark.parametrize(
    "the_pr, reviews, checks, expected",
    [
        (pr(state="closed"), APPROVALS, [check()], "PR is closed, not open"),
        (pr(draft=True), APPROVALS, [check()], "PR is a draft"),
        (pr(), [], [check()], "no approval from nn-review1[bot]"),
        (pr(), [review("mac-claude", "APPROVED")], [check()], "no approval from nn-review1[bot]"),
        (pr(), [review("nn-agy", "APPROVED")], [check()], "no approval from nn-review1[bot]"),
        (pr(), [*APPROVALS, review(BOT, "DISMISSED", at="2026-12-08T11:00:00Z")], [check()], "review was dismissed"),
        (pr(), [review(BOT, "APPROVED", commit="b" * 40)], [check()], "is for an older commit"),
        (pr(), APPROVALS, [], "no status checks ran"),
        (pr(), APPROVALS, [check(status="in_progress", conclusion=None)], "is still in_progress"),
        (pr(), APPROVALS, [check(conclusion="failure")], "concluded failure"),
        (
            pr(),
            [*APPROVALS, review("mac-codex", "CHANGES_REQUESTED")],
            [check()],
            "mac-codex requested changes",
        ),
    ],
)
def test_each_reason_to_wait_is_reported(the_pr, reviews, checks, expected):
    blockers = find_reasons(the_pr, reviews, checks)
    assert any(expected in b for b in blockers), blockers


def test_ready_pr_is_squash_merged_with_the_head_pinned_and_its_branch_deleted():
    gh = FakeGh(pr(), APPROVALS, [check()])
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
    gh = FakeGh(pr(), APPROVALS, [check()])
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh, dry_run=dry_run)
    assert result.output_state == "blocked" and result.reasons == ["why it did not pass"] and result.changed is False
    assert combined_tests["calls"] == [(REPO, 7, HEAD, "main")]
    assert not is_merge_called(gh)


def test_a_run_goes_on_with_its_own_code_when_nns_main_moves(monkeypatch, tmp_path):
    """It starts no program to look at NN's main, where the rules may have changed since."""
    looked = tmp_path / "looked"
    git = tmp_path / "bin" / "git"
    git.parent.mkdir()
    git.write_text(f"#!/bin/sh\necho x >> '{looked}'\nexit 1\n")
    git.chmod(0o755)
    monkeypatch.setenv("PATH", str(git.parent))
    new_main = "e" * 40
    gh = FakeGh(pr(), APPROVALS, [check()])

    def test_with_the_new_main(*_args, **_options):
        gh.responses[f"repos/{REPO}/git/ref/heads/main"] = {"object": {"sha": new_main}}
        return CombinedTestResult("passed", new_main)

    monkeypatch.setattr(node, "run_pull_request_combined_test", test_with_the_new_main)
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.output_state == "merged", result.reasons
    assert is_merge_called(gh) and not looked.exists()


def is_delete_called(gh):
    return any("graphql" in args for args, _ in gh.calls)


def find_delete_command(warning):
    [command] = re.findall(r"git push .*?(?= \. |$)", warning, re.MULTILINE)
    return command


def find_look_command(warning):
    [command] = re.findall(r"git ls-remote \S+ \S+", warning)
    return command


def assert_says_to_list_again_before_deleting(warning):
    """Another PR may have been based on the branch since, and deleting the branch would close it."""
    in_order = ["gh pr edit", f"gh pr list --repo {REPO} --base claude/topic", find_delete_command(warning)]
    assert re.search(".*".join(re.escape(command) for command in in_order), warning), warning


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
    reviews = [review(BOT, "APPROVED", body=marker(base=base)), SECOND_APPROVAL]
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
    gh = FakeGh(pr(), APPROVALS, [check()], pulls_error=error)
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
    gh = FakeGh(pr(), APPROVALS, [check()])

    def open_a_pr_meanwhile(*_args, **_options):
        gh.open_prs[8] = "claude/topic"
        return CombinedTestResult("passed", MAIN)

    monkeypatch.setattr(node, "run_pull_request_combined_test", open_a_pr_meanwhile)
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh, dry_run=dry_run)
    assert result.output_state == "merged" and not result.branch_deleted and not is_delete_called(gh)
    assert any("8" in warning and "claude/topic" in warning for warning in result.warnings)
    assert not any("delete" in action for action in result.planned_actions)


def test_open_prs_with_other_bases_do_not_keep_the_branch():
    gh = FakeGh(pr(), APPROVALS, [check()], open_prs={8: "main", 9: "claude/topic-2"})
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.branch_deleted is True and is_delete_called(gh) and result.warnings == []


@pytest.mark.parametrize("why", ["newer commits", GhError("gh: Bad Gateway (HTTP 502)"), GhTimeoutError("timed out")])
def test_a_failed_deletion_gives_a_warning_that_says_how_to_look_and_what_to_do(why):
    """Somebody may have pushed to the branch after the merge, or it may be gone although the call failed."""
    gh = FakeGh(pr(), APPROVALS, [check()], **({} if why == "newer commits" else {"fail_on": "graphql", "error": why}))
    if why == "newer commits":
        gh.newest_commits["claude/topic"] = "d" * 40
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert (result.output_state, result.changed, result.merged_sha, result.reasons) == ("merged", True, "c" * 40, [])
    assert result.branch_deleted is False and "claude/topic" in gh.newest_commits
    [warning] = result.warnings
    # First how to look, and then a line for each answer: nothing, the merged head or another commit.
    look, nothing, merged_head, another_commit = warning.splitlines()
    assert look.endswith(find_look_command(warning)), warning
    assert re.search("gone|deleted", nothing) and "author" in another_commit, warning
    # GitHub would close an open PR that is based on the branch, so its reader looks for those before deleting it.
    before, list_command, after = merged_head.partition(f"gh pr list --repo {REPO} --base claude/topic")
    assert HEAD in before and list_command and after.endswith(find_delete_command(warning)), warning


@pytest.mark.parametrize("why", [{"fail_on": "graphql"}, {"open_prs": {8: "claude/topic"}}, {"pulls_error": GhError("HTTP 502")}])
def test_the_commands_in_the_warning_find_the_branch_and_delete_it_only_at_the_merged_head(tmp_path, why):
    """Runs it with real Git. A folder stands in for github.com, and Git may use no network."""
    github, checkout = tmp_path / "github", tmp_path / "checkout"
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "GIT_ALLOW_PROTOCOL": "file", "GIT_TERMINAL_PROMPT": "0"}

    def run_git(*args):
        return subprocess.run(["git", *args], cwd=checkout, env=env, check=True, capture_output=True, text=True, timeout=30).stdout.strip()

    def commit():
        run_git("-c", "user.name=a", "-c", "user.email=a@example.com", "commit", "--allow-empty", "-m", "a commit")
        return run_git("rev-parse", "HEAD")

    checkout.mkdir()
    run_git("init", "--bare", str(github / f"{REPO}.git"))
    run_git("init")
    run_git("config", f"url.{github}/.insteadOf", "https://github.com/")
    run_git("remote", "add", "origin", f"https://github.com/{REPO}.git")
    merged_head, newer = commit(), commit()
    result = merge_pull_request(REPO, 7, "merge-token", gh=FakeGh(pr(), APPROVALS, [check()], **why))
    [warning] = result.warnings
    command = shlex.split(find_delete_command(warning).replace(HEAD, merged_head))
    if "fail_on" in why:
        look = shlex.split(find_look_command(warning))[1:]
        assert run_git(*look) == ""
        run_git("push", "origin", f"{newer}:refs/heads/claude/topic")
        assert run_git(*look).split() == [newer, "refs/heads/claude/topic"]
    for newest, is_kept in ((newer, True), (merged_head, False)):
        run_git("push", "--force", "origin", f"{newest}:refs/heads/claude/topic")
        pushed = subprocess.run(command, cwd=checkout, env=env, check=False, capture_output=True, text=True, timeout=30)
        assert (pushed.returncode != 0) is is_kept, pushed.stderr
        assert (newest in run_git("ls-remote", "origin", "refs/heads/claude/topic")) is is_kept


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("head_repo", ["someone/NN", None])
def test_a_forks_branch_is_left_alone_without_asking_or_warning(head_repo, dry_run):
    """Our own repo may have a branch of the same name, with PRs based on it. It has nothing to do with this PR."""
    gh = FakeGh(pr(head_repo=head_repo), APPROVALS, [check()], open_prs={8: "claude/topic"})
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
    gh = FakeGh(pr(), APPROVALS, [check()])
    code, output, err = run_cli(capsys, [REPO, "7", "--app", "nn-merge"], gh=gh)
    assert code == 0
    assert output["output_state"] == "merged" and output["changed"] is True and output["dry_run"] is False
    assert output["merged_sha"] == "c" * 40 and output["branch_deleted"] is True
    assert err == ""


@pytest.mark.parametrize(
    "why",
    [
        {"fail_on": "graphql"},
        {"open_prs": {8: "claude/topic"}},
        {"pulls_error": GhError("HTTP 502")},
    ],
)
def test_cli_merged_with_branch_left_warns_on_stderr_and_still_exits_0(capsys, why):
    gh = FakeGh(pr(), APPROVALS, [check()], **why)
    code, output, err = run_cli(capsys, [REPO, "7", "--app", "nn-merge"], gh=gh)
    assert code == 0 and output["changed"] is True and output["branch_deleted"] is False and output["reasons"] == []
    [warning] = output["warnings"]
    assert " ".join(warning.split()) in err and len(err.splitlines()) == 1
    assert is_delete_called(gh) is ("fail_on" in why)


@pytest.mark.parametrize("fail_on", ["check-runs", "/files", "/comments"])
def test_a_check_that_times_out_does_not_claim_a_merge_may_have_happened(capsys, fail_on):
    gh = FakeGh(pr(), APPROVALS, [check()], fail_on=fail_on, error=GhTimeoutError("timed out"))
    gh.files[7] = [changed_file()]
    code, output, _ = run_cli(capsys, [REPO, "7", "--app", "nn-merge"], gh=gh)
    assert code == 2 and output["changed"] is False
    assert "may have merged" not in output["reasons"][0]


def test_dry_run_of_a_ready_pr_lists_the_merge_and_delete_and_writes_nothing(capsys):
    gh = FakeGh(pr(), APPROVALS, [check()])
    code, output, err = run_cli(capsys, [REPO, "7", "--app", "nn-merge", "--dry-run"], gh=gh)
    assert code == 0
    assert output["output_state"] == "merged"
    assert output["dry_run"] is True and output["changed"] is True
    assert output["merged_sha"] is None and output["branch_deleted"] is False
    assert output["planned_actions"] == [
        f"squash-merge PR 7 in {REPO} at head {HEAD}",
        f"delete branch claude/topic in {REPO}",
    ]
    assert not is_merge_called(gh) and not is_delete_called(gh)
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
        super().__init__(pr(), APPROVALS, [check()], error=error)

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
    assert not is_delete_called(gh)


@pytest.mark.parametrize("status", [403, 405, 409])
def test_a_merge_call_that_github_refused_changed_nothing(capsys, status):
    gh = FailingMergeGh(GhError(f"gh: Pull Request is not mergeable, 502 (HTTP {status})"))
    code, output, _ = run_cli(capsys, [REPO, "7", "--app", "nn-merge"], gh=gh)
    assert code == 2 and output["output_state"] == "error" and output["changed"] is False
    assert f"HTTP {status}" in output["reasons"][0]
    assert sum("PUT" in args for args, _ in gh.calls) == 1
    assert not is_delete_called(gh)


def test_merge_put_timing_out_in_real_run_gh_reports_it_may_have_merged(monkeypatch):
    gh = FakeGh(pr(), APPROVALS, [check()])

    def fake_run(command, **options):
        if find_path(command).endswith("/merge"):
            raise subprocess.TimeoutExpired(command, 60)
        return subprocess.CompletedProcess(command, 0, gh(command[1:], {}), "")

    monkeypatch.setattr(subprocess, "run", fake_run)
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


@pytest.mark.parametrize(
    ("app_reviews", "is_new_review_needed"),
    [
        ([], True),
        ([review(BOT, "COMMENTED")], True),
        ([review(BOT, "APPROVED"), review(BOT, "DISMISSED", at="2026-12-08T11:00:00Z")], True),
        ([review(BOT, "APPROVED", commit="b" * 40)], True),
        ([review(BOT, "CHANGES_REQUESTED", commit="b" * 40)], True),
        ([review(BOT, "CHANGES_REQUESTED")], False),  # no reviewer reviews a commit twice, so the command would do nothing
    ],
)
def test_a_missing_review_app_approval_names_the_command_for_a_review_unless_it_asks_for_changes_to_the_head(app_reviews, is_new_review_needed):
    reasons = [reason for reason in find_reasons(pr(), [SECOND_APPROVAL, *app_reviews], [check()]) if BOT in reason and HEAD[:7] in reason]
    assert reasons and any(f"nn-merge-gate run_reviews 7 --repo {REPO}" in reason for reason in reasons) == is_new_review_needed, reasons


@pytest.mark.parametrize(
    ("repo", "named", "not_named"), [(REPO, "merge skill", "external_projects__AA"), ("nedsnodes/wiki", "external_projects__AA", "merge skill")]
)
def test_changes_that_the_review_app_asks_for_come_with_the_page_on_settling_them(repo, named, not_named):
    """Agents of other projects don't have NN's merge skill."""
    fake = FakeGh(pr(), [SECOND_APPROVAL, review(BOT, "CHANGES_REQUESTED")], [check()])

    def gh(args, env):
        return fake([arg.replace(repo, REPO) for arg in args], env).replace(REPO, repo)

    result = merge_pull_request(repo, 7, "merge-token", gh=gh, dry_run=True)
    assert result.output_state == "blocked", result.reasons
    reasons = " ".join(result.reasons)
    assert named in reasons and not_named not in reasons, reasons


def test_a_review_app_change_request_blocks_until_it_approves_the_new_head():
    reviews = [SECOND_APPROVAL, review(BOT, "CHANGES_REQUESTED", commit="b" * 40, at="2026-12-08T09:00:00Z")]
    assert any(f"{BOT} requested changes" in b for b in find_reasons(pr(), reviews, [check()]))
    reviews.append(review(BOT, "APPROVED", at="2026-12-08T10:00:00Z"))
    assert find_reasons(pr(), reviews, [check()]) == []


def test_cli_app_mints_the_merge_token_and_passes_it_to_gh_and_the_combined_test(capsys, monkeypatch, combined_tests):
    for variable in ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN"):
        monkeypatch.setenv(variable, f"inherited-{variable}")  # an agent's own token must never reach the merge's gh
    minted = []

    def mint(role, repositories, permissions):
        minted.append((role, repositories, permissions))
        return node.GitHubToken(role=role, token="token-of-nn-merge", expires_at="", permissions={}, repository_selection="all", repositories=None)

    gh = FakeGh(pr(), APPROVALS, [check()])
    code, output, err = run_cli(capsys, [REPO, "7", "--app", "nn-merge"], gh=gh, mint_token=mint)
    assert (
        code == 0 and output["output_state"] == "merged" and minted == [("nn-merge", ["NN"], {"checks": "read", "contents": "write", "pull_requests": "write"})]
    )
    assert {call_env["GH_TOKEN"] for call_env in gh.envs} == {"token-of-nn-merge"} and combined_tests["tokens"] == ["token-of-nn-merge"]
    assert not [call_env for call_env in gh.envs if any("inherited" in value for value in call_env.values())]
    assert "token-of-nn-merge" not in json.dumps(output) + err + json.dumps([args for args, _ in gh.calls])


def test_cli_app_mint_failure_is_an_error_and_calls_no_gh(capsys):
    def mint(role, *_narrowing):
        raise node.GitHubTokenMintError(f"no key for {role}")

    gh = FakeGh(pr(), APPROVALS, [check()])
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


def assert_names_the_missing_second_approval(reasons):
    names = ("nn-agy", "nn-codex", HEAD[:7], f"nn-merge-gate run_reviews 7 --repo {REPO}")  # the last is the command that gets the review
    assert any(all(name in reason for name in names) for reason in reasons), reasons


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
        ([review("nn-agy", "APPROVED", body=agy_marker(model="gemini-4-neon-medium"))], "merged"),
        ([review("nn-agy", "APPROVED", body=agy_marker(sha="b" * 40))], "blocked"),
        ([review("nn-agy", "APPROVED", body=agy_marker(base="release"))], "blocked"),
        ([review("nn-agy", "APPROVED", body=agy_marker(verdict="request_changes"))], "blocked"),
        ([review("nn-agy", "APPROVED", body=agy_marker(model="gemini-4-neon-low"))], "blocked"),
        ([review("nn-agy", "APPROVED", body=agy_marker().replace(" model=gemini-4-neon-high", ""))], "blocked"),
        ([review("nn-agy", "APPROVED"), review("nn-codex", "APPROVED")], "merged"),
        ([review("nn-codex", "APPROVED")], "merged"),
    ],
)
def test_every_pr_needs_a_current_approval_from_nn_agy_or_nn_codex(owner_reviews, expected):
    """FakeGh can't answer a question about the PR's files, so this holds whichever files it changes."""
    gh = FakeGh(pr(), [review(BOT, "APPROVED"), *owner_reviews], [check()])
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.output_state == expected and is_merge_called(gh) is (expected == "merged")
    if expected == "blocked":
        assert result.changed is False
        assert_names_the_missing_second_approval(result.reasons)


def test_a_named_agents_app_can_block_but_never_approve_in_nn_review1s_place():
    # A switched agent reviews as nn-NAME[bot], which GitHub marks NONE: its change request must still block.
    blocked = find_reasons(pr(), [*APPROVALS, review("nn-tools-manager[bot]", "CHANGES_REQUESTED")], [check()])
    assert blocked == ["nn-tools-manager[bot] requested changes"]
    reasons = find_reasons(pr(), [SECOND_APPROVAL, review("nn-tools-manager[bot]", "APPROVED")], [check()])
    assert len(reasons) == 1 and "no approval from nn-review1[bot]" in reasons[0]
    # Some other App, or a User named like one, still doesn't count.
    assert find_reasons(pr(), [*APPROVALS, review("other-app[bot]", "CHANGES_REQUESTED")], [check()]) == []


def test_a_deleted_accounts_review_neither_approves_nor_blocks():
    ghost_block = review("someone", "CHANGES_REQUESTED", at="2026-12-08T11:00:00Z") | {"user": None}
    assert find_reasons(pr(), [*APPROVALS, ghost_block], [check()]) == []
    blockers = find_reasons(pr(), [review(BOT, "APPROVED") | {"user": None}], [check()])
    assert any("no approval from" in b for b in blockers)


def test_a_pr_by_a_deleted_account_is_still_judged():
    assert find_reasons(pr() | {"user": None}, APPROVALS, [check()]) == []


class PagingGh(FakeGh):
    """Gives check runs in pages, as GitHub does: 30 per page, or as many as per_page asks, up to 100."""

    def __init__(self, the_pr, reviews, checks, total_count=None):
        super().__init__(the_pr, reviews, checks)
        self.checks = checks
        self.total_count = len(checks) if total_count is None else total_count

    def __call__(self, args, env):
        path = find_path(args)
        if "/check-runs" not in path:
            return super().__call__(args, env)
        self.calls.append((args, env.get("GH_TOKEN")))
        return answer_in_pages(args, self.checks, lambda checks: {"total_count": self.total_count, "check_runs": checks})


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("base", ["main", "release"])
def test_a_pr_that_conflicts_with_its_base_is_blocked_and_told_to_merge_it(combined_tests, base, dry_run):
    the_pr = pr() | {"mergeable": False}
    the_pr["base"]["ref"] = base
    gh = FakeGh(the_pr, [review(BOT, "APPROVED", body=marker(base=base)), SECOND_APPROVAL], [check()])
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh, dry_run=dry_run)
    assert result.output_state == "blocked" and result.changed is False
    assert len(result.reasons) == 1 and base in result.reasons[0] and "merge" in result.reasons[0] and "into the branch" in result.reasons[0]
    assert combined_tests["calls"] == [] and not is_merge_called(gh)


def test_a_conflict_is_named_too_when_github_started_no_checks_for_it():
    """GitHub starts no checks for a PR that conflicts. The missing checks alone would send its author the wrong way."""
    gh = FakeGh(pr() | {"mergeable": False}, APPROVALS, [])
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.output_state == "blocked"
    assert any("main" in reason and "into the branch" in reason for reason in result.reasons)
    assert any("check" in reason for reason in result.reasons)


@pytest.mark.parametrize("mergeable", [True, None])
def test_a_pr_that_github_does_not_say_conflicts_goes_on_to_the_combined_test(combined_tests, mergeable):
    gh = FakeGh(pr() | {"mergeable": mergeable}, APPROVALS, [check()])
    assert merge_pull_request(REPO, 7, "merge-token", gh=gh).output_state == "merged"
    assert len(combined_tests["calls"]) == 1


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("base", ["main", "release"])
def test_without_checks_a_pr_that_may_conflict_is_told_so(combined_tests, base, dry_run):
    """GitHub starts no checks for a PR that conflicts, and may not know yet that it does."""
    the_pr = pr() | {"mergeable": None}
    the_pr["base"]["ref"] = base
    gh = FakeGh(the_pr, [review(BOT, "APPROVED", body=marker(base=base)), SECOND_APPROVAL], [])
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

    gh = TwoReadingsGh(pr() | {"mergeable": first}, APPROVALS, [check()])
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.output_state == ("blocked" if conflicts else "merged")
    assert any("main" in reason and "into the branch" in reason for reason in result.reasons) is conflicts
    assert len(combined_tests["calls"]) == (0 if conflicts else 1)


def assert_says_nothing_was_tested_and_how_to_start_a_new_run(reason):
    commands = [f"gh pr {verb} 7 --repo {REPO}" for verb in ("close", "reopen")]
    assert all(text in reason for text in ("tested", *commands, "test_systems_manager")), reason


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
        ([run_of(9, "skipped"), run_of(10)], None),
        ([run_of(9, None), run_of(10)], None),
        ([run_of(8), run_of(9, "failure"), run_of(10)], None),
        ([run_of(9), run_of(10, "failure")], "failure"),
        ([run_of(9), run_of(10, "skipped")], "skipped"),
        ([run_of(9), run_of(10, None)], "in_progress"),
        ([run_of(9, "failure"), run_of(10, None)], "in_progress"),
        ([run_of(8, "failure"), run_of(9), run_of(10, "cancelled")], "cancelled"),
    ],
)
def test_only_the_latest_run_of_a_repeated_check_counts(runs, blocked_by, runs_between, newest_first):
    """After a PR is closed and reopened, GitHub lists the runs of both check suites. They can be on different pages."""
    others = [run_of(1000 + n, name=f"passed-{n}") for n in range(runs_between)]
    checks = [runs[0], *others, *runs[1:]]
    gh = PagingGh(pr(), APPROVALS, checks[::-1] if newest_first else checks)
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.output_state == ("blocked" if blocked_by else "merged"), result.reasons
    assert is_merge_called(gh) is (blocked_by is None)
    if blocked_by:
        assert len(result.reasons) == 1 and "lint-and-test" in result.reasons[0] and blocked_by in result.reasons[0]
    if blocked_by == "skipped":
        assert_says_nothing_was_tested_and_how_to_start_a_new_run(result.reasons[0])


@pytest.mark.parametrize("newest_first", [False, True])
@pytest.mark.parametrize("newer", [run_of(10, app=2), run_of(10, app=None), run_of(10, name="lint")])
def test_a_newer_run_of_another_app_or_name_does_not_replace_a_failed_run(newer, newest_first):
    checks = [run_of(9, "failure"), newer]
    reasons = find_reasons(pr(), APPROVALS, checks[::-1] if newest_first else checks)
    assert len(reasons) == 1 and "lint-and-test" in reasons[0] and "failure" in reasons[0]


@pytest.mark.parametrize("bad", [{"conclusion": "failure"}, {"conclusion": "cancelled"}, {"status": "in_progress", "conclusion": None}])
@pytest.mark.parametrize("passed_before", [30, 100])
def test_a_check_run_on_a_later_page_blocks(combined_tests, passed_before, bad):
    checks = [*(check(f"passed-{n}") for n in range(passed_before)), check("the-late-one", **bad)]
    gh = PagingGh(pr(), APPROVALS, checks)
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.output_state == "blocked" and result.changed is False
    assert len(result.reasons) == 1 and "the-late-one" in result.reasons[0] and (bad["conclusion"] or bad["status"]) in result.reasons[0]
    assert combined_tests["calls"] == [] and not is_merge_called(gh)


def test_a_pr_with_many_passed_check_runs_merges():
    gh = PagingGh(pr(), APPROVALS, [check(f"passed-{n}") for n in range(250)])
    assert merge_pull_request(REPO, 7, "merge-token", gh=gh).output_state == "merged"


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize(("listed", "total_count"), [(1, 2), (0, 1), (100, 101)])
def test_fewer_check_runs_than_github_counts_is_an_error(capsys, listed, total_count, dry_run):
    gh = PagingGh(pr(), APPROVALS, [check(f"passed-{n}") for n in range(listed)], total_count=total_count)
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
def test_codexs_approval_counts_only_for_this_head_and_base(approval, expected):
    """An approval given while the PR was based on another branch covered other changes."""
    gh = FakeGh(pr(), [review(BOT, "APPROVED"), review("nn-codex", "APPROVED", **approval)], [check()])
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.output_state == expected and is_merge_called(gh) is (expected == "merged")
    if expected == "blocked":
        assert len(result.reasons) == 1
        assert_names_the_missing_second_approval(result.reasons)


def test_codexs_approval_against_another_base_does_not_hide_agys():
    reviews = [review(BOT, "APPROVED"), review("nn-codex", "APPROVED", body=codex_marker(base="old")), review("nn-agy", "APPROVED", body=agy_marker())]
    gh = FakeGh(pr(), reviews, [check()])
    assert merge_pull_request(REPO, 7, "merge-token", gh=gh).output_state == "merged"


@pytest.mark.parametrize(
    ("state", "expected"),
    [("success", True), ("neutral", True), ("skipped", False), ("cancelled", False), ("timed_out", False), ("action_required", False), ("stale", False)],
)
def test_only_success_and_neutral_checks_pass(state, expected):
    reasons = find_reasons(pr(), APPROVALS, [check(), check("the-other", conclusion=state)])
    assert (reasons == []) is expected
    assert expected or (len(reasons) == 1 and "the-other" in reasons[0] and state in reasons[0])
    if state == "skipped":
        assert_says_nothing_was_tested_and_how_to_start_a_new_run(reasons[0])


ONLY_CLAUDE, NO_CHECKS = {"reviewers": ["claude"]}, {"github_checks": "none"}


@pytest.mark.parametrize(
    ("settings", "reviews", "checks", "blocked_by"),
    [
        (ONLY_CLAUDE, [review(BOT, "APPROVED")], [check()], None),
        (ONLY_CLAUDE, [SECOND_APPROVAL], [check()], BOT),
        (ONLY_CLAUDE, [review(BOT, "APPROVED")], [], "no status checks ran"),
        (ONLY_CLAUDE, [review(BOT, "APPROVED"), review("nn-codex", "CHANGES_REQUESTED")], [check()], "nn-codex"),
        (NO_CHECKS, APPROVALS, [], None),
        (NO_CHECKS, [review(BOT, "APPROVED")], [], "nn-agy"),
        (NO_CHECKS, APPROVALS, [check(conclusion="failure")], "failure"),
    ],
)
def test_a_projects_settings_say_whether_it_needs_a_second_reviewer_and_checks(settings, reviews, checks, blocked_by):
    gh = FakeGh(pr(), reviews, checks)
    gh.settings = json.dumps(MERGE_SETTINGS | settings)
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert (result.output_state, is_merge_called(gh)) == (("blocked", False) if blocked_by else ("merged", True)), result.reasons
    if blocked_by:
        [reason] = result.reasons
        assert blocked_by in reason


@pytest.mark.parametrize("dry_run", [[], ["--dry-run"]])
@pytest.mark.parametrize(
    ("settings", "named"),
    [
        (None, "project_settings.json"),
        ("{not json", "project_settings.json"),
        (json.dumps(MERGE_SETTINGS | {"reviewers": ["codex_or_agy"]}), "reviewers"),
        (json.dumps(MERGE_SETTINGS | {"github_checks": "optional"}), "github_checks"),
        (json.dumps(MERGE_SETTINGS | {"main_branch": "trunk"}), "main_branch"),  # GitHub's default branch is main
    ],
)
def test_without_usable_settings_on_the_default_branch_nothing_merges(capsys, combined_tests, settings, named, dry_run):
    gh = ready_gh()
    gh.settings = settings
    code, output, _ = run_cli(capsys, [REPO, "7", "--app", "nn-merge", *dry_run], gh=gh)
    assert (code, output["output_state"], output["changed"]) == (2, "error", False)
    assert all(text in output["reasons"][0] for text in ("project_settings.json", named, "project's manager"))
    assert combined_tests["calls"] == [] and not is_merge_called(gh)


def test_when_github_fails_to_give_the_settings_the_reason_says_to_run_it_again(capsys, combined_tests):
    """Nothing is wrong with the file, so the project's manager couldn't help."""
    gh = FakeGh(pr(), APPROVALS, [check()], fail_on="contents/project_settings.json", error=GhError("(HTTP 502)"))
    code, output, _ = run_cli(capsys, [REPO, "7", "--app", "nn-merge"], gh=gh)
    assert (code, output["output_state"], output["changed"]) == (2, "error", False)
    reason = " ".join(output["reasons"])
    assert "again" in reason and "project's manager" not in reason, reason
    assert combined_tests["calls"] == [] and not is_merge_called(gh)


def test_a_repo_in_other_letter_case_is_an_error_that_names_the_right_one(capsys, combined_tests):
    """GitHub answers all the same, but the lock and the notes of such a run would be other files."""
    gh = ready_gh()
    code, output, _ = run_cli(capsys, ["NedsNodes/nn", "7", "--app", "nn-merge"], gh=gh)
    assert (code, output["output_state"], output["changed"]) == (2, "error", False) and REPO in output["reasons"][0]
    assert combined_tests["calls"] == [] and not is_merge_called(gh)


def test_every_reason_is_listed_at_once():
    reviews = [review(BOT, "APPROVED", commit="b" * 40), review("mac-codex", "CHANGES_REQUESTED", commit="b" * 40)]
    checks = [check("unit", conclusion="failure"), check("lint", status="queued", conclusion=None)]
    gh = FakeGh(pr(draft=True) | {"mergeable": False}, reviews, checks)
    gh.files[7], gh.comments[7] = [changed_file()], [nn_gdocs_result("failure")]
    reasons = "\n".join(merge_pull_request(REPO, 7, "merge-token", gh=gh, dry_run=True).reasons)
    for expected in (
        "nn_gdocs_end_to_end_test",
        "draft",
        "unit",
        "failure",
        "lint",
        "queued",
        "mac-codex",
        "nn-agy",
        "nn-codex",
        BOT,
        HEAD[:7],
        "into the branch",
    ):
        assert expected in reasons


@pytest.mark.parametrize("association", ["OWNER", "MEMBER", "COLLABORATOR"])
def test_our_own_peoples_change_request_blocks_even_on_an_older_commit(association):
    objection = review("someone", "CHANGES_REQUESTED", commit="b" * 40, association=association)
    assert any("someone" in reason for reason in find_reasons(pr(), [*APPROVALS, objection], [check()]))


@pytest.mark.parametrize("association", ["NONE", "CONTRIBUTOR", "FIRST_TIME_CONTRIBUTOR", "FIRST_TIMER", "MANNEQUIN"])
def test_everyone_elses_change_request_is_ignored(association):
    objection = review("someone", "CHANGES_REQUESTED", association=association)
    assert find_reasons(pr(), [*APPROVALS, objection], [check()]) == []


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
    others = [SECOND_APPROVAL] if login == BOT else APPROVALS
    for listed in (reviews, reviews[::-1]):
        assert any(login in reason for reason in find_reasons(pr(), [*others, *listed], [check()])) is blocks


def test_a_dismissed_change_request_no_longer_blocks():
    dismissed = [review("nn-agy", "CHANGES_REQUESTED"), review("nn-agy", "DISMISSED", at="2026-12-08T11:00:00Z")]
    assert find_reasons(pr(), [*APPROVALS, *dismissed], [check()]) == []


def test_reviews_on_a_later_page_count():
    gh = FakeGh(pr(), [], [check()])
    gh.responses[f"repos/{REPO}/pulls/7/reviews"] = [APPROVALS, [review("nn-agy", "CHANGES_REQUESTED")]]
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.output_state == "blocked" and any("nn-agy" in reason for reason in result.reasons)


@pytest.mark.parametrize("author", ["nn-codex", "nn-agy"])
def test_the_authors_own_approval_does_not_count(author):
    approval = review(author, "APPROVED", body=agy_marker() if author == "nn-agy" else "")
    for the_author, expected in ((author, "blocked"), ("mac-claude", "merged")):
        gh = FakeGh(pr(author=the_author), [review(BOT, "APPROVED"), approval], [check()])
        assert merge_pull_request(REPO, 7, "merge-token", gh=gh, dry_run=True).output_state == expected


@pytest.mark.parametrize("body", ["", agy_marker(base="release"), agy_marker(model="gemini-4-neon-low")])
def test_an_agy_approval_without_a_usable_marker_names_the_launchers_command_for_a_new_review(body):
    gh = FakeGh(pr(), [review(BOT, "APPROVED"), review("nn-agy", "APPROVED", body=body)], [check()])
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh, dry_run=True)
    assert result.output_state == "blocked"
    assert any(f"nn-merge-gate agy_review 7 --repo {REPO}" in reason for reason in result.reasons), result.reasons


OTHER_FILES = [changed_file(f"docs/{number}.md") for number in range(100)]
OTHER_COMMENTS = [comment(f"comment {number}") for number in range(100)]
NOON = "2026-12-08T12:00:00Z"  # later than the other comments


@pytest.mark.parametrize(
    ("files", "comments", "blocked_by"),
    [
        ([changed_file()], [], ""),
        ([changed_file(status="removed")], [], ""),
        ([changed_file(status="renamed", previous_filename="src/nn/old.py")], [], ""),
        ([changed_file("src/nn/new.py", status="renamed", previous_filename=NN_GDOCS_FILE)], [], ""),
        ([*OTHER_FILES, changed_file()], [], ""),
        # Comments that don't count
        ([changed_file()], [nn_gdocs_result(sha="9" * 40)], ""),
        ([changed_file()], [nn_gdocs_result(association="NONE")], ""),  # the PR's author, as an outsider
        ([changed_file()], [comment(f"{nn_gdocs_line()}\nThis was the run before the last fix.")], ""),
        ([changed_file()], [comment(f"> {nn_gdocs_line()}")], ""),
        ([changed_file()], [nn_gdocs_result(sha=HEAD[:7])], ""),
        ([changed_file()], [nn_gdocs_result("pending")], ""),
        # The newest result for the head decides, wherever it is in the list
        ([changed_file()], [nn_gdocs_result("failure", at=NOON), nn_gdocs_result()], "fail"),
        ([changed_file()], [nn_gdocs_result(), *OTHER_COMMENTS, nn_gdocs_result("failure", at=NOON)], "fail"),
        ([changed_file()], [nn_gdocs_result(at=NOON), nn_gdocs_result("failure")], None),
        ([changed_file()], [*OTHER_COMMENTS, nn_gdocs_result()], None),
        ([changed_file()], [nn_gdocs_result(), nn_gdocs_result("failure", sha="9" * 40, at=NOON)], None),
        ([changed_file()], [nn_gdocs_result(), nn_gdocs_result("failure", login=None, association="NONE", at=NOON)], None),
        ([changed_file()], [nn_gdocs_result(login="nn-tester[bot]", association="NONE")], None),
        # Not nn_gdocs's own code. The fake GitHub has no comments to give, so the tool mustn't ask.
        ([changed_file("src/nn/tools/gdocs_tools/nn_gdocs/pyproject.toml"), changed_file("src/nn/tools/gdocs_tools/new.py")], None, None),
    ],
)
def test_a_pr_that_changes_nn_gdocs_needs_a_run_that_passed_on_its_head(files, comments, blocked_by):
    """blocked_by is a part of the word for the result in the reason, "" if there is no result for this head, or None if the PR merges."""
    gh = FakeGh(pr(), APPROVALS, [check()])
    gh.files[7] = files
    if comments is not None:
        gh.comments[7] = comments
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    if blocked_by is None:
        assert result.output_state == "merged" and is_merge_called(gh), result.reasons
        return
    assert result.output_state == "blocked" and not is_merge_called(gh), result.reasons
    [reason] = result.reasons
    assert all(named in reason for named in ("uv run python -m nn.test_systems.nn_gdocs_end_to_end_test 7", HEAD[:7], blocked_by)), reason


def ready_gh(**changes):
    return FakeGh(pr() | changes, APPROVALS, [check()])


@pytest.mark.parametrize("dry_run", [False, True])
def test_a_conflict_found_by_the_combined_test_blocks(combined_tests, dry_run):
    combined_tests["results"] = [CombinedTestResult("conflict", MAIN, ["conflicts in a.py"])]
    gh = ready_gh()
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh, dry_run=dry_run)
    assert (result.output_state, result.changed, result.reasons) == ("blocked", False, ["conflicts in a.py"]) and not is_merge_called(gh)


def move_head(gh):
    gh.responses[f"repos/{REPO}/pulls/7"] = pr() | {"head": pr()["head"] | {"sha": "9" * 40}}
    gh.responses[f"repos/{REPO}/pulls/7/reviews"] = [[review(login, "APPROVED", commit="9" * 40) for login in (BOT, "nn-codex")]]
    gh.responses[f"repos/{REPO}/commits/{'9' * 40}/check-runs"] = gh.responses[f"repos/{REPO}/commits/{HEAD}/check-runs"]


def make_draft(gh):
    gh.responses[f"repos/{REPO}/pulls/7"] = pr(draft=True)


def close(gh):
    gh.responses[f"repos/{REPO}/pulls/7"] = pr(state="closed")


def dismiss_approval(gh):
    gh.responses[f"repos/{REPO}/pulls/7/reviews"] = [[*APPROVALS, review(BOT, "DISMISSED", at="2026-12-08T11:00:00Z")]]


def dismiss_second_approval(gh):
    gh.responses[f"repos/{REPO}/pulls/7/reviews"] = [[*APPROVALS, review("nn-codex", "DISMISSED", at="2026-12-08T11:00:00Z")]]


def fail_check(gh):
    gh.responses[f"repos/{REPO}/commits/{HEAD}/check-runs"] = {"total_count": 1, "check_runs": [check(conclusion="failure")]}


def request_changes(gh):
    gh.responses[f"repos/{REPO}/pulls/7/reviews"] = [[*APPROVALS, review("nn-agy", "CHANGES_REQUESTED")]]


def fail_nn_gdocs_run(gh):
    gh.comments[7].append(nn_gdocs_result("failure", at=NOON))


def start_to_conflict(gh):
    gh.responses[f"repos/{REPO}/pulls/7"] = pr() | {"mergeable": False}


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize(
    "change",
    [
        move_head,
        make_draft,
        close,
        dismiss_approval,
        dismiss_second_approval,
        fail_check,
        fail_nn_gdocs_run,
        request_changes,
        start_to_conflict,
        move_base,
    ],
)
def test_a_pr_that_changes_while_it_is_tested_is_not_merged(monkeypatch, change, dry_run):
    """An approved and green new head was still not the one that was tested."""
    gh, tests = ready_gh(), []
    gh.files[7], gh.comments[7] = [changed_file()], [nn_gdocs_result(), nn_gdocs_result(sha="9" * 40)]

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

    def test(_repo, _number, _head, _base, limit_s, token):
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
    second = {"answers": []}

    class SlowGh(FakeGh):
        def __call__(self, args, env):
            if not self.calls:
                time.sleep(0.3)
            answer = super().__call__(args, env)
            second["answers"].append(time.monotonic())
            return answer

    def start_second(*_args, **_options):
        with monkeypatch.context() as short_wait:
            set_wait_limit(short_wait, wait=0.2)
            second["result"] = merge_pull_request(REPO, 7, "merge-token", gh=SlowGh(pr(), APPROVALS, [check()]))
        return CombinedTestResult("passed", MAIN)

    monkeypatch.setattr(node, "run_pull_request_combined_test", start_second)
    assert merge_pull_request(REPO, 7, "merge-token", gh=ready_gh()).output_state == "merged"
    assert second["result"].output_state == "blocked" and second["result"].changed is False
    # After the wait, it asks GitHub about the PR once more.
    assert max(later - earlier for earlier, later in itertools.pairwise(second["answers"])) >= 0.2


def test_the_time_limits_are_those_of_the_contract():
    assert (node.PULL_REQUEST_MERGE_WAIT_LIMIT_S, node.PULL_REQUEST_MERGE_TEST_LIMIT_S) == (1800, 480)


FIELDS = {"output_state", "repo", "number", "reasons", "warnings", "dry_run", "changed", "planned_actions", "merged_sha", "branch_deleted"}
FIELDS |= {"group", "group_state", "wait_s", "test_s"}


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


class ChangingGh(FakeGh):
    """Once PR 7 has been read, it has these changes."""

    def __init__(self, change):
        super().__init__(pr(), APPROVALS, [check()])
        self.change = change

    def __call__(self, args, env):
        answer = super().__call__(args, env)
        if f"repos/{REPO}/pulls/7" in args:
            self.responses[f"repos/{REPO}/pulls/7"] = pr() | self.change
        return answer


@pytest.mark.parametrize("change", [{"head": pr()["head"] | {"sha": "9" * 40}}, {"base": pr()["base"] | {"ref": "release"}}])
def test_a_head_or_base_that_changes_while_the_pr_is_read_is_an_error(change):
    gh = ChangingGh(change)
    result = merge_pull_request(REPO, 7, "merge-token", gh=gh)
    assert result.output_state == "error" and result.changed is False and result.reasons and not is_merge_called(gh)


def test_a_new_commit_on_the_same_base_while_the_pr_is_read_does_not_matter():
    """GitHub updates a PR's base commit in its own time after a merge."""
    gh = ChangingGh({"base": pr()["base"] | {"sha": "e" * 40}})
    assert merge_pull_request(REPO, 7, "merge-token", gh=gh).output_state == "merged" and is_merge_called(gh)
