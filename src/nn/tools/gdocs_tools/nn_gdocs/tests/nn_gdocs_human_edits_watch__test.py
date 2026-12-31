"""tools__contract, section 12: a text event of human-edits-watch leaves out the lines that agents wrote with nn-gdocs on this machine, and no line of a person."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

HEADER = "Owner: x · #edit\n"
LINES = "Twin.\nMiddle.\nTwin.\nAlpha one.\nBravo two.\nCharlie three.\nDelta four.\nEcho five.\n"
AGENT, PERSON = "Agent", "The user"  # the fake HOME's human-edits-watch.json lists only the first
OWN_PROCESS = Path(__file__).with_name("edit_in_own_process__cli.py")
Step = Callable[[SimpleNamespace], Iterator[str] | None]  # it yields ROUND where the watcher has a round while the step goes on, or STOP
ROUND, STOP = "round", "stop"  # after STOP the watcher starts again at once


class _Stop(Exception):
    pass


@pytest.fixture
def world(google, run_command, tmp_path) -> SimpleNamespace:
    doc = google.add(google.text(HEADER), google.table(["Key", "State"], ["disk", "old"]), google.text(LINES))
    world = SimpleNamespace(google=google, doc=doc, run_command=run_command, folder=tmp_path, last_editor=AGENT, version_less=0, clock=0.0)
    world.events = []  # what the watcher has printed, each with the time of its round
    world.while_drive_waits = None  # what happens before Drive answers the watcher's next question for the version
    return world


def _watch(world: SimpleNamespace, phases: list[list[Step]], *, while_running: bool) -> list[list[list[str]]]:
    """The changed_lines of each text event, sorted, for each phase. A phase is some edits and then 100 quiet seconds.

    While the watcher runs, it has a round after each edit. Otherwise it is stopped before a phase's edits and started again after them.
    """
    if while_running:
        return _session(world, phases)
    assert _session(world, [[]]) == [[]]
    found = []
    for steps in phases:
        for step in steps:
            list(step(world) or [])
        found += _session(world, [[]])
    return found


def _session(world: SimpleNamespace, phases: list[list[Step]]) -> list[list[list[str]]]:
    # Imported here, because the google fixture imports nn_gdocs afresh.
    from nn_gdocs.human_edits_watch import watch_human_edits
    from nn_gdocs.ignored_accounts__common import resolve_ignored_accounts

    out, found = io.StringIO(), []

    def rounds_and_stops() -> Iterator[str]:
        yield ROUND
        for steps in phases:
            start = len(world.events)
            for step in steps:
                yield from step(world) or []
                yield ROUND
            end = world.clock + 100
            while world.clock < end:
                yield ROUND
            found.append([sorted(event["changed_lines"]) for event in world.events[start:] if event["kind"] == "text"])
        yield STOP

    script = rounds_and_stops()

    def sleep(seconds: float) -> None:
        assert 0 < seconds < 30, "two rounds must fit into the 60 quiet seconds"
        world.events += [json.loads(line) | {"at": world.clock} for line in out.getvalue().splitlines()]
        out.seek(0)
        out.truncate()
        world.clock += seconds
        if next(script) == STOP:
            raise _Stop

    inline = httpx.QueryParams({"includeTabsContent": "true", "suggestionsViewMode": "SUGGESTIONS_INLINE", "commentsViewMode": "SHOWN"})
    while len(found) < len(phases):
        with pytest.raises(_Stop):
            watch_human_edits(
                probe_version=lambda: _version_and_editor(world),
                list_comments=lambda _since: [],
                read_raw_doc=lambda: world.doc.as_json(inline),
                ignored_accounts=resolve_ignored_accounts(None, config_path=None, resolve_identity=lambda _account: {}),
                state_file=Path.home() / f".local/state/nn-gdocs/human-edits-watch/{world.doc.doc_id}.json",
                out=out,
                err=io.StringIO(),
                sleep=sleep,
                now=lambda: world.clock,
            )
    return found


def _version(world: SimpleNamespace) -> int:
    """Two higher for each edit: one higher, with an agent as the last editor, gives no event for the agent's edit even if nothing leaves its lines out."""
    return 2 * world.doc.revision - world.version_less


def _version_and_editor(world: SimpleNamespace) -> dict[str, object]:
    if happens := world.while_drive_waits:
        world.while_drive_waits = None
        happens()
    return {"version": str(_version(world)), "last_modifying_user": {"displayName": world.last_editor}}


def _put_into_one_version_of_the_agent(world: SimpleNamespace, last: int) -> None:
    """Drive puts all edits since the version ``last`` into the next one, and names the agent."""
    world.version_less += _version(world) - (last + 1)
    world.last_editor = AGENT


# The edits.


def _agent(command: str, *options: str) -> Step:
    def step(world: SimpleNamespace) -> None:
        result = world.run_command(command, world.doc.doc_id, *options)
        assert result.state in ("ok", "applied"), result
        world.last_editor = AGENT

    return step


def _agent_replaces(find: str, new: str) -> Step:
    return _agent("edit-replace", "--find", find, "--replace", new)


def _agent_makes_two_changes(world: SimpleNamespace) -> None:
    file = world.folder / "changes.json"
    file.write_text(json.dumps([{"op": "replace", "find": "Bravo two.\n", "text": ""}, {"op": "replace", "find": "four", "text": "4"}]))
    _agent("doc_change_list_apply", str(file))(world)


def _agent_moves_a_line(world: SimpleNamespace) -> None:
    line = "Charlie, so I say three."
    file = world.folder / "changes.json"
    file.write_text(json.dumps([{"op": "replace", "find": f"{line}\n", "text": ""}, {"op": "insert_after", "find": "Echo five.", "text": f"\n{line}"}]))
    _agent("doc_change_list_apply", str(file))(world)


def _agent_suggests_a_table_row(world: SimpleNamespace) -> None:
    file = world.folder / "changes.json"
    file.write_text(json.dumps([{"op": "table_row_insert", "find": "disk", "cells": ["lamp", "new"]}]))
    _agent("doc_change_list_apply", str(file), "--mode", "suggest")(world)
    assert world.doc.suggestions


def _agent_applies_a_draft(world: SimpleNamespace) -> None:
    draft = Path(world.run_command("doc_draft_save", world.doc.doc_id, "--dir", str(world.folder / "draft")).out["draft"])
    text = draft.read_text(encoding="utf-8")
    assert "Bravo two." in text and "four" in text, text
    draft.write_text(text.replace("Bravo two.", "Bravo two.\n\nA new line.").replace("four", "4"), encoding="utf-8")
    result = world.run_command("doc_draft_apply", str(draft))
    assert result.state == "applied", result
    world.last_editor = AGENT


def _agent_on_another_machine(world: SimpleNamespace) -> None:
    """The command has a HOME, a folder of settings and a process of its own."""
    home = world.folder / "other_home"
    settings = home / ".config/nedsnodes/human-edits-watch.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"ignore_display_names": [AGENT]}))
    token = Path(os.environ["NN_GDOCS_CONFIG_DIR"], "tokens/claude.json").read_text()
    (home / "config/tokens").mkdir(parents=True)
    (home / "config/tokens/claude.json").write_text(token)
    given = {"tokens": world.doc.tokens, "command": ["edit-replace", world.doc.doc_id, "--find", "four", "--replace", "4"]}
    done = subprocess.run(
        [sys.executable, str(OWN_PROCESS)],
        check=False,
        input=json.dumps(given),
        env=os.environ | {"HOME": str(home), "NN_GDOCS_CONFIG_DIR": str(home / "config")},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done
    world.doc.tabs[0].tokens = json.loads(done.stdout.splitlines()[-1])
    world.doc.revision += 1
    world.last_editor = AGENT


def _person(*changes: tuple[str, str]) -> Step:
    """Each change is words to type and the words that they go in front of, or words to take out and an empty string."""

    def step(world: SimpleNamespace) -> None:
        for words, before in changes:
            world.doc.someone_inserts(before, words) if before else world.doc.someone_deletes(words)
        world.last_editor = PERSON

    return step


def _person_types_while_the_command_runs(world: SimpleNamespace) -> None:
    def type_once() -> None:
        world.google.after_write = None
        _person(("A new line.\n", "Bravo"))(world)

    world.google.after_write = type_once
    result = world.run_command("edit-replace", world.doc.doc_id, "--find", "four", "--replace", "4")
    assert result.state == "ok" and world.last_editor == PERSON, result


def _person_types_in_a_version_of_the_agent(world: SimpleNamespace) -> None:
    last = _version(world)
    ADDED(world)
    _put_into_one_version_of_the_agent(world, last)


def _person_types_while_the_command_waits(seconds: float) -> Step:
    """The person types right after the agent's write has landed, and the watcher has rounds for so many seconds before the command goes on."""

    def step(world: SimpleNamespace) -> Iterator[str]:
        last, has_landed, may_end = _version(world), threading.Event(), threading.Event()

        def type_and_wait() -> None:
            world.google.after_write = None
            ADDED(world)
            _put_into_one_version_of_the_agent(world, last)
            has_landed.set()
            assert may_end.wait(30)

        world.google.after_write = type_and_wait
        with ThreadPoolExecutor(1) as pool:
            running = pool.submit(world.run_command, "edit-replace", world.doc.doc_id, "--find", "four", "--replace", "4")
            try:
                assert has_landed.wait(30)
                end = world.clock + seconds
                while world.clock < end:
                    yield ROUND
            finally:
                may_end.set()
            assert running.result().state == "ok"

    return step


def _person_types_just_before_a_post_lands(world: SimpleNamespace) -> None:
    def type_once() -> None:
        world.google.before_write = None
        ADDED(world)

    world.google.before_write = type_once
    _agent("edit-append", "--mode", "edit", "--text", "\nThe last line.")(world)
    assert world.google.before_write is None and world.doc.text().endswith("The last line.\n"), world.doc.text()


def _person_types_after_a_slow_round(world: SimpleNamespace) -> Iterator[str]:
    """A round of the watcher takes 51 seconds, and the agent writes near its end. The next round finds the person's line, less than 60 seconds after the write."""
    written_at = []

    def wait() -> None:
        world.clock += 46
        _agent_replaces("four", "4")(world)
        written_at.append(world.clock)
        world.clock += 5

    world.while_drive_waits = wait
    yield ROUND
    _person_types_in_a_version_of_the_agent(world)
    assert world.clock - written_at[0] < 60


def _watcher_restarts(_world: SimpleNamespace) -> Iterator[str]:
    yield STOP


def _person_accepts(world: SimpleNamespace) -> None:
    (suggestion,) = world.doc.suggestions
    world.doc._settle(suggestion["suggestionId"], accept=True)
    world.doc.revision += 1
    world.last_editor = PERSON


WHEN = pytest.mark.parametrize("while_running", [True, False], ids=["while_it_runs", "while_it_is_stopped"])


@WHEN
@pytest.mark.parametrize(
    "edits",
    [
        [_agent_replaces("four", "4")],
        [_agent("edit-append", "--text", "\nThe last line.")],
        [_agent("edit-append", "--mode", "edit", "--text", "\nThe last line.")],
        [_agent_makes_two_changes],
        [_agent_applies_a_draft],
        [_agent_replaces("four", "4"), _agent_replaces("Delta 4", "Delta 5")],
        [_agent("suggest-insert", "--after", "Delta", "--text", " and more.\nIn all,")],
        [_agent_suggests_a_table_row],
    ],
    ids=[
        "edit-replace",
        "edit-append",
        "edit-append_--mode_edit",
        "doc_change_list_apply",
        "doc_draft_apply",
        "the_same_line_twice",
        "suggestion_with_a_line_break",
        "suggested_table_row",
    ],
)
def test_an_agents_own_edits_give_no_text_event(world, edits, while_running) -> None:
    before = world.doc.text()
    found = _watch(world, [edits, [_person(("or so ", "five."))], [_agent_replaces("or so", "about")]], while_running=while_running)
    assert found == [[], [["+ Echo or so five.", "- Echo five."]], []] and "Echo about five." in world.doc.text() != before, found


NEW, ADDED = "+ A new line.", _person(("A new line.\n", "Bravo"))
AGENT_WRITES = _agent("edit-insert", "--after", "Bravo two.", "--text", "\nA new line.")
AGENT_TAKES_OUT = _agent_replaces("Bravo two.\nCharlie", "Charlie")


# What is done, the lines that the event must list, and the lines that it may list too.
CASES: dict[str, tuple[list[Step], list[str], list[str]]] = {
    "a_line_before_the_agents_edit": ([ADDED, _agent_replaces("four", "4")], [NEW], []),
    "a_line_after_the_agents_edit": ([_agent_replaces("four", "4"), ADDED], [NEW], []),
    "words_in_a_line_that_the_agent_then_changes": (
        [_person((", so I say", " three")), _agent_replaces("three", "3")],
        ["- Charlie, so I say three.", "+ Charlie, so I say 3."],
        ["- Charlie three."],
    ),
    "words_in_a_line_that_the_agent_then_takes_out": (
        [_person((", so I say", " three")), _agent_replaces("Charlie, so I say three.\nDelta", "Delta")],
        ["- Charlie three.", "- Charlie, so I say three."],
        [],
    ),
    "a_word_in_the_agents_line": ([AGENT_WRITES, _person(("long ", "line."))], ["+ A new long line."], ["- A new line."]),
    "puts_back_a_line": ([AGENT_TAKES_OUT, _person(("Bravo two.\n", "Charlie"))], ["+ Bravo two."], []),
    "takes_out_the_agents_line": ([AGENT_WRITES, _person(("A new line.\n", ""))], ["- A new line."], []),
    "puts_back_a_word": ([_agent_replaces("four", "4"), _person(("4", ""), ("four", ".\nEcho"))], ["- Delta 4.", "+ Delta four."], []),
    "puts_back_a_word_that_the_agent_changes_again": (
        [_agent_replaces("four", "4"), _person(("4", ""), ("four", ".\nEcho")), _agent_replaces("four", "4")],
        ["- Delta four.", "+ Delta 4."],
        ["- Delta 4."],
    ),
    "puts_back_a_line_that_the_agent_takes_out_again": (
        [AGENT_TAKES_OUT, _person(("Bravo two.\n", "Charlie")), AGENT_TAKES_OUT],
        ["- Bravo two."],
        [],
    ),
    "takes_out_a_line_that_the_agent_puts_in_again_and_takes_out": (
        [_person(("Bravo two.\n", "")), _agent("edit-insert", "--after", "Alpha one.", "--text", "\nBravo two."), AGENT_TAKES_OUT],
        ["- Bravo two."],
        [],
    ),
    "takes_out_a_line_that_the_agent_puts_in_again_with_new_words_beside_it_and_takes_out": (
        [
            _person(("Bravo two.\n", ""), (", so I say", " three")),
            _agent_replaces("Charlie, so I say three.", "Bravo two.\nCharlie 3."),
            AGENT_TAKES_OUT,
        ],
        ["- Bravo two.", "- Charlie, so I say three.", "+ Charlie 3."],
        ["- Charlie three."],
    ),
    "puts_back_one_of_two_equal_lines_that_the_agent_takes_out_again": (
        [_agent_replaces("Twin.\nAlpha", "Alpha"), _person(("Twin.\n", "Alpha")), _agent_replaces("Twin.\nAlpha", "Alpha")],
        ["- Twin."],
        ["+ Twin."],
    ),
    "takes_out_a_line_and_puts_back_the_next_that_the_agent_takes_out_again": (
        [_person(("Alpha one.\n", "")), AGENT_TAKES_OUT, _person(("Bravo two.\n", "Charlie")), AGENT_TAKES_OUT],
        ["- Alpha one.", "- Bravo two."],
        [],
    ),
    "puts_back_a_word_that_the_agent_changes_again_after_a_new_line_below": (
        [
            _agent_replaces("five", "5"),
            _person(("five", "5."), ("5", "")),
            _agent("edit-append", "--text", "\nThe last line."),
            _agent_replaces("five", "5"),
        ],
        ["- Echo five.", "+ Echo 5."],
        ["- Echo 5."],
    ),
    "a_line_that_the_agent_takes_out_with_new_words_beside_it": (
        [ADDED, _agent_replaces("A new line.\nBravo two.", "Bravo 2.")],
        ["- A new line.", "+ Bravo 2."],
        ["- Bravo two."],
    ),
    "takes_out_the_line_that_the_agent_changed_beside_the_persons": (
        [ADDED, _agent_replaces("A new line.\nBravo two.", "Bravo 2."), _person(("Bravo 2.\n", ""))],
        ["- A new line.", "- Bravo 2."],
        ["- Bravo two."],
    ),
    "puts_back_a_line_that_the_agent_takes_out_with_new_words_beside_it": (
        [AGENT_TAKES_OUT, _person(("Bravo two.\n", "Charlie")), _agent_replaces("Bravo two.\nCharlie three.", "Charlie 3.")],
        ["- Bravo two.", "+ Charlie 3."],
        ["- Charlie three."],
    ),
    "words_in_a_line_that_the_agent_moves": (
        [_person((", so I say", " three")), _agent_moves_a_line],
        ["- Charlie, so I say three."],
        ["- Charlie three.", "+ Charlie, so I say three."],
    ),
    "words_in_a_paragraph_that_the_agent_splits": (
        [_person((", so I say", " three")), _agent_replaces("so I say", "so\nI say")],
        ["- Charlie, so I say three.", "+ Charlie, so", "+ I say three."],
        ["- Charlie three."],
    ),
    "a_paragraph_that_the_agent_splits": ([ADDED, _agent_replaces("new line", "new\nline")], ["- A new line.", "+ A new", "+ line."], []),
    "a_line_that_the_agent_changes_and_the_person_takes_out": (
        [ADDED, _agent_replaces("new line", "newer line"), _person(("A newer line.\n", ""))],
        ["- A new line.", "- A newer line."],
        [],
    ),
    "the_same_words_as_the_agent": ([_agent("edit-append", "--text", "\nDone."), _person(("Done.\n", "Bravo"))], ["+ Done."], []),
    "a_line_while_the_command_runs": ([_person_types_while_the_command_runs], [NEW], ["- Delta four.", "+ Delta 4."]),
    "a_line_in_a_version_of_the_agent": ([_agent_replaces("four", "4"), _person_types_in_a_version_of_the_agent], [NEW], []),
    "a_line_in_a_version_of_the_agent_while_the_command_runs": (
        [_person_types_while_the_command_waits(1)],
        [NEW],
        ["- Delta four.", "+ Delta 4."],
    ),
    "a_line_in_a_version_of_the_agent_after_a_restart": (
        [_agent_replaces("four", "4"), _watcher_restarts, _person_types_in_a_version_of_the_agent],
        [NEW],
        [],
    ),
    "a_line_in_a_version_of_the_agent_while_the_command_waits_for_long": (
        [_person_types_while_the_command_waits(25)],
        [NEW],
        ["- Delta four.", "+ Delta 4."],
    ),
    "a_line_in_a_version_of_the_agent_after_a_slow_round": ([_person_types_after_a_slow_round], [NEW], []),
    "a_line_just_before_the_agents_post_lands": ([_person_types_just_before_a_post_lands], [NEW], []),
    "accepts_a_suggestion": ([_agent("suggest-replace", "--find", "four", "--replace", "4"), _person_accepts], ["+ Delta 4."], ["- Delta four."]),
    "an_agent_on_another_machine": ([_agent_on_another_machine], ["+ Delta 4."], ["- Delta four."]),
}
# Who the event names, by the case and whether the watcher runs: nobody if it lists a new line of the agent beside the person's.
AUTHORS = {
    ("a_line_that_the_agent_takes_out_with_new_words_beside_it", True): "unknown",
    ("a_line_that_the_agent_takes_out_with_new_words_beside_it", False): "unknown",
    ("words_in_a_line_that_the_agent_then_takes_out", True): PERSON,
}
ONLY_WHILE_RUNNING = {name for name in CASES if name.startswith("a_line_in_a_version_of_the_agent")}


@pytest.mark.parametrize(
    ("name", "while_running"),
    [
        pytest.param(name, while_running, id=f"{name}-{'while_it_runs' if while_running else 'while_it_is_stopped'}")
        for name in CASES
        for while_running in (True, False)
        if while_running or name not in ONLY_WHILE_RUNNING
    ],
)
def test_what_a_person_does_beside_an_agents_edit_is_listed(world, name, while_running) -> None:
    steps, listed, may_be_listed = CASES[name]
    (events,) = _watch(world, [steps], while_running=while_running)
    assert [[line for line in lines if line not in may_be_listed] for lines in events] == [sorted(listed)], events
    authors = [event["author"] for event in world.events if event["kind"] == "text"]
    if name == "a_line_while_the_command_runs" and set(events[0]) & set(may_be_listed):
        assert authors == ["unknown"], authors  # so that the agent's words don't stand under the person's name, though Drive names the person
    assert authors == [AUTHORS.get((name, while_running), *authors)], authors


@WHEN
def test_a_persons_line_comes_before_the_agents_new_lines_when_an_event_is_full(world, while_running) -> None:
    old, new = ([f"{word} {number}." for number in range(25)] for word in ("Old", "New"))
    world.doc = world.google.add(world.google.text(HEADER + "\n".join([*old, "End.\n"])))
    block = "\n".join([*old[:12], "A new line.", *old[12:]])
    _watch(world, [[_person(("A new line.\n", "Old 12.")), _agent_replaces(block, "\n".join(new))]], while_running=while_running)
    (lines,) = [event["changed_lines"] for event in world.events if event["kind"] == "text"]
    assert len(lines) <= 20 and "- A new line." in lines, lines
    assert not [line for line in lines[: lines.index("- A new line.")] if line.startswith("+")], lines


@pytest.mark.parametrize(
    "agent_writes",
    [
        [_agent("suggest-replace", "--find", "four", "--replace", "4")],
        [_agent_replaces("four", "4"), _agent("suggest-replace", "--find", "five", "--replace", "5")],
    ],
    ids=["suggestion", "direct_edit_and_suggestion"],
)
def test_an_agents_writes_after_a_persons_edit_delay_no_event_and_change_no_author(world, agent_writes) -> None:
    typed_at = []

    def person_types_and_agent_writes(world: SimpleNamespace) -> Iterator[str]:
        ADDED(world)
        typed_at.append(world.clock)
        while world.clock < typed_at[0] + 30:
            yield ROUND
        for write in agent_writes:  # the watcher has no round between them
            write(world)

    _watch(world, [[person_types_and_agent_writes]], while_running=True)
    (event,) = [event for event in world.events if event["kind"] == "text"]
    assert (event["changed_lines"], event["author"]) == ([NEW], PERSON), event
    assert 60 <= event["at"] - typed_at[0] < 75, event  # the agent wrote after 30 seconds, and there is a round every 15
