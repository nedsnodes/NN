"""Tests of the rounds of tool_message_cold_read, and of the wait between them (prose_review__contract, section 3).

A start is what the timer does: run --if_due. A round that finds nothing is empty."""

from datetime import datetime, timedelta

import pytest

from nn.pinfo.prose_review.tool_message_cold_read import tool_message_cold_read
from nn.pinfo.prose_review.tool_message_cold_read.tests.tool_message_cold_read_fakes__common import LIST, NO_ANSWER, texts, tool_path

CAUSE = NO_ANSWER["reasons"][0]
DECISIONS = {"accepted", "declined"}


def next_round_at(answer):
    return datetime.fromisoformat(answer["next_round_at"])


def hours_until_next_round(answer, end):
    """The wait that the output gives, counted from the end of the last round."""
    return (next_round_at(answer) - end) / timedelta(hours=1)


def reason_and_time(answer):
    return answer["batches_left_out_because"], answer["next_round_at"]


def make_empty_round(world, program):
    """A round that reads one new program and finds nothing. Gives its end."""
    world.add(**{program: 1})
    ran = world.start()
    assert ran.code == 0 and ran["pieces_read"] == 1 and ran["batches_left_out_because"] is None
    return world.now


@pytest.fixture
def rounds_file(world):
    return world.tool_folder / "rounds.jsonl"


@pytest.mark.parametrize(
    ("rounds", "waits"),
    [
        (["empty"], [40]),
        (["empty", "empty"], [40, 80]),
        (["empty", "accepted"], [40, 20]),
        (["declined"], [40]),
        (["undecided"], [20]),
        (["notice failed"], [20]),
        (["empty", "batch failed"], [40, 20]),
        (["empty", "by hand"], [40, 40]),
        (["an hour long"], [40]),
    ],
    ids=lambda value: ", ".join(map(str, value)),
)
def test_the_wait_after_each_round(world, rounds, waits):
    """The first start finds no round on record, so it doesn't wait. One by hand comes 5 hours after the round before it, and finds nothing.
    In the accepted one, a second finding gets no decision."""
    hours_later = 0
    for number, (kind, wait) in enumerate(zip(rounds, waits, strict=True)):
        pieces = texts(f"p{number}", 2 if kind == "accepted" else 1)
        world.add(**{f"p{number}": len(pieces)})
        if kind in {*DECISIONS, "undecided", "notice failed"}:
            world.mislead(*pieces)
        if kind == "notice failed":
            world.send_failures["tools_manager"] = "no such session"
        if kind == "batch failed":
            world.add(failing=40)
            world.spoil(LIST, "failing", NO_ANSWER)
        if kind == "an hour long":
            world.during_call = lambda _: end_an_hour_later(world)
        if kind == "by hand":
            world.now += timedelta(hours=5)
            ran = world.run()
        else:
            ran = world.start(hours_later=hours_later)
        assert ran["batches_left_out_because"] is None and pieces in world.batches()
        end = world.now
        if kind in DECISIONS:
            assert world.command("record_decision", ran["findings"][0]["id"], "--decision", kind).code == 0
        else:
            assert hours_until_next_round(ran, end) == wait
        hours_later = wait + 1

    world.spoiled.clear()
    world.send_failures.clear()
    world.add(last=1)
    waiting = world.start(hours_later=wait - 1)
    assert waiting.code == (1 if kind == "notice failed" else 0) and world.calls == [] and waiting["batches_left_out_because"] == "wait"
    assert waiting["new_pieces_left"] == (41 if kind == "batch failed" else 1) and hours_until_next_round(waiting, end) == wait
    ran = world.start(hours_later=2)
    assert ran.code == 0 and texts("last", 1) in world.batches() and ran["batches_left_out_because"] is None and ran["new_pieces_left"] == 0


def end_an_hour_later(world):
    world.during_call = None
    world.now += timedelta(hours=1)


def test_a_backlog_is_read_without_the_longer_wait_and_an_empty_round_still_doubles_it(world):
    make_empty_round(world, "a")
    world.add(b=9 * 40)
    ran = world.start(hours_later=41)
    end = world.now
    assert ran.code == 0 and ran["pieces_read"] == 8 * 40 and hours_until_next_round(ran, end) == 20
    waiting = world.start(hours_later=19)
    assert world.calls == [] and waiting["batches_left_out_because"] == "wait"
    ran = world.start(hours_later=2)
    assert ran.code == 0 and ran["pieces_read"] == 40 and hours_until_next_round(ran, world.now) == 80


def test_a_later_finding_or_decision_changes_the_result_of_its_round(world):
    [piece] = texts("a", 1)
    world.add(a=1)
    world.verdicts[piece] = "misled"  # but its message never came
    ran = world.start()
    end = world.now
    assert ran.code == 0 and ran["pieces_read"] == 1 and hours_until_next_round(ran, end) == 40
    world.now += timedelta(hours=4)
    world.transcripts.see(piece, 1, days_ago=1 / 24)
    ran = world.start()
    assert ran.code == 1 and world.calls == [] and hours_until_next_round(ran, end) == 20
    [finding] = ran["findings"]
    for decision, wait in (("declined", 40), ("accepted", 20)):
        assert world.command("record_decision", finding["id"], "--decision", decision).code == 0
        ran = world.start(hours_later=1)
        assert ran.code == 0 and ran["batches_left_out_because"] == "wait" and hours_until_next_round(ran, end) == wait


def test_a_start_without_a_batch_and_a_trial_are_no_rounds(world):
    """A dry run before a start gives the same two fields."""

    def start(hours_later):
        world.now += timedelta(hours=hours_later)
        planned = world.start("--dry_run")
        started = world.start()
        assert started.code == 0 and world.calls == [] and reason_and_time(planned) == reason_and_time(started)
        return reason_and_time(started)

    assert start(0) == ("nothing_unread", None)
    end = make_empty_round(world, "a")
    reason, due = start(4)
    assert reason == "wait" and datetime.fromisoformat(due) == end + timedelta(hours=40)
    world.add(b=1)
    planned = world.start("--dry_run")
    assert planned.code == 0 and planned["batches"] == [] and len(world.run("--dry_run")["batches"]) == 1
    world.commit({tool_path("b"): None})
    assert start(37) == ("nothing_unread", due)
    world.add(b=1)
    assert world.run("--program", tool_path("b")).code == 0 and world.calls != []
    planned = world.start("--dry_run")
    assert reason_and_time(planned) == (None, due) and len(planned["batches"]) == 1


@pytest.mark.parametrize("first", ["start", "start and trial", "by hand"])
def test_an_outage_is_an_error_once_a_day_until_a_call_gets_an_answer(world, first):
    """A trial that gets answers doesn't end it. What failed by hand isn't known to the starts, and by hand it is always an error."""

    def fail(run, hours_later, code):
        world.now += timedelta(hours=hours_later)
        ran = run()
        assert ran.code == code and world.calls != [] and ran["pieces_read"] == 0
        named, other = (ran["reasons"], ran["warnings"]) if code == 2 else (ran["warnings"], ran.get("reasons", []))
        assert any(CAUSE in text for text in named) and not any(CAUSE in text for text in other)
        return ran

    world.add(a=1)
    world.spoil(LIST, "a", NO_ANSWER)
    failed = fail(world.run if first == "by hand" else world.start, 0, 2)
    assert failed["next_round_at"] is None
    if first == "start and trial":
        world.spoiled.clear()
        assert world.run("--program", tool_path("a")).code == 0
        world.spoil(LIST, "a", NO_ANSWER)
    fail(world.start, 4, 2 if first == "by hand" else 0)
    if first == "by hand":
        fail(world.run, 1, 2)
    if first != "start":
        return
    fail(world.start, 16, 0)
    failed = fail(world.start, 5, 2)
    assert failed["next_round_at"] is None and failed["changed"] is False
    world.spoiled.clear()
    world.mislead(*texts("a", 1))
    ran = world.start(hours_later=1)  # four failures have set nothing aside
    end = world.now
    assert ran.code == 1 and ran["pieces_read"] == 1 and hours_until_next_round(ran, end) == 20
    world.add(b=1)
    world.spoil(LIST, "b", NO_ANSWER)
    assert hours_until_next_round(fail(world.start, 21, 2), end) == 20


def test_without_a_readable_file_of_rounds_nothing_is_read_and_a_decision_is_still_saved(world, rounds_file):
    make_empty_round(world, "a")
    sent, kept = texts("b", 2)
    world.add(b=2)
    world.mislead(sent)
    world.verdicts[kept] = "misled"
    ran = world.start(hours_later=41)
    end = world.now
    assert ran.code == 1 and hours_until_next_round(ran, end) == 40
    world.add(c=1)
    world.transcripts.see(kept, 1)
    good = rounds_file.read_bytes()
    rounds_file.write_bytes(good + b"not JSON\n")
    failed = world.run()
    assert failed.code == 2 and world.calls == [] and world.notices == [] and rounds_file.name in " ".join(failed["reasons"])
    record = ("record_decision", ran["findings"][0]["id"], "--decision", "accepted")
    assert world.command(*record).code == 2 and world.command("decisions_report")["accepted"] == 1
    rounds_file.write_bytes(good)
    assert world.command(*record).code == 0 and world.command("decisions_report")["accepted"] == 1
    ran = world.start(hours_later=1)
    assert ran.code == 1 and ran["batches_left_out_because"] == "wait" and hours_until_next_round(ran, end) == 20


def test_pieces_that_came_during_the_wait_are_read_in_the_order_in_which_they_came(world):
    make_empty_round(world, "first")
    for number_of_pieces, program in ((8 * 40, "z"), (40, "a")):
        world.add(**{program: number_of_pieces})
        assert world.start(hours_later=12)["batches_left_out_because"] == "wait"
    assert world.start(hours_later=17)["pieces_read"] == 8 * 40
    assert {tuple(programs) for programs, _ in world.programs_and_sizes()} == {(tool_path("z"),)}


def test_a_higher_version_of_the_check_makes_what_was_read_unread_as_old_pieces(fresh, monkeypatch):
    fresh.add(old=3 * 40)
    fresh.settle()
    assert fresh.run()["old_pieces_left"] == 0
    fresh.add(new=1)
    fresh.mislead(*texts("new", 1))
    assert fresh.run().code == 1
    fresh.add(latest=1)
    monkeypatch.setattr(tool_message_cold_read, "CHECK_VERSION", tool_message_cold_read.CHECK_VERSION + 1)
    ran = fresh.run()
    assert len(fresh.batches()) == 3 and texts("latest", 1) in fresh.batches()
    read = [text for batch in fresh.batches() for text in batch]
    assert ran["new_pieces_left"] == 0 and ran["old_pieces_left"] == 3 * 40 + 2 - len(read) > 0
    while ran["old_pieces_left"]:
        assert ran.code == 0 and ran["findings"] == [] and fresh.notices == []  # also when the sent finding comes again
        ran = fresh.run()
        assert fresh.calls != []
        read += [text for batch in fresh.batches() for text in batch]
    assert ran.code == 0 and fresh.notices == [] and sorted(read) == sorted(texts("old", 3 * 40) + texts("new", 1) + texts("latest", 1))
    assert fresh.run().code == 0 and fresh.calls == []
