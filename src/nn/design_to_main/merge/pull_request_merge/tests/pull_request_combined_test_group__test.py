"""Several PRs that are tested together, once: run_pull_request_group_combined_test (section 2 of design_to_main__contract)."""

import shlex

import pytest

from nn.design_to_main.merge.pull_request_merge import pull_request_combined_test as node
from nn.design_to_main.merge.pull_request_merge.tests.pull_request_combined_test_fakes__common import (
    PYTEST,
    REPO,
    SETTINGS_FILE,
    TOKEN,
    FakeMachine,
    StandInMachine,
    git,
    needs_timeout,
    settings,
)


def add_pr(origin, number, files, start="main"):
    """Open PR number on a branch cut from start, with these files, and return its head."""
    git(origin.folder, "switch", "--quiet", "-c", f"pr-{number}", start)
    for name, text in files.items():
        (origin.folder / name).parent.mkdir(parents=True, exist_ok=True)
        (origin.folder / name).write_text(text)
    git(origin.folder, "add", ".")
    git(origin.folder, "commit", "--quiet", "-m", f"pr {number}")
    head = git(origin.folder, "rev-parse", "HEAD")
    git(origin.folder, "update-ref", f"refs/pull/{number}/head", head)
    git(origin.folder, "switch", "--quiet", "main")
    return head


def run_group(machine, heads, limit_s=200):
    return node.run_pull_request_group_combined_test(REPO, heads, "main", limit_s, TOKEN, runner=machine)


def find_answers(origin, tmp_path, heads, questions, number, *, is_first=False):
    """Test the group with one more PR, its first or last, whose settings ask these questions. Return each one's answer, in words."""
    script = " && ".join(f"{question} >> {shlex.quote(str(tmp_path / name))}" for name, question in questions.items())
    asking = {number: add_pr(origin, number, {SETTINGS_FILE: settings([["", PYTEST], ["", script]])})}
    heads = asking | heads if is_first else heads | asking
    result = run_group(StandInMachine(origin, tmp_path), heads)
    assert (result.output_state, result.base_sha, result.reasons) == ("passed", origin.main, [])
    return {name: (tmp_path / name).read_text().split() for name in questions}


@needs_timeout
def test_a_group_is_tested_once_in_one_commit_with_the_changes_of_all_its_prs(origin, tmp_path):
    """So affected_tests_run --base HEAD^ picks the tests of all of them. The list of commands comes from all of them together too."""
    add_pr(origin, 9, {"nine.txt": "9\n"})
    git(origin.folder, "switch", "--quiet", "pr-9")
    git(origin.folder, "rm", "--quiet", "shared.txt")
    git(origin.folder, "commit", "--quiet", "-m", "a second commit")
    nine = git(origin.folder, "rev-parse", "HEAD")
    git(origin.folder, "update-ref", "refs/pull/9/head", nine)
    git(origin.folder, "switch", "--quiet", "main")
    questions = {
        "parents": "git show --no-patch --format=%P HEAD",
        "count": "git rev-list --all --count",
        "changes": "git diff --name-status HEAD^ HEAD",
        "files": "git ls-files",
        "uncommitted": "git status --porcelain",
    }
    assert find_answers(origin, tmp_path, {7: origin.head, 9: nine}, questions, number=8, is_first=True) == {
        "parents": [origin.main],
        "count": ["2"],
        "changes": ["A", "from_pr.txt", "A", "nine.txt", "M", SETTINGS_FILE, "D", "shared.txt"],
        "files": ["from_main.txt", "from_pr.txt", "nine.txt", SETTINGS_FILE],
        "uncommitted": [],
    }


def test_two_prs_that_pass_alone_but_conflict_with_each_other_are_a_conflict(origin):
    eight = add_pr(origin, 8, {"from_pr.txt": "another PR's\n"})
    for number, head in ((7, origin.head), (8, eight)):
        assert run_group(FakeMachine(origin), {number: head}).output_state == "passed"
    machine = FakeMachine(origin)
    result = run_group(machine, {7: origin.head, 8: eight})
    assert result.output_state == "conflict" and "from_pr.txt" in " ".join(result.reasons) and machine.spec is None


@needs_timeout
@pytest.mark.parametrize("cut_from", ["the other PR", "a commit they share"])
def test_commits_that_two_prs_share_do_not_conflict(origin, tmp_path, cut_from):
    first = origin.head
    if cut_from == "a commit they share":
        first = add_pr(origin, 6, {"six.txt": "6\n"}, start=origin.head)
    second = add_pr(origin, 8, {"eight.txt": "8\n"}, start=origin.head)
    heads = {6: first, 8: second} if cut_from == "a commit they share" else {7: first, 8: second}
    answers = find_answers(origin, tmp_path, heads, {"contents": "cat from_pr.txt eight.txt from_main.txt"}, number=9)
    assert answers == {"contents": ["pr", "8", "main"]}


def test_a_group_is_combined_by_squash_merges_and_not_by_history(origin):
    """GitHub would refuse the second PR: after the first one's squash merge, both have added the same file, differently."""
    second = add_pr(origin, 8, {"from_pr.txt": "pr, then changed\n"}, start=origin.head)
    result = run_group(FakeMachine(origin), {7: origin.head, 8: second})
    assert result.output_state == "conflict" and "from_pr.txt" in " ".join(result.reasons)


@needs_timeout
def test_prs_that_pass_alone_but_fail_together_fail_as_a_group(origin, tmp_path):
    together = "if test -f from_pr.txt && test -f eight.txt; then exit 3; fi"
    (origin.folder / SETTINGS_FILE).write_text(settings([["", "true"], ["", PYTEST], ["", together]]))
    git(origin.folder, "add", ".")
    git(origin.folder, "commit", "--quiet", "-m", "list")
    eight = add_pr(origin, 8, {"eight.txt": "8\n"})
    refs, machine = git(origin.folder, "for-each-ref"), StandInMachine(origin, tmp_path)
    (tmp_path / "fake-uv" / "uv").write_text("#!/bin/sh\n")  # PR 8 alone lacks the file that the usual one looks for
    for heads, expected in (({7: origin.head}, "passed"), ({8: eight}, "passed"), ({7: origin.head, 8: eight}, "failed")):
        assert run_group(machine, heads).output_state == expected
    assert git(origin.folder, "for-each-ref") == refs


def test_a_group_with_a_head_that_github_does_not_serve_yet_does_not_run(origin):
    eight = add_pr(origin, 8, {"eight.txt": "8\n"})
    machine = FakeMachine(origin)
    result = run_group(machine, {7: origin.head, 8: "f" * 40})
    assert result.output_state == "not_run" and "f" * 7 in result.reasons[0] and eight[:7] in result.reasons[0] and machine.spec is None
