"""Tests of the commands record_decision and decisions_report of tool_message_cold_read, and of bad arguments (prose_review__contract, section 3)."""

from datetime import timedelta

import pytest

from nn.pinfo.prose_review.tool_message_cold_read.tests.tool_message_cold_read_fakes__common import (
    CALL_COST,
    COMPARE,
    NOW,
    fail_without_a_folder,
    give_one_twice,
    read_tree,
    texts,
    tool_path,
)


@pytest.fixture
def ids(world):
    """The ids of four findings that a run has sent."""
    world.add(a=4)
    world.mislead(*texts("a", 4))
    return [finding["id"] for finding in world.run()["findings"]]


def count_decisions(world, *options):
    report = world.command("decisions_report", *options)
    return {name: report[name] for name in ("accepted", "declined", "mistaken", "undecided")}


def test_the_report_counts_each_decision_and_the_findings_without_one(world, ids):
    assert len(set(ids)) == 4
    assert world.command("record_decision", *ids[:2], "--decision", "accepted").code == 0
    assert world.command("record_decision", ids[2], "--decision", "mistaken", "--reason", "The step was right").code == 0
    assert count_decisions(world) == {"accepted": 2, "declined": 0, "mistaken": 1, "undecided": 1}


def test_a_second_decision_replaces_the_first_with_its_reason(world, ids):
    world.command("record_decision", ids[0], "--decision", "mistaken", "--reason", "first-reason")
    world.command("record_decision", ids[0], "--decision", "declined", "--reason", "second-reason")
    assert count_decisions(world) == {"accepted": 0, "declined": 1, "mistaken": 0, "undecided": 3}
    saved = b"".join(read_tree(world.tool_folder).values())
    assert b"second-reason" in saved and b"first-reason" not in saved


def test_changed_is_false_only_if_each_id_had_the_same_decision_and_reason(world, ids):
    def record(count, *words):
        return world.command("record_decision", *ids[:count], "--decision", *words)["changed"]

    assert [record(1, "declined"), record(1, "declined"), record(2, "declined"), record(2, "declined")] == [True, False, True, False]
    assert [record(2, "declined", "--reason", "Too rare"), record(2, "declined", "--reason", "Too rare")] == [True, False]
    assert [record(2, "mistaken", "--reason", "Too rare"), record(2, "mistaken", "--reason", "Too rare")] == [True, False]


def test_with_an_unknown_id_nothing_is_saved(world, ids):
    answer = world.command("record_decision", ids[0], "no-such-id", ids[1], "--decision", "accepted")
    assert answer.code == 1 and answer["unknown_ids"] == ["no-such-id"]
    assert count_decisions(world) == {"accepted": 0, "declined": 0, "mistaken": 0, "undecided": 4}


@pytest.mark.parametrize(("days_later", "options", "counted"), [(27, (), 4), (29, (), 0), (29, ("--days", "30"), 4), (2, ("--days", "1"), 0)])
def test_the_report_counts_the_findings_and_costs_of_its_days(world, ids, days_later, options, counted):
    world.now = NOW + timedelta(days=days_later)
    report = world.command("decisions_report", *options)
    assert report["undecided"] == counted and report["cost_usd"] == pytest.approx(6 * CALL_COST if counted else 0)


@pytest.mark.parametrize(("arrived", "decided_days_ago", "counted"), [(False, 25, 1), (False, 29, 0), (True, 25, 0)])
def test_a_finding_whose_notice_failed_has_the_time_of_its_decision(world, arrived, decided_days_ago, counted):
    """The notice was tried 35 days before the report, which counts 28 days."""
    world.add(a=1)
    world.mislead(*texts("a", 1))
    if not arrived:
        world.send_failures["tools_manager"] = "no answer in time"
    ran = world.run()
    [found] = [finding["id"] for finding in ran["findings"]] if arrived else world.run("--dry_run")["findings_to_send"]
    world.now = NOW + timedelta(days=35 - decided_days_ago)
    assert world.command("record_decision", found, "--decision", "declined").code == 0
    world.now = NOW + timedelta(days=35)
    assert count_decisions(world) == {"accepted": 0, "declined": counted, "mistaken": 0, "undecided": 0}


@pytest.mark.parametrize(("change", "paid"), [(give_one_twice, 3), (fail_without_a_folder, 2)], ids=["unusable answer", "no temporary folder"])
def test_the_cost_includes_failed_batches_and_trials(world, ids, change, paid):
    """The run before this one and the trial paid for 6 calls each, 4 of them for the 4 messages."""
    world.add(b=1)
    world.spoil(COMPARE, "b", change)
    ran = world.run()
    assert ran.code == 0 and ran["cost_usd"] == pytest.approx(paid * CALL_COST)
    world.run("--program", tool_path("a"))
    assert world.command("decisions_report")["cost_usd"] == pytest.approx((6 + paid + 6) * CALL_COST)


def test_saved_findings_that_cannot_be_read_are_an_error(world, ids):
    for name in read_tree(world.tool_folder):
        (world.tool_folder / name).unlink()
        (world.tool_folder / name).mkdir()
    assert world.command("record_decision", ids[0], "--decision", "accepted").code == 2
    assert world.command("decisions_report").code == 2


@pytest.mark.parametrize(
    "argv",
    [
        (),
        ("read",),
        ("run", "--dry-run-now"),
        ("run", "--program"),
        ("run", "--if_due", "--program", tool_path("a")),
        ("record_decision", "--decision", "accepted"),
        ("record_decision", "some-id"),
        ("record_decision", "some-id", "--decision", "maybe"),
        ("decisions_report", "--days", "0"),
        ("decisions_report", "--days", "-1"),
        ("decisions_report", "--days", "many"),
    ],
    ids=" ".join,
)
def test_bad_arguments_print_usage_and_run_nothing(fresh, capsys, argv):
    try:
        code = fresh.call_main(*argv)
    except SystemExit as stopped:  # argparse stops this way
        code = stopped.code
    shown = capsys.readouterr()
    assert code == 2 and shown.out == "" and "usage" in shown.err.lower() and "Traceback" not in shown.err
    assert fresh.calls == [] and read_tree(fresh.home) == {}
