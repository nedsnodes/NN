"""tools__contract, section 5, "Which suggestion answers which comment": answers_comment, note_answer, answered_by, and what goes by the notes."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

SUGGEST_HEADER, EDIT_HEADER = "Owner: x · #suggest\n", "Owner: x · #edit\n"
USER, AGENT = "The user", "Agent"
COMMENT, SECOND = "comment.user", "comment.second"  # two open threads of the user's
ONE = [{"op": "replace", "find": "high", "text": "20 dollars"}]
TWO = [*ONE, {"op": "replace", "find": "soon", "text": "in May"}]
IN_SECOND_TAB = [{"op": "replace", "find": "Old ", "text": ""}]
OTHER_PROPERTIES = {"nn_owner": "x", "nn_user_approval": "2026-01-02", "nn_notified_tester_one": "2026-01-02T03:04Z"}
SWEEP_TEXT = "Auto-resolved by comment-thread-sweep: settled."
A_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z")


def _ago(hours: float) -> str:
    return (datetime.now(UTC) - timedelta(hours=hours)).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class World:
    """The fake doc, what an agent does with it by real commands, and what the user does."""

    def __init__(self, google, run_command, run_mcp_tool, tmp_path) -> None:
        self.google, self.run_command, self.run_mcp_tool, self.file = google, run_command, run_mcp_tool, tmp_path / "changes.json"
        self.written_at = _ago(100)  # when the user wrote each comment
        self.add_doc(SUGGEST_HEADER)

    def add_doc(self, header: str) -> None:
        self.doc = self.google.add(self.google.text(header + "The cost is high.\nIt starts soon.\n"))
        self.google.add_tab(self.doc, self.google.text("Old words.\n"))
        self.doc.drive["properties"] = dict(OTHER_PROPERTIES)
        for comment in (COMMENT, SECOND):
            self.add_comment(comment)

    def add_comment(self, comment: str, author: str = USER, status: str = "OPEN") -> None:
        self.doc.add_thread("comment", comment, author, words="Please say how much.", status=status)
        self.doc.comments[-1]["headPost"]["createTime"] = self.written_at

    def thread(self, comment: str = COMMENT) -> dict[str, Any]:
        return next(thread for thread in self.doc.comments if thread["commentId"] == comment)

    # The agent.

    def apply(self, *changes: dict[str, Any], options: tuple[str, ...] = ()):
        self.file.write_text(json.dumps(changes), encoding="utf-8")
        return self.run_command("doc_change_list_apply", self.google.doc_id, "--changes", str(self.file), *options)

    def read(self) -> tuple[dict[str, tuple[set[str], str]], dict[str, str]]:
        """Each comment's answered_by, as its IDs and its state, and the time of the last message in each comment thread that waits for an agent."""
        by_command = self.run_command("read", self.google.doc_id).out
        by_mcp = self.run_mcp_tool("gdocs_read", doc_id_or_url=self.google.doc_id, include_comments=True)
        said = []
        for out in (by_command, by_mcp):
            answers = {c["commentId"]: c["answered_by"] for c in out["comments"] if "answered_by" in c}
            waiting = {t["id"]: t["time"] for t in out["threads_awaiting_agent"] if t["kind"] == "comment"}
            said.append(({comment: (set(answer["suggestion_ids"]), answer["state"]) for comment, answer in answers.items()}, waiting))
        assert said[0] == said[1]
        return said[0]

    def time(self, comment: str = COMMENT) -> str:
        """The last_message_time that an agent gives after a read."""
        thread = self.thread(comment)
        return self.read()[1].get(comment) or [thread["headPost"], *thread["replies"]][-1]["createTime"]

    def answering(self, change: dict[str, Any], comment: str = COMMENT) -> dict[str, Any]:
        return change | {"answers_comment": comment, "last_message_time": self.time(comment)}

    def note_answer(self, *suggestions: str, comment: str = COMMENT) -> dict[str, Any]:
        return {"op": "note_answer", "comment_id": comment, "last_message_time": self.time(comment), "suggestion_ids": list(suggestions)}

    def suggest(self, *changes: dict[str, Any], options: tuple[str, ...] = ()) -> list[str]:
        """Make these changes as suggestions, and give the ID of each."""
        result = self.apply(*changes, options=options)
        assert (result.state, result.exit_code) == ("applied", 0), result
        return [suggestion for change in result.out["changes"] for suggestion in change["suggestion_ids"]]

    def answer(self, *changes: dict[str, Any], options: tuple[str, ...] = ()) -> list[str]:
        """The same, with a note that they answer the comment."""
        return self.suggest(*(self.answering(change) for change in changes), options=options)

    def send(self, note: dict[str, Any]) -> str:
        """Send a note_answer, and give its status."""
        return self.apply(note).out["changes"][0]["status"]

    # The user, or an agent that writes by itself.

    def post(self, author: str = USER, content: str = "And in euros?", hours_ago: float = 1, **more: Any) -> str:
        """Add a reply. As Google does, give the first post's updateTime the same time."""
        thread, time = self.thread(), _ago(hours_ago)
        post = {"author": {"displayName": author, "me": author == AGENT}, "content": content, "createTime": time, "postId": self.doc.new_id("post")}
        thread["replies"].append(post | more)
        thread["headPost"]["updateTime"] = time
        self.doc.revision += 1
        return post["postId"]

    def edit_first_post(self) -> None:
        self.thread()["headPost"] |= {"content": "Please say how much, in euros.", "updateTime": _ago(0.5)}
        self.doc.revision += 1

    def edit_first_reply(self) -> None:
        self.thread()["replies"][0] |= {"content": "It is for June.", "updateTime": _ago(2)}
        self.doc.revision += 1

    def close_and_reopen(self) -> None:
        self.post(content="", hours_ago=2, commentAction="RESOLVE")
        self.post(content="", hours_ago=1, commentAction="REOPEN")

    def accept(self, suggestion: str, *hours_ago: float) -> None:
        self.doc.someone_settles(suggestion, "ACCEPTED", *map(_ago, hours_ago))

    def reject(self, suggestion: str) -> None:
        self.doc.someone_settles(suggestion, "REJECTED")

    def spoil_the_notes(self) -> None:
        notes = self.doc.drive["properties"].keys() - OTHER_PROPERTIES.keys()
        assert notes
        self.doc.drive["properties"] |= dict.fromkeys(notes, "soon")

    def drive_gives_no_answer(self) -> None:
        self.google.properties_failure, self.google.drive_failures = 503, {(self.google.doc_id, "file"): 503}


@pytest.fixture
def world(google, run_command, run_mcp_tool, tmp_path) -> World:
    return World(google, run_command, run_mcp_tool, tmp_path)


def _in_turn(*steps: Callable[[], Any]) -> None:
    for step in steps:
        step()


# What the agent suggests, what happens then, the state, and whether the thread waits for an agent.
SITUATIONS: dict[str, tuple[list[dict[str, Any]], Callable[[World, list[str]], Any], str | None, bool]] = {
    "pending": (ONE, lambda w, ids: None, "pending", False),
    "accepted": (ONE, lambda w, ids: w.accept(ids[0], 1), "accepted", False),
    "one_accepted_and_one_pending": (TWO, lambda w, ids: w.accept(ids[0], 1), "pending", False),
    "rejected": (ONE, lambda w, ids: w.reject(ids[0]), "void", True),
    "withdrawn": (ONE, lambda w, ids: w.run_command("delete-suggestion", w.google.doc_id, "--suggestion-id", ids[0]), "void", True),
    "one_rejected_and_one_accepted": (TWO, lambda w, ids: _in_turn(lambda: w.reject(ids[0]), lambda: w.accept(ids[1], 1)), "void", True),
    "user_writes_again": (ONE, lambda w, ids: w.post(), "void", True),
    "user_edits_the_first_post": (ONE, lambda w, ids: w.edit_first_post(), "void", True),
    "user_edits_a_reply_and_an_agent_replies": (
        ONE,
        lambda w, ids: _in_turn(w.edit_first_reply, lambda: w.post(AGENT, "I looked at the bill.")),
        "void",
        False,
    ),
    "user_closes_and_reopens_it": (ONE, lambda w, ids: w.close_and_reopen(), "void", True),
    "rejected_after_an_agents_question": (ONE, lambda w, ids: _in_turn(lambda: w.post(AGENT, "Question: which?"), lambda: w.reject(ids[0])), "void", False),
    "agent_replies": (ONE, lambda w, ids: w.post(AGENT, "I looked at the bill."), "pending", False),
    "only_a_deletion_in_the_second_tab": (IN_SECOND_TAB, lambda w, ids: None, "pending", False),
    "note_that_is_no_time": (ONE, lambda w, ids: w.spoil_the_notes(), None, True),
    "no_answer_from_drive": (ONE, lambda w, ids: w.drive_gives_no_answer(), None, True),
}


@pytest.mark.parametrize(("changes", "happens", "state", "waits"), SITUATIONS.values(), ids=SITUATIONS)
def test_a_comment_waits_for_an_agent_unless_a_suggestion_that_still_counts_answers_it(world, changes, happens, state, waits) -> None:
    world.post(USER, "It is for May.", 90)
    ids = world.answer(*changes, options=("--tab", "t.second") if changes is IN_SECOND_TAB else ())
    happens(world, ids)
    answers, waiting = world.read()
    assert (answers[COMMENT][1] if COMMENT in answers else None, COMMENT in waiting) == (state, waits), (answers, waiting)


# What is noted. Each gives the pairs that a read must show.


def _note_for_an_accepted_one(w: World) -> dict[str, list[str]]:
    ids = w.suggest(*ONE)
    w.accept(ids[0], 1)
    assert w.send(w.note_answer(*ids)) == "applied"
    return {COMMENT: ids}


def _note_for_a_pending_one(w: World) -> dict[str, list[str]]:
    ids = w.suggest(*ONE)
    assert w.send(w.note_answer(*ids)) == "applied"
    return {COMMENT: ids}


def _one_for_two_comments(w: World) -> dict[str, list[str]]:
    ids = w.answer(*ONE)
    assert w.send(w.note_answer(*ids, comment=SECOND)) == "applied"
    return {COMMENT: ids, SECOND: ids}


def _noted_anew_after_the_user_wrote(w: World) -> dict[str, list[str]]:
    ids = w.answer(*ONE)
    w.post()
    assert COMMENT in w.read()[1] and w.send(w.note_answer(*ids)) == "applied"
    return {COMMENT: ids}


def _noted_anew_after_the_other_was_rejected(w: World) -> dict[str, list[str]]:
    kept, rejected = w.answer(*TWO)
    w.reject(rejected)
    assert COMMENT in w.read()[1] and w.send(w.note_answer(kept)) == "applied"
    return {COMMENT: [kept]}


def _a_direct_edit(w: World) -> dict[str, list[str]]:
    w.add_doc(EDIT_HEADER)
    result = w.apply(w.answering(ONE[0]))
    assert result.state == "applied" and "20 dollars" in w.doc.text() and "Done" in str(result.out["warnings"]), result
    return {}


def _a_refused_change(w: World) -> dict[str, list[str]]:
    assert w.apply(w.answering(ONE[0] | {"find": "not there"})).out["changes"][0]["status"] == "not_found"
    return {}


def _a_dry_run(w: World) -> dict[str, list[str]]:
    assert w.apply(w.answering(ONE[0]), options=("--dry-run",)).out["changes"][0]["status"] == "would_apply"
    return {}


NOTED: dict[str, Callable[[World], dict[str, list[str]]]] = {
    "a_change": lambda w: {COMMENT: w.answer(*ONE)},
    "two_changes_for_one_comment": lambda w: {COMMENT: w.answer(*TWO)},
    "note_for_a_pending_one": _note_for_a_pending_one,
    "note_for_an_accepted_one": _note_for_an_accepted_one,
    "one_for_two_comments": _one_for_two_comments,
    "noted_anew_after_the_user_wrote": _noted_anew_after_the_user_wrote,
    "noted_anew_after_the_other_was_rejected": _noted_anew_after_the_other_was_rejected,
    "nothing_after_a_direct_edit": _a_direct_edit,
    "nothing_after_a_refused_change": _a_refused_change,
    "nothing_after_a_dry_run": _a_dry_run,
}


@pytest.mark.parametrize("make", NOTED.values(), ids=NOTED)
def test_only_a_suggestion_is_noted_for_the_comment_that_it_answers(world, make) -> None:
    pairs = make(world)
    answers, waiting = world.read()
    assert {comment: ids for comment, (ids, _) in answers.items()} == {comment: set(ids) for comment, ids in pairs.items()}
    assert "void" not in [state for _, state in answers.values()] and set(waiting) == {COMMENT, SECOND} - set(pairs)


WRONG_COMMENTS = ["comment.gone", "comment.closed", "comment.agents"]


@pytest.mark.parametrize(
    ("by", "wrong"),
    [*((by, comment) for by in ("answers_comment", "note_answer") for comment in WRONG_COMMENTS), ("note_answer", "a_rejected_suggestion")],
)
def test_a_wrong_comment_or_suggestion_is_invalid_and_stops_no_other_change(world, by, wrong) -> None:
    world.add_comment("comment.closed", status="RESOLVED")
    world.add_comment("comment.agents", author=AGENT)
    comment = wrong if wrong in WRONG_COMMENTS else COMMENT
    if by == "answers_comment":
        change = ONE[0] | {"answers_comment": comment, "last_message_time": world.time()}
    else:
        pending, rejected = world.suggest(*TWO)
        world.reject(rejected)
        named = [pending] if wrong in WRONG_COMMENTS else [pending, rejected]
        change = world.note_answer(*named) | {"comment_id": comment}
    before = world.doc.text().count("20 dollars")
    result = world.apply(change, {"op": "replace", "find": "starts", "text": "begins"})
    assert [c["status"] for c in result.out["changes"]] == ["invalid", "applied"], result
    assert world.doc.text().count("20 dollars") == before and "begins" in world.doc.text()
    assert world.doc.drive["properties"] == OTHER_PROPERTIES


# When Drive doesn't take the note.


def _objects_in(value: Any) -> Iterator[dict[str, Any]]:
    """Every JSON object that stands in the words of a result."""
    if isinstance(value, dict | list):
        for part in value.values() if isinstance(value, dict) else value:
            yield from _objects_in(part)
    elif isinstance(value, str):
        for start in re.finditer(r"\{", value):
            try:
                yield json.JSONDecoder().raw_decode(value, start.start())[0]
            except json.JSONDecodeError:
                continue


@pytest.mark.parametrize("user_writes_first", [False, True], ids=["sent_at_once", "sent_after_the_user_wrote"])
@pytest.mark.parametrize("failure", [403, httpx.ReadTimeout], ids=["refused", "no_clear_answer"])
def test_a_note_that_drive_did_not_take_can_be_sent_as_the_warning_gives_it(google, world, failure, user_writes_first) -> None:
    google.after_write = lambda: setattr(google, "write_failure", failure)
    change = world.answering(ONE[0])
    result = world.apply(change)
    assert (result.state, result.exit_code, result.out["changes"][0]["status"]) == ("applied", 0, "applied"), result
    google.after_write = google.write_failure = None
    assert world.doc.drive["properties"] == OTHER_PROPERTIES and COMMENT in world.read()[1]
    (note,) = [found for found in _objects_in(result.out["warnings"]) if found.get("op") == "note_answer"]
    assert note["last_message_time"] == change["last_message_time"]
    if user_writes_first:
        world.post()
    assert world.send(note) == ("invalid" if user_writes_first else "applied")
    answers, waiting = world.read()
    assert (COMMENT in waiting, COMMENT in answers) == (user_writes_first, not user_writes_first)
    assert OTHER_PROPERTIES.items() <= world.doc.drive["properties"].items()


@pytest.mark.parametrize("one_is_rejected", [False, True], ids=["all_hold", "one_is_rejected"])
def test_a_doc_has_at_most_20_notes_that_hold(world, one_is_rejected) -> None:
    comments = [f"comment.{number}" for number in range(21)]
    for comment in comments:
        world.add_comment(comment)
    kept, other = world.suggest(*TWO)
    time = world.time(comments[0])
    notes = [
        {"op": "note_answer", "comment_id": comment, "last_message_time": time, "suggestion_ids": [other if comment == comments[0] else kept]}
        for comment in comments[:20]
    ]
    assert world.apply(*notes).state == "applied"
    before = dict(world.doc.drive["properties"])
    assert len(before) == 20 + len(OTHER_PROPERTIES)
    if one_is_rejected:
        world.reject(other)
    new = comments[0] if one_is_rejected else comments[20]
    result = world.apply(world.answering({"op": "replace", "find": "starts", "text": "begins"}, new))
    assert (result.state, result.exit_code) == ("applied", 0) and "begins" in world.doc.text(), result
    ids = result.out["changes"][0]["suggestion_ids"]
    if one_is_rejected:
        assert world.read()[0][new] == (set(ids), "pending") and len(world.doc.drive["properties"]) == len(before)
    else:
        assert result.out["warnings"] and world.send(world.note_answer(*ids, comment=new)) == "refused"
        assert world.doc.drive["properties"] == before and new in world.read()[1]
    assert OTHER_PROPERTIES.items() <= world.doc.drive["properties"].items()


# comment_thread_sweep_resolve. Each prepares the thread, and gives the ID of the last reply, or None for a thread without replies.


def _accepted(w: World, *hours_ago: float, posts_before: tuple = (), posts_after: tuple = ()) -> str | None:
    last = None
    for post in posts_before:
        last = w.post(*post)
    (suggestion,) = w.answer(*ONE)
    w.accept(suggestion, *hours_ago)
    for post in posts_after:
        last = w.post(*post)
    return last


def _two_accepted(w: World) -> None:
    for suggestion, hours_ago in zip(w.answer(*TWO), (72, 47), strict=True):
        w.accept(suggestion, hours_ago)


def _last_reply_is_deleted(w: World) -> str:
    _accepted(w, 49)
    return w.post(AGENT, "I looked at the bill.", 60, deleted=True)


def _closed_already(w: World) -> None:
    _accepted(w, 49)
    w.thread()["status"] = "RESOLVED"


def _id_of_an_older_reply(w: World) -> str:
    older = w.post(USER, "It is for May.", 95)
    _accepted(w, 49, posts_before=((USER, "Is it 20?", 90),))
    return older


def _rejected(w: World, *posts_after: tuple) -> str | None:
    w.reject(w.answer(*ONE)[0])
    return [w.post(*post) for post in posts_after][-1] if posts_after else None


def _pending(w: World, *posts_after: tuple) -> str | None:
    w.answer(*ONE)
    return [w.post(*post) for post in posts_after][-1] if posts_after else None


def _text_is_gone_while_pending(w: World) -> str | None:
    w.thread().update(plainTextQuote="words that are gone", anchorId="kix.lost")
    return _pending(w, (AGENT, "Done: fixed.", 1))


def _drive_gives_no_answer(w: World) -> str | None:
    last = _accepted(w, 49, posts_after=(DONE,))  # an old Done closes a thread too, if no note is known
    w.drive_gives_no_answer()
    return last


def _user_posts_before_the_write(w: World) -> None:
    _accepted(w, 49)
    w.google.before_write = w.post


DONE = (AGENT, "Done: fixed.", 49)
THREADS: dict[str, tuple[Callable[[World], str | None], str]] = {
    "accepted_after_the_users_question": (lambda w: _accepted(w, 49, posts_before=((USER, "Is it 20?", 90),)), "ok"),
    "accepted_and_an_agent_replied": (lambda w: _accepted(w, 49, posts_after=((AGENT, "I looked at the bill.", 1),)), "ok"),
    "accepted_without_replies": (lambda w: _accepted(w, 49), "ok"),
    "accepted_too_lately": (lambda w: _accepted(w, 47), "refused"),
    "accepted_at_an_unknown_time": (lambda w: _accepted(w), "refused"),
    "one_of_two_accepted_too_lately": (_two_accepted, "refused"),
    "accepted_again_too_lately": (lambda w: _accepted(w, 72, 47), "refused"),
    "last_reply_deleted": (_last_reply_is_deleted, "refused"),
    "pending": (_pending, "refused"),
    "rejected": (_rejected, "refused"),
    "user_wrote_after_the_note": (lambda w: _accepted(w, 72, posts_after=((USER, "And in euros?", 60),)), "refused"),
    "no_answer_from_drive": (_drive_gives_no_answer, "error"),
    "agent_starts_with_question": (lambda w: _accepted(w, 49, posts_after=((AGENT, "Question: say which one", 60),)), "refused"),
    "agent_starts_with_deferred": (lambda w: _accepted(w, 49, posts_after=((AGENT, "Deferred: the rest, NN issue #12.", 60),)), "refused"),
    "agent_asks": (lambda w: _accepted(w, 49, posts_after=((AGENT, "Is that all?", 60),)), "refused"),
    "closed_already": (_closed_already, "refused"),
    "id_of_an_older_reply": (_id_of_an_older_reply, "refused"),
    "done_while_pending": (lambda w: _pending(w, DONE), "refused"),
    "text_gone_while_pending": (_text_is_gone_while_pending, "refused"),
    "done_and_rejected": (lambda w: _rejected(w, DONE), "ok"),
    "user_posts_before_the_write": (_user_posts_before_the_write, "conflict"),
}


@pytest.mark.parametrize(("prepare", "state"), THREADS.values(), ids=THREADS)
def test_the_sweep_closes_a_thread_only_when_the_suggestions_that_answer_it_were_accepted_long_ago(world, run_sweep_resolve, prepare, state) -> None:
    last_reply = prepare(world)
    before, status = world.doc.snapshot(), world.thread()["status"]
    named = ["--last_reply_post_id", last_reply] if last_reply else []
    result = run_sweep_resolve(world.google.doc_id, "--comment_id", COMMENT, *named, "--text", SWEEP_TEXT)
    assert (result.state, result.exit_code) == (state, {"ok": 0, "error": 2}.get(state, 1)), result
    if state == "ok":
        assert world.thread()["status"] == "RESOLVED" and world.thread()["replies"][-1]["content"] == SWEEP_TEXT
    else:
        assert world.thread()["status"] == status and SWEEP_TEXT not in world.doc.snapshot()
        assert state == "conflict" or world.doc.snapshot() == before


# A message that the agent hasn't read.


@pytest.mark.parametrize("by", ["answers_comment", "note_answer"])
@pytest.mark.parametrize("act", [World.post, World.edit_first_post], ids=["user_writes_again", "user_edits_the_first_post"])
def test_a_message_that_the_agent_has_not_read_stops_the_change_and_its_note(world, act, by) -> None:
    change = world.answering(ONE[0]) if by == "answers_comment" else world.note_answer(*world.suggest(*ONE))
    act(world)
    before = world.doc.snapshot()
    (refused,) = world.apply(change).out["changes"]
    assert refused["status"] == "invalid" and world.doc.snapshot() == before and COMMENT in world.read()[1], refused
    thread = world.thread()
    assert [thread["headPost"], *thread["replies"]][-1]["content"] in refused["reason"], refused
    time = [found for found in A_TIME.findall(refused["reason"]) if found != change["last_message_time"]][-1]
    (made,) = world.apply(change | {"last_message_time": time}).out["changes"]
    answers, waiting = world.read()
    ids = made["suggestion_ids"] if by == "answers_comment" else change["suggestion_ids"]
    assert made["status"] == "applied" and answers[COMMENT] == (set(ids), "pending") and COMMENT not in waiting, (made, answers)


@pytest.mark.parametrize(
    ("time", "happens", "status", "state"),
    [
        (None, None, "invalid", None),
        ("just now", None, "invalid", None),
        ("as_read", "agent_replies_after_the_read", "applied", "pending"),
        ("as_read", "user_writes_before_the_note", "applied", "void"),
    ],
    ids=["no_time", "words_for_a_time", "agent_replies_after_the_read", "user_writes_between_the_suggestion_and_its_note"],
)
def test_the_time_of_the_last_message_decides_whether_a_note_counts(google, world, time, happens, status, state) -> None:
    change = world.answering(ONE[0])
    if time != "as_read":
        change |= {"last_message_time": time}
        change = {name: value for name, value in change.items() if value is not None}
    if happens == "agent_replies_after_the_read":
        world.post(AGENT, "I looked at the bill.")

    def user_writes_once() -> None:
        google.after_write = None
        world.post()

    if happens == "user_writes_before_the_note":
        google.after_write = user_writes_once
    assert world.apply(change).out["changes"][0]["status"] == status
    answers, waiting = world.read()
    assert (answers[COMMENT][1] if COMMENT in answers else None, COMMENT in waiting) == (state, state != "pending")
    assert ("20 dollars" in world.doc.text()) is (status == "applied")


def test_without_a_usable_list_of_agents_nothing_in_the_list_is_written(google, world) -> None:
    """Whether a message is a person's can't be told then."""
    other = google.add(google.text(EDIT_HEADER + "It starts soon.\n"), doc_id="IdOther_0123456789-abcdefghijklmnopqrstuvwxy")
    changes = [TWO[1] | {"doc": other.doc_id}, world.answering(ONE[0])]
    Path(os.environ["HOME"], ".config/nedsnodes/human-edits-watch.json").write_text("not JSON")
    before = world.doc.snapshot(), other.snapshot()
    result = world.apply(*changes)
    assert (result.state, result.exit_code) == ("error", 2) and (world.doc.snapshot(), other.snapshot()) == before, result
