"""The facts that a session found out: what propose does with them and what daily tells the pages' owners."""

import json
from pathlib import Path
from typing import Any

import pytest

from nn.pinfo.session_end_page_corrections.tests.session_end_page_corrections__common import (
    World,
    copy_answer,
    found_fact,
    session_id,
    verdict,
)

NOTES = "demo__notes"
OTHER_NOTES = "other__notes"
TEST_PLAN = "demo__test_plan"
TOKEN = "ghp_" + "a1B2" * 9


@pytest.fixture
def world(tmp_path: Path) -> World:
    world = World(tmp_path)
    world.set_config()
    return world


def test_a_fact_is_kept_for_the_owner_and_told_once(world: World) -> None:
    """The made-up home has no ~/NN-pages, which does no harm."""
    page = world.add_page(NOTES, owner="other_manager")
    before = page.text

    exit_code, output = world.find_out(found_fact(NOTES, "It closes at noon.", evidence="I stood there."))

    assert (exit_code, output["output_state"], output["outcomes"], output["fact_outcomes"]) == (0, "done", {}, {"for_owner": 1})
    assert not output.get("warnings")
    assert [line["fact_outcomes"] for line in world.log("session_done")] == [{"for_owner": 1}]
    assert (page.text, page.suggested_text, world.writes, world.messages) == (before, None, [], [])

    exit_code, output = world.daily()

    assert (exit_code, output["output_state"], output["owners"]) == (0, "sent", ["other_manager"])
    [(owner, text)] = world.messages
    assert owner == "other_manager"
    assert all(part in text for part in ("It closes at noon.", NOTES, "demo_manager", "I stood there."))

    _, output = world.daily()
    assert (output["output_state"], len(world.messages), world.writes) == ("nothing_to_send", 1, [])


@pytest.mark.parametrize(
    ("owner", "reader_answer", "outcome"),
    [
        ("demo_manager", verdict("known"), "known"),
        ("demo_manager", verdict("needless"), "needless"),
        ("demo_manager", verdict("wrong"), "wrong"),
        ("demo_manager", verdict("unknown"), "unknown"),
        ("demo_manager", "It looks right to me.", "unknown"),
        ("demo_manager", verdict("tells_other_side"), "unknown"),
        ("demo_test_manager", verdict("tells_other_side"), "tells_other_side"),
    ],
)
def test_a_fact_that_the_second_reader_turns_down_is_not_told(world: World, owner: str, reader_answer: str, outcome: str) -> None:
    world.add_page(NOTES, owner=owner)
    world.reader_answer = reader_answer

    world.find_out(found_fact(NOTES))
    _, output = world.daily()

    assert (world.fact_outcomes(), len(world.briefs)) == ([outcome], 1)
    assert (output["output_state"], world.messages) == ("nothing_to_send", [])


@pytest.mark.parametrize(
    ("agent", "fact", "outcome"),
    [
        ("demo_manager", {name: value for name, value in found_fact(NOTES).items() if name != "evidence"}, "unusable"),
        ("demo_manager", found_fact(NOTES, " "), "unusable"),
        ("demo_manager", found_fact(NOTES, search_words="locked"), "unusable"),
        ("demo_manager", found_fact(NOTES, search_words=[" "]), "unusable"),
        ("demo_manager", found_fact(NOTES, search_words=["locked", 1]), "unusable"),
        ("demo_coder", found_fact(TEST_PLAN), "not_for_this_agent"),
        ("demo_manager", found_fact("demo__missing"), "page_not_found"),
        ("demo_manager", found_fact("open__notes"), "open_to_anyone"),
        ("demo_manager", found_fact("unreadable__notes"), "read_failed"),
        ("demo_test_manager", found_fact(TEST_PLAN), "not_for_owner"),
    ],
)
def test_a_fact_that_does_not_reach_the_second_reader_is_not_told(world: World, agent: str, fact: dict[str, Any], outcome: str) -> None:
    world.add_page(NOTES)
    world.add_page(TEST_PLAN, owner="demo_manager")
    world.add_page("open__notes").open_to_anyone = True
    world.add_page("unreadable__notes").drive_values_error = "Drive gave no answer."

    exit_code, output = world.find_out(fact, agent=agent)
    world.daily()

    assert (exit_code, output["fact_outcomes"], world.fact_outcomes()) == (0, {outcome: 1}, [outcome])
    assert (world.briefs, world.messages) == ([], [])
    assert bool(output.get("warnings")) == bool(world.log("fact")[0].get("failure")) == (outcome == "read_failed")


def test_a_secret_in_a_fact_stands_nowhere(world: World) -> None:
    world.add_page(NOTES)

    _, output = world.find_out(
        found_fact(NOTES, f"Log in with {TOKEN}."),
        found_fact(NOTES, evidence=f"I logged in with {TOKEN}.", search_words=["locked", TOKEN]),
    )
    _, dry_output = world.daily("--dry_run")
    world.daily()

    assert (world.fact_outcomes(), len(world.briefs)) == (["secret", "for_owner"], 1)
    [(_, text)] = world.messages
    assert TOKEN not in world.log_path.read_text() + text + json.dumps([output, dry_output])


@pytest.mark.parametrize("first_copy_fails", [False, True])
def test_only_the_first_two_facts_of_the_first_usable_copy_count(world: World, first_copy_fails: bool) -> None:
    world.add_page(NOTES)
    three_facts = copy_answer(found_out=[found_fact(NOTES, fact) for fact in ("Fact one.", "Fact two.", "Fact three.")])
    one_fact = copy_answer(found_out=[found_fact(NOTES, "Fact four.")])

    _, output = world.propose(answers=[None, three_facts] if first_copy_fails else [three_facts, one_fact])

    assert output["fact_outcomes"] == {"for_owner": 2}
    assert [line["fact"] for line in world.log("fact")] == ["Fact one.", "Fact two."]
    assert len(world.briefs) == 2


@pytest.mark.parametrize(
    ("first_verdict", "second_outcome"),
    [("right", "repeated"), ("known", "repeated"), ("needless", "repeated"), ("wrong", "repeated"), ("unknown", "for_owner")],
)
def test_a_fact_that_was_judged_before_is_repeated(world: World, first_verdict: str, second_outcome: str) -> None:
    world.add_page(NOTES)
    world.reader_answer = verdict(first_verdict)
    world.find_out(found_fact(NOTES))
    world.reader_answer = verdict("right")

    world.find_out(found_fact(NOTES, evidence="I saw it too."), session=session_id(2))
    world.daily()

    first, second = world.log("fact")
    assert (second["outcome"], second["id"]) == (second_outcome, first["id"])
    assert len(world.briefs) == (1 if second_outcome == "repeated" else 2)
    assert len(world.messages) == (1 if "for_owner" in world.fact_outcomes() else 0)


@pytest.mark.parametrize(
    ("agent", "owner"), [("demo_test_coder_2", "demo_manager"), ("demo_manager", "demo_test_manager"), ("test_systems_manager", "demo_manager")]
)
def test_the_other_side_is_told_a_fact_without_its_evidence(world: World, agent: str, owner: str) -> None:
    world.add_page(NOTES, owner=owner)
    world.reader_answer = verdict("right", why="It is so, says reasonword.")
    world.find_out(found_fact(NOTES, "It closes at noon.", evidence="It is so, says evidenceword."), agent=agent)

    _, dry_output = world.daily("--dry_run")
    _, output = world.daily()

    [(receiver, text)] = world.messages
    assert receiver == owner
    assert "It closes at noon." in text and f"The evidence is left out; ask {agent}" in text
    everything_told = text + json.dumps([dry_output, output])
    assert "evidenceword" not in everything_told and "reasonword" not in everything_told


def test_the_name_of_a_skill_stands_for_its_page_in_a_fact(world: World) -> None:
    title = "call_agent_skill__instructions"
    world.add_page(title)

    world.find_out(found_fact("call-agent"))
    world.daily()

    assert [(line["page"], line["outcome"]) for line in world.log("fact")] == [(title, "for_owner")]
    [(_, text)] = world.messages
    assert title in text


def test_the_second_reader_sees_where_the_fact_may_stand_already(world: World) -> None:
    world.add_page(NOTES, body="The page says currentword.")
    world.add_page(OTHER_NOTES, owner="other_manager")
    pages = world.home / "NN-pages"
    pages.mkdir()
    (pages / f"{NOTES}.md").write_text("It is locked, says ownfileword.\n")
    (pages / f"{OTHER_NOTES}.md").write_text("It is LOCKED, says otherpageword.\nIt is open, says unmatchedword.\n")
    world.find_out(
        found_fact(NOTES, "The gate is Locked, says sentbeforeword."),
        found_fact(OTHER_NOTES, "The gate is locked, says otherownerword."),
    )
    world.reader_answer = verdict("needless")
    world.find_out(found_fact(NOTES, "The gate is locked, says turneddownword."), session=session_id(2))
    world.reader_answer = verdict("right")

    world.find_out(found_fact(NOTES, "It closes, says factword.", evidence="I saw evidenceword."), session=session_id(3))

    assert world.fact_outcomes() == ["for_owner", "for_owner", "needless", "for_owner"]
    words = ("factword", "evidenceword", "currentword", "otherpageword", "sentbeforeword")
    words_to_leave_out = ("ownfileword", "unmatchedword", "otherownerword", "turneddownword")
    assert [word for word in words + words_to_leave_out if word in world.briefs[-1]] == list(words)
