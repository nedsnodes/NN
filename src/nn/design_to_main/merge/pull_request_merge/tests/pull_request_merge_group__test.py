"""PRs that wait for the merge lock at the same time are tested and merged together (section 1.5 of design_to_main__contract)."""

import contextlib
import fcntl
import itertools
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from nn.design_to_main.merge.pull_request_merge import pull_request_merge as node
from nn.design_to_main.merge.pull_request_merge.pull_request_combined_test import CombinedTestResult
from nn.design_to_main.merge.pull_request_merge.pull_request_merge import merge_pull_request
from nn.design_to_main.merge.pull_request_merge.pull_request_merge_blockers__common import GhError, GhTimeoutError
from nn.design_to_main.merge.pull_request_merge.tests.pull_request_merge_fakes__common import (
    BOT,
    HEAD,
    MAIN,
    REPO,
    GroupGh,
    changed_file,
    check,
    find_path,
    head_of,
    merged_sha_of,
    move_base,
    review,
)

pytestmark = pytest.mark.usefixtures("combined_tests")

STATE_FOLDER = ".local/state/pull_request_merge"
BASE_MODIFIED = "gh: Base branch was modified. Review and try the merge again. (HTTP 405)"


@pytest.fixture
def state(tmp_path):
    """The tool's folder on the machine."""
    folder = tmp_path / STATE_FOLDER
    folder.mkdir(parents=True)
    return folder


def note_of(state, number):
    return state / "nedsnodes-NN.waiting" / f"{number}.json"


def log_of(state):
    return state.parent / "NN_logs/design_to_main/merge/merge_runs.jsonl"


def read_note(state, number):
    return json.loads(note_of(state, number).read_text())


def write_note(state, number, /, **changes):
    note = {"number": number, "head": head_of(number), "base": "main", "state": "waiting", "group": [], "merged_sha": None, "problem": ""}
    note_of(state, number).parent.mkdir(exist_ok=True)
    note_of(state, number).write_text(json.dumps(note | changes))


@contextlib.contextmanager
def hold(path):
    with path.open("a") as file:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield file


@pytest.fixture
def wait(state):
    """wait(8) has a run for PR 8 wait for the lock until the test ends. It returns the file, and closing that ends the run.
    The first that waits has waited longest, unless a test gives another time (since)."""
    times = itertools.count(1_700_000_000)
    with contextlib.ExitStack() as runs:

        def start(number, since=None, **changes):
            write_note(state, number, **changes)
            its_time = next(times) if since is None else since
            os.utime(note_of(state, number), (its_time, its_time))
            return runs.enter_context(hold(note_of(state, number)))

        yield start


def merge(gh, number=7, dry_run=False):
    return merge_pull_request(REPO, number, "merge-token", gh=gh, dry_run=dry_run)


def groups_tested(combined_tests):
    return [[number for number, _ in heads] for _, heads, _, _ in combined_tests["group_calls"]]


def assert_still_waits(state, *numbers):
    for number in numbers:
        note = read_note(state, number)
        assert (note["state"], note["merged_sha"], note["problem"]) == ("waiting", None, "")


def test_the_waiting_prs_are_tested_once_and_merged_one_after_another(combined_tests, state, wait):
    gh = GroupGh(7, 12, 100, 3)
    for number, since in ((3, 1_700_000_300), (100, 1_700_000_200), (12, 1_700_000_100)):
        wait(number, since=since)  # so neither the numbers nor the order of the files give the right order
    result = merge(gh)
    [(repo, heads, base, limit_s)] = combined_tests["group_calls"]
    assert (repo, heads, base) == (REPO, [(number, head_of(number)) for number in (7, 12, 100, 3)], "main") and 235 <= limit_s <= 240
    assert combined_tests["tokens"] == ["merge-token"]
    assert combined_tests["calls"] == [] and gh.merge_calls == gh.merged == [7, 12, 100, 3]
    assert (result.output_state, result.changed, result.merged_sha, result.reasons, result.warnings) == ("merged", True, merged_sha_of(7), [], [])
    assert (result.group, result.group_state) == ([7, 12, 100, 3], "passed") and result.wait_s >= 0 and result.test_s >= 0
    assert gh.deleted == ["claude/topic-7"]  # each run deletes its own PR's branch
    for number in (3, 12, 100):
        note = read_note(state, number)
        assert (note["state"], note["group"], note["merged_sha"], note["problem"]) == ("merged", [7, 12, 100, 3], merged_sha_of(number), "")


def test_a_pr_that_starts_to_wait_while_the_group_is_tested_is_not_merged_with_it(monkeypatch, state, wait):
    """Its files weren't in the test."""
    gh = GroupGh(7, 8, 10)
    wait(8)

    def test_as_another_comes(*_args, **_options):
        wait(10)
        return CombinedTestResult("passed", MAIN)

    monkeypatch.setattr(node, "run_pull_request_group_combined_test", test_as_another_comes)
    result = merge(gh)
    assert result.output_state == "merged" and result.group == [7, 8] and gh.merge_calls == [7, 8]
    assert_still_waits(state, 10)


def test_a_group_has_only_prs_with_the_same_base(combined_tests, wait):
    gh = GroupGh(9)
    for number in (7, 8):
        gh.put(number, base="release")
    wait(8, base="release")
    wait(9)
    assert merge(gh).group == [7, 8] and gh.merged == [7, 8]
    assert [base for _, _, base, _ in combined_tests["group_calls"]] == ["release"]


def find_prs_asked_about(gh):
    paths = [find_path(args).split("/") for args, _ in gh.calls]
    return {int(path[4]) for path in paths if path[3:4] == ["pulls"] and len(path) > 4}


def test_the_limits_of_a_group_are_those_of_the_contract():
    assert (node.PULL_REQUEST_MERGE_GROUP_LIMIT, node.PULL_REQUEST_MERGE_GROUP_TEST_LIMIT_S) == (8, 240)


@pytest.mark.parametrize("limit", [None, 3])
def test_a_full_group_looks_at_no_more_waiting_prs(monkeypatch, combined_tests, state, wait, limit):
    """One that isn't ready takes no place. The rest wait on, and the next run takes them."""
    if limit:
        monkeypatch.setattr(node, "PULL_REQUEST_MERGE_GROUP_LIMIT", limit)
    size = limit or 8
    not_ready, *ready = range(20, 20 + size + 2)
    taken, rest = ready[: size - 1], ready[size - 1 :]
    gh = GroupGh(7, not_ready, *ready)
    gh.put(not_ready, draft=True)
    for number in (not_ready, *ready):
        wait(number)
    result = merge(gh)
    assert result.group == gh.merged == [7, *taken] and groups_tested(combined_tests) == [[7, *taken]]
    assert len(rest) == 2 and find_prs_asked_about(gh) == {7, not_ready, *taken}
    assert_still_waits(state, *rest)
    gh.put(11)
    assert merge(gh, number=11).group == [11, *rest]


NOT_GOOD = {
    "draft": {"draft": True},
    "closed": {"state": "closed"},
    "conflict": {"mergeable": False},
    "check failed": {"checks": [check(conclusion="failure")]},
    "check skipped": {"checks": [check(conclusion="skipped")]},
    "no approval": {"reviews": []},
    "no run of nn_gdocs": {"files": [changed_file()], "comments": []},
    "new head, approved": {"head": "9" * 40},
    "new base, approved": {"base": "release"},
}


@pytest.mark.parametrize(("why", "with_a_good_one"), [*((why, True) for why in [*NOT_GOOD, "killed"]), ("draft", False)])
def test_a_waiting_pr_that_is_not_good_is_left_out(combined_tests, state, wait, why, with_a_good_one):
    gh = GroupGh(7, 8, 9)
    gh.put(8, **NOT_GOOD.get(why, {}))
    if why == "killed":
        write_note(state, 8)  # and no run holds it
    else:
        wait(8)
    if with_a_good_one:
        wait(9)
    result = merge(gh)
    assert result.output_state == "merged", result.reasons
    assert gh.merged == ([7, 9] if with_a_good_one else [7])
    assert (result.group, result.group_state) == (([7, 9], "passed") if with_a_good_one else ([], None))
    assert len(combined_tests["calls"]) == (0 if with_a_good_one else 1) and len(combined_tests["group_calls"]) == int(with_a_good_one)


@pytest.mark.parametrize(("group_state", "alone"), [("failed", "passed"), ("conflict", "failed"), ("not_run", "passed")])
def test_a_group_that_does_not_pass_merges_nothing_and_the_pr_is_tested_alone(monkeypatch, combined_tests, state, wait, group_state, alone):
    gh = GroupGh(7, 8, 9)
    wait(8)
    wait(9)
    limits = []

    def test_group(*_args, **_options):
        time.sleep(0.2)
        assert gh.merge_calls == []
        return CombinedTestResult(group_state, MAIN, ["why the group did not pass"])

    def test_alone(_repo, number, head, base, limit_s, token):
        time.sleep(0.2)
        assert gh.merge_calls == [] and (number, head, base) == (7, HEAD, "main")
        limits.append(limit_s)
        return CombinedTestResult(alone, MAIN, [] if alone == "passed" else ["why it failed alone"])

    monkeypatch.setattr(node, "run_pull_request_group_combined_test", test_group)
    monkeypatch.setattr(node, "run_pull_request_combined_test", test_alone)
    result = merge(gh)
    assert (result.output_state, result.reasons) == (("merged", []) if alone == "passed" else ("blocked", ["why it failed alone"]))
    assert "why the group" not in " ".join(result.warnings)
    assert gh.merged == ([7] if alone == "passed" else [])
    assert (result.group, result.group_state) == ([7, 8, 9], group_state)
    assert [line["group_reasons"] for line in read_log(state)] == [["why the group did not pass"]]
    assert len(limits) == 1 and 475 <= limits[0] <= 480 and result.test_s >= 0.35 and result.test_s == round(result.test_s, 1)
    assert [read_note(state, number)["state"] for number in (8, 9)] == ["alone", "alone"]


@pytest.mark.parametrize("why", [*NOT_GOOD, "killed"])
def test_a_group_with_a_pr_that_changed_while_it_was_tested_is_not_merged(monkeypatch, combined_tests, state, wait, why):
    gh = GroupGh(7, 8, 9)
    run_of_8 = wait(8)
    wait(9)

    def change_8(*_args, **_options):
        if why == "killed":
            run_of_8.close()
        else:
            gh.put(8, **NOT_GOOD[why])
        return CombinedTestResult("passed", MAIN)

    monkeypatch.setattr(node, "run_pull_request_group_combined_test", change_8)
    result = merge(gh)
    assert result.output_state == "merged" and gh.merged == [7] and len(combined_tests["calls"]) == 1
    assert (result.group, result.group_state) == ([7, 8, 9], "member_not_ready")
    assert [line["group_reasons"] for line in read_log(state)] == [[]]
    assert read_note(state, 9)["state"] == "alone"


@pytest.mark.parametrize("then", ["ended", "killed", "replaced after it ended", "replaced after it was killed"])
def test_after_a_failed_group_the_note_of_a_run_that_is_gone_is_left_as_it_is(monkeypatch, state, wait, then):
    gh = GroupGh(7, 8, 9)
    run_of_8 = wait(8)
    wait(9)
    notes = []

    def find_note():
        return note_of(state, 8).read_text() if note_of(state, 8).exists() else None

    def end_run_of_8(*_args, **_options):
        if "ended" in then:
            note_of(state, 8).unlink()
        run_of_8.close()
        if "replaced" in then:
            wait(8, head="9" * 40)
        notes.append(find_note())
        return CombinedTestResult("failed", MAIN, ["they fail together"])

    monkeypatch.setattr(node, "run_pull_request_group_combined_test", end_run_of_8)
    result = merge(gh)
    assert (result.group, result.group_state) == ([7, 8, 9], "failed") and gh.merged == [7]
    assert notes == [find_note()] and (notes[0] is None) is (then == "ended")
    assert read_note(state, 9)["state"] == "alone"


def test_after_a_failed_group_the_note_of_a_new_run_with_the_same_head_is_marked_alone(monkeypatch, state, wait):
    """That head was in the group that failed."""
    gh = GroupGh(7, 8)
    run_of_8 = wait(8)

    def replace_run_of_8(*_args, **_options):
        note_of(state, 8).unlink()
        run_of_8.close()
        wait(8)
        return CombinedTestResult("failed", MAIN, ["they fail together"])

    monkeypatch.setattr(node, "run_pull_request_group_combined_test", replace_run_of_8)
    assert merge(gh).group_state == "failed" and gh.merged == [7]
    assert read_note(state, 8)["state"] == "alone"


@pytest.fixture
def get_lock_after(monkeypatch, state):
    """get_lock_after(change) has another run hold the repo's lock. As the tool waits for it, change() is called and the lock is free."""
    with (state / "nedsnodes-NN.lock").open("a") as lock:

        def start(change):
            fcntl.flock(lock, fcntl.LOCK_EX)

            def sleep(_seconds):
                if not lock.closed:
                    change()
                    lock.close()

            monkeypatch.setattr(node, "time", SimpleNamespace(monotonic=time.monotonic, sleep=sleep))
            return lock

        yield start


def test_a_run_whose_group_was_not_merged_takes_no_others_on_its_own_turn(combined_tests, state, wait, get_lock_after):
    gh = GroupGh(8, 9)

    def mark_alone():
        write_note(state, 8, state="alone")  # as the run that has the lock does
        wait(9)

    lock = get_lock_after(mark_alone)
    result = merge(gh, number=8)
    assert lock.closed and result.output_state == "merged" and (result.group, result.group_state) == ([], None)
    assert combined_tests["group_calls"] == [] and len(combined_tests["calls"]) == 1 and gh.merge_calls == [8]
    assert_still_waits(state, 9)


MARKED = 1_800_000_000  # when PR 8 was marked alone


@pytest.mark.parametrize(
    ("options", "mark_7", "waits"),
    [
        ({}, None, True),
        ({"dry_run": True}, None, True),
        ({"base": "release"}, None, True),
        ({"marked": "during the wait"}, None, True),
        ({"killed": True}, None, False),
        ({}, MARKED + 1, True),
        ({}, MARKED - 1, False),
    ],
)
def test_a_pr_marked_alone_goes_before_all_others_but_those_marked_before_it(combined_tests, state, wait, monkeypatch, options, mark_7, waits):
    """The run for PR 7 meets PR 8, which is marked alone. If mark_7 is a time, PR 7 is marked alone too, at that time, while it waits."""
    dry_run, base = options.get("dry_run", False), options.get("base", "main")
    gh = GroupGh(7)
    gh.put(8, base=base)
    lock = (state / "nedsnodes-NN.lock").open("a")
    runs, sleeps_with_free_lock = [], []

    def mark_8():
        runs.append(wait(8, since=MARKED, state="alone", base=base))
        if options.get("killed"):
            runs[0].close()

    def sleep(_seconds):
        if not lock.closed:  # the first sleep: the run that had the lock marks the notes and ends
            if not runs:
                mark_8()
            if mark_7:
                write_note(state, 7, state="alone")
                os.utime(note_of(state, 7), (mark_7, mark_7))
            lock.close()
            return
        with hold(state / "nedsnodes-NN.lock"):  # fails if the run keeps the lock from PR 8 while it waits
            sleeps_with_free_lock.append(len(combined_tests["calls"]))
        if len(sleeps_with_free_lock) == 3:
            note_of(state, 8).unlink()
            runs[0].close()

    monkeypatch.setattr(node, "time", SimpleNamespace(monotonic=time.monotonic, sleep=sleep))
    if options.get("marked") != "during the wait":
        mark_8()
    if mark_7 or options.get("marked") == "during the wait":
        fcntl.flock(lock, fcntl.LOCK_EX)
    else:
        lock.close()  # it is free from the start
    result = merge(gh, dry_run=dry_run)
    assert lock.closed and sleeps_with_free_lock == ([0, 0, 0] if waits else [])
    assert (result.output_state, result.group) == ("merged", []), result.reasons
    assert len(combined_tests["calls"]) == 1 and gh.merge_calls == ([] if dry_run else [7])


class NoGoodAnswerGh(GroupGh):
    """Once trouble is set, gives no usable answer about PR 8."""

    trouble = None

    def __call__(self, args, env):
        path, answer = find_path(args), super().__call__(args, env)
        if self.trouble == "error" and path.endswith("/pulls/8/reviews"):
            raise GhError("gh: Bad Gateway (HTTP 502)")
        if self.trouble == "changes while read" and path.endswith("/pulls/8"):
            its = json.loads(answer)
            self.put(8, head=("8" if its["head"]["sha"][0] == "9" else "9") * 40)
        if self.trouble == "too few checks" and path.endswith(f"/{head_of(8)}/check-runs"):
            page = {"total_count": 2, "check_runs": [check()]}
            return json.dumps([page] if "--slurp" in args else page)
        return answer


@pytest.mark.parametrize(
    ("trouble", "starts"),
    [("error", "before the test"), ("changes while read", "during the test"), ("too few checks", "after its own merge")],
)
def test_no_answer_about_another_pr_never_makes_an_error(monkeypatch, combined_tests, state, wait, trouble, starts):
    gh = NoGoodAnswerGh(7, 8)
    wait(8)

    def start_trouble():
        gh.trouble = trouble

    def test_group(*_args, **_options):
        if starts == "during the test":
            start_trouble()
        return CombinedTestResult("passed", MAIN)

    monkeypatch.setattr(node, "run_pull_request_group_combined_test", test_group)
    if starts == "before the test":
        start_trouble()
    if starts == "after its own merge":
        gh.after_merge[7] = start_trouble
    result = merge(gh)
    assert result.output_state == "merged" and result.reasons == [] and gh.merge_calls == [7]
    if starts == "after its own merge":
        assert (result.group, result.group_state) == ([7, 8], "passed") and combined_tests["calls"] == []
        assert_still_waits(state, 8)
    else:
        assert (result.group, result.group_state) == (([7, 8], "member_not_ready") if starts == "during the test" else ([], None))
        assert len(combined_tests["calls"]) == 1


def move_head(gh):
    gh.put(7, head="9" * 40)


def make_draft(gh):
    gh.put(7, draft=True)


def dismiss_approval(gh):
    gh.put(7, reviews=[review("nn-codex", "APPROVED")])


@pytest.mark.parametrize("change", [move_head, make_draft, dismiss_approval, move_base])
def test_when_its_own_pr_changed_nothing_is_merged_and_the_others_wait_on(monkeypatch, combined_tests, state, wait, change):
    gh = GroupGh(7, 8)
    wait(8)

    def test_then_change(*_args, **_options):
        change(gh)
        return CombinedTestResult("passed", MAIN)

    monkeypatch.setattr(node, "run_pull_request_group_combined_test", test_then_change)
    result = merge(gh)
    assert result.output_state == "blocked" and result.changed is False and result.reasons
    assert gh.merge_calls == [] and combined_tests["calls"] == []
    assert_still_waits(state, 8)  # and the next run may take it into its group


@pytest.mark.parametrize("change", [move_head, make_draft, dismiss_approval])
def test_when_its_own_pr_changed_while_it_waited_nothing_is_tested_as_a_group(combined_tests, state, wait, get_lock_after, change):
    gh = GroupGh(7, 8)
    wait(8)
    lock = get_lock_after(lambda: change(gh))
    result = merge(gh)
    assert lock.closed and (result.output_state, result.changed) == ("blocked", False) and result.reasons
    assert (result.group, result.group_state) == ([], None) and combined_tests["group_calls"] == [] and gh.merge_calls == []
    assert_still_waits(state, 8)
    gh.put(11)
    assert merge(gh, number=11).group == [11, 8]


REFUSED = GhError("gh: Head branch was modified (HTTP 409)")
UNCLEAR = [GhTimeoutError("gh api timed out"), GhError("gh: Bad Gateway (HTTP 502)")]


@pytest.mark.parametrize("error", [REFUSED, *UNCLEAR])
def test_when_its_own_merge_call_fails_no_other_pr_is_merged(state, wait, error):
    gh = GroupGh(7, 8)
    wait(8)
    gh.merge_errors[7] = [error]
    result = merge(gh)
    assert result.output_state == "error" and result.changed is (False if error is REFUSED else None)
    assert gh.merge_calls == [7] and gh.merged == [] and gh.deleted == []
    assert_still_waits(state, 8)


@pytest.mark.parametrize("error", [REFUSED, *UNCLEAR])
def test_after_a_merge_call_that_failed_no_later_pr_is_merged(state, wait, error):
    gh = GroupGh(7, 8, 9, 10)
    for number in (8, 9, 10):
        wait(number)
    gh.merge_errors[9] = [error]
    result = merge(gh)
    assert result.output_state == "merged" and result.changed is True and result.merged_sha == merged_sha_of(7)
    assert gh.merge_calls == [7, 8, 9] and gh.merged == [7, 8]
    [line] = read_log(state)
    if error is REFUSED:
        [reason] = line["group_reasons"]
        assert re.search(r"\b9\b", reason) and str(error) in reason
    else:
        assert line["group_reasons"] == []
    assert read_note(state, 8)["state"] == "merged"
    if error is REFUSED:
        assert_still_waits(state, 9, 10)
        gh.put(11)
        assert merge(gh, number=11).group == [11, 9, 10] and gh.merged == [7, 8, 11, 9, 10]
    else:
        assert read_note(state, 9)["state"] == "unknown" and str(error) in read_note(state, 9)["problem"]
        assert_still_waits(state, 10)


def dismiss_second_approval(gh, number):
    approvals = [review(login, "APPROVED", commit=head_of(number)) for login in (BOT, "nn-codex")]
    gh.put(number, reviews=[*approvals, review("nn-codex", "DISMISSED", commit=head_of(number), at="2026-12-08T11:00:00Z")])


@pytest.mark.parametrize(("changed", "why"), [(8, "second approval dismissed"), *((9, why) for why in [*NOT_GOOD, "killed"])])
def test_a_pr_that_changes_after_the_merge_before_it_is_not_merged(combined_tests, state, wait, changed, why):
    """The run looks at each PR again right before its merge, not only once after the test."""
    gh = GroupGh(7, 8, 9, 10)
    runs = {number: wait(number) for number in (8, 9, 10)}

    def change():
        if why == "killed":
            runs[changed].close()
        elif why == "second approval dismissed":
            dismiss_second_approval(gh, changed)
        else:
            gh.put(changed, **NOT_GOOD[why])

    gh.after_merge[changed - 1] = change
    result = merge(gh)
    merged, later = list(range(7, changed)), list(range(changed + 1, 11))
    assert (result.output_state, result.changed, result.merged_sha, result.reasons) == ("merged", True, merged_sha_of(7), [])
    assert gh.merge_calls == merged and (result.group, result.group_state) == ([7, 8, 9, 10], "passed") and combined_tests["calls"] == []
    assert all(read_note(state, number)["state"] == "merged" for number in merged[1:])
    assert_still_waits(state, changed, *later)
    gh.put(11)
    assert merge(gh, number=11).group == [11, *later] and gh.merged == [*merged, 11, *later]


def test_a_pr_whose_base_commit_changes_while_it_is_read_after_the_merge_before_it_is_merged(state, wait):
    """GitHub updates the base commit of the other PRs in its own time after each merge."""
    gh = GroupGh(7, 8, 9)
    wait(8)
    wait(9)

    def outdate(number):
        move_base(gh)
        gh.outdated.add(number)

    gh.after_merge = {7: lambda: outdate(8), 8: lambda: outdate(9)}
    result = merge(gh)
    assert (result.output_state, result.group_state) == ("merged", "passed") and gh.merge_calls == gh.merged == [7, 8, 9]
    assert gh.outdated == set()
    assert [read_note(state, number)["state"] for number in (8, 9)] == ["merged", "merged"]


@pytest.fixture
def sleeps(monkeypatch):
    """The tool's sleeps, which take no time."""
    seconds = []
    monkeypatch.setattr(node, "time", SimpleNamespace(monotonic=time.monotonic, sleep=seconds.append))
    return seconds


@pytest.mark.parametrize(("refused", "times"), [(7, 5), (8, 4), (8, 5)])
def test_a_merge_just_after_another_is_tried_up_to_5_times(sleeps, state, wait, refused, times):
    gh = GroupGh(7, 8)
    wait(8)
    gh.merge_errors[refused] = [GhError(BASE_MODIFIED) for _ in range(times)]
    result = merge(gh)
    assert gh.merge_calls.count(refused) == 5 and sleeps == [2] * 4
    assert (refused in gh.merged) is (times == 4)
    if refused == 7:
        assert (result.output_state, result.changed) == ("error", False) and gh.merged == []
    else:
        assert result.output_state == "merged"


CHANGES_BETWEEN_TRIES = {
    "draft": ({"draft": True}, "draft"),
    "closed": ({"state": "closed"}, "closed"),
    "conflict": ({"mergeable": False}, "into the branch"),
    "check failed": ({"checks": [check(conclusion="failure")]}, "failure"),
    "no approval": ({"reviews": []}, BOT),
    "second approval dismissed": (None, "nn-codex"),
    "new head, approved": ({"head": "9" * 40}, "head"),
    "new base, old approval": ({"base": "release", "reviews": [review(BOT, "APPROVED"), review("nn-codex", "APPROVED")]}, "release"),
}


@pytest.fixture
def change_at_sleep(monkeypatch):
    """change_at_sleep(n, change) calls change() during the tool's nth sleep. Sleeps take no time."""

    def start(which, change):
        numbers = itertools.count(1)

        def sleep(_seconds):
            if next(numbers) == which:
                change()

        monkeypatch.setattr(node, "time", SimpleNamespace(monotonic=time.monotonic, sleep=sleep))

    return start


@pytest.mark.parametrize(("why", "tries"), [*((why, 1) for why in CHANGES_BETWEEN_TRIES), ("draft", 3)])
def test_a_pr_that_changes_between_two_tries_is_not_tried_again(change_at_sleep, why, tries):
    gh = GroupGh(7)
    gh.merge_errors[7] = [GhError(BASE_MODIFIED) for _ in range(tries)]
    changes, named = CHANGES_BETWEEN_TRIES[why]
    change_at_sleep(tries, lambda: dismiss_second_approval(gh, 7) if changes is None else gh.put(7, **changes))
    result = merge(gh)
    assert (result.output_state, result.changed, result.merged_sha, result.branch_deleted) == ("error", False, None, False)
    assert any(named in reason for reason in result.reasons), result.reasons
    assert gh.merge_calls == [7] * tries and gh.merged == gh.deleted == []


def test_a_failed_lookup_between_two_tries_is_an_error_that_changed_nothing(change_at_sleep):
    gh = GroupGh(7)
    gh.merge_errors[7] = [GhError(BASE_MODIFIED)]

    def fail():
        gh.fail_on, gh.error = "/reviews", GhError("gh: Bad Gateway (HTTP 502)")

    change_at_sleep(1, fail)
    result = merge(gh)
    assert (result.output_state, result.changed) == ("error", False) and result.reasons and gh.merge_calls == [7]


def test_a_base_that_moves_between_two_tries_does_not_stop_the_merge(change_at_sleep):
    """That is what GitHub's refusal means."""
    gh = GroupGh(7)
    gh.merge_errors[7] = [GhError(BASE_MODIFIED)]

    def move():
        move_base(gh)
        gh.outdated.add(7)

    change_at_sleep(1, move)
    assert merge(gh).output_state == "merged" and gh.merge_calls == [7, 7]


@pytest.mark.parametrize("changed", [7, 8])
def test_a_pr_of_a_group_that_changes_between_two_tries_counts_as_refused(change_at_sleep, state, wait, changed):
    gh = GroupGh(7, 8, 9)
    wait(8)
    wait(9)
    gh.merge_errors[changed] = [GhError(BASE_MODIFIED)]
    change_at_sleep(1, lambda: dismiss_second_approval(gh, changed))
    result = merge(gh)
    assert gh.merge_calls == [7, 8][: changed - 6] and result.group == [7, 8, 9]
    if changed == 7:
        assert (result.output_state, result.changed) == ("error", False) and any("nn-codex" in reason for reason in result.reasons)
        assert_still_waits(state, 8, 9)
    else:
        assert (result.output_state, result.reasons, gh.merged) == ("merged", [], [7])
        assert_still_waits(state, 8, 9)
        gh.put(8)  # approved again, so a later group may have it
        gh.put(11)
        assert merge(gh, number=11).group == [11, 8, 9] and gh.merged == [7, 11, 8, 9]


def test_a_merge_without_a_clear_answer_is_never_tried_again(sleeps):
    gh = GroupGh(7)
    gh.merge_errors[7] = [GhError("gh: Base branch was modified (HTTP 502)")]
    result = merge(gh)
    assert result.output_state == "error" and result.changed is None and gh.merge_calls == [7] and sleeps == []


def push_past_the_tool(gh, *numbers):
    """Put commits on main that no run merged. Returns what a warning must name of each."""
    commits = [(f"{number:d<40}", f"pushed {number}\n\nnot the first line") for number in numbers]
    gh.commits["main"] += commits
    return [text for sha, message in commits for text in (sha[:7], message.splitlines()[0])]


def test_commits_that_came_to_main_without_the_tool_are_named_once_after_the_next_merge(state, wait):
    gh = GroupGh(7, 8, 9, 10, 11)
    push_past_the_tool(gh, 100000)
    assert merge(gh).warnings == [] and gh.comparisons == []  # there is no earlier merge to compare with
    named = push_past_the_tool(gh, 1000001, 1000002)
    wait(9)
    gh.after_merge[8] = lambda: named.extend(push_past_the_tool(gh, 1000003))
    result = merge(gh, number=8)  # with 9 in its group
    assert (result.output_state, result.changed, gh.merged) == ("merged", True, [7, 8, 9])
    warnings = " ".join(result.warnings)
    assert all(text in warnings for text in [*named, "manager"]), warnings
    assert not any(text in warnings for text in ("not the first line", merged_sha_of(8)[:7], "(#"))
    assert merge(gh, number=10).warnings == []
    assert merge(gh, number=11).warnings == []


def test_a_warning_says_how_many_commits_came_and_names_20(state):
    gh = GroupGh(7, 8)
    merge(gh)
    push_past_the_tool(gh, *range(1000100, 1000123))
    [warning] = merge(gh, number=8).warnings
    assert len(re.findall(r"pushed \d+", warning)) == 20 and re.search(r"\b23\b|\b3 more\b", warning), warning


def test_a_last_merge_that_is_gone_from_main_gives_a_warning(state):
    gh = GroupGh(7, 8)
    merge(gh)
    gh.commits["main"] = [("e" * 40, "main was rewritten")]
    result = merge(gh, number=8)
    assert result.output_state == "merged" and len(result.warnings) == 1 and merged_sha_of(7)[:7] in result.warnings[0], result.warnings


def test_a_failed_check_for_such_commits_is_only_a_warning_with_the_command_that_shows_them(state):
    gh = GroupGh(7, 8, 9)
    merge(gh)
    push_past_the_tool(gh, 1000001)
    gh.fail_on, gh.error = "/compare/", GhError("gh: Bad Gateway (HTTP 502)")
    result = merge(gh, number=8)
    assert (result.output_state, result.changed, result.branch_deleted) == ("merged", True, True)
    [warning] = result.warnings
    assert re.search(rf"gh api \S*repos/{REPO}/compare/{merged_sha_of(7)}\.\.\.{merged_sha_of(8)}", warning), warning
    gh.fail_on = None
    assert merge(gh, number=9).warnings == []


def test_a_merge_call_without_a_clear_answer_is_never_named_as_somebody_elses(state):
    """It may have merged, so the next merge compares with nothing, and the one after it compares again."""
    gh = GroupGh(7, 8, 9, 10)
    merge(gh)
    gh.merge_errors[8] = [GhError("gh: Bad Gateway (HTTP 502)")]
    assert merge(gh, number=8).changed is None
    gh.commits["main"].append((merged_sha_of(8), "PR 8 (#8)"))  # it did merge
    assert merge(gh, number=9).warnings == [] and gh.comparisons == []
    named = push_past_the_tool(gh, 1000001)
    [warning] = merge(gh, number=10).warnings
    assert all(text in warning for text in named), warning


def test_after_a_merge_into_another_branch_nothing_is_checked(state):
    gh = GroupGh(7, 9)
    gh.put(8, base="release")
    merge(gh)
    named = push_past_the_tool(gh, 1000001)
    result = merge(gh, number=8)
    assert result.output_state == "merged" and result.warnings == [] and gh.comparisons == []
    [warning] = merge(gh, number=9).warnings
    assert all(text in warning for text in named), warning


@pytest.fixture
def wait_for_lock(monkeypatch, state):
    """wait_for_lock(gh, during) runs the merge of PR 8 while another run holds the repo's lock to the end. during() is called once, as it waits."""

    def run(gh, during, limit_s=30, dry_run=False):
        calls = [during]

        def sleep(_seconds):
            if calls:
                calls.pop()()
            time.sleep(0.12)  # long enough to show in wait_s

        monkeypatch.setattr(node, "PULL_REQUEST_MERGE_WAIT_LIMIT_S", limit_s)
        monkeypatch.setattr(node, "time", SimpleNamespace(monotonic=time.monotonic, sleep=sleep))
        with hold(state / "nedsnodes-NN.lock"):
            result = merge(gh, number=8, dry_run=dry_run)
        assert calls == [], "it never waited"
        return result

    return run


def assert_merged_by_another_run(gh, combined_tests, result):
    assert (result.output_state, result.changed, result.merged_sha, result.reasons) == ("merged", True, merged_sha_of(8), [])
    assert gh.merge_calls == [] and combined_tests["calls"] == combined_tests["group_calls"] == []
    assert result.wait_s > 0 and result.wait_s == round(result.wait_s, 1) and result.test_s is None


@pytest.mark.parametrize("branch_kept_for", [None, "PR 99", "newer commits"])
def test_a_run_whose_pr_another_run_merged_reports_it_as_its_own(combined_tests, state, wait_for_lock, branch_kept_for):
    gh = GroupGh(8)
    gh.open_prs = {99: "claude/topic-8"} if branch_kept_for == "PR 99" else {}

    def merge_8():
        assert read_note(state, 8) == {
            "number": 8,
            "head": head_of(8),
            "base": "main",
            "state": "waiting",
            "group": [],
            "merged_sha": None,
            "problem": "",
        }
        with note_of(state, 8).open() as other, pytest.raises(BlockingIOError):
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        gh.set_merged(8)
        if branch_kept_for == "newer commits":  # a commit pushed after the merge
            gh.newest_commits["claude/topic-8"] = "d" * 40
        write_note(state, 8, state="merged", group=[7, 8], merged_sha=merged_sha_of(8))

    result = wait_for_lock(gh, merge_8)
    assert_merged_by_another_run(gh, combined_tests, result)
    assert (result.group, result.group_state) == ([7, 8], "passed")
    assert gh.deleted == ([] if branch_kept_for else ["claude/topic-8"]) and result.branch_deleted is (branch_kept_for is None)
    if branch_kept_for:
        [warning] = result.warnings
        named = ["99"] if branch_kept_for == "PR 99" else ["git ls-remote", "gh pr list", "git push", head_of(8), "author"]
        assert all(part in warning for part in ["claude/topic-8", *named]), warning
    else:
        assert result.warnings == []
    assert not note_of(state, 8).exists()


def assert_says_how_to_check(result):
    assert any("may have merged" in reason for reason in result.reasons), result.reasons
    assert any(f"gh pr view 8 --repo {REPO} --json state" in reason for reason in result.reasons), result.reasons


@pytest.mark.parametrize("then", ["merged", "open", "no answer"])
def test_a_waiting_run_looks_at_its_pr_when_the_merge_call_had_no_clear_answer(combined_tests, state, wait, wait_for_lock, then):
    run_of_8, other_gh = wait(8), GroupGh(7, 8)
    other_gh.merge_errors[8] = [GhError("gh: Bad Gateway (HTTP 504)")]
    merge(other_gh)
    problem = read_note(state, 8)["problem"]  # as the run that makes the merge call writes it
    run_of_8.close()
    for calls in combined_tests.values():
        calls.clear()
    gh = GroupGh(8)

    def lose_the_answer():
        if then == "merged":
            gh.set_merged(8)
        elif then == "no answer":
            gh.fail_on, gh.error = "/pulls/8", GhError("HTTP 502")
        write_note(state, 8, state="unknown", group=[7, 8], problem=problem)

    result = wait_for_lock(gh, lose_the_answer)
    if then == "merged":
        assert_merged_by_another_run(gh, combined_tests, result)
    else:
        assert (result.output_state, result.changed, result.merged_sha, result.branch_deleted) == ("error", None, None, False)
        assert_says_how_to_check(result)
        assert then == "no answer" or any("HTTP 504" in reason for reason in result.reasons), result.reasons
        assert gh.merge_calls == [] and gh.deleted == []


@pytest.mark.parametrize("then", ["merged", "open", "no answer"])
def test_a_run_whose_wait_ends_looks_at_its_pr_once_more(combined_tests, state, wait_for_lock, then):
    gh = GroupGh(8)

    def change():
        if then == "merged":
            gh.set_merged(8)
        elif then == "no answer":
            gh.fail_on, gh.error = "/pulls/8", GhError("HTTP 502")

    result = wait_for_lock(gh, change, limit_s=0.2)
    if then == "merged":
        assert_merged_by_another_run(gh, combined_tests, result)
    else:
        assert (result.output_state, result.changed) == (("blocked", False) if then == "open" else ("error", None)) and result.reasons
        assert gh.merge_calls == [] and gh.deleted == []
    if then == "no answer":
        assert_says_how_to_check(result)


def test_a_dry_run_is_never_in_a_group_and_writes_nothing(combined_tests, state, wait):
    gh = GroupGh(7, 8)
    wait(8)
    before = note_of(state, 8).read_text()
    result = merge(gh, dry_run=True)
    assert result.output_state == "merged" and len(combined_tests["calls"]) == 1 and combined_tests["group_calls"] == []
    assert (result.group, result.group_state, result.wait_s) == ([], None, None) and result.test_s is not None
    assert gh.merge_calls == [] and note_of(state, 8).read_text() == before
    assert not note_of(state, 7).exists() and not log_of(state).exists()


def test_a_dry_run_that_waits_has_no_note(state, wait_for_lock):
    """So no other run takes its PR into a group and merges it."""
    seen = []
    result = wait_for_lock(GroupGh(8), lambda: seen.append(note_of(state, 8).exists()), limit_s=0.1, dry_run=True)
    assert seen == [False] and result.output_state == "blocked" and result.wait_s is None


@pytest.mark.parametrize("old_state", ["waiting", "alone", "merged", "unknown"])
def test_the_note_of_a_killed_run_counts_for_nothing(combined_tests, state, old_state):
    write_note(state, 7, head="5" * 40, state=old_state, group=[7, 8], merged_sha="6" * 40)
    gh = GroupGh(7)
    result = merge(gh)
    assert (result.output_state, result.merged_sha, result.group) == ("merged", merged_sha_of(7), []) and gh.merged == [7]
    assert len(combined_tests["calls"]) == 1 and not note_of(state, 7).exists()


def test_a_second_run_for_the_same_pr_is_in_no_group_and_leaves_the_firsts_note(combined_tests, state, wait):
    gh = GroupGh(7, 8)
    wait(7)
    wait(8)
    before = note_of(state, 7).read_text()
    result = merge(gh)
    assert result.output_state == "merged" and (result.group, result.group_state) == ([], None)
    assert gh.merged == [7] and combined_tests["group_calls"] == [] and len(combined_tests["calls"]) == 1
    assert note_of(state, 7).read_text() == before


def read_log(state):
    path = log_of(state)
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def test_each_real_run_of_a_ready_pr_leaves_one_log_line_and_no_note(combined_tests, state, wait):
    gh = GroupGh(6, 7, 8)
    wait(8)
    results = [merge(gh)]  # merged, in a group
    combined_tests["results"] = [CombinedTestResult("failed", MAIN, ["it failed"])]
    results.append(merge(gh, number=6))
    gh.merge_errors[6] = [REFUSED]
    results.append(merge(gh, number=6))
    gh.put(6, draft=True)
    not_ready = merge(gh, number=6)
    assert (not_ready.group, not_ready.group_state, not_ready.wait_s, not_ready.test_s) == ([], None, None, None)
    lines = read_log(state)
    assert [line["output_state"] for line in lines] == [result.output_state for result in results] == ["merged", "blocked", "error"]
    for line, result in zip(lines, results, strict=True):
        assert all(line[name] == getattr(result, name) for name in ("repo", "number", "group", "group_state", "wait_s", "test_s"))
        assert line["group_reasons"] == []  # also after a failed test of the PR alone
        assert datetime.fromisoformat(line["time"]).utcoffset() == timedelta(0)
    assert not note_of(state, 7).exists() and not note_of(state, 6).exists()


def test_a_log_that_cannot_be_written_is_only_a_warning(state):
    log_of(state).mkdir(parents=True)
    result = merge(GroupGh(7))
    assert result.output_state == "merged" and result.changed is True and result.merged_sha == merged_sha_of(7)
    [warning] = result.warnings
    assert "output_state, changed and reasons are right" in warning and "Don't run the merge again because of this warning" in warning
    assert "Send this warning to design_to_main_manager" in warning


@pytest.mark.parametrize("group_state", ["passed", "failed"])
def test_runs_that_wait_at_the_same_time_all_get_their_pr_merged(monkeypatch, state, group_state):
    """Real runs in threads: 8, 9 and 10 start while 7 is tested alone. Main moves with each merge. After a failed group, two are
    marked alone at the same time, as notes written right after each other often are, and must not wait for each other."""

    def sleep(_seconds):
        for number in (8, 9, 10):
            with contextlib.suppress(FileNotFoundError):
                if '"alone"' in note_of(state, number).read_text():
                    os.utime(note_of(state, number), (MARKED, MARKED))
        time.sleep(0.02)

    monkeypatch.setattr(node, "PULL_REQUEST_MERGE_WAIT_LIMIT_S", 10)
    monkeypatch.setattr(node, "time", SimpleNamespace(monotonic=time.monotonic, sleep=sleep))
    gh, results, alone, groups = GroupGh(7, 8, 9, 10), {}, [], []
    threads = [threading.Thread(target=lambda number=number: results.update({number: merge(gh, number=number)})) for number in (8, 9, 10)]

    def find_main():
        return merged_sha_of(gh.merged[-1]) if gh.merged else MAIN

    class MovingGh(dict):
        def __getitem__(self, path):
            return {"object": {"sha": find_main()}} if path.endswith("/git/ref/heads/main") else super().__getitem__(path)

    gh.responses = MovingGh(gh.responses)

    def test_alone(_repo, number, *_args, **_options):
        alone.append(number)
        if number == 7:
            for thread in threads:
                thread.start()
            deadline = time.monotonic() + 20
            while not all(note_of(state, other).exists() and note_of(state, other).read_text() for other in (8, 9, 10)):
                assert time.monotonic() < deadline
                time.sleep(0.01)
        return CombinedTestResult("passed", find_main())

    def test_group(_repo, heads, *_args, **_options):
        groups.append(list(heads))
        return CombinedTestResult(group_state, find_main(), [] if group_state == "passed" else ["they fail together"])

    monkeypatch.setattr(node, "run_pull_request_combined_test", test_alone)
    monkeypatch.setattr(node, "run_pull_request_group_combined_test", test_group)
    results[7] = merge(gh)
    for thread in threads:
        thread.join(20)
    assert {number: (result.output_state, result.changed, result.merged_sha) for number, result in results.items()} == {
        number: ("merged", True, merged_sha_of(number)) for number in (7, 8, 9, 10)
    }
    assert sorted(gh.merge_calls) == [7, 8, 9, 10] and set(gh.deleted) == {f"claude/topic-{number}" for number in (7, 8, 9, 10)}
    [group] = groups
    assert sorted(group) == [8, 9, 10]
    first, *others = group
    assert (results[first].group, results[first].group_state) == (group, group_state)
    for other in others:
        assert (results[other].group, results[other].group_state) == ((group, "passed") if group_state == "passed" else ([], None))
    assert sorted(alone) == ([7] if group_state == "passed" else [7, 8, 9, 10])
    assert len(read_log(state)) == 4


# Merges PR 7 with fakes, and sends itself SIGTERM twice at one point of the run: MERGE_RUN STOP_AT OPTIONS ...
MERGE_RUN = """
import json, os, signal, subprocess, sys, time
from pathlib import Path
from types import SimpleNamespace
from nn.design_to_main.merge.pull_request_merge import pull_request_merge as node
from nn.design_to_main.merge.pull_request_merge.pull_request_combined_test import CombinedTestResult
from nn.design_to_main.merge.pull_request_merge.tests.pull_request_merge_fakes__common import MAIN, GroupGh, merged_sha_of

stop_at, *options = sys.argv[1:]
gh = GroupGh(7, 8)
now = {"point": "the first look at the PR"}

def reach(point):
    global stop_at
    if point == stop_at:
        stop_at = None
        try:
            os.kill(os.getpid(), signal.SIGTERM)
        finally:
            os.kill(os.getpid(), signal.SIGTERM)

def ask(args, env):
    reach("the merge call" if "PUT" in args else now["point"])
    return gh(args, env)

def test(point):
    def run(*_, **__):
        if stop_at == point + ", which loses the stop":
            try:
                reach(stop_at)
            except BaseException:
                pass
            return CombinedTestResult("not_run", None, ["something else went wrong"])
        reach(point)
        if stop_at is None:
            subprocess.run(["sleep", "20"])  # a test that goes on: the run must end all the same
        now["point"] = "the look after the test"
        return CombinedTestResult("passed", MAIN)
    return run

def sleep(_seconds):
    if stop_at in ("merged", "unknown"):  # the run that has the lock says so in this run's note, right before the stop
        note = Path(os.environ["HOME"], ".local/state/pull_request_merge/nedsnodes-NN.waiting/7.json")
        merged_sha = None
        if stop_at == "merged":
            gh.set_merged(7)
            merged_sha = merged_sha_of(7)
        problem = "" if merged_sha else "HTTP 502"
        note.write_text(json.dumps(json.loads(note.read_text()) | {"state": stop_at, "group": [8, 7], "merged_sha": merged_sha, "problem": problem}))
        reach(stop_at)
    reach("the wait")
    if stop_at == "the look after the wait":
        gh.set_merged(7)  # by the run that has the lock
        time.sleep(node.PULL_REQUEST_MERGE_WAIT_LIMIT_S)
    now["point"] = "the look after the wait"
    time.sleep(0.01)

node.run_pull_request_combined_test = test("the PR's own test")
node.run_pull_request_group_combined_test = test("the group's test")
node.time = SimpleNamespace(monotonic=time.monotonic, sleep=sleep)
node.PULL_REQUEST_MERGE_WAIT_LIMIT_S = 0.3 if stop_at == "the look after the wait" else 20
signal.signal(signal.SIGTERM, node.stop_merge_on_sigterm)
code = node.run_pull_request_merge_cli(["nedsnodes/NN", "7", "--app", "nn-merge", *options], gh=ask, mint_token=lambda *_: SimpleNamespace(token="t"))
Path(os.environ["HOME"], "github.json").write_text(json.dumps({"stopped": stop_at is None, "merge_calls": gh.merge_calls, "merged": gh.merged, "deleted": gh.deleted}))
sys.exit(code)
"""


def run_stopped_merge(home, stop_at, *options):
    """Returns the exit code, the JSON on stdout, and what the fake GitHub saw."""
    command = [sys.executable, "-c", MERGE_RUN, stop_at, *options]
    run = subprocess.run(command, check=False, capture_output=True, text=True, timeout=15, start_new_session=True, env=os.environ | {"HOME": str(home)})
    github = json.loads((home / "github.json").read_text())
    assert github.pop("stopped"), "the run never got to the point of the stop"
    return run.returncode, json.loads(run.stdout), github


CHECK_PR_7 = "gh pr view 7 --repo nedsnodes/NN --json state"


@pytest.mark.parametrize(
    ("stop_at", "options", "changed"),
    [
        ("the first look at the PR", [], False),
        ("the wait", [], None),  # the run that has the lock may be merging this PR
        ("the wait", ["--dry-run"], False),
        ("the PR's own test", [], False),
        ("the PR's own test", ["--dry-run"], False),
        ("the group's test", [], False),
        ("the group's test, which loses the stop", [], False),
        ("the look after the test", [], False),
    ],
)
def test_a_run_that_is_stopped_before_its_first_merge_call_merges_nothing(tmp_path, state, wait, stop_at, options, changed):
    if stop_at.startswith("the group's test"):
        wait(8)
    with hold(state / "nedsnodes-NN.lock") if stop_at == "the wait" else contextlib.nullcontext():
        code, output, github = run_stopped_merge(tmp_path, stop_at, *options)
    if stop_at.startswith("the group's test"):
        assert read_note(state, 8)["state"] == "waiting"  # so that it can be in the next run's group
    assert (code, output["output_state"], output["changed"], output["merged_sha"]) == (2, "error", changed, None)
    assert output["reasons"] and (CHECK_PR_7 in " ".join(output["reasons"])) == (changed is None)
    assert github == {"merge_calls": [], "merged": [], "deleted": []}
    assert not note_of(state, 7).exists() and not log_of(state).exists()


def test_a_run_that_is_stopped_during_its_merge_call_finishes_its_group_and_its_branch(tmp_path, state, wait):
    wait(8)
    code, output, github = run_stopped_merge(tmp_path, "the merge call")
    assert (code, output["output_state"], output["changed"], output["merged_sha"]) == (0, "merged", True, merged_sha_of(7))
    assert github == {"merge_calls": [7, 8], "merged": [7, 8], "deleted": ["claude/topic-7"]}
    assert read_note(state, 8)["state"] == "merged"
    assert not note_of(state, 7).exists() and len(log_of(state).read_text().splitlines()) == 1


def test_a_run_that_is_stopped_after_its_wait_has_ended_still_reports_what_another_run_did(tmp_path, state):
    with hold(state / "nedsnodes-NN.lock"):
        code, output, github = run_stopped_merge(tmp_path, "the look after the wait")
    assert (code, output["output_state"], output["changed"], output["merged_sha"]) == (0, "merged", True, merged_sha_of(7))
    assert github["merge_calls"] == []


@pytest.mark.parametrize("note_state", ["merged", "unknown"])
def test_a_run_whose_pr_is_settled_in_its_note_when_the_stop_comes_goes_on_to_its_normal_end(tmp_path, state, note_state):
    with hold(state / "nedsnodes-NN.lock"):
        code, output, github = run_stopped_merge(tmp_path, note_state)
    if note_state == "merged":
        assert (code, output["output_state"], output["changed"], output["merged_sha"]) == (0, "merged", True, merged_sha_of(7))
        assert github["deleted"] == ["claude/topic-7"]
    else:  # GitHub says that the PR is still open
        assert (code, output["output_state"], output["changed"]) == (2, "error", None)
        assert "HTTP 502" in " ".join(output["reasons"])
    assert output["group"] == [8, 7] and github["merge_calls"] == []
    assert not note_of(state, 7).exists() and len(log_of(state).read_text().splitlines()) == 1


# Stands in for the program gh. During the merge call it sends SIGTERM to the process group that the merge tool leads.
GH_PROGRAM = """#!{python}
import json, os, signal, sys, time
from pathlib import Path
from nn.design_to_main.merge.pull_request_merge.tests.pull_request_merge_fakes__common import GroupGh
if "PUT" in sys.argv:
    os.killpg(int(Path({home!r}, "merge-tool-pid").read_text()), signal.SIGTERM)
    time.sleep(0.5)
print(GroupGh(7)(sys.argv[1:], {{}}))
"""

# Runs the real command, which installs its SIGTERM handler itself. Only the token and the combined test are fakes, set before it starts.
REAL_COMMAND_WITH_GH_PROGRAM = """
import os, runpy, sys
from pathlib import Path
from types import SimpleNamespace
from nn.identity_and_security.github_token_mint import github_token_mint
github_token_mint.mint_github_token = lambda *_: SimpleNamespace(token="t")
from nn.design_to_main.merge.pull_request_merge import pull_request_merge as node
from nn.design_to_main.merge.pull_request_merge.pull_request_combined_test import CombinedTestResult
from nn.design_to_main.merge.pull_request_merge.tests.pull_request_merge_fakes__common import MAIN

Path(os.environ["HOME"], "merge-tool-pid").write_text(str(os.getpid()))
node.run_pull_request_combined_test = lambda *_, **__: CombinedTestResult("passed", MAIN)
sys.argv = ["pull_request_merge", "nedsnodes/NN", "7", "--app", "nn-merge"]
runpy.run_module("nn.design_to_main.merge.pull_request_merge", run_name="__main__")
"""


def test_a_stop_of_the_real_commands_whole_process_group_does_not_reach_the_merge_call(tmp_path):
    """If it did, or if the command didn't handle the stop, the PR would be merged and nobody told."""
    programs = tmp_path / "programs"
    programs.mkdir()
    (programs / "gh").write_text(GH_PROGRAM.format(python=sys.executable, home=str(tmp_path)))
    (programs / "gh").chmod(0o755)
    env = os.environ | {"HOME": str(tmp_path), "PATH": f"{programs}:{os.environ['PATH']}"}
    command = [sys.executable, "-c", REAL_COMMAND_WITH_GH_PROGRAM]
    run = subprocess.run(command, check=False, capture_output=True, text=True, timeout=30, start_new_session=True, env=env)
    output = json.loads(run.stdout)
    assert (run.returncode, output["output_state"], output["changed"]) == (0, "merged", True), output["reasons"]
