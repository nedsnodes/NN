"""Tests of page_home_move against 16.3 of docs_system__contract, with the real moved_pages_update and page_change where they meet it.

Git is real, in temporary folders. The page server and Google are fakes.
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Callable
from copy import deepcopy
from itertools import count
from pathlib import Path
from typing import Any

import pytest

from nn.common.nn_gdocs_run__common import NnGdocsError
from nn.pinfo.docs_system.moved_pages_update import moved_pages_update
from nn.pinfo.docs_system.page_change import page_change
from nn.pinfo.docs_system.page_home_move import page_home_move as program
from nn.pinfo.docs_system.page_home_move.page_home_move import build_gone_notice
from nn.pinfo.docs_system.pages_folder_update.page_text import build_home_notice
from nn.pinfo.docs_system.tests.moved_pages_fakes__common import CHANGE_COMMAND, OTHER, PAGE, PLAN, TEXT, Killed, MovedPages, git

ODD_TEXT = "Owner: a_manager\n\n\nTwo spaces  , a tab\t, für 5 € 🙂, \\_.  \r\nA lone\rreturn.\nNo line break at the end"
TO_SERVER, BACK = ("--to_server", "a_page"), ("--back",)


class World(MovedPages):
    def __init__(self, place: Path, capsys: pytest.CaptureFixture[str]) -> None:
        super().__init__(place)
        self.capsys, self.asks_without_lock = capsys, False
        self.in_doc: dict[str, list[Any]] = {"applied_suggestion_ids": [], "suggestion_threads": [], "comments": []}
        self.google_fails = False
        self.doc_ids = {f"ID_{title}" for title in (PAGE, OTHER, PLAN)}
        if not self.list.exists():
            self.list.write_text(json.dumps({"server": "http://127.0.0.1:1", "change_command": CHANGE_COMMAND, "pages": {}}))

    def copy_to(self, place: Path) -> World:
        """The same pages in other folders, which is faster than making them again."""
        shutil.copytree(self.place, place, symlinks=True)
        world = World(place, self.capsys)
        world.server.pages = deepcopy(self.server.pages)
        return world

    def run_gdocs(self, arguments: list[str], *_more: Any, **_options: Any) -> dict[str, Any]:
        assert arguments[0] == "read" and arguments[1] in self.doc_ids and list(arguments[2:]) == ["--pending_suggestions", "apply"]

        def answer() -> dict[str, Any]:
            if self.google_fails:
                raise NnGdocsError("HTTP 503", exit_code=2)
            return {"output_state": "ok", **self.in_doc}

        found: dict[str, Any] = self.around("nn-gdocs", answer)
        return found

    def folders(self) -> list[str]:
        paths = {"--moved_pages_list": self.list, "--pages_folder": self.folder, "--closed_folder": self.closed}
        return [part for name, path in paths.items() for part in (name, str(path))]

    def move(self, *arguments: str, title: str = PAGE) -> tuple[int, dict[str, Any]]:
        given: dict[str, Any] = {"server": self.server, "run_gdocs": self.run_gdocs, "update_docs": self.update_docs} | self.git_runner()
        given |= {"send_message": self.send, "lock_wait_s": 0}
        code = program.main([title, *arguments, *self.folders(), "--pages_with_file_as_home", str(self.home_files)], **given)
        output = json.loads(self.capsys.readouterr().out)
        assert (code, output["output_state"]) in ((0, "moved"), (1, "blocked"), (2, "error"))
        assert output.get("title") == title, output
        assert output["dry_run"] == ("--dry_run" in arguments) and bool(output["reasons"]) == (code != 0), output
        return code, output

    def moved(self, *arguments: str, title: str = PAGE) -> dict[str, Any]:
        code, output = self.move(*arguments, title=title)
        assert code == 0, output
        return output

    def stopped(self, how: str, step: int, *arguments: str) -> bool:
        """Whether the move got as far as this step, after or at which it is killed, Git fails or the server stops to answer."""
        if how == "killed":
            return self.killed(step, *arguments)
        self.steps = 0
        if how == "Git fails":
            self.failing_git_call = step
        else:
            self.step = lambda number, what: setattr(self.server, "down", number >= step)
        code, output = self.move(*arguments)
        reached = self.steps >= step
        self.let_run()
        self.server.down = False
        assert output["home"] == {"": "file", "moving": None, "moved": "server"}[self.state_of()] or code == 2, output
        return reached

    def killed(self, step: int, *arguments: str) -> bool:
        """Whether the move was killed after this step, and not done before it."""
        self.kill_after(step)
        try:
            self.move(*arguments)
        except Killed:
            self.capsys.readouterr()
            return True
        finally:
            self.let_run()
        return False

    def copy(self) -> int:
        """A round of moved_pages_update."""
        given: dict[str, Any] = {"server": self.server, "send_message": self.send, "update_docs": self.update_docs} | self.git_runner()
        arguments = ["--once", *self.folders(), "--state", str(self.state)]
        code = moved_pages_update.main(arguments, **given, now=lambda: self.now, pause=self.pass_time, lock_wait_s=0)
        self.capsys.readouterr()
        return code

    def change(self, text: str, *options: str) -> int:
        """An agent changes the page with page_change."""
        changes = self.place / "changes.json"
        changes.write_text(json.dumps([{"op": "append", "text": text}]))
        given: dict[str, Any] = {"pages_folder": self.folder, "closed_folder": self.closed, "pages_with_file_as_home": self.home_files}
        given |= {"moved_pages_list": self.list, "environment": os.environ | {"NN_AGENT_NAME": "b_manager"}, "machine": "ned-box", "lock_wait_s": 0}
        code = page_change.main([PAGE, "--changes", str(changes), *options], **given, send_message=self.send)
        self.capsys.readouterr()
        return code

    def state_of(self, title: str = PAGE) -> str:
        """The page's state in the list, or an empty text."""
        return self.listed().get(title, {"state": ""})["state"]


MakeWorld = Callable[..., World]


@pytest.fixture
def make_world(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> MakeWorld:
    """Makes a world like the one that is given, or an empty one."""
    numbers, empty = count(), World(tmp_path / "empty", capsys)
    return lambda like=empty: like.copy_to(tmp_path / f"world{next(numbers)}")


@pytest.fixture
def world(make_world: MakeWorld) -> World:
    return make_world()


def on_server(make_world: MakeWorld, title: str = PAGE) -> World:
    """The page is on the server, and two versions aren't copied yet."""
    world = make_world()
    world.add_file_page(title)
    world.moved(*TO_SERVER, title=title)
    world.server.write("a_page", "Two.\n", "b_writer")
    world.server.write("a_page", "Three.\n", "a_writer")
    return world


@pytest.mark.parametrize("title, text", [(PAGE, ODD_TEXT), (PLAN, TEXT)])
def test_there_and_back(world: World, title: str, text: str) -> None:
    world.has_own_git = True
    world.add_file_page(title, text)
    world.add_moved(OTHER)
    others = world.listed()
    world.in_doc["suggestion_threads"] = [{"id": "s1"}]  # the thread of a withdrawn suggestion can stay open, and blocks nothing
    output = world.moved("--to_server", "a_page", title=title)
    version = world.server.version("a_page")
    assert (output["home"], output["version"], output["changed"], output["warnings"]) == ("server", version, True, [])
    entry = {"doc_id": f"ID_{title}", "server_page": "a_page", "state": "moved", "google_doc": "kept_up_to_date"}
    assert world.listed() == others | {title: entry}
    assert world.server.text("a_page") == world.head_text(title) == text
    assert [entry["by"]["name"] for entry in world.server.page("a_page")["entries"]] == ["docs_manager"]
    first = world.head(title).split("\n")[0]
    assert first.startswith(f"(The home of the page {title} ") and f"change_it {title} --now" in first and str(version) in first

    for number, by in enumerate(("a_writer", "b_writer", None)):
        world.server.write("a_page", f"{text}\nChange {number}", by)
    world.updated_docs.clear()
    output = world.moved("--back", title=title)
    assert (output["home"], output["changed"]) == ("file", True) and world.listed() == others
    first = world.head(title).split("\n")[0]
    assert world.head_text(title) == f"{text}\nChange 2" and first.startswith(build_home_notice(title)[:-1])
    assert world.server.text("a_page") == build_gone_notice(title)
    assert ("test_manager" in first) == (title == PLAN)
    assert [(author, text) for author, _, text in world.history(title)][-3:] == [
        (author, f"{text}\nChange {number}") for number, author in enumerate(("a_writer", "b_writer", "outside"))
    ]
    assert world.updated_docs == [title] and git(world.root(title), "status", "--porcelain") == ""
    assert world.path(title).read_bytes().decode() == world.head(title)

    world.moved("--to_server", "a_page", title=title)
    assert world.server.text("a_page") == world.head_text(title) == f"{text}\nChange 2"


def test_page_change_keeps_the_line_ends_of_a_page_that_came_back(world: World) -> None:
    world.add_file_page(PAGE, ODD_TEXT)
    world.moved(*TO_SERVER)
    world.moved(*BACK)
    assert world.change("More.\n") == 0 and world.head_text() == f"{ODD_TEXT}\nMore.\n"


def doc_not_up_to_date(world: World) -> None:
    world.doc_trouble = "typed text waits for the owner"


def doc_suggestion(world: World) -> None:
    world.in_doc["applied_suggestion_ids"] = ["s1"]


def doc_comment(world: World) -> None:
    world.in_doc["comments"] = [{"id": "c1"}]


def page_on_server(world: World) -> None:
    world.server.write("a_page", "Somebody else's page.\n")


def server_down(world: World) -> None:
    world.server.down = True


def other_home(world: World) -> None:
    world.home_files.write_text(json.dumps({OTHER: f"ID_{OTHER}"}))


def on_the_list(world: World) -> None:
    world.list_page(PAGE)


TROUBLES = [doc_not_up_to_date, doc_suggestion, doc_comment, page_on_server, server_down, other_home, on_the_list]


@pytest.mark.parametrize("trouble", TROUBLES)
def test_a_move_to_the_server_that_is_refused_changes_nothing(world: World, trouble: Callable[[World], None]) -> None:
    world.add_file_page()
    trouble(world)
    before = world.snapshot()
    code, output = world.move(*TO_SERVER, "--dry_run")
    # A dry run can't know whether the doc is up to date, because finding that out can write the doc.
    assert code == (0 if trouble is doc_not_up_to_date else 1) and world.updated_docs == [] and world.snapshot() == before
    code, output = world.move(*TO_SERVER)
    assert (code, output["changed"], world.snapshot()) == (1, False, before)


def test_every_cause_of_a_refusal_is_named(world: World) -> None:
    world.add_file_page()
    for trouble in (doc_not_up_to_date, doc_comment, page_on_server):
        trouble(world)
    reasons = " ".join(world.move(*TO_SERVER)[1]["reasons"])
    assert "typed text waits for the owner" in reasons and "comment" in reasons and "a_page" in reasons


def waiting_suggestion(world: World) -> None:
    world.server.page("a_page")["suggestions"] = [{"id": "s1"}]


def open_comment(world: World) -> None:
    world.server.page("a_page")["comments"] = [{"id": "c1", "resolved": None}]


def page_lock(world: World) -> None:
    world.server.page("a_page")["lock"] = "ann"


def not_on_the_list(world: World) -> None:
    world.list.write_text(json.dumps(json.loads(world.list.read_text()) | {"pages": {}}))


@pytest.mark.parametrize("trouble", [waiting_suggestion, open_comment, page_lock, server_down, not_on_the_list])
def test_a_move_back_that_is_refused_changes_nothing(make_world: MakeWorld, trouble: Callable[[World], None]) -> None:
    world = on_server(make_world)
    trouble(world)
    before = world.snapshot()
    for options in (["--dry_run"], []):
        code, output = world.move(*BACK, *options)
        assert (code, output["changed"], world.snapshot()) == (1, False, before)


def test_a_resolved_comment_does_not_hold_up_the_move_back(make_world: MakeWorld) -> None:
    world = on_server(make_world)
    world.server.page("a_page")["comments"] = [{"id": "c1", "resolved": {"by": "ann"}}]
    world.moved(*BACK)


def test_a_dry_run_changes_nothing_and_says_what_it_would_do(world: World) -> None:
    world.add_file_page()
    for arguments in (TO_SERVER, BACK):
        before = world.snapshot()
        world.updated_docs.clear()
        output = world.moved(*arguments, "--dry_run")
        assert output["changed"] and output["home"] == ("server" if arguments == BACK else "file")
        assert output["planned_actions"] and world.snapshot() == before and world.updated_docs == []
        assert output["warnings"] or arguments == BACK  # there, it says that it didn't look whether the doc is up to date
        world.moved(*arguments)


@pytest.mark.parametrize("damaged", ["{", "[]", None], ids=["cut off", "another form", "missing"])
def test_a_damaged_list_or_no_answer_from_google_is_an_error_that_changes_nothing(world: World, damaged: str | None) -> None:
    world.add_file_page()
    world.google_fails = True
    before = world.snapshot()
    assert world.move(*TO_SERVER)[0] == 2 and world.snapshot() == before
    world.google_fails = False
    if damaged is None:
        world.list.unlink()
    else:
        world.list.write_text(damaged)
    before = world.snapshot()
    for arguments in (TO_SERVER, BACK):
        assert world.move(*arguments)[0] == 2 and world.snapshot() == before


def test_if_the_text_does_not_arrive_whole_the_file_stays_the_home(world: World) -> None:
    world.add_file_page(PAGE, ODD_TEXT)
    world.server.change_text = lambda text: text.replace("\r\n", "\n")
    code, output = world.move(*TO_SERVER)
    assert code == 1 and output["home"] == "file"
    assert world.listed() == {} and world.head() == f"{build_home_notice(PAGE)}\n\n{ODD_TEXT}"
    assert world.change("\nMore.\n") == 0


def test_if_the_text_arrives_but_the_answer_is_lost_the_same_command_finishes_the_move(world: World) -> None:
    world.add_file_page(PAGE, ODD_TEXT)
    world.server.answer_lost = True
    world.move(*TO_SERVER)
    assert world.state_of() in ("moving", "moved") and world.change("More.\n") == 1  # never two homes
    world.server.answer_lost = False
    if world.state_of() == "moving":
        world.moved(*TO_SERVER)
    assert (world.state_of(), world.server.text("a_page"), world.head_text()) == ("moved", ODD_TEXT, ODD_TEXT)


def test_a_page_that_somebody_makes_on_the_server_before_the_text_arrives_is_not_written_over(make_world: MakeWorld) -> None:
    start = make_world()
    start.add_file_page()
    trial = make_world(start)
    steps_to_stop_at(trial, "killed", *TO_SERVER)
    for step in range(1, trial.calls.index("change_page") + 1):
        world = make_world(start)

        def write(number: int, what: str, world: World = world, at: int = step) -> None:
            if number == at:
                world.server.write("a_page", "Somebody else's page.\n", "b_writer")

        world.steps, world.step = 0, write
        code, output = world.move(*TO_SERVER)
        world.let_run()
        assert (code, output["home"], world.listed()) == (1, "file", {}), step
        assert "Somebody else's page.\n" in world.server.text("a_page") and world.head() == start.head(), step


@pytest.mark.parametrize("arguments", [TO_SERVER, BACK], ids=["to server", "back"])
def test_a_change_by_hand_is_put_back_first_and_kept(make_world: MakeWorld, arguments: tuple[str, ...]) -> None:
    world = make_world()
    world.add_file_page()
    if arguments == BACK:
        world.moved(*TO_SERVER)
    by_hand = world.head() + "Typed by hand.\n"
    world.put(PAGE, by_hand)
    world.moved(*arguments)
    assert world.undone() == [by_hand] and world.head_text() == TEXT
    assert [recipient for recipient, _ in world.messages] == ["docs_manager"]


SERVER_CALLS = ("list_versions", "read_page", "read_version", "list_entries", "change_page")


def steps_to_stop_at(world: World, how: str, *arguments: str) -> list[int]:
    """The steps of a move without trouble at which this kind of trouble can come."""
    world.calls.clear()
    world.moved(*arguments)
    kinds = {"Git fails": ("git",), "no answer": SERVER_CALLS}
    return [number for number, what in enumerate(world.calls, 1) if what in kinds.get(how, world.calls)]


@pytest.mark.parametrize("how", ["killed", "Git fails", "no answer"])
def test_to_the_server_stopped_at_any_step_goes_on_when_it_is_run_again(make_world: MakeWorld, how: str) -> None:
    start = make_world()
    start.add_file_page(PAGE, ODD_TEXT)
    steps = steps_to_stop_at(make_world(start), how, *TO_SERVER)
    for step in steps:
        world = make_world(start)
        assert world.stopped(how, step, *TO_SERVER)
        assert world.head_text() == ODD_TEXT
        state = world.state_of()
        if state != "moved":
            assert (world.change("More.", "--dry_run") == 0) == (state == "")
            code, output = world.move(*TO_SERVER)
            assert code == 0, (step, state, output)
        assert (world.state_of(), world.server.text("a_page"), world.head_text()) == ("moved", ODD_TEXT, ODD_TEXT)
        world.server.write("a_page", "New.\n")
        assert world.copy() == 0 and world.head_text() == "New.\n"
    assert len(steps) > 2


@pytest.mark.parametrize("how", ["killed", "Git fails", "no answer"])
def test_back_stopped_at_any_step_goes_on_when_it_is_run_again(make_world: MakeWorld, how: str) -> None:
    start = on_server(make_world)
    steps = steps_to_stop_at(make_world(start), how, *BACK)
    for step in steps:
        world = make_world(start)
        assert world.stopped(how, step, *BACK)
        if world.state_of():
            world.moved(*BACK)
        assert world.state_of() == "" and world.head() == f"{build_home_notice(PAGE)}\n\nThree.\n"
        assert [(author, text) for author, _, text in world.history()][-2:] == [("b_writer", "Two.\n"), ("a_writer", "Three.\n")]
        assert sum(text == "Two.\n" for _, _, text in world.history()) == 1 and world.change("More.\n") == 0
    assert len(steps) > 2


def killed_while_moving(make_world: MakeWorld, *, is_on_server: bool) -> World:
    """The move to the server was killed when the page was on the list, before or after its text went to the server."""
    for step in count(1):
        world = make_world()
        world.add_file_page()
        assert world.killed(step, *TO_SERVER)
        if world.state_of() == "moving" and bool(world.server.version("a_page")) == is_on_server:
            return world
    raise AssertionError


@pytest.mark.parametrize("is_on_server", [False, True])
def test_a_move_there_that_was_stopped_has_to_be_finished_before_the_move_back(make_world: MakeWorld, is_on_server: bool) -> None:
    world = killed_while_moving(make_world, is_on_server=is_on_server)
    before = world.snapshot()
    code, output = world.move(*BACK)
    assert code == 1 and "--to_server a_page" in " ".join(output["reasons"]) and world.snapshot() == before
    world.moved(*TO_SERVER)
    world.moved(*BACK)
    assert world.listed() == {} and world.head() == f"{build_home_notice(PAGE)}\n\n{TEXT}"


@pytest.mark.parametrize("arguments", [TO_SERVER, BACK], ids=["to server", "back"])
def test_after_a_stop_another_text_on_the_server_blocks_both_ways(make_world: MakeWorld, arguments: tuple[str, ...]) -> None:
    world = killed_while_moving(make_world, is_on_server=True)
    world.server.write("a_page", "Somebody else's words.\n")
    assert world.move(*arguments)[0] == 1
    assert (world.state_of(), world.head_text(), world.server.text("a_page")) == ("moving", TEXT, "Somebody else's words.\n")


@pytest.mark.parametrize("adds", [False, True], ids=["another text", "words at the end"])
def test_a_change_on_the_server_at_any_moment_of_the_move_back_is_not_lost(make_world: MakeWorld, adds: bool) -> None:
    start = on_server(make_world)
    last_question = steps_to_stop_at(make_world(start), "no answer", *BACK)[-1]
    for step in count(1):
        world = make_world(start)
        written: list[int] = []

        def write(number: int, what: str, world: World = world, at: int = step, written: list[int] = written) -> None:
            if number == at:
                old = world.server.text("a_page") if adds else ""
                world.server.write("a_page", f"{old}Written meanwhile.\n", "b_writer")
                written.append(number)

        world.steps, world.step = 0, write
        code, output = world.move(*BACK)
        world.let_run()
        if not written:
            break
        if code == 1:
            assert (world.state_of(), output["home"]) == ("moved", "server") and world.copy() == 0
            assert world.head_text() == world.server.text("a_page") == ("Three.\n" if adds else "") + "Written meanwhile.\n"
        else:
            assert code == 0 and world.state_of() == ""
        told = [recipient for recipient, text in world.messages if PAGE in text]
        # Nothing can tell the program of a change after its last question: the known limit of 16.3.
        assert "Written meanwhile.\n" in world.head_text() or told == ["docs_manager"] or step >= last_question, step
    assert step > 5


def test_what_page_change_saved_before_the_move_is_on_the_server(make_world: MakeWorld) -> None:
    for step in count(1):
        world = make_world()
        world.add_file_page()
        codes: list[int] = []

        def change(number: int, what: str, world: World = world, at: int = step, codes: list[int] = codes) -> None:
            if number == at:
                codes.append(world.change("Saved.\n"))

        world.steps, world.step = 0, change
        world.move(*TO_SERVER)
        world.let_run()
        if not codes:
            break
        assert ("Saved." in world.head_text()) == (codes == [0]), step
        assert not world.server.version("a_page") or world.server.text("a_page") == world.head_text(), step
    assert step > 5


def test_two_moves_at_the_same_time_lose_no_entry(make_world: MakeWorld) -> None:
    for step in count(1):
        world = make_world()
        world.add_file_page()
        world.add_moved(OTHER)
        codes: list[int] = []

        def move_other(number: int, what: str, world: World = world, at: int = step, codes: list[int] = codes) -> None:
            if number == at:
                codes.append(world.move("--back", title=OTHER)[0])

        world.steps, world.step = 0, move_other
        code = world.move(*TO_SERVER)[0]
        world.let_run()
        if not codes:
            break
        assert (world.state_of(PAGE) == "moved") == (code == 0), step
        assert (world.state_of(OTHER) == "") == (codes == [0]), step
    assert step > 5


@pytest.mark.parametrize("first", ["move back", "copy"])
def test_a_copy_and_a_move_back_at_the_same_time_lose_and_repeat_no_version(make_world: MakeWorld, first: str) -> None:
    """One program runs whole after each step of the other."""
    start = on_server(make_world)
    for step in count(1):
        world = make_world(start)
        reached: list[bool] = []

        def run_other(number: int, what: str, world: World = world, at: int = step, reached: list[bool] = reached) -> None:
            if number == at:
                reached.append(True)
                if first == "move back":
                    world.copy()
                else:
                    world.move(*BACK)

        world.steps, world.step = 0, run_other
        if first == "move back":
            world.move(*BACK)
        else:
            world.copy()
        world.let_run()
        if not reached:
            break
        if world.state_of():
            world.moved(*BACK)
        assert world.state_of() == "" and world.head() == f"{build_home_notice(PAGE)}\n\nThree.\n", step
        copied = [(author, text) for author, _, text in world.history() if text != TEXT]
        assert copied == [("b_writer", "Two.\n"), ("a_writer", "Three.\n")], step
    assert step > 5


def test_docs_manager_is_told_of_words_that_reach_the_server_when_the_page_is_back(make_world: MakeWorld) -> None:
    world = on_server(make_world)

    def write(number: int, what: str) -> None:
        if what == "update_docs":
            assert world.state_of() == ""
            world.server.write("a_page", "Written just after the move.\n", "b_writer")

    world.step = write
    world.doc_trouble = "no answer from Google"
    output = world.moved(*BACK)
    assert any("no answer from Google" in warning for warning in output["warnings"]) and len(output["warnings"]) == 2, (output, world.messages)
    ((recipient, message),) = world.messages
    assert recipient == "docs_manager" and PAGE in message and output["home"] == "file"


@pytest.mark.parametrize("title, with_words", [(PAGE, "Added.\nThree.\n"), (PLAN, "Three.\nAdded.\n")], ids=["before", "behind a test plan"])
def test_words_added_just_as_the_gone_notice_goes_in_do_not_stop_the_move_and_are_told(make_world: MakeWorld, title: str, with_words: str) -> None:
    """Also if the run is killed at any step from then on, as long as the page is on the list, and is run again."""
    start = on_server(make_world, title)
    trial = make_world(start)
    trial.moved(*BACK, title=title)
    notice_goes_in = trial.calls.index("change_page") + 1
    kills = 0
    for stop in (None, *range(notice_goes_in, len(trial.calls) + 1)):
        world = make_world(start)

        def add_and_kill(number: int, what: str, world: World = world, stop: int | None = stop) -> None:
            if number == notice_goes_in - 1:
                world.server.write("a_page", with_words, "b_writer")
            if number == stop:
                raise Killed

        world.step = add_and_kill
        try:
            output = world.moved(*BACK, title=title)
        except Killed:
            world.capsys.readouterr()
            if not world.state_of(title):
                break  # the page is back, and docs_manager looks at the server by hand
            kills += 1
            world.let_run()
            output = world.moved(*BACK, title=title)
        assert (output["home"], world.state_of(title), world.head_text(title)) == ("file", "", "Three.\n"), stop
        assert world.head(title).startswith("(The home of the page") and build_gone_notice(title).strip() not in world.head(title), stop
        assert "Added.\n" in world.server.text("a_page") and output["warnings"], stop
        # A kill between the write of the file and its commit adds a message before this one, on the file that was put back (14.1).
        assert {recipient for recipient, _ in world.messages} == {"docs_manager"} and len(world.messages) <= (1 if stop is None else 2), stop
        message = world.messages[-1][1]
        assert title in message and ("Added." in message) == (title != PLAN), stop
    assert kills > 2
