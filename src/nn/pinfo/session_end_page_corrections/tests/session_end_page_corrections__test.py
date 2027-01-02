"""propose and daily, called through main with a made-up home, clock and outside programs."""

import hashlib
import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from nn.pinfo.session_end_page_corrections.tests.session_end_page_corrections__common import (
    CONFIG,
    NEW_TEXT,
    SENTENCE,
    ProgramStopped,
    Proposal,
    World,
    copy_answer,
    proposal,
    session_id,
    verdict,
)

NOTES = "demo__notes"
OTHER_NOTES = "other__notes"
ON, HELD_PAGES, LIMIT, SHARE = (f"session_end_page_corrections_{name}" for name in ("on", "held_pages", "max_usd_a_day", "share"))


@pytest.fixture
def world(tmp_path: Path) -> World:
    world = World(tmp_path)
    world.set_config()
    return world


def test_a_change_is_made_and_its_owner_told_once(world: World) -> None:
    page = world.add_page(NOTES, owner="other_manager")
    before = page.text

    exit_code, output = world.propose(proposal(NOTES))

    assert (exit_code, output["output_state"], output["outcomes"]) == (0, "done", {"changed": 1})
    assert page.text == before.replace(SENTENCE, NEW_TEXT)
    assert [len(world.log(kind)) for kind in ("copy", "proposal", "session_done")] == [2, 1, 1]
    assert world.messages == []

    exit_code, output = world.daily()

    assert (exit_code, output["output_state"], output["owners"]) == (0, "sent", ["other_manager"])
    assert output["changed"] is True
    [(owner, text)] = world.messages
    assert owner == "other_manager"
    assert all(part in text for part in (NOTES, SENTENCE, NEW_TEXT, "demo_manager"))

    exit_code, output = world.daily()
    assert (exit_code, output["output_state"], output["changed"], len(world.messages)) == (0, "nothing_to_send", False, 1)


@pytest.mark.parametrize(("command", "switch"), [("propose", None), ("propose", "true"), ("daily", None), ("daily", False)])
def test_switched_off_does_nothing(world: World, command: str, switch: Any) -> None:
    world.add_page(NOTES)
    world.propose(proposal(NOTES))
    world.write_config({name: value for name, value in (CONFIG | {ON: switch}).items() if value is not None})
    transcript = world.home / ".claude/projects/demo" / f"{session_id(2)}.jsonl"
    transcript.write_text("{}\n")
    files = {path: path.read_bytes() for path in world.home.rglob("*") if path.is_file()}
    world.calls.clear()

    exit_code, output = world.daily() if command == "daily" else world.main("propose", "--agent", "demo_manager", "--transcript", str(transcript))

    assert (exit_code, output["output_state"], world.calls) == (0, "switched_off", [])
    assert {path: path.read_bytes() for path in world.home.rglob("*") if path.is_file()} == files


@pytest.mark.parametrize(
    ("command", "config"),
    [
        ("propose", None),
        ("daily", None),
        ("propose", [CONFIG]),
        ("daily", [CONFIG]),
        ("propose", CONFIG | {HELD_PAGES: NOTES}),
        ("daily", CONFIG | {HELD_PAGES: NOTES}),
        ("propose", {name: value for name, value in CONFIG.items() if name != LIMIT}),
        ("propose", CONFIG | {LIMIT: 0}),
        ("propose", CONFIG | {LIMIT: "50"}),
        ("propose", CONFIG | {SHARE: 0}),
        ("propose", CONFIG | {SHARE: 1.5}),
        ("propose", CONFIG | {SHARE: "0.5"}),
    ],
)
def test_broken_settings_are_an_error(world: World, command: str, config: Any) -> None:
    world.write_config(config)
    if config is None:
        (world.home / ".config/nn-agents/nn-agents.json").unlink()

    exit_code, output = world.daily() if command == "daily" else world.propose(proposal(NOTES))

    assert (exit_code, output["output_state"], world.calls) == (2, "error", [])


def test_a_handled_session_is_not_handled_again(world: World) -> None:
    world.propose()
    exit_code, output = world.propose()
    assert (exit_code, output["output_state"], world.copies_made) == (0, "already_handled", 2)


@pytest.mark.parametrize(
    ("first_at", "second_at", "exit_code", "output_state", "copies_made"),
    [
        # One day in Pacific time, two in UTC.
        (datetime(2026, 1, 10, 8, 1, tzinfo=UTC), datetime(2026, 1, 11, 7, 0, tzinfo=UTC), 1, "over_daily_limit", 2),
        # The other way round: midnight, Pacific time, is between them.
        (datetime(2026, 1, 10, 7, 59, tzinfo=UTC), datetime(2026, 1, 10, 8, 1, tzinfo=UTC), 0, "done", 4),
    ],
)
def test_the_daily_limit(world: World, first_at: datetime, second_at: datetime, exit_code: int, output_state: str, copies_made: int) -> None:
    world.set_config(max_usd_a_day=2.5)  # two copies without a known price, and a second reader for 0.5
    world.add_page(NOTES)
    world.now = first_at
    world.propose(proposal(NOTES))
    assert [line["cost_usd"] for line in world.log("copy") + world.log("proposal")] == [None, None, 0.5]

    world.now = second_at
    second_exit_code, output = world.propose(session=session_id(2))

    assert (second_exit_code, output["output_state"], world.copies_made) == (exit_code, output_state, copies_made)


def test_only_a_drawn_session_is_handled(world: World) -> None:
    def is_drawn(session: str) -> bool:
        digest = hashlib.sha256(f"session_end_page_corrections:{session}".encode()).hexdigest()
        return int(digest[:8], 16) / 2**32 < 0.5

    sessions = [session_id(number) for number in range(1, 50)]
    drawn = next(session for session in sessions if is_drawn(session))
    not_drawn, handled_before = [session for session in sessions if not is_drawn(session)][:2]
    page = world.add_page(NOTES)
    world.propose(session=handled_before)
    world.set_config(share=0.5)
    world.calls.clear()

    for _ in range(2):
        exit_code, output = world.propose(proposal(NOTES), session=not_drawn)
        assert (exit_code, output["output_state"], world.calls) == (0, "not_drawn", [])
        assert [line["session_id"] for line in world.log("session_not_drawn")] == [not_drawn]

    exit_code, output = world.propose(session=handled_before)
    assert (exit_code, output["output_state"], world.calls) == (0, "already_handled", [])

    exit_code, output = world.propose(proposal(NOTES), session=drawn)
    assert (exit_code, output["output_state"], output["outcomes"]) == (0, "done", {"changed": 1})
    assert NEW_TEXT in page.text


@pytest.mark.parametrize(
    ("agent", "proposed", "outcome"),
    [
        ("demo_manager", {name: value for name, value in proposal(NOTES).items() if name != "problem"}, "unusable"),
        ("demo_manager", proposal(NOTES, new_text=SENTENCE), "unusable"),
        ("demo_manager", proposal(NOTES, new_text=" "), "unusable"),
        ("demo_coder", proposal("demo__test_plan"), "not_for_this_agent"),
        ("demo_manager", proposal("demo__missing"), "page_not_found"),
        ("demo_manager", proposal("Demo__notes"), "page_not_found"),  # also a held page, in another letter case
        ("demo_manager", proposal(NOTES, sentence="Nobody wrote this."), "sentence_not_found"),
        ("demo_manager", proposal(OTHER_NOTES), "sentence_not_found"),
        ("demo_manager", proposal(NOTES, sentence=f"{SENTENCE} This one stays too."), "sentence_not_found"),
        ("demo_manager", proposal("brackets__notes", sentence="Start it with --dry-run."), "sentence_not_found"),
        ("demo_manager", proposal("ownerless__notes"), "read_failed"),
    ],
)
def test_not_written_and_the_second_reader_not_asked(world: World, agent: str, proposed: Proposal, outcome: str) -> None:
    world.set_config(held_pages=[NOTES] if proposed["page"] == "Demo__notes" else [])
    world.add_page(NOTES)
    world.add_page("demo__test_plan")
    world.add_page(OTHER_NOTES, body=f"{SENTENCE} Then lock it. {SENTENCE}")
    world.add_page("brackets__notes", body="Start it with [--dry-run].")
    world.add_page("ownerless__notes", owner=None).drive_values_error = "Drive gave no answer."

    exit_code, output = world.propose(proposed, agent=agent)

    assert (exit_code, world.outcomes(), world.writes, world.briefs) == (0, [outcome], [], [])
    assert bool(output.get("warnings")) == bool(world.log("proposal")[0].get("failure")) == (outcome == "read_failed")


@pytest.mark.parametrize("open_to_anyone", [True, None])
@pytest.mark.parametrize(
    ("page", "outcome"),
    [("What is NedsNodes (NN)", "open_to_anyone"), ("what is nedsnodes (nn)", "page_not_found"), ("id-What is NedsNodes (NN)", "page_not_found")],
)
def test_a_page_that_outsiders_can_open_is_neither_read_nor_told(world: World, open_to_anyone: bool | None, page: str, outcome: str) -> None:
    """Whoever has its link may have written in it."""
    world.set_config(held_pages=["What is NedsNodes (NN)"])
    world.add_page("What is NedsNodes (NN)").open_to_anyone = open_to_anyone
    world.add_page(NOTES)

    world.propose(proposal(page), proposal(page, op="add"), proposal(NOTES))
    _, output = world.daily()

    assert world.outcomes() == [outcome, outcome, "changed"]
    assert len(world.calls_of("list-folder")) == 1
    assert all(NOTES in command for command in world.calls_of("read"))
    assert (len(world.briefs), len(world.writes), output["owners"]) == (1, 1, ["demo_manager"])
    [(_, text)] = world.messages
    assert NOTES in text and page not in text


def test_the_name_of_a_skill_stands_for_its_page(world: World) -> None:
    merge, call_agent, root_cause, git = (f"{name}_skill__instructions" for name in ("merge", "call_agent", "root_cause", "git_and_github"))
    for title in (merge, call_agent, root_cause):
        world.add_page(title)
    world.add_page(git).open_to_anyone = True
    page = world.add_page("root_cause")  # a page of its own, beside that of the skill root-cause

    world.propose(*(proposal(name) for name in ("merge", merge, "call-agent", "root-cause", "root_cause", "git-and-github")))
    world.daily()

    assert [(line["page"], line["outcome"]) for line in world.log("proposal")] == [
        (merge, "for_owner"),
        (merge, "repeated"),
        (call_agent, "for_owner"),
        (root_cause, "for_owner"),
        ("root_cause", "changed"),
        (git, "open_to_anyone"),
    ]
    assert NEW_TEXT in page.text and len(world.writes) == 1
    assert not any(git in command for command in world.calls_of("read"))
    [(owner, text)] = world.messages
    assert owner == "demo_manager" and all(title in text for title in (merge, call_agent, root_cause))


@pytest.mark.parametrize(
    ("owner", "told", "outcome"),
    [("nn-leader", "nn-leader", "changed"), (None, "pinfo_manager", "for_owner"), ("someone_else", "pinfo_manager", "for_owner")],
)
def test_who_is_told_when_no_listed_agent_owns_the_page(world: World, owner: str | None, told: str, outcome: str) -> None:
    world.add_page(NOTES, owner=owner)

    world.propose(proposal(NOTES))
    world.daily()

    assert world.outcomes() == [outcome]
    [(receiver, text)] = world.messages
    assert receiver == told and NEW_TEXT in text


def test_the_same_proposal_has_the_same_id_in_every_session(world: World) -> None:
    world.add_page(NOTES)
    world.add_page(OTHER_NOTES)

    world.propose(proposal(NOTES), proposal(NOTES, new_text="Keep it."), proposal(OTHER_NOTES))
    world.propose(proposal(NOTES, problem="It moved.", evidence="I read it."), session=session_id(2))

    ids = [line["id"] for line in world.log("proposal")]
    assert ids[3] == ids[0]
    assert len(set(ids)) == 3


def test_no_page_is_read_when_the_folder_cannot_be_listed(world: World) -> None:
    world.add_page(NOTES)
    world.list_folder_fails = True

    _, output = world.propose(proposal(NOTES))

    assert (world.outcomes(), world.calls_of("read"), world.briefs, world.writes) == (["read_failed"], [], [], [])
    assert output["warnings"]


@pytest.mark.parametrize(
    ("owner", "reader_answer", "outcome"),
    [
        ("demo_manager", verdict("needless"), "needless"),
        ("demo_manager", verdict("wrong"), "wrong"),
        ("demo_manager", verdict("unknown"), "unknown"),
        ("demo_manager", "It looks right to me.", "unknown"),
        ("demo_manager", json.dumps({"output_state": "judged", "verdict": "right"}), "unknown"),
        ("demo_manager", verdict("tells_other_side"), "unknown"),
        ("demo_test_manager", verdict("tells_other_side"), "tells_other_side"),
    ],
)
def test_the_second_reader_stops_a_proposal(world: World, owner: str, reader_answer: str, outcome: str) -> None:
    world.add_page(NOTES, owner=owner)
    world.reader_answer = reader_answer

    world.propose(proposal(NOTES))

    assert (world.outcomes(), world.writes) == ([outcome], [])
    _, output = world.daily()
    assert (output["output_state"], world.messages) == ("nothing_to_send", [])


class WorldWithReaderAnswers(World):
    """The second reader gives one answer after the other."""

    reader_answers: list[str]

    def run(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        if "--system-prompt-file" in command:
            self.reader_answer = self.reader_answers.pop(0)
        return super().run(command, **options)


def test_a_second_reader_without_a_usable_answer_is_asked_once_more(tmp_path: Path) -> None:
    world = WorldWithReaderAnswers(tmp_path)
    world.set_config()
    world.add_page(NOTES)
    world.reader_answers = ["It looks right to me.", verdict("right")]

    _, output = world.propose(proposal(NOTES))

    [line] = world.log("proposal")
    assert (line["outcome"], line["cost_usd"], "failure" in line, output["warnings"]) == ("changed", 1.0, False, [])
    assert (len(world.briefs), len(set(world.briefs))) == (2, 1)


def test_a_second_reader_is_not_asked_a_third_time(world: World) -> None:
    world.add_page(NOTES)
    world.reader_answer = "It looks right to me."

    world.propose(proposal(NOTES))

    assert (world.outcomes(), len(world.briefs)) == (["unknown"], 2)


@pytest.mark.parametrize(
    ("agent", "title", "owner", "op"),
    [
        ("demo_manager", "held__notes", "demo_manager", "change"),
        ("demo_manager", NOTES, "demo_manager", "add"),
        ("demo_manager", "AGENTS", "demo_manager", "change"),
        ("demo_manager", "demo__prompt", "demo_manager", "change"),
        ("demo_manager", "demo__instructions", "demo_manager", "change"),
        ("demo_manager", "demo__contract", "demo_manager", "change"),
        ("demo_test_manager", "demo__test_plan", "demo_test_manager", "change"),
        ("demo_manager", "demo__list", "demo_manager", "change"),
        ("demo_manager", NOTES, None, "change"),
        ("demo_manager", NOTES, "someone_else", "change"),
        ("demo_manager", NOTES, "demo_test_manager", "change"),
        ("demo_test_coder", NOTES, "demo_manager", "change"),
        ("demo_test_coder_2", NOTES, "demo_manager", "change"),
        ("demo_test_coder_2", "demo__test_plan", "test_systems_manager", "change"),
        ("test_systems_manager", NOTES, "demo_manager", "change"),
    ],
)
def test_kept_for_the_owner(world: World, agent: str, title: str, owner: str | None, op: str) -> None:
    world.set_config(held_pages=["held__notes"])
    world.add_page(title, owner=owner)

    world.propose(proposal(title, op=op), agent=agent)

    assert (world.outcomes(), world.writes) == (["for_owner"], [])


@pytest.mark.parametrize("agent", ["demo_test_manager", "test_systems_manager"])
@pytest.mark.parametrize("owner", ["demo_manager", "pinfo_manager", "someone_else", None])
def test_a_test_plan_is_told_to_no_owner_who_may_not_read_it(world: World, agent: str, owner: str | None) -> None:
    world.add_page("demo__test_plan", owner=owner)

    _, proposed = world.propose(proposal("demo__test_plan"), agent=agent)
    _, output = world.daily()

    assert (proposed["outcomes"], world.writes, world.briefs) == ({"not_for_owner": 1}, [], [])
    assert (output["output_state"], world.messages) == ("nothing_to_send", [])


@pytest.mark.parametrize(("held_pages", "outcome"), [([], "suggested"), ([NOTES], "for_owner")])
def test_a_suggest_page_is_never_changed_directly(world: World, held_pages: list[str], outcome: str) -> None:
    world.set_config(held_pages=held_pages)
    page = world.add_page(NOTES, tag="#suggest")
    before = page.text

    world.propose(proposal(NOTES))

    assert (world.outcomes(), page.text) == ([outcome], before)
    assert page.suggested_text == (before.replace(SENTENCE, NEW_TEXT) if outcome == "suggested" else None)
    assert len(world.writes) == (1 if outcome == "suggested" else 0)


def test_the_page_spells_the_sentence_differently(world: World) -> None:
    page = world.add_page(NOTES, body="See [[demo__AA]] and stop at a_b.")
    before = page.text

    world.propose(proposal(NOTES, sentence="See demo__AA and stop at a\\_b.", new_text="See [[demo__AA]] and stop at c_d."))

    assert world.outcomes() == ["changed"]
    assert page.text == before.replace("a_b", "c_d")


@pytest.mark.parametrize("mark", ["## ", "- ", "1. "])
def test_a_heading_or_list_item_keeps_its_mark(world: World, mark: str) -> None:
    page = world.add_page(NOTES, body=mark + SENTENCE)
    before = page.text

    world.propose(proposal(NOTES, sentence=mark + SENTENCE, new_text=mark + NEW_TEXT))

    assert world.outcomes() == ["changed"]
    assert page.text == before.replace(SENTENCE, NEW_TEXT)


def test_the_place_that_has_the_sentence_letter_for_letter_is_changed(world: World) -> None:
    page = world.add_page(NOTES, body="Run `it` twice.\nRun it twice.")
    before = page.text

    world.propose(proposal(NOTES, sentence="Run it twice.", new_text="Run it once."))

    assert world.outcomes() == ["changed"]
    assert page.text == before.replace("Run it twice.", "Run it once.")


def test_the_marks_of_an_export_are_not_written(world: World) -> None:
    page = world.add_page(NOTES)
    before = page.text

    world.propose(proposal(NOTES, new_text="Keep **the list** in the `cabinet`, as demo\\_notes and [naming__AA](src/nn/pinfo/naming__AA.md) say."))

    assert world.outcomes() == ["changed"]
    assert page.text == before.replace(SENTENCE, "Keep the list in the cabinet, as demo_notes and naming__AA say.")


@pytest.mark.parametrize(
    ("body", "sentence", "new_text"),
    [
        ("See [Rules](http://address) and stop.", "See Rules and stop.", "See Rules and go."),
        (SENTENCE, SENTENCE, "Keep the list in [the cabinet](http://address)."),
        ("See [[AGENTS]] and stop.", "See [[AGENTS]] and stop.", "See [[AGENTS]] and go."),
        (SENTENCE, SENTENCE, "Keep the list in [[AGENTS]]."),
        (SENTENCE, SENTENCE, "Keep the list in /swap/** and nowhere else."),
        (SENTENCE, SENTENCE, "Keep the list as the [naming rules](src/nn/pinfo/naming__AA.md) say."),
        ("Run `it` twice.", "Run it twice.", "Run them twice."),
        (SENTENCE, SENTENCE, "Keep the *whole* list in the drawer."),
        ("| List | the drawer |", "| List | the drawer |", "| List | the cabinet |"),
        (f"| List | {SENTENCE} |", SENTENCE, NEW_TEXT),
        (f"| List | {SENTENCE} Then lock it. |", SENTENCE, ""),
        (SENTENCE, SENTENCE, "Keep the list in the cabinet.\nLock it."),
        (SENTENCE, SENTENCE, "Keep **the list** in the drawer."),  # only marks differ
        (SENTENCE, SENTENCE, f"- {NEW_TEXT}"),
        (f"- {SENTENCE}", f"- {SENTENCE}", NEW_TEXT),
        # Deletions after which no words are left in the line
        (SENTENCE, SENTENCE, ""),
        (f"## {SENTENCE}", f"## {SENTENCE}", ""),
        (f"- {SENTENCE}", SENTENCE, ""),
        (f"3. {SENTENCE}", f"3. {SENTENCE}", ""),
        (f"3. {SENTENCE}", SENTENCE, ""),
    ],
)
def test_what_is_not_plain_is_left_to_the_owner(world: World, body: str, sentence: str, new_text: str) -> None:
    world.add_page(NOTES, body=body)

    world.propose(proposal(NOTES, op="change" if new_text else "delete", sentence=sentence, new_text=new_text))

    assert (world.outcomes(), world.writes) == (["for_owner"], [])


@pytest.mark.parametrize(
    ("line", "left"),
    [
        (f"3. Open it. {SENTENCE} Then lock it.", "3. Open it. Then lock it."),
        (f"{SENTENCE} Then lock it.", "Then lock it."),
        (f"Open it. {SENTENCE}", "Open it."),
    ],
)
def test_a_deletion_is_made_and_its_owner_told(world: World, line: str, left: str) -> None:
    page = world.add_page(NOTES, owner="other_manager", body=line)
    before = page.text

    world.propose(proposal(NOTES, op="delete", new_text=""))
    world.daily()

    assert world.outcomes() == ["changed"]
    assert page.text == before.replace(line, left)
    [(owner, text)] = world.messages
    assert owner == "other_manager" and SENTENCE in text


@pytest.mark.parametrize(("old", "new"), [("This line stays.", "The drawer is the right place."), (SENTENCE, NEW_TEXT)])
def test_a_page_edited_since_it_was_read_is_not_changed(world: World, old: str, new: str) -> None:
    page = world.add_page(NOTES)
    edited = page.text.replace(old, new)
    world.edited_meanwhile = (page, edited)

    world.propose(proposal(NOTES))

    assert (world.outcomes(), page.text) == (["for_owner"], edited)


def test_a_page_without_a_revision_id_is_not_written(world: World) -> None:
    world.add_page(NOTES).revision = None

    world.propose(proposal(NOTES))

    assert (world.outcomes(), world.writes) == (["for_owner"], [])


def test_a_direct_change_of_a_suggest_page_is_called_a_change(world: World) -> None:
    world.add_page(NOTES, tag="#suggest")
    world.writes_directly = True

    world.propose(proposal(NOTES))

    assert world.outcomes() == ["changed"]


def test_the_same_proposal_is_not_handled_twice(world: World) -> None:
    world.set_config(held_pages=[OTHER_NOTES])
    page = world.add_page(NOTES)
    before = page.text
    world.add_page(OTHER_NOTES)
    same = copy_answer(proposal(NOTES), proposal(OTHER_NOTES))

    world.propose(answers=[same, same])
    page.text = before  # the owner undoes the change
    world.propose(proposal(NOTES), proposal(OTHER_NOTES, op="delete", new_text=""), session=session_id(2))

    assert world.outcomes() == ["changed", "for_owner", "repeated", "repeated", "repeated", "repeated"]
    assert (len(world.writes), page.text) == (1, before)


def test_what_only_looks_repeated_or_forbidden_reaches_the_owner(world: World) -> None:
    world.add_page(NOTES)
    world.add_page("demo__test_plan", owner="demo_test_manager")

    world.propose(proposal(NOTES, op="add", new_text="Lock it."), proposal(NOTES, op="add", new_text="Then leave."))
    world.propose(proposal("demo__test_plan"), agent="test_systems_manager", session=session_id(2))

    assert world.outcomes() == ["for_owner", "for_owner", "for_owner"]


@pytest.mark.parametrize(
    ("write_fault", "reads_fail", "new_text", "outcome"),
    [
        ("after_writing", False, NEW_TEXT, "changed"),
        ("before_writing", False, NEW_TEXT, "for_owner"),
        ("before_writing", True, NEW_TEXT, "for_owner"),
        ("nothing_changed", False, NEW_TEXT, "for_owner"),
        ("before_writing", False, "Keep the list", "for_owner"),  # the page holds this already, as a part of the sentence
    ],
)
def test_the_write_fails(world: World, write_fault: Any, reads_fail: bool, new_text: str, outcome: str) -> None:
    page = world.add_page(NOTES)
    before = page.text
    world.write_fault = write_fault
    world.reads_fail_after_write = reads_fail

    _, output = world.propose(proposal(NOTES, new_text=new_text))

    assert world.outcomes() == [outcome]
    if outcome == "for_owner":
        assert output["warnings"] and world.log("proposal")[0]["failure"]
    assert page.text == (before.replace(SENTENCE, new_text) if outcome == "changed" else before)
    if reads_fail:
        write_problem = world.log("proposal")[0]["write_problem"]
        world.daily()
        [(_, text)] = world.messages
        assert write_problem and write_problem in text


def test_the_write_fails_and_the_new_text_stands_elsewhere(world: World) -> None:
    world.add_page(NOTES, body=f"{SENTENCE} Then lock it.\n{NEW_TEXT}")
    world.write_fault = "before_writing"

    world.propose(proposal(NOTES))

    assert world.outcomes() == ["for_owner"]


@pytest.mark.parametrize("answers", [[copy_answer(), copy_answer()], [None, "I have nothing to say."]])
def test_only_the_transcripts_of_the_copies_are_deleted(world: World, answers: list[str | None]) -> None:
    def transcripts() -> dict[Path, str]:
        return {path: path.read_text() for path in (world.home / ".claude/projects").rglob("*") if path.is_file()}

    world.propose()  # another session, which stays too
    own = world.home / ".claude/projects/demo" / f"{session_id(2)}.jsonl"
    before = transcripts()
    world.copies_leave_transcripts = True

    world.propose(session=session_id(2), answers=answers)

    after = transcripts()
    assert world.copies_made == 4
    assert after.pop(own)
    assert after == before


@pytest.mark.parametrize("failed_answer", [None, "I have nothing to say."])
def test_one_copy_fails(world: World, failed_answer: str | None) -> None:
    page = world.add_page(NOTES)

    exit_code, output = world.propose(answers=[failed_answer, f"Here it is:\n{copy_answer(proposal(NOTES))}\nThat is all."])

    assert (exit_code, output["output_state"], output["failed_copies"], output["outcomes"]) == (0, "done", 1, {"changed": 1})
    assert NEW_TEXT in page.text


def test_both_copies_fail(world: World) -> None:
    world.add_page(NOTES)

    exit_code, output = world.propose(answers=[None, "I have nothing to say."])
    assert (exit_code, output["output_state"], world.log("session_done")) == (2, "error", [])

    exit_code, output = world.propose(proposal(NOTES))
    assert (exit_code, output["outcomes"], world.copies_made) == (0, {"changed": 1}, 4)


def test_stopped_halfway(world: World) -> None:
    pages = [world.add_page(NOTES), world.add_page(OTHER_NOTES, body="Close the door.")]
    proposals = [proposal(NOTES), proposal(OTHER_NOTES, sentence="Close the door.", new_text="Close the gate.")]
    world.stop_at = "Close the gate."
    with pytest.raises(ProgramStopped):
        world.propose(*proposals)
    assert len(world.writes) == 1

    world.stop_at = None
    exit_code, output = world.propose(*proposals)

    assert (exit_code, output["outcomes"], world.copies_made) == (0, {"repeated": 1, "changed": 1}, 4)
    assert len(world.writes) == 2
    assert NEW_TEXT in pages[0].text and "Close the gate." in pages[1].text


@pytest.mark.parametrize("agent", ["demo_test_coder", "demo_test_coder_2"])
def test_the_other_side_is_not_told_the_evidence(world: World, agent: str) -> None:
    world.add_page("demo__contract")
    world.reader_answer = verdict("right", why="It is so, says reasonword.")
    world.propose(proposal("demo__contract", problem="The place is wrong.", evidence="It is so, says evidenceword."), agent=agent)

    _, dry_output = world.daily("--dry_run")
    _, output = world.daily()

    [(owner, text)] = world.messages
    assert owner == "demo_manager"
    assert "The place is wrong." in text and f"The evidence is left out; ask {agent}" in text
    everything_told = text + json.dumps([dry_output, output])
    assert "evidenceword" not in everything_told and "reasonword" not in everything_told


def test_a_secret_is_neither_written_told_nor_logged(world: World) -> None:
    token = "ghp_" + "a1B2" * 9
    world.set_config(held_pages=[OTHER_NOTES])
    world.add_page(NOTES)
    world.add_page(OTHER_NOTES)

    world.propose(proposal(NOTES, new_text=f"Log in with {token}."), proposal(OTHER_NOTES, evidence=f"I saw {token} there."))
    world.daily()

    assert (world.outcomes(), world.writes, len(world.briefs)) == (["secret", "for_owner"], [], 1)
    [(_, text)] = world.messages
    assert OTHER_NOTES in text and token not in text
    assert token not in world.log_path.read_text()


@pytest.mark.parametrize(("refusing", "other"), [("demo_manager", "other_manager"), ("other_manager", "demo_manager")])
def test_one_message_fails(world: World, refusing: str, other: str) -> None:
    world.add_page(NOTES, owner="demo_manager")
    world.add_page(OTHER_NOTES, owner="other_manager")
    world.propose(proposal(NOTES), proposal(OTHER_NOTES))
    world.refusing_owner = refusing

    exit_code, output = world.daily()

    assert (exit_code, output["output_state"], output["owners"]) == (2, "error", [other])
    assert [owner for owner, _ in world.messages] == [other]

    world.refusing_owner = None
    exit_code, output = world.daily()

    assert (exit_code, output["owners"]) == (0, [refusing])
    assert [owner for owner, _ in world.messages] == [other, refusing]


def test_a_dry_run_sends_and_logs_nothing(world: World) -> None:
    world.add_page(NOTES, owner="demo_manager")
    world.add_page(OTHER_NOTES, owner="other_manager")
    world.propose(proposal(NOTES), proposal(OTHER_NOTES))
    log = world.log_path.read_bytes()

    exit_code, output = world.daily("--dry_run")

    assert (exit_code, output["output_state"], output["dry_run"]) == (0, "sent", True)
    assert sorted(output["owners"]) == ["demo_manager", "other_manager"]
    assert (world.messages, world.log_path.read_bytes()) == ([], log)

    world.daily()
    assert dict(world.messages) == output["messages"]


def test_whether_the_changes_of_the_last_week_are_still_there(world: World) -> None:
    pages = {title: world.add_page(title) for title in ("old__notes", "standing__notes", "undone__notes", "gone__notes")}
    undone_before = pages["undone__notes"].text
    evening = world.now
    world.now = evening - timedelta(days=7, minutes=1)
    world.propose(proposal("old__notes"))
    world.now = evening - timedelta(days=6)
    world.propose(*(proposal(title) for title in ("standing__notes", "undone__notes", "gone__notes")), session=session_id(2))
    assert world.outcomes() == ["changed"] * 4
    pages["undone__notes"].text = undone_before
    del world.pages["gone__notes"]
    pages["standing__notes"].drive_values_error = "Drive gave no answer."
    world.now = evening

    exit_code, _ = world.daily()

    page_of = {line["id"]: line["page"] for line in world.log("proposal")}
    still_there = {page_of[line["proposal_id"]]: line["still_there"] for line in world.log("still_there")}
    assert (exit_code, still_there) == (0, {"standing__notes": True, "undone__notes": False, "gone__notes": None})
    assert len(world.writes) == 4
