"""The program called through main, with a made-up home, clock and outside programs. pinfo__contract, section 2, has the promises."""

import contextlib
import fcntl
import json
import os
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from nn.common.tests.claude_output__common import claude_output
from nn.pinfo.tests.talk_records__common import PACIFIC, agent, minute, never_read, user
from nn.pinfo.user_dialog_idea_check.tests.user_dialog_idea_check_fakes__common import (
    CONFIG,
    PAGE,
    STATE,
    ProgramStopped,
    World,
    contradiction,
    idea,
    reader_answer,
)

SECOND = 1 / 60
HOUR = 60
NEXT_08_00 = 20 * HOUR  # minute 0 is noon
OTHER_PAGE = "other__notes"
TIME_OUT = subprocess.TimeoutExpired("claude", 1200)


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def state(result: tuple[int, dict[str, Any]]) -> tuple[int, str]:
    return result[0], result[1]["output_state"]


def test_from_the_talk_to_the_owner(world: World) -> None:
    world.owners[OTHER_PAGE] = "pinfo_manager"
    transcript = world.talk(user("Put the red list in the drawer.", 0), agent("The key stays with the porter.", 1))
    before = transcript.read_bytes()
    answer = reader_answer(
        ideas=[idea("the red list", page=OTHER_PAGE, delete_or_change="REPLACED WORDS")],
        contradictions=[contradiction("the drawer"), contradiction("the key", who_is_wrong="agent")],
        agent_mistakes=[{"user_quote": "Put the red list", "what": "STILL WAITS"}],
    )

    exit_code, output = world.start(11, answers=[answer])

    assert (exit_code, output["output_state"], output["stretches"], output["sent"]) == (0, "checked", 1, ["demo_manager"]), output
    [brief] = world.briefs
    assert all(part in brief for part in ("demo_manager", "Put the red list in the drawer.", "The key stays with the porter."))
    [(recipient, text)] = world.messages
    assert recipient == "demo_manager"
    parts = (PAGE, "SETTLED the drawer", "SENTENCE the drawer", "OLD the drawer", "demo_manager", "2027-01-12 12:00 PST")
    assert [part for part in parts if part not in text] == []

    assert state(world.start(16)) == state(world.start(NEXT_08_00 - 1)) == (0, "nothing_to_check")
    assert (len(world.briefs), len(world.messages)) == (1, 1)

    world.owners[OTHER_PAGE] = "other_manager"  # the owner of today counts
    assert state(world.start(NEXT_08_00)) == (0, "checked")
    recipient, text = world.messages[1]
    assert recipient == "other_manager"
    parts = (OTHER_PAGE, "IDEA the red list", "SENTENCE the red list", "REPLACED WORDS", "demo_manager", "2027-01-12 12:00 PST")
    assert [part for part in parts if part not in text] == []

    assert state(world.start(NEXT_08_00 + 5)) == (0, "nothing_to_check")
    assert len(world.messages) == 2
    told = "".join(text for _, text in world.messages)
    assert "SETTLED the key" not in told and "STILL WAITS" not in told
    assert transcript.read_bytes() == before


def test_the_reader_learns_what_was_found_in_the_last_48_hours(world: World) -> None:
    found = ("IDEA first", "SETTLED first", "SETTLED talk")
    world.talk(user("The first talk.", 0))
    items = {"ideas": [idea("first")], "contradictions": [contradiction("first"), contradiction("talk", who_is_wrong="agent")]}
    world.start(10, answers=[reader_answer(**items)])
    world.talk(user("A second one.", HOUR), agent_name="other_manager")
    world.talk(user("Later in the first.", HOUR), agent("Yes, later.", HOUR + 1))
    world.start(HOUR + 11)
    world.talk(user("The last one.", 49 * HOUR))
    world.start(49 * HOUR + 10)

    _, *later, last = world.briefs
    assert len(later) == 2 and all(part in brief for brief in later for part in found)
    assert [part for part in found if part in last] == []
    assert "Later in the first." in last and "Yes, later." in last and "The first talk." not in last


def test_the_code_side_learns_nothing_found_on_the_test_side(world: World) -> None:
    for name in ("demo_test_manager", "demo_test_coder_2", "test_systems_manager"):
        world.talk(user("a", 0), agent_name=name)
    world.talk(user("a", 0))
    secret = ["demo_test_coder_2", "demo_test_manager", "test_systems_manager", "plan"]
    from_the_code_side = {
        "ideas": [idea("a", idea="IDEA plan", page="demo__test_plan"), idea("a", idea="IDEA open")],
        "contradictions": [contradiction("a", talk="SETTLED plan", page="demo__test_plan.md"), contradiction("a", talk="SETTLED open")],
    }
    from_the_test_side = [
        reader_answer(ideas=[idea("a", idea=f"IDEA {name}")], contradictions=[contradiction("a", talk=f"SETTLED {name}", who_is_wrong="agent")])
        for name in secret[:3]
    ]
    world.start(10, answers=[reader_answer(**from_the_code_side), *from_the_test_side])
    assert len(world.log("stretch")) == 4

    readers = ("nn-leader", "other_manager", "demo_test_manager", "test_systems_manager")
    for name in readers:
        world.talk(user("b", HOUR), agent_name=name)
    world.start(HOUR + 10)
    briefs = world.briefs[4:]
    assert len(briefs) == 4
    for name, brief in zip(("nn-leader", "demo_test_manager", "other_manager", "test_systems_manager"), briefs, strict=True):
        assert "IDEA open" in brief and "SETTLED open" in brief
        seen = [f"{kind} {found}" for found in secret for kind in ("IDEA", "SETTLED") if f"{kind} {found}" in brief]
        assert len(seen) == (0 if name in ("nn-leader", "other_manager") else 8), (name, seen)


TALKS = {
    "10 minutes after the last message": [
        ([user("a", 0), agent("b", 1)], 10 - SECOND, []),
        ([], 10, [(0, 1)]),
    ],
    "the user goes on": [
        ([user("a", 0), agent("b", 1), user("c", 9), agent("d", 10)], 10, []),
        ([], 19, [(0, 10)]),
    ],
    "60 minutes after the first message": [
        ([user(f"turn {at}", at) for at in range(0, 64, 9)], 70, [(0, 54)]),
        ([], 73, [(0, 54), (63, 63)]),
    ],
    "a turn exactly at the end time": [
        ([user("a", 0), user("b", 10)], 11, [(0, 0)]),
        ([], 20, [(0, 0), (10, 10)]),
    ],
    "the agent answers late": [
        ([user("a", 0)], 10, [(0, 0)]),
        ([agent("b", 30)], 3 * HOUR, [(0, 0)]),
        ([user("c", 4 * HOUR)], 4 * HOUR + 10, [(0, 0), (30, 4 * HOUR)]),
    ],
    "the agent writes for hours without the user": [
        ([agent("a", 0), agent("b", HOUR)], 2 * HOUR, []),
        ([agent("c", 3 * HOUR)], 5 * HOUR, []),
        ([user("d", 5 * HOUR + 5)], 5 * HOUR + 15, [(3 * HOUR, 5 * HOUR + 5)]),
    ],
    "the user's only message is never read by the agent": [
        ([agent("a", 0)], 1, []),
        ([], 2, []),
        ([never_read("b", 5)], 15, [(0, 5)]),
    ],
    "sent at 5 while the agent worked, and recorded at 13, after a text of the agent's": [
        ([user("a", 0), agent("b", 12), user("c", 13, sentAtMs=int(minute(5).timestamp() * 1000)), agent("d", 14)], 15 - SECOND, []),
        ([], 15, [(0, 14)]),
    ],
}


@pytest.mark.parametrize("steps", TALKS.values(), ids=TALKS)
def test_where_a_stretch_ends(world: World, steps: list[Any]) -> None:
    for records, at, expected in steps:
        if records:
            world.talk(*records)
        world.start(at)
        assert world.stretches() == expected
    assert len(world.briefs) == len(world.stretches()), "nothing is read twice"


def test_a_talk_over_two_transcripts_is_read_once_and_whole(world: World) -> None:
    first = [user("Before the hand-off.", 0), agent("I hand off.", 1)]
    path = world.talk(*first, never_read("Nobody read this.", 3))
    world.talk(*first, user("After the hand-off.", 5), agent("I go on.", 6), session=2)
    world.talk(user("The app's request.", 4, origin={}, hostSaysNotTyped=True, turnOrigin="host_synthetic"), session=2)
    world.talk(user("Start up as demo_manager.\n\nThe old launch text.", 4), session=2)
    world.talk(user("A program's request.", 2, entrypoint="sdk-cli"), session=3)
    path.write_text("{no JSON\n" + path.read_text())
    os.utime(path, (minute(3).timestamp(),) * 2)

    assert state(world.start(15)) == (0, "checked")
    [brief] = world.briefs
    texts = ("Before the hand-off.", "I hand off.", "Nobody read this.", "After the hand-off.", "I go on.")
    assert [brief.count(text) for text in texts] == [1] * 5
    assert [text for text in ("A program's request.", "The app's request.", "The old launch text.") if text in brief] == []
    assert world.stretches() == [(0, 6)]


def test_an_agent_is_read_from_its_first_run_on(world: World) -> None:
    world.write_config(CONFIG | {"agents": {**CONFIG["agents"], "new_manager": {}}})
    world.talk(user("Too early.", 0), agent_name="new_manager")
    world.start(20)
    assert world.briefs == []
    world.talk(user("Just right.", 21), agent_name="new_manager")
    world.start(31)
    assert world.stretches("new_manager") == [(21, 21)]


def test_nn_leaders_talk_comes_first_and_its_end_may_arrive_late(world: World) -> None:
    world.talk(user("To the demo_manager.", 0))
    world.talk(user("From one folder.", 0), agent_name="nn-leader")
    world.talk(user("To somebody else on the Mac.", 1), agent_name="nn-leader", session=3, folder="-Users-someone-NN-worktrees-demo-test-manager")
    world.talk(user("From the other folder.", 1), agent_name="nn-leader", session=2, folder="-Users-someone-else-NN-worktrees-nn-leader")
    world.start(11)
    assert "From one folder." in world.briefs[0] and "From the other folder." in world.briefs[0]
    assert "To the demo_manager." in world.briefs[1]
    assert "To somebody else on the Mac." not in "".join(world.briefs)

    world.talk(agent("Said while the Mac slept.", 2), user("The end of the talk.", 4), agent_name="nn-leader")  # arrives an hour later
    world.start(70)
    assert world.stretches("nn-leader") == [(0, 1), (2, 4)]
    assert world.stretches() == [(0, 0)]


def test_a_transcript_that_cant_be_read_holds_up_only_its_agent(world: World) -> None:
    transcript = world.talk(user("a", 0))
    world.talk(user("b", 0), agent_name="other_manager")
    transcript.chmod(0)
    exit_code, output = world.start(10)
    assert (exit_code, output["output_state"]) == (2, "error") and output["reasons"]
    assert (world.stretches(), world.stretches("other_manager")) == ([], [(0, 0)])
    transcript.chmod(0o600)
    assert state(world.start(15)) == (0, "checked")
    assert world.stretches() == [(0, 0)]


UNUSABLE = {
    "too slow": TIME_OUT,
    "no JSON": "I found nothing.",
    "another output_state": json.dumps({"output_state": "error", "problem": "I can't read the pages.", "ideas": []}),
    "none of the lists": json.dumps({"output_state": "read"}),
    "a list that is a text": json.dumps({"output_state": "read", "ideas": "none", "contradictions": []}),
}


@pytest.mark.parametrize("failure", UNUSABLE.values(), ids=UNUSABLE)
@pytest.mark.parametrize("fails_again", [False, True])
def test_a_reader_that_fails_gets_one_more_try(world: World, failure: Any, fails_again: bool) -> None:
    world.talk(user("a", 0), user("b", 30))
    exit_code, output = world.start(40, answers=[failure])
    assert (exit_code, output["output_state"], world.stretches()) == (0, "nothing_to_check", []) and output["warnings"], output

    if fails_again:
        assert state(world.start(45, answers=[failure])) == (2, "error")
        assert world.stretches() == [(30, 30)]
    else:
        good = {key: value for key, value in json.loads(reader_answer(contradictions=[contradiction("a")])).items() if key == "contradictions"}
        in_a_block = f"I read {{both}} pages.\n\n```json\n{reader_answer(contradictions=[contradiction('b')])}\n```\n\nNothing {{else}} was open."
        assert state(world.start(45, answers=[f"Here it is: {json.dumps(good)} That's all.", in_a_block])) == (0, "checked")
        assert world.stretches() == [(0, 0), (30, 30)]
        assert "SETTLED a" in world.told("demo_manager") and "SETTLED b" in world.told("demo_manager")
    assert state(world.start(50)) == (0, "nothing_to_check")
    assert len(world.briefs) == 3


def test_an_answer_without_output_state_in_a_code_block_is_found(world: World) -> None:
    world.talk(user("a", 0))
    block = json.dumps({"contradictions": [contradiction("a")]})
    assert state(world.start(10, answers=[f"I read {{both}} pages.\n\n```json\n{block}\n```"])) == (0, "checked")
    assert "SETTLED a" in world.told("demo_manager")


CLAUDE_FAILURES = {
    "not there": FileNotFoundError("claude"),
    "exits 1": subprocess.CompletedProcess(["claude"], 1, "", "broken"),
    "at its limit": subprocess.CompletedProcess(["claude"], 1, claude_output("You have reached your limit.", is_error=True), ""),
}


@pytest.mark.parametrize("failure", CLAUDE_FAILURES.values(), ids=CLAUDE_FAILURES)
def test_no_talk_is_lost_while_claude_fails(world: World, failure: Any) -> None:
    agents = ("demo_manager", "other_manager", "pinfo_manager")
    for name in agents:
        world.talk(user("a", 0), agent_name=name)
    for number in (1, 2, 3):
        assert state(world.start(10 + number, answers=[failure] * 3)) == (2, "error")
        assert len(world.briefs) == 2 * number, "the third agent isn't tried"
    assert state(world.start(20, answers=[])) == (0, "checked")
    assert [world.stretches(name) for name in agents] == [[(0, 0)]] * 3


def test_a_stretch_that_makes_claude_fail_is_skipped_once_another_was_read(world: World) -> None:
    broken = CLAUDE_FAILURES["exits 1"]
    world.talk(user("a", 0))
    world.start(10, answers=[broken])
    world.start(11, answers=[broken])
    world.talk(user("b", 0), agent_name="other_manager")
    world.start(12, answers=[broken])
    assert world.stretches("other_manager") == [(0, 0)]
    assert [line["skipped"] for line in world.log("read_failed")] == [False] * 3
    world.talk(user("c", 0), agent_name="nn-leader")
    world.talk(user("d", 20))
    world.talk(user("e", 0), agent_name="pinfo_manager")
    assert state(world.start(30, answers=[broken] * 4)) == (2, "error")
    assert [(line["agent"], line["skipped"]) for line in world.log("read_failed")[3:]] == [("nn-leader", False), ("demo_manager", True)]
    assert state(world.start(31, answers=[])) == (0, "checked")
    assert world.stretches() == [(20, 20)] and world.stretches("nn-leader") == world.stretches("pinfo_manager") == [(0, 0)]
    assert state(world.start(32)) == (0, "nothing_to_check")


def test_a_failure_of_claude_itself_isnt_the_readers_first_try(world: World) -> None:
    world.talk(user("a", 0))
    skipped = []
    for at, failure in ((10, CLAUDE_FAILURES["at its limit"]), (11, TIME_OUT), (12, TIME_OUT)):
        world.start(at, answers=[failure])
        skipped.append(world.log("read_failed")[-1]["skipped"])
    assert skipped == [False, False, True]


def test_claudes_first_failure_after_a_slow_reader_skips_nothing(world: World) -> None:
    world.talk(user("a", 0))
    world.talk(user("b", 0), agent_name="other_manager")
    world.start(10, answers=[TIME_OUT])
    assert world.stretches("other_manager") == [(0, 0)]
    assert state(world.start(11, answers=[CLAUDE_FAILURES["at its limit"]])) == (2, "error")
    assert state(world.start(12)) == (0, "checked")
    assert world.stretches() == [(0, 0)]


def test_a_run_that_is_stopped_loses_and_repeats_nothing(world: World) -> None:
    world.talk(user("a", 0), user("b", 30))
    with contextlib.suppress(ProgramStopped):
        world.start(40, answers=[reader_answer(contradictions=[contradiction("a")]), ProgramStopped()])
    world.start(45, answers=[])
    world.start(50)
    assert world.stretches() == [(0, 0), (30, 30)] and len(world.briefs) == 3
    assert "".join(text for _, text in world.messages).count("SETTLED a") == 1


def test_a_run_that_is_stopped_between_two_messages_repeats_none(world: World) -> None:
    world.owners[OTHER_PAGE] = "other_manager"
    world.talk(user("a and b", 0))
    answer = reader_answer(contradictions=[contradiction("a"), contradiction("b", page=OTHER_PAGE)])
    owners = {"demo_manager", "other_manager"}
    for stops_at in sorted(owners, reverse=True):  # whichever is written to second
        world.stops_at = stops_at
        with contextlib.suppress(ProgramStopped):
            world.start(10, answers=[answer])
        if world.messages:
            break
    world.stops_at = None
    world.start(15)
    assert sorted(name for name, _ in world.messages) == sorted(owners)


def leave_a_due_report_and_a_ready_stretch(world: World) -> None:
    """At minute 40."""
    world.talk(user("a", 0))
    world.refusing = {"demo_manager"}
    world.start(10, answers=[reader_answer(contradictions=[contradiction("a")])])
    world.refusing = set()
    world.talk(user("b", 30))
    world.programs.clear()


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        (CONFIG | {"user_dialog_idea_check_on": "true"}, (0, "switched_off")),
        (CONFIG | {"user_dialog_idea_check_on": False}, (0, "switched_off")),
        ({"agents": CONFIG["agents"], "user_dialog_idea_check_max_usd_a_day": 1000}, (0, "switched_off")),
        (None, (2, "error")),
        ([], (2, "error")),
        ({"agents": CONFIG["agents"], "user_dialog_idea_check_on": True}, (2, "error")),
        (CONFIG | {"user_dialog_idea_check_max_usd_a_day": 0}, (2, "error")),
        (CONFIG | {"user_dialog_idea_check_max_usd_a_day": "40"}, (2, "error")),
    ],
    ids=["switch is a text", "off", "no switch", "no config", "config is a list", "no limit", "limit 0", "limit is a text"],
)
def test_switched_off_or_with_broken_settings_it_does_nothing(world: World, config: Any, expected: tuple[int, str]) -> None:
    leave_a_due_report_and_a_ready_stretch(world)
    world.write_config(config)
    if config is None:
        (world.home / ".config/nn-agents/nn-agents.json").unlink()
    before = world.files()
    assert state(world.start(40)) == expected
    assert (world.programs, world.files()) == ([], before)


def test_the_days_limit(world: World) -> None:
    leave_a_due_report_and_a_ready_stretch(world)  # costs 0.5
    spent = {"kind": "read_failed", "agent": "other_manager", "from": minute(0).isoformat(), "claude_failed": False, "problem": "slow", "skipped": False}
    world.log_lines(spent | {"cost_usd": 2}, spent | {"cost_usd": None}, at=minute(20))  # an unknown price counts as 1
    world.set_config(max_usd_a_day=3.5)

    exit_code, output = world.start(40)
    assert (exit_code, output["output_state"], world.stretches()) == (1, "over_daily_limit", [(0, 0)]) and output["reasons"]
    assert "SETTLED a" in world.told("demo_manager")
    assert state(world.start(12 * HOUR - 1)) == (1, "over_daily_limit")
    assert state(world.start(12 * HOUR)) == (0, "checked")  # midnight
    assert world.stretches() == [(0, 0), (30, 30)]


def test_the_limit_is_reached_between_two_stretches(world: World) -> None:
    world.set_config(max_usd_a_day=0.5)
    world.talk(user("a", 0), user("b", 30))
    assert state(world.start(40)) == (1, "over_daily_limit")
    assert world.stretches() == [(0, 0)]


def test_two_runs_at_once_and_a_dry_run(world: World) -> None:
    leave_a_due_report_and_a_ready_stretch(world)
    world.write_config(CONFIG | {"agents": {**CONFIG["agents"], "new_manager": {}}})
    world.talk(user("c", 30), agent_name="new_manager")
    with (world.home / STATE / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        before = world.files()
        assert state(world.start(40)) == (1, "busy")
        exit_code, output = world.start(40, "--dry_run")
        assert (exit_code, output["output_state"], output["dry_run"], output["ready"]) == (0, "checked", True, {"demo_manager": 1})
        assert (world.programs, world.files()) == ([], before)


@pytest.mark.parametrize(
    ("talking", "page", "owner", "recipient"),
    [
        ("demo_manager", PAGE, "other_manager", "other_manager"),
        ("nn-leader", f"{PAGE}.md", "other_manager", "other_manager"),
        ("demo_manager", PAGE, "nn-leader", "nn-leader"),
        ("demo_manager", PAGE, "somebody", "pinfo_manager"),
        ("demo_manager", PAGE, None, "pinfo_manager"),
        ("demo_manager", "no_such__page", "other_manager", "pinfo_manager"),
        ("demo_manager", "Demo__Notes", "other_manager", "pinfo_manager"),
        ("demo_manager", PAGE, "demo_test_manager", "test_systems_manager"),
        ("nn-leader", "demo__test_plan", "other_manager", "test_systems_manager"),
        ("demo_manager", "demo__test_plan.md", "other_manager", "test_systems_manager"),
        ("demo_test_manager", PAGE, "other_manager", "test_systems_manager"),
        ("demo_test_coder_2", PAGE, "other_manager", "test_systems_manager"),
        ("test_systems_manager", PAGE, "other_manager", "test_systems_manager"),
        ("demo_test_manager", "no_such__page", "other_manager", "test_systems_manager"),
    ],
)
def test_who_gets_a_report(world: World, talking: str, page: str, owner: str | None, recipient: str) -> None:
    world.owners = {PAGE: owner, "demo__test_plan": owner}
    world.talk(user("a and b", 0), agent_name=talking)
    world.start(10, answers=[reader_answer(ideas=[idea("a", page=page)], contradictions=[contradiction("b", page=page)])])
    world.start(NEXT_08_00)
    assert [name for name, _ in world.messages] == [recipient] * 2
    assert "SETTLED b" in world.messages[0][1] and "IDEA a" in world.messages[1][1]


@pytest.mark.parametrize("fault", ["the owner can't be read", "the message fails"])
def test_a_report_that_cant_be_sent_is_sent_later(world: World, fault: str) -> None:
    world.owners[OTHER_PAGE] = "other_manager"
    world.talk(user("a and b", 0))
    if fault == "the message fails":
        world.refusing = {"demo_manager"}
    else:
        world.unreadable_pages = {PAGE}
    exit_code, output = world.start(10, answers=[reader_answer(contradictions=[contradiction("a"), contradiction("b", page=OTHER_PAGE)])])
    if fault == "the message fails":
        assert (exit_code, output["output_state"]) == (2, "error") and output["reasons"]
    else:
        assert output["warnings"]
    assert output["sent"] == ["other_manager"] == [name for name, _ in world.messages]
    assert "SETTLED a" not in world.told("other_manager")

    world.refusing, world.unreadable_pages = set(), set()
    world.start(15)
    world.start(20)
    assert [name for name, _ in world.messages] == ["other_manager", "demo_manager"]
    assert "SETTLED a" in world.told("demo_manager") and "SETTLED b" not in world.told("demo_manager")


@pytest.mark.parametrize("day", [datetime(2027, 1, 13, tzinfo=PACIFIC), datetime(2027, 3, 13, tzinfo=PACIFIC)], ids=["winter", "summer time begins"])
def test_the_ideas_of_a_day_are_sent_at_08_00(world: World, day: datetime) -> None:
    def clock(hour: int, minutes: int, days: int = 0) -> datetime:
        return day.replace(day=day.day + days, hour=hour, minute=minutes)

    world.talk(user("early", clock(7, 40)), user("late", clock(7, 51)))
    world.start(clock(7, 59), answers=[reader_answer(ideas=[idea("early")])])
    assert world.messages == []
    world.start(clock(8, 1), answers=[reader_answer(ideas=[idea("late")])])
    [(_, text)] = world.messages
    assert "IDEA early" in text and "IDEA late" not in text
    world.start(clock(7, 59, days=1))
    assert len(world.messages) == 1
    world.start(clock(8, 0, days=1))
    world.start(clock(8, 5, days=1))
    _, (_, text) = world.messages
    assert "IDEA late" in text and "IDEA early" not in text


def test_only_what_was_said_is_quoted(world: World) -> None:
    long = "word " * 60
    world.talk(user("An older remark.", -20))
    world.start(-10)
    world.talk(
        user('Put "the red list" in the\n**first** drawer, and keep the key for 5 days.', 0),
        agent(f"The lamp is in the cellar for .5 days. {long}", 1),
        user("And then go home.", 2),
    )
    quotes = {
        "put “the red list” in the  first drawer": "user",
        "Put ... first drawer [...] the key": "user",
        "The lamp is in the cellar": "agent",
        long.strip(): "agent",
        ".5 days": "agent",
        "the red list … go home": None,
        "keep the key ... the red list": None,
        "the blue list": None,
        "An older remark": None,
    }
    items = {f"S{number}": quote for number, quote in enumerate(quotes)}
    world.start(
        12,
        answers=[
            reader_answer(
                ideas=[idea(quote, idea=f"IDEA {name}.", sentence="Do it.") for name, quote in items.items()],
                contradictions=[contradiction(quote, talk=f"SETTLED {name}.", sentence="Do it.", page_quote="Leave it.") for name, quote in items.items()],
            )
        ],
    )
    world.start(NEXT_08_00)

    told = "".join(text for _, text in world.messages)
    assert [name for name in items if f"IDEA {name}." in told] == [name for name in items if f"SETTLED {name}." in told] == ["S0", "S1", "S2", "S3", "S4"]
    line = world.log("stretch")[-1]
    assert line["unusable"] == 8
    assert [report["quote_speaker"] for report in line["reports"]] == ["user", "user", "agent", "agent", "agent"] * 2
    assert long[:200].strip() in told and long[:206].strip() not in told


def tell(folder: Path, records: list[Any], **items: Any) -> str:
    """What demo_manager is told after such a talk."""
    folder.mkdir()
    world = World(folder)
    world.talk(*records)
    world.start(11, answers=[reader_answer(**items)])
    return world.told("demo_manager")


def test_a_message_says_who_said_it_and_what_is_private(tmp_path: Path) -> None:
    by_user = tell(tmp_path / "user", [user("red", 0), agent("red", 1)], contradictions=[contradiction("red")])
    by_agent = tell(tmp_path / "agent", [user("blue", 0), agent("red", 1)], contradictions=[contradiction("red")])
    assert "SETTLED red" in by_user and "SETTLED red" in by_agent and by_user != by_agent

    privacy = [(False, False), (True, False), (False, True), (True, True)]
    texts = [
        tell(tmp_path / f"{first}{second}", [user("red blue", 0)], contradictions=[contradiction("red", private=first), contradiction("blue", private=second)])
        for first, second in privacy
    ]
    assert all("SETTLED red" in text and "SETTLED blue" in text for text in texts) and len(set(texts)) == 4


def test_the_same_report_from_a_later_talk_is_sent_too(world: World) -> None:
    world.talk(user("a", 0), user("a", 30))
    for at in (10, 40):
        world.start(at, answers=[reader_answer(contradictions=[contradiction("a")])])
    assert world.told("demo_manager").count("SETTLED a") == 2


def test_each_report_to_test_systems_manager_has_a_warning(tmp_path: Path) -> None:
    """What one side of the tests may not see must be taken out before the report is passed on."""
    extra = []
    for count in (1, 2):
        lengths = {}
        for owner in ("other_manager", "demo_test_manager"):
            folder = tmp_path / f"{owner}{count}"
            folder.mkdir()
            world = World(folder, owners={PAGE: owner})
            world.talk(user("red blue", 0))
            world.start(11, answers=[reader_answer(contradictions=[contradiction(quote) for quote in ("red", "blue")[:count]])])
            [(recipient, text)] = world.messages
            lengths[recipient] = len(text.replace(recipient, ""))
        extra.append(lengths["test_systems_manager"] - lengths["other_manager"])
    assert 0 < extra[0] and extra[1] == 2 * extra[0]


def test_an_unusable_item_is_dropped_alone(world: World) -> None:
    world.talk(user("a", 0))
    no_sentence = idea("a", idea="BAD 1")
    del no_sentence["sentence"]
    ideas = [no_sentence, idea("a", idea="BAD 2", private="false"), idea("a", idea="GOOD 1")]
    contradictions = [
        contradiction("a", talk="BAD 3", sentence=" "),
        contradiction("a", talk="BAD 4", who_is_wrong="user"),
        contradiction("a", talk="AGENT WRONG", who_is_wrong="agent", sentence=None),
        contradiction("a", talk="GOOD 2"),
    ]
    world.start(10, answers=[reader_answer(ideas=ideas, contradictions=contradictions)])
    world.start(NEXT_08_00)
    told = world.told("demo_manager")
    assert "GOOD 1" in told and "GOOD 2" in told and "BAD" not in told and "AGENT WRONG" not in told
    [line] = world.log("stretch")
    assert (line["unusable"], len(line["agent_wrong"])) == (4, 1)


def test_a_secret_goes_nowhere(world: World) -> None:
    typed, found = "ghp_" + "a" * 20, "ghp_" + "b" * 20  # parts of tokens, too short for the pre-push hook
    world.talk(user(f"The key is {typed} for now.", 0))
    fields = {"sentence": f"Use {found}.", "page": PAGE}
    answer = reader_answer(
        ideas=[idea("for now", idea=f"KEY {found}", delete_or_change=found, **fields)],
        contradictions=[contradiction("The key is", talk=f"KEY {found}", page_quote=found, **fields)],
        agent_mistakes=[{"user_quote": "The key is", "what": found}],
    )
    unusable = json.dumps({"output_state": "error", "problem": f"PAGES CLOSED {found}"})
    outputs = [world.start(10, answers=[unusable]), world.start(15, answers=[answer]), world.start(NEXT_08_00)]
    assert "PAGES CLOSED" in "".join(outputs[0][1]["warnings"]) and "PAGES CLOSED" in world.log("read_failed")[0]["problem"]
    assert len(world.messages) == 2 and all("KEY" in text for _, text in world.messages)
    everything = "".join([*world.briefs, *(text for _, text in world.messages), json.dumps(outputs), world.log_path.read_text()])
    assert typed not in everything and found not in everything
