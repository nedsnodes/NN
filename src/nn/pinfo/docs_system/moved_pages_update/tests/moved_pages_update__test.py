"""Tests of moved_pages_update against 16.2 of docs_system__contract. Git is real, in temporary folders. The page server is a fake."""

from __future__ import annotations

import fcntl
import json
import shlex
import stat
from collections.abc import Callable
from functools import partial
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest

from nn.pinfo.docs_system.moved_pages_update import moved_pages_update as program
from nn.pinfo.docs_system.tests.moved_pages_fakes__common import OTHER, PAGE, PLAN, TEXT, MovedPages, git

ODD_TEXT = "\n\n  Two spaces, a tab\t, für 5 € 🙂, \\_ and \x0c.  \r\nA lone\rreturn.\nNo line break at the end"
Event = Callable[[], object]


class World(MovedPages):
    def __init__(self, place: Path, capsys: pytest.CaptureFixture[str]) -> None:
        super().__init__(place)
        self.capsys = capsys

    def main(self, *options: str, pause: Callable[[float], None] | None = None) -> int:
        paths = {"--moved_pages_list": self.list, "--pages_folder": self.folder, "--closed_folder": self.closed, "--state": self.state}
        arguments = [*options, *(part for name, path in paths.items() for part in (name, str(path)))]
        given: dict[str, Any] = {"server": self.server, "send_message": self.send, "update_docs": self.update_docs} | self.git_runner()
        return program.main(arguments, **given, now=lambda: self.now, pause=pause or self.pass_time, lock_wait_s=0)

    def once(self) -> tuple[int, dict[str, Any]]:
        code = self.main("--once")
        self.shown = self.capsys.readouterr()
        output = json.loads(self.shown.out)
        assert (code, output["output_state"]) in ((0, "up_to_date"), (1, "incomplete"), (2, "error"))
        assert code != 2, output
        assert bool(output["reasons"]) == (code != 0) and output["changed"] == bool(output["copied"]), output
        return code, output

    def follow(self, events: list[Event], at_least: float = 0) -> None:
        """Runs all the time, with one event in each pause, until they are used up. A pause takes at least so many seconds."""

        def pause(seconds: float) -> None:
            assert 0 < seconds <= (10 if self.server.down else 5)
            if not events:
                raise KeyboardInterrupt
            self.pass_time(max(seconds, at_least))
            events.pop(0)()

        try:
            self.main(pause=pause)
        except KeyboardInterrupt:
            pass
        self.shown = self.capsys.readouterr()


@pytest.fixture
def world(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> World:
    return World(tmp_path / "world", capsys)


def test_the_words_of_a_suggestion_stand_under_its_authors_name_also_if_it_is_older_than_the_last_copy(world: World) -> None:
    world.add_moved()
    suggestions = [world.server.add_entry(PAGE, by, suggestion="New words") for by in ("b_writer", "c_writer")]
    edit = world.server.add_entry(PAGE, "ann", suggestion="Newer words")
    world.server.write(PAGE, "Two.\n", "a_writer")
    assert world.once()[0] == 0
    world.server.write(PAGE, "Two, kept.\n", "ann", kind="keep", of=suggestions[0], edited_by=[edit])
    taken = world.server.write(PAGE, "Two, taken.\n", None, kind="taken", of=suggestions[1])
    assert world.once()[0] == 0 and world.history() == world.versions()
    assert [author for author, _, _ in world.history()] == ["a_writer", "b_writer", "c_writer"] and taken == 7


def nothing() -> None:
    pass


@pytest.mark.parametrize("title", [PAGE, PLAN, "An agent's old page"])
def test_each_version_is_a_commit_of_whoever_made_it(world: World, title: str) -> None:
    world.has_own_git = True
    world.add_moved(title)
    world.server.write(title, ODD_TEXT, "a_writer")
    world.server.add_entry(title, "b_writer", comment="No change of the text")
    world.server.add_entry(title, "b_writer", result="refused", edits=[{"start": 0, "end": 1, "find": "x", "put": "y"}])
    world.server.write(title, "", "b_writer")
    world.server.write(title, "Moved.\n", None, how="move")
    newest = world.server.write(title, ODD_TEXT, "a_writer")
    code, output = world.once()
    assert code == 0 and [(copied["title"], copied["version"]) for copied in output["copied"]] == [(title, 2), (title, 5), (title, 6), (title, newest)]
    assert world.history(title) == world.versions(title)
    assert [author for author, _, _ in world.history(title)] == ["a_writer", "b_writer", "outside", "a_writer"]
    first, rest = world.path(title).read_bytes().decode().split("\n", 1)
    assert rest == f"\n{ODD_TEXT}" and stat.S_IMODE(world.path(title).stat().st_mode) == 0o444
    assert first.startswith(f"(The home of the page {title} ") and str(newest) in first and f"change_it {shlex.quote(title)} --now" in first
    assert ("test_manager" in first) == (title == PLAN)
    assert git(world.root(title), "status", "--porcelain") == "" and world.messages == []
    assert set(world.updated_docs) == {title}

    before = world.snapshot()
    code, output = world.once()  # a new start compares HEAD with the server again
    assert (code, output["copied"], world.messages) == (0, [], []) and world.snapshot() == before


def test_a_page_that_is_moving_or_whose_doc_is_frozen(world: World) -> None:
    world.add_moved(PAGE, state="moving")
    world.add_moved(OTHER, google_doc="frozen")
    for title in (PAGE, OTHER):
        world.server.write(title, "New.\n")
    world.once()
    assert (world.head_text(PAGE), world.head_text(OTHER), world.updated_docs) == (TEXT, "New.\n", [])


def test_changes_arrive_within_5_seconds_while_it_runs(world: World) -> None:
    world.add_moved()

    def write(text: str) -> Event:
        return lambda: world.server.write(PAGE, text)

    def arrived(text: str) -> None:
        assert world.head_text() == text

    world.follow([write("Two.\n"), lambda: arrived("Two.\n"), write("Three.\n"), lambda: arrived("Three.\n")])
    assert world.history() == world.versions()


@pytest.mark.parametrize("trouble", ["Git fails", "the server stops", "the lock is taken"])
def test_a_later_copy_that_fails_once_is_made_in_the_next_round(world: World, trouble: str) -> None:
    """In one run that has copied the page before, with the trouble at each call of a round in turn."""
    world.add_moved()
    world.server.write(PAGE, "First.\n")
    lock = (world.folder / ".git/nn_pages_lock").open("a")
    late: list[int] = []  # the calls at which the trouble held up the copy

    def write_with_trouble(number: int) -> None:
        world.server.write(PAGE, f"Text {number}.\n")
        world.steps = 0
        if trouble == "Git fails":
            world.failing_git_call = number
        elif trouble == "the lock is taken":
            world.asks_without_lock = False
            fcntl.flock(lock, fcntl.LOCK_EX)
        else:
            world.step = lambda step, what: setattr(world.server, "down", world.server.down or step == number)

    def end_trouble(number: int) -> None:
        if world.head_text() != f"Text {number}.\n":
            late.append(number)
        world.let_run()
        world.server.down = False
        fcntl.flock(lock, fcntl.LOCK_UN)
        world.asks_without_lock = True

    def arrived(number: int) -> None:
        assert world.head_text() == f"Text {number}.\n", f"{trouble} at call {number}"

    events: list[Event] = [nothing]
    for number in [1] if trouble == "the lock is taken" else range(1, 16):
        events += [partial(step, number) for step in (write_with_trouble, end_trouble, arrived)]
    with lock:
        world.follow(events)
    assert events == [] and late and world.history() == world.versions()


def lost_text(world: World, title: str) -> None:
    world.server.page(title)["texts"][1] = "Secret: another text under the same version.\n"


def unknown_version(world: World, title: str) -> None:
    del world.server.page(title)["texts"][1]
    world.server.write(title, "Secret: a new text.\n")


def older_version(world: World, title: str) -> None:
    world.server.write(title, "Secret: new.\n")
    assert world.once()[0] == 0
    world.server.pages[title]["entries"].pop()
    world.server.pages[title]["texts"].popitem()


@pytest.mark.parametrize("damage, title", [(lost_text, PLAN), (unknown_version, PAGE), (older_version, PAGE)])
def test_text_that_may_have_been_lost_stops_the_page_and_docs_manager_is_told_once(world: World, damage: Callable[[World, str], None], title: str) -> None:
    world.add_moved(title)
    world.add_moved(OTHER)
    damage(world, title)
    before, world.undelivered = world.head(title), True
    world.server.write(OTHER, "New.\n")
    code, output = world.once()
    assert (code, output["not_copied"], world.head(title), world.head_text(OTHER)) == (1, [title], before, "New.\n")
    assert world.messages == []
    printed, world.undelivered = world.shown.out + world.shown.err, False
    for seconds in (0, 3700):  # the next start sends it again at once
        world.pass_time(seconds)
        assert world.once()[0] == 1
        printed += world.shown.out + world.shown.err
    ((recipient, text),) = world.messages
    assert recipient == "docs_manager" and title in text and world.head(title) == before
    world.server.add_entry(title, comment="Where is the text?")  # so that the next version is another one than in HEAD
    newest = world.server.write(title, world.head_text(title))  # somebody puts the lost text back
    code, output = world.once()
    assert (code, [(copied["title"], copied["version"]) for copied in output["copied"]]) == (0, [(title, newest)])
    assert str(newest) in world.head(title).split("\n")[0] and world.head(title).split("\n")[1:] == before.split("\n")[1:]
    world.server.page(title)["texts"][newest] = "Secret: lost once more.\n"
    assert world.once()[0] == 1 and len(world.messages) == 2  # the same trouble later is told anew
    if title == PLAN:
        assert not any(words in printed + text for words in ("Secret", "First rule"))


def test_lost_text_is_noticed_within_an_hour_without_a_new_version(world: World) -> None:
    world.add_moved()
    world.follow([nothing, lambda: lost_text(world, PAGE), *[nothing] * 14], at_least=600)
    assert [recipient for recipient, _ in world.messages] == ["docs_manager"] and world.head_text() == TEXT


def test_a_message_that_is_not_delivered_is_tried_again_after_an_hour(world: World) -> None:
    world.add_moved()
    lost_text(world, PAGE)
    world.undelivered = True

    def deliver() -> None:
        world.undelivered = False

    world.follow([*[nothing] * 30, deliver, *[nothing] * 30], at_least=300)
    assert len(world.tried_at) == 4  # at the start, after 1 and 2 hours, and after 3, when it is delivered
    assert all(3600 <= (later - earlier).total_seconds() <= 3900 for earlier, later in pairwise(world.tried_at))
    assert [recipient for recipient, _ in world.messages] == ["docs_manager"]


@pytest.mark.parametrize("is_gone", [False, True], ids=["emptied", "gone"])
def test_an_emptied_or_missing_page_keeps_its_file_until_it_has_text_again(world: World, is_gone: bool) -> None:
    world.add_moved()
    kept = world.server.pages[PAGE] | {"texts": dict(world.server.pages[PAGE]["texts"])}
    if is_gone:
        del world.server.pages[PAGE]
    else:
        world.server.write(PAGE, "")
    world.add_moved(OTHER)
    world.server.write(OTHER, "New.\n")
    before = world.head()
    assert [world.once()[0], world.once()[0]] == [1, 1] and world.head_text(OTHER) == "New.\n"
    assert world.head() == before and world.path().read_text() == before
    ((recipient, text),) = world.messages
    assert recipient == "docs_manager" and PAGE in text
    if is_gone:
        world.server.pages[PAGE] = kept
    world.server.write(PAGE, "Filled again.\n")
    assert world.once()[0] == 0 and world.history() == world.versions()


def test_a_server_that_does_not_answer(world: World) -> None:
    world.add_moved()
    world.server.write(PAGE, "New.\n")
    world.server.down = True
    before = world.snapshot()
    assert world.once()[0] == 1 and world.snapshot() == before

    def not_told_yet() -> None:
        assert world.messages == []

    def told() -> None:
        assert [recipient for recipient, _ in world.messages] == ["docs_manager"]

    def answer() -> None:
        world.server.down = False

    world.follow([*[not_told_yet] * 4, *[nothing] * 4, *[told] * 6, answer, nothing], at_least=600)
    assert world.history() == world.versions() and len(world.messages) == 1


def test_a_change_by_hand_is_kept_and_docs_manager_is_told(world: World) -> None:
    world.add_moved()
    by_hand = world.head() + "Typed by hand.\n"
    world.put(PAGE, by_hand)
    world.state.parent.mkdir()
    world.state.write_text("{")  # an unusable state counts as empty
    (world.folder / ".git/index.lock").touch()  # a killed Git left it
    world.server.write(PAGE, "New.\n")
    assert world.once()[0] == 0
    assert world.undone() == [by_hand] and world.history() == world.versions()
    assert [recipient for recipient, _ in world.messages] == ["docs_manager"]


def test_while_another_program_has_the_lock_nothing_is_written(world: World) -> None:
    world.add_moved()
    world.server.write(PAGE, "New.\n")
    before, world.asks_without_lock = world.snapshot(), False
    with (world.folder / ".git/nn_pages_lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert world.once()[0] == 1 and world.snapshot() == before
    assert world.once()[0] == 0 and world.history() == world.versions()


@pytest.mark.parametrize("damaged", ["{", "[]", '{"pages": []}'])
def test_a_list_that_cannot_be_used_writes_no_page_until_it_is_right(world: World, damaged: str) -> None:
    world.add_moved()
    world.server.write(PAGE, "New.\n")
    right = world.list.read_text()
    world.list.write_text(damaged)
    before = world.snapshot()
    assert world.once()[0] == 1 and world.snapshot() == before

    def repair() -> None:
        assert world.snapshot() == before
        world.list.write_text(right)

    world.follow([repair, nothing])
    assert world.history() == world.versions()
