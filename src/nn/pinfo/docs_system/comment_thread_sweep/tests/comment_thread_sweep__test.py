"""Tests of comment_thread_sweep against section 4 of docs_system__contract.

run_gdocs is a fake. The tests of the command use fake nn-gdocs and python programs, and one runs it as a real process.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from nn.pinfo.docs_system.comment_thread_sweep.comment_thread_sweep import (
    SweepError,
    load_sweep_config,
    run_comment_thread_sweep_cli,
    sweep_comment_threads,
)

HUMAN, CLAUDE, AGY, STRANGER = "users/1", "users/2", "users/3", "users/9"
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
CONFIG = {"folder_id": "FOLDER", "manifesto_doc_id": "MANIFESTO", "human_user_ids": [HUMAN], "agent_user_ids": {CLAUDE: "claude", AGY: "agy"}}
GOOGLE_DOC = "application/vnd.google-apps.document"
NOT_TRUE = [None, False, "true", "True", 1, 1.0, [True], {"gone": True}]


def ago(hours: float, now: datetime = NOW) -> str:
    return (now - timedelta(hours=hours)).isoformat().replace("+00:00", "Z")


def post(user: str, content: str, hours_ago: float, post_id: str, now: datetime = NOW, **more: Any) -> dict[str, Any]:
    time = ago(hours_ago, now)
    base = {"postId": post_id, "author": {"user": user}, "content": content, "createTime": time, "updateTime": time}
    return {**base, "commentAction": "NO_COMMENT_ACTION_CHANGE", **more}


def thread(comment_id: str = "THREAD_1", *, last: str = "Done.", hours: float = 1, now: datetime = NOW, **more: Any) -> dict[str, Any]:
    """The user's thread, started 100 hours ago, that claude answered some hours ago. Its text is gone unless a test says otherwise."""
    comment = {"commentId": comment_id, "status": "OPEN", "plainTextQuote": "some text", "text_gone": True}
    head = post(HUMAN, "Please fix this.", 100, "head", now)
    return {**comment, "headPost": head, "replies": [post(CLAUDE, last, hours, "last", now)], **more}


def suggestion(suggestion_id: str, hours: float | None, status: str = "ACCEPTED") -> dict[str, Any]:
    replies = [] if hours is None else [{"suggestionAction": "ACCEPT", "createTime": ago(hours), "author": {"user": HUMAN}}]
    return {"suggestionId": suggestion_id, "status": status, "replies": replies}


def without_closed(doc: dict[str, Any]) -> dict[str, Any]:
    """What nn-gdocs reads without --include-closed: closed comment threads and decided suggestions are left out."""
    kept = {name: [entry for entry in doc[name] if entry["status"] == "OPEN"] for name in ("comments", "suggestion_threads")}
    return {**doc, **kept}


class Drive:
    """A fake nn-gdocs with some docs."""

    def __init__(self, tmp_path: Path) -> None:
        path = tmp_path / "config.json"
        path.write_text(json.dumps(CONFIG))
        self.config = load_sweep_config(path)
        self.docs: dict[str, dict[str, Any]] = {}
        self.resolved: list[list[str]] = []
        self.fails: set[str] = set()  # "list-folder", a doc's ID when it is read, or a thread's ID when it is resolved

    def add(
        self,
        *threads: dict[str, Any],
        doc_id: str = "DOC",
        title: str = "A doc",
        suggestion_threads: tuple[dict[str, Any], ...] = (),
    ) -> None:
        self.docs[doc_id] = {
            "title": title,
            "text": "",
            "suggestions": [],
            "comments": list(threads),
            "suggestion_threads": list(suggestion_threads),
            "notified_agents": [],
        }

    def run_gdocs(self, arguments: list[str]) -> dict[str, Any]:
        command, target = arguments[:2]
        if {command, target if command == "read" else "", *(arguments if command == "comment_thread_sweep_resolve" else [])} & self.fails:
            raise SweepError("no access")
        if command == "list-folder":
            return {
                "files": [
                    {"id": doc_id, "name": doc["title"], "mimeType": doc.get("mimeType", GOOGLE_DOC), "folder": doc.get("folder", "")}
                    for doc_id, doc in self.docs.items()
                ]
            }
        if command == "read":
            assert arguments[arguments.index("--pending_suggestions") + 1] == "mark", arguments
            doc = self.docs[target]
            return doc if "--include-closed" in arguments else without_closed(doc)
        assert command == "comment_thread_sweep_resolve"
        self.resolved.append(arguments[1:])
        return {}

    def sweep(self, **options: Any) -> dict[str, Any]:
        return sweep_comment_threads(config=self.config, run_gdocs=self.run_gdocs, now=NOW, **options)


@pytest.fixture
def drive(tmp_path: Path) -> Drive:
    return Drive(tmp_path)


@pytest.fixture
def machine_zone() -> Iterator[Callable[[str], None]]:
    """Sets the time zone of this process, and puts the real one back."""
    with pytest.MonkeyPatch.context() as patch:

        def use(zone: str) -> None:
            patch.setenv("TZ", zone)
            time.tzset()

        yield use
    time.tzset()


def how_it_qualified(output: dict[str, Any]) -> str | None:
    """qualified_by of the only candidate, or None if the only thread didn't qualify."""
    if not output["candidates"]:
        return None
    (candidate,) = output["candidates"]
    return candidate["qualified_by"]


# When the text is gone, the thread needn't wait


@pytest.mark.parametrize("hours, expected", [(0, "text_gone"), (1, "text_gone"), (47.9, "text_gone"), (48, "age"), (60, "age")])
def test_a_thread_whose_text_is_gone_qualifies_at_any_age(drive: Drive, hours: float, expected: str) -> None:
    drive.add(thread(hours=hours))
    assert how_it_qualified(drive.sweep()) == expected


@pytest.mark.parametrize("value", NOT_TRUE, ids=repr)
def test_text_gone_counts_only_when_it_is_exactly_true(drive: Drive, value: Any) -> None:
    drive.add(thread(hours=47.9, text_gone=value))
    output = drive.sweep()
    assert how_it_qualified(output) is None
    assert len(output["skipped"]) == 1 and output["skipped"][0]["skip_reasons"]
    drive.add(thread(hours=48, text_gone=value))
    assert how_it_qualified(drive.sweep()) == "age"


def test_a_thread_without_text_gone_still_waits_48_hours(drive: Drive) -> None:
    young, old = thread(hours=47.9), thread(hours=48)
    del young["text_gone"], old["text_gone"]
    drive.add(young)
    assert how_it_qualified(drive.sweep()) is None
    drive.add(old)
    assert how_it_qualified(drive.sweep()) == "age"


@pytest.mark.parametrize("last", ["Done. Is that right?", "Done? Yes.", "Done, see https://example.com/?a=1 for more"])
def test_a_question_mark_in_the_last_reply_means_waiting_48_hours(drive: Drive, last: str) -> None:
    for hours, expected, questions in ((47.9, None, ["THREAD_1"]), (48, "age", [])):
        drive.add(thread(last=last, hours=hours))
        output = drive.sweep()
        assert (how_it_qualified(output), thread_ids(output["questions_on_gone_text"])) == (expected, questions)


def test_a_question_mark_in_an_earlier_post_does_not_matter(drive: Drive) -> None:
    replies = [post(CLAUDE, "Question: which one?", 30, "r1"), post(HUMAN, "The first, ok?", 20, "r2"), post(CLAUDE, "Done.", 1, "last")]
    drive.add(thread(headPost=post(HUMAN, "Can you fix this?", 100, "head"), replies=replies))
    assert how_it_qualified(drive.sweep()) == "text_gone"


def test_a_first_comment_updated_by_the_last_reply_itself_is_not_edited_since(drive: Drive) -> None:
    """Google Docs moves the first comment's updateTime to the time of the newest reply."""
    drive.add(thread(hours=60, headPost=post(HUMAN, "Fix this.", 100, "head", updateTime=ago(60))))
    assert how_it_qualified(drive.sweep()) == "age"


def test_a_longer_minimum_age_is_the_one_that_counts(drive: Drive) -> None:
    for hours, value, expected in [(60, True, "text_gone"), (60, False, None), (72, True, "age")]:
        drive.add(thread(hours=hours, text_gone=value))
        assert how_it_qualified(drive.sweep(min_age_hours=72)) == expected


@pytest.mark.parametrize("last", ["Suggested: suggest.one.", "Done, you accepted suggest.one."])
def test_an_accepted_suggestion_needs_no_wait_either_when_the_text_is_gone(drive: Drive, last: str) -> None:
    drive.add(thread(last=last, hours=60), suggestion_threads=(suggestion("suggest.one", 1),))
    assert how_it_qualified(drive.sweep()) == "text_gone"
    drive.add(thread(last=last, hours=60, text_gone=False), suggestion_threads=(suggestion("suggest.one", 1),))
    assert how_it_qualified(drive.sweep()) is None


# Each rule of 4.1 broken alone, and which of them still count when the text is gone (4.5)

DONE = post(CLAUDE, "Done.", 1, "last")
DELETED_REPLY = {**post(HUMAN, "", 1, "last", deleted=True), "author": {}}  # as Google shows a deleted reply: without author and text
BROKEN_RULES = {
    "resolved already": thread(status="RESOLVED"),
    "started by an agent": thread(headPost=post(AGY, "Fix this.", 100, "head")),
    "started by a stranger": thread(headPost=post(STRANGER, "Fix this.", 100, "head")),
    "no reply": thread(replies=[]),
    "last reply by the user": thread(replies=[DONE, post(HUMAN, "Done.", 0.5, "r2")]),
    "last reply by a stranger": thread(replies=[post(STRANGER, "Done.", 1, "last")]),
    "last reply deleted": thread(replies=[post(CLAUDE, "Done.", 2, "r1"), DELETED_REPLY]),
    "only reply deleted": thread(replies=[DELETED_REPLY]),
    "last reply resolves": thread(replies=[post(CLAUDE, "Done.", 1, "last", commentAction="RESOLVE")]),
    "last reply reopens": thread(replies=[post(CLAUDE, "Done.", 1, "last", commentAction="REOPEN")]),
    "done in small letters": thread(last="done."),
    "Donething": thread(last="Donething."),
    "Not Done": thread(last="Not Done."),
    "a question to the user": thread(last="Question: keep it or cut it"),
    "Deferred": thread(last="Deferred: waits for a pull request."),
    "the word suggested": thread(last="Done. #draft is a suggested row in the table."),
    "suggested in small letters": thread(last="suggested: suggest.fine."),
    "first comment edited since": thread(headPost=post(HUMAN, "Fix this too.", 100, "head", updateTime=ago(0.5))),
    "the user's reply edited since": thread(replies=[post(HUMAN, "And this.", 2, "r1", updateTime=ago(0.5)), DONE]),
    "Suggested without an ID": thread(last="Suggested: a new sentence."),
    "a suggestion without an ID": thread(last="Done, and I left a suggestion below."),
    "suggestion pending": thread(last="Suggested: suggest.pending."),
    "suggestion rejected": thread(last="Done, see suggest.rejected."),
    "suggestion not found": thread(last="Done, see suggest.nowhere."),
}
SUGGESTIONS = (
    suggestion("suggest.pending", None, "OPEN"),
    suggestion("suggest.rejected", None, "REJECTED"),
    suggestion("suggest.fine", 60),
)


NO_RULE_WHEN_GONE = {"started by an agent", "done in small letters", "Donething", "Not Done", "Deferred", "the word suggested", "suggested in small letters"}
NO_RULE_WHEN_GONE |= {"Suggested without an ID", "a suggestion without an ID", "suggestion pending", "suggestion rejected", "suggestion not found"}


@pytest.mark.parametrize("hours", [0, 100])
@pytest.mark.parametrize("rule", BROKEN_RULES)
def test_which_rules_still_count_when_the_text_is_gone(drive: Drive, rule: str, hours: float) -> None:
    drive.add({**older(BROKEN_RULES[rule], hours), "text_gone": True}, suggestion_threads=SUGGESTIONS)
    output = drive.sweep(dry_run=False)
    assert [closed["qualified_by"] for closed in output["closed"]] == (["text_gone"] if rule in NO_RULE_WHEN_GONE else [])
    assert len(drive.resolved) == len(output["closed"])
    assert len(output["questions_on_gone_text"]) == (rule == "a question to the user")


def of_agent(*replies: dict[str, Any], words: str = "I cut this.", hours: float = 100, **more: Any) -> dict[str, Any]:
    """A thread that agy started, on text that is gone unless a test says otherwise."""
    return thread(headPost=post(AGY, words, hours, "head"), replies=list(replies), **more)


def test_without_replies_an_agents_first_post_is_the_last_one(drive: Drive, machine_zone: Callable[[str], None]) -> None:
    machine_zone("UTC")
    drive.add(of_agent(hours=3), thread("THE_USERS", replies=[]))
    output = drive.sweep(dry_run=False)
    assert (ids(output["closed"]), output["closed"][0]["qualified_by"]) == (["THREAD_1"], "text_gone")
    (call,) = drive.resolved
    assert "--last_reply_post_id" not in call and option(call, "--comment_id") == "THREAD_1"
    reply = option(call, "--text")
    assert reply.startswith("Auto-resolved by comment-thread-sweep")
    assert all(part in reply for part in ("2026-12-20", "12:00", "09:00", "agy", "gone"))


def test_the_reply_about_gone_text_names_the_agent_and_the_time_of_the_last_post(drive: Drive, machine_zone: Callable[[str], None]) -> None:
    machine_zone("UTC")
    drive.add(of_agent(post(CLAUDE, "I agree.", 5, "last")))
    drive.sweep(dry_run=False)
    (call,) = drive.resolved
    assert option(call, "--last_reply_post_id") == "last"
    assert all(part in option(call, "--text") for part in ("12:00", "07:00", "claude", "gone")) and "agy" not in option(call, "--text")


WORDS_THAT_ASK = ["Question: keep it or cut it", "Question", "Cut it?", "Is it right? I think so.", "See https://example.com/?a=1 for more"]
WORDS_THAT_DO_NOT = ["question: keep it or cut it", "Questionable words, so I cut them.", "Your Question is answered.", "I will do it later."]


@pytest.mark.parametrize("words, asks", [*((words, True) for words in WORDS_THAT_ASK), *((words, False) for words in WORDS_THAT_DO_NOT)])
def test_a_last_post_that_asks_something_keeps_the_thread_open(drive: Drive, words: str, asks: bool) -> None:
    drive.add(thread("THE_USERS", last=words, hours=60), of_agent(words=words, commentId="NO_REPLY"), of_agent(DONE | {"content": words}, commentId="REPLY"))
    output = drive.sweep(dry_run=False)
    everything = ["NO_REPLY", "REPLY", "THE_USERS"]
    assert (sorted(ids(output["closed"])), thread_ids(output["questions_on_gone_text"])) == (([], everything) if asks else (everything, []))


def test_an_agents_question_stays_open_at_any_age_though_it_starts_with_done(drive: Drive) -> None:
    drive.add(of_agent(post(CLAUDE, "Done, ok?", 900, "last"), hours=901))  # 4.1 closes only a thread that the user started
    output = drive.sweep()
    assert (output["candidates"], thread_ids(output["questions_on_gone_text"])) == ([], ["THREAD_1"])


@pytest.mark.parametrize("length, shown", [(200, 200), (201, 200)])
def test_the_text_of_a_question_on_gone_text_is_cut_to_200_characters(drive: Drive, length: int, shown: int) -> None:
    quote = ("0123456789" * 21)[:length]
    drive.add(thread(last="Question: keep it?", plainTextQuote=quote))
    assert [entry["on"] for entry in drive.sweep()["questions_on_gone_text"]] == [quote[:shown]]


def test_a_question_on_gone_text_is_listed_with_the_fields_of_an_unanswered_thread(drive: Drive) -> None:
    add_waiting(drive, "DOC", "tools_manager", finished=(thread(last="Question: keep it?", hours=1),))
    add_waiting(drive, "DOC_2", "", finished=(of_agent(words="Cut it?", hours=0.1, commentId="THREAD_2"),))
    for dry_run in (True, False):
        output = drive.sweep(dry_run=dry_run)
        assert (output["output_state"], output["changed"], output["unanswered"], drive.resolved) == ("swept", False, [], [])
        assert output["counts"]["questions_on_gone_text"] == 2
        first, second = sorted(output["questions_on_gone_text"], key=lambda entry: entry["id"])
        common = {"kind": "question_on_gone_text", "on": "some text"}
        assert {**common, "doc_id": "DOC", "doc_title": "Page DOC", "owner": "tools_manager", "id": "THREAD_1"}.items() <= first.items()
        assert {**common, "doc_id": "DOC_2", "doc_title": "Page DOC_2", "owner": "", "id": "THREAD_2"}.items() <= second.items()
        assert [entry["last_message"] for entry in (first, second)] == ["Question: keep it?", "Cut it?"]
        assert [datetime.fromisoformat(entry["time"]) for entry in (first, second)] == [NOW - timedelta(hours=1), NOW - timedelta(hours=0.1)]


ASKS = post(CLAUDE, "Question: keep it?", 1, "last")
NO_QUESTIONS = {
    "the text may still be there": thread(replies=[ASKS], text_gone=None),
    "resolved": thread(replies=[ASKS], status="RESOLVED"),
    "started by a stranger": thread(headPost=post(STRANGER, "Fix this.", 100, "head"), replies=[ASKS]),
    "the user's question": thread(replies=[ASKS, post(HUMAN, "Which one?", 0.5, "r2")]),
    "a stranger's question": thread(replies=[ASKS, post(STRANGER, "Which one?", 0.5, "r2")]),
    "a deleted post after it": thread(replies=[ASKS, DELETED_REPLY]),
    "it reopens the thread": thread(replies=[{**ASKS, "commentAction": "REOPEN"}]),
    "the user edited since": thread(headPost=post(HUMAN, "Fix this too.", 100, "head", updateTime=ago(0.5)), replies=[ASKS]),
}


@pytest.mark.parametrize("comment", NO_QUESTIONS.values(), ids=NO_QUESTIONS.keys())
def test_a_question_is_listed_only_if_nothing_else_keeps_the_thread_open(drive: Drive, comment: dict[str, Any]) -> None:
    drive.add(comment)
    output = drive.sweep(dry_run=False)
    assert output["questions_on_gone_text"] == output["closed"] == drive.resolved == []


@pytest.mark.parametrize("edited, closes", [(2, True), (1, True), (0.9, False), (0.1, False)])
@pytest.mark.parametrize("by", [HUMAN, STRANGER])
def test_an_edit_by_someone_else_after_the_last_post_was_written_keeps_the_thread_open(drive: Drive, by: str, edited: float, closes: bool) -> None:
    last = {**DONE, "updateTime": ago(0.5)}  # editing the last post itself doesn't make it a later one
    drive.add(thread("REPLY", replies=[post(by, "And this.", 3, "r1", updateTime=ago(edited)), last]))
    if by == HUMAN:
        drive.docs["DOC"]["comments"].append(thread("FIRST", headPost=post(by, "Fix this.", 3, "head", updateTime=ago(edited)), replies=[last]))
    output = drive.sweep()
    assert len(output["candidates"]) == (len(drive.docs["DOC"]["comments"]) if closes else 0)


@pytest.mark.parametrize("by", [CLAUDE, AGY])
def test_an_edit_by_any_agent_does_not_matter(drive: Drive, by: str) -> None:
    edited = {"updateTime": ago(0.1)}
    drive.add(
        thread("REPLY", replies=[post(by, "Soon.", 3, "r1", **edited), DONE]),
        thread("FIRST", headPost=post(by, "I cut this.", 3, "head", **edited), replies=[DONE]),
    )
    assert sorted(ids(drive.sweep()["candidates"])) == ["FIRST", "REPLY"]


@pytest.mark.parametrize("value", NOT_TRUE, ids=repr)
def test_an_agents_thread_is_left_alone_while_its_text_may_still_be_there(drive: Drive, value: Any) -> None:
    drive.add(of_agent(text_gone=value), of_agent(post(CLAUDE, "Done.", 90, "last"), text_gone=value, commentId="THREAD_2"))
    output = drive.sweep(dry_run=False)
    assert output["candidates"] == output["closed"] == output["skipped"] == drive.resolved == []


@pytest.mark.parametrize("doc_id, title", [("MANIFESTO", "Renamed"), ("OTHER", "What is NedsNodes (NN)")])
def test_the_manifesto_is_never_touched_though_the_text_is_gone(drive: Drive, doc_id: str, title: str) -> None:
    drive.add(thread(), of_agent(commentId="THREAD_2"), doc_id=doc_id, title=title)
    output = drive.sweep(dry_run=False)
    assert output["candidates"] == output["closed"] == drive.resolved == []
    assert len(output["skipped_docs"]) == 1


# What --apply does


def option(call: list[str], name: str) -> str:
    return call[call.index(name) + 1]


def test_the_reply_says_that_the_text_is_gone_only_when_that_is_why(drive: Drive) -> None:
    drive.add(thread("THREAD_GONE", hours=1), thread("THREAD_OLD", hours=50))
    output = drive.sweep(dry_run=False)
    assert (output["output_state"], output["changed"]) == ("swept", True)
    assert sorted(closed["qualified_by"] for closed in output["closed"]) == ["age", "text_gone"]
    calls = {option(call, "--comment_id"): call for call in drive.resolved}
    assert set(calls) == {"THREAD_GONE", "THREAD_OLD"}
    for call in calls.values():
        assert call[0] == "DOC"
        assert option(call, "--last_reply_post_id") == "last"
        assert "claude" in option(call, "--text")
        assert option(call, "--text").startswith("Auto-resolved by comment-thread-sweep")  # the real resolver refuses any other start
    assert "gone" in option(calls["THREAD_GONE"], "--text").lower()
    assert "gone" not in option(calls["THREAD_OLD"], "--text").lower()


def test_without_apply_it_only_lists_the_thread(drive: Drive) -> None:
    drive.add(thread())
    output = drive.sweep()
    assert (how_it_qualified(output), output["changed"], output["closed"], drive.resolved) == ("text_gone", False, [], [])


def test_threads_over_the_limit_say_how_they_qualified_too(drive: Drive) -> None:
    drive.add(thread("THREAD_1"), doc_id="DOC_1", title="A")
    drive.add(thread("THREAD_2"), doc_id="DOC_2", title="B")
    drive.add(thread("THREAD_3", hours=50), doc_id="DOC_3", title="C")
    output = drive.sweep(dry_run=False, max_close=1)
    assert [closed["qualified_by"] for closed in output["closed"]] == ["text_gone"]
    assert [capped["qualified_by"] for capped in output["capped_candidates"]] == ["text_gone", "age"]
    assert [option(call, "--comment_id") for call in drive.resolved] == ["THREAD_1"]


# Every rule when the text is still there and all of it is old


def older(comment: dict[str, Any], hours: float) -> dict[str, Any]:
    """The same thread with every time in it moved back, and with its text still in the doc."""

    def move_back(time: re.Match[str]) -> str:
        return (datetime.fromisoformat(time[0]) - timedelta(hours=hours)).isoformat().replace("+00:00", "Z")

    text = json.dumps({**comment, "text_gone": False})
    return json.loads(re.sub(r"2026-12-\d\dT[\d:.]+Z", move_back, text))


@pytest.mark.parametrize("comment", BROKEN_RULES.values(), ids=BROKEN_RULES.keys())
def test_a_thread_that_breaks_one_rule_never_qualifies_however_old_it_is(drive: Drive, comment: dict[str, Any]) -> None:
    drive.add(older(comment, 100), older(thread("CONTROL"), 100), suggestion_threads=SUGGESTIONS)
    output = drive.sweep(dry_run=False)
    assert [closed["comment_id"] for closed in output["closed"]] == ["CONTROL"]
    assert [option(call, "--comment_id") for call in drive.resolved] == ["CONTROL"]


ACCEPTED = (suggestion("suggest.one", 60), suggestion("suggest.two", 50))


@pytest.mark.parametrize(
    "replies, qualifies",
    [
        ([("claude", "Suggested: suggest.one."), ("claude", "Done, as suggest.two too.")], True),
        ([("claude", "Suggested: suggest.pending."), ("claude", "Done.")], False),
        ([("claude", "Suggested: suggest.pending."), ("human", "No, drop it."), ("claude", "Done.")], True),
        ([("claude", "I left a suggestion."), ("human", "No, drop it."), ("claude", "Done.")], True),
        ([("human", "Hm."), ("claude", "I made suggestions."), ("agy", "Done.")], False),
        ([("human", "Hm."), ("claude", "See suggest.rejected."), ("agy", "Done.")], False),
        ([("claude", "Suggested: suggest.one."), ("claude", "Suggested, as I said.")], False),
        ([("claude", "Suggested: suggest.one."), ("human", "Shorter."), ("claude", "Suggested, as I said.")], False),
        ([("claude", "Suggested: suggest.one, like the other suggestion.")], False),
        ([("claude", "Done. I Suggested suggest.one.")], False),
        ([("claude", "Done: suggest.one and suggest.two.")], True),
        ([("claude", "Done: suggest.one and suggest.pending.")], False),
        ([("human", "I like your suggestion."), ("claude", "Done.")], True),
    ],
)
def test_which_suggestions_in_the_replies_count(drive: Drive, replies: list[tuple[str, str]], qualifies: bool) -> None:
    users = {"claude": CLAUDE, "agy": AGY, "human": HUMAN}
    posts = [post(users[name], text, 90 - number, f"r{number}") for number, (name, text) in enumerate(replies)]
    drive.add(thread(replies=posts, text_gone=False), suggestion_threads=(*ACCEPTED, *SUGGESTIONS))
    assert how_it_qualified(drive.sweep()) == ("age" if qualifies else None)


@pytest.mark.parametrize("first, second, qualifies", [(80, 47.9, False), (47.9, 80, False), (80, 48, True), (48, 80, True)])
def test_the_wait_starts_again_when_the_last_suggestion_is_accepted(drive: Drive, first: float, second: float, qualifies: bool) -> None:
    suggestions = (suggestion("suggest.one", first), suggestion("suggest.two", second))
    drive.add(thread(last="Suggested: suggest.one and suggest.two.", hours=90, text_gone=False), suggestion_threads=suggestions)
    assert (how_it_qualified(drive.sweep()) == "age") is qualifies


# Which docs, the limit, and failures


def ids(entries: list[dict[str, Any]]) -> list[str]:
    return [entry["comment_id"] for entry in entries]


def test_it_resolves_20_threads_in_order_of_title_and_then_start(drive: Drive) -> None:
    def started(comment_id: str, hours: float) -> dict[str, Any]:
        return thread(comment_id, hours=60, headPost=post(HUMAN, "Fix this.", hours, "head"))

    drive.add(*[started(f"B{number:02}", 100 + number) for number in range(12)], doc_id="DOC_1", title="B doc")
    drive.add(*[started(f"A{number:02}", 100 + number) for number in range(12)], doc_id="DOC_2", title="A doc")
    expected = [f"{letter}{number:02}" for letter in "AB" for number in reversed(range(12))]
    output = drive.sweep(dry_run=False)
    assert (ids(output["closed"]), ids(output["capped_candidates"])) == (expected[:20], expected[20:])
    assert [option(call, "--comment_id") for call in drive.resolved] == expected[:20]


def test_docs_it_never_touches_and_docs_it_does(drive: Drive, tmp_path: Path) -> None:
    config = {**CONFIG, "skip_doc_ids": ["SKIPPED"], "skip_doc_titles": ["Private page"]}
    (tmp_path / "skips.json").write_text(json.dumps(config))
    drive.config = load_sweep_config(tmp_path / "skips.json")
    for doc_id, title in [("SKIPPED", "x"), ("DOC_1", "Private page"), ("SHEET", "A sheet"), ("OLD", "An old page"), ("DEEP", "A deep page")]:
        drive.add(thread(doc_id, hours=60), doc_id=doc_id, title=title)
    drive.docs["SHEET"]["mimeType"] = "application/vnd.google-apps.spreadsheet"
    drive.docs["OLD"]["folder"], drive.docs["DEEP"]["folder"] = "archived/x", "a/b/c"
    output = drive.sweep(dry_run=False)
    assert sorted(ids(output["closed"])) == ["DEEP", "OLD"]
    assert len(output["skipped_docs"]) == 2 and all(entry["reason"] for entry in output["skipped_docs"])


def test_one_failure_does_not_stop_the_others(drive: Drive) -> None:
    for number in range(4):
        drive.add(thread(f"THREAD_{number}", hours=60), doc_id=f"DOC_{number}", title=f"Page {number}")
    drive.fails = {"THREAD_1", "DOC_2"}
    closed_out: list[dict[str, Any]] = []
    output = drive.sweep(dry_run=False, closed_out=closed_out)
    assert (output["output_state"], output["changed"], ids(output["closed"]), ids(closed_out)) == (
        "error",
        True,
        ["THREAD_0", "THREAD_3"],
        ["THREAD_0", "THREAD_3"],
    )
    in_doc, in_thread = sorted(output["errors"], key=lambda entry: "comment_id" in entry)
    assert (in_doc["doc_id"], in_doc["doc_title"]) == ("DOC_2", "Page 2")
    assert (in_thread["doc_id"], in_thread["doc_title"], in_thread["comment_id"]) == ("DOC_1", "Page 1", "THREAD_1")
    assert "no access" in in_doc["error"] and "no access" in in_thread["error"]


def test_a_run_that_stops_early_has_told_which_threads_are_resolved(drive: Drive) -> None:
    drive.add(thread("THREAD_1", hours=60), thread("THREAD_2", hours=60))
    run_gdocs, closed_out = drive.run_gdocs, []

    def stop_after_one(arguments: list[str]) -> dict[str, Any]:
        if drive.resolved:
            raise KeyboardInterrupt
        return run_gdocs(arguments)

    drive.run_gdocs = stop_after_one  # type: ignore[method-assign]
    with pytest.raises(KeyboardInterrupt):
        drive.sweep(dry_run=False, closed_out=closed_out)
    assert ids(closed_out) == ["THREAD_1"]


def test_the_output_counts_each_list_and_says_how_it_ran(drive: Drive) -> None:
    drive.add(thread("ONE", hours=60), thread("TWO", hours=60), thread("THREE", last="Question: later."))
    drive.add(thread(), doc_id="MANIFESTO", title="M")
    output = drive.sweep(dry_run=False, max_close=1, min_age_hours=50)
    assert (output["dry_run"], output["max_close"], output["min_age_hours"]) == (False, 1, 50)
    assert datetime.fromisoformat(output["run_at_utc"]) == NOW
    counts = output["counts"]
    assert {name: counts[name] for name in ("closed", "skipped", "errors")} == {"closed": 1, "skipped": 1, "errors": 0}
    assert counts["questions_on_gone_text"] == len(output["questions_on_gone_text"]) == 1
    assert (counts["eligible_to_close"], counts["capped"], len(output["candidates"]), len(output["capped_candidates"])) == (2, 1, 1, 1)
    assert (counts["docs_scanned"], counts["human_open_threads"], counts["docs_skipped"], len(output["skipped_docs"])) == (1, 3, 1, 1)
    assert (len(output["closed"]), len(output["skipped"])) == (1, 1)


def test_open_threads_that_do_not_qualify_are_listed_but_an_agents_only_if_its_text_is_gone(drive: Drive) -> None:
    drive.add(
        thread("OPEN", last="Question: keep it?"),
        thread("OPEN_WITH_TEXT", last="Question: keep it?", text_gone=False),
        thread("RESOLVED", status="RESOLVED"),
        of_agent(words="Keep it?", commentId="AGENTS"),
        of_agent(words="Keep it?", commentId="AGENTS_WITH_TEXT", text_gone=False),
        of_agent(words="Keep it?", commentId="AGENTS_RESOLVED", status="RESOLVED"),
    )
    output = drive.sweep()
    assert sorted(ids(output["skipped"])) == ["AGENTS", "OPEN", "OPEN_WITH_TEXT"] and all(entry["skip_reasons"] for entry in output["skipped"])
    assert output["counts"]["human_open_threads"] == 2


@pytest.mark.parametrize(
    "now, times",
    [("2026-12-20T20:00Z", ("2026-12-20 12:00 PST", "2026-12-18 10:00 PST")), ("2026-07-08T19:00Z", ("2026-07-08 12:00 PDT", "2026-07-06 10:00 PDT"))],
)
def test_the_times_in_the_reply_are_in_the_machines_zone(drive: Drive, machine_zone: Callable[[str], None], now: str, times: tuple[str, str]) -> None:
    machine_zone("America/Los_Angeles")
    moment = datetime.fromisoformat(now)
    drive.add(thread(hours=50, now=moment))
    sweep_comment_threads(config=drive.config, run_gdocs=drive.run_gdocs, now=moment, dry_run=False)
    assert all(expected in option(drive.resolved[0], "--text") for expected in times)


def test_a_reply_by_another_agent_counts_too_and_names_it(drive: Drive) -> None:
    drive.add(thread(replies=[post(AGY, "Done.", 60, "last")]))
    assert ids(drive.sweep(dry_run=False)["closed"]) == ["THREAD_1"]
    assert "agy" in option(drive.resolved[0], "--text") and "claude" not in option(drive.resolved[0], "--text")


@pytest.mark.parametrize("hours, replied, elapsed", [(72, "2026-12-17", "50.0"), (49, "2026-12-18", "49.0")])
def test_the_reply_gives_the_times_the_agent_the_suggestions_and_the_hours(
    drive: Drive, machine_zone: Callable[[str], None], hours: float, replied: str, elapsed: str
) -> None:
    """The suggestions were accepted 60 and 50 hours ago. The hours count from the last reply or the last acceptance, whichever is later."""
    machine_zone("UTC")
    drive.add(thread(last="Suggested: suggest.one and suggest.two.", hours=hours), suggestion_threads=ACCEPTED)
    drive.sweep(dry_run=False)
    (call,) = drive.resolved
    reply = option(call, "--text")
    assert all(part in reply for part in ("12:00", "2026-12-20", replied, "claude", "UTC", elapsed))
    assert re.search(r"\b(2|two)\b", reply) and "suggest." not in reply  # how many there are, and none of their IDs
    assert not any(other in reply for other in {"72.0", "60.0", "50.0", "49.0"} - {elapsed})


# Suggestions that nn-gdocs has noted as the answer to a thread (4.1, point 8 and below the list)


def answered(state: str, *replies: dict[str, Any], by: tuple[str, ...] = ("suggest.old",), **more: Any) -> dict[str, Any]:
    """The user's thread, on text that is still in the doc unless a test says otherwise, with noted suggestions."""
    return thread(replies=list(replies), answered_by={"suggestion_ids": list(by), "state": state}, **{"text_gone": False, **more})


NOTED = (
    suggestion("suggest.old", 60),
    suggestion("suggest.49", 49),
    suggestion("suggest.48", 48),
    suggestion("suggest.47", 47),
    suggestion("suggest.pending", None, "OPEN"),
    suggestion("suggest.no_time", None),
    {**suggestion("suggest.twice", 47), "replies": [*suggestion("", 47)["replies"], *suggestion("", 60)["replies"]]},
)
OLD_DONE, YOUNG_DONE = post(CLAUDE, "Done.", 70, "last"), post(CLAUDE, "Done.", 1, "last")
USERS_LAST = (post(CLAUDE, "Question: which one?", 80, "r1"), post(HUMAN, "The first. Can you?", 70, "last"))
ASKED, ANSWERED_BY_AGY = post(CLAUDE, "Question: keep the rest", 80, "r1"), post(AGY, "Answered: see the glossary.", 70, "last")
ANSWERED = {
    "the user has the last word": (answered("accepted", *USERS_LAST, by=("suggest.49",)), "accepted_answer"),
    "nobody has replied": (answered("accepted", by=("suggest.49",)), "accepted_answer"),
    "exactly 48 hours": (answered("accepted", by=("suggest.48",)), "accepted_answer"),
    "47 hours": (answered("accepted", *USERS_LAST, by=("suggest.47",)), None),
    "47 hours, no reply": (answered("accepted", by=("suggest.47",)), None),
    "47 hours, an old Done": (answered("accepted", OLD_DONE, by=("suggest.47",)), None),
    "the last of two 49 hours ago": (answered("accepted", *USERS_LAST, by=("suggest.49", "suggest.old")), "accepted_answer"),
    "the last of two 47 hours ago": (answered("accepted", *USERS_LAST, by=("suggest.47", "suggest.old")), None),
    "accepted again 47 hours ago": (answered("accepted", *USERS_LAST, by=("suggest.twice",)), None),
    "no time of acceptance": (answered("accepted", *USERS_LAST, by=("suggest.old", "suggest.no_time")), None),
    "a suggestion that the doc does not have": (answered("accepted", *USERS_LAST, by=("suggest.old", "suggest.nowhere")), None),
    "a young Done": (answered("accepted", YOUNG_DONE), "accepted_answer"),
    "an old Done": (answered("accepted", OLD_DONE), "accepted_answer"),
    "the user reopened it": (answered("accepted", OLD_DONE, post(HUMAN, "", 65, "r2", commentAction="REOPEN")), "accepted_answer"),
    "an agent's Question": (answered("accepted", post(CLAUDE, "Question: keep the rest", 70, "last")), None),
    "an agent's Deferred": (answered("accepted", post(AGY, "Deferred: waits for a pull request.", 70, "last")), None),
    "a Question before another agent's words": (answered("accepted", ASKED, ANSWERED_BY_AGY), None),
    "a Deferred before another agent's words": (answered("accepted", {**ASKED, "content": "Deferred: waits for a yes."}, ANSWERED_BY_AGY), None),
    "a Question, the user's words, an agent's words": (answered("accepted", ASKED, post(HUMAN, "Yes.", 75, "r2"), ANSWERED_BY_AGY), "accepted_answer"),
    "a Question, a deleted post, an agent's words": (answered("accepted", ASKED, {**DELETED_REPLY, "createTime": ago(75)}, ANSWERED_BY_AGY), None),
    "an agent's question mark": (answered("accepted", post(CLAUDE, "I cut it. Is that right?", 70, "last")), None),
    "the last post is deleted": (answered("accepted", OLD_DONE, DELETED_REPLY), None),
    "started by an agent": (answered("accepted", headPost=post(AGY, "Fix this.", 100, "head")), None),
    "text gone, the user has the last word": (answered("accepted", *USERS_LAST, text_gone=True), "accepted_answer"),
    "text gone, an agent has the last word": (answered("accepted", YOUNG_DONE, text_gone=True), "accepted_answer"),
    "text gone, 47 hours": (answered("accepted", *USERS_LAST, by=("suggest.47",), text_gone=True), None),
    "pending, an old Done": (answered("pending", OLD_DONE, by=("suggest.old", "suggest.pending")), None),
    "pending, the user has the last word": (answered("pending", *USERS_LAST, by=("suggest.old", "suggest.pending")), None),
    "pending, text gone, a young Done": (answered("pending", YOUNG_DONE, by=("suggest.pending",), text_gone=True), None),
    "pending, text gone, an agent's thread": (
        answered(
            "pending",
            post(HUMAN, "Say it shorter.", 80, "r1"),
            YOUNG_DONE,
            by=("suggest.pending",),
            text_gone=True,
            headPost=post(AGY, "I cut this.", 100, "head"),
        ),
        None,
    ),
    "void, text gone, a young Done": (answered("void", YOUNG_DONE, text_gone=True), "text_gone"),
    "text gone, 47 hours, an agent has the last word": (answered("accepted", YOUNG_DONE, by=("suggest.47",), text_gone=True), "text_gone"),
    "void, an old Done": (answered("void", OLD_DONE, by=("suggest.47",)), "age"),
    "void, a young Done": (answered("void", YOUNG_DONE), None),
    "void, the user has the last word": (answered("void", *USERS_LAST), None),
    "void, no reply": (answered("void"), None),
}


@pytest.mark.parametrize("comment, expected", ANSWERED.values(), ids=ANSWERED.keys())
def test_noted_suggestions_answer_a_thread_once_all_were_accepted_48_hours_ago(drive: Drive, comment: dict[str, Any], expected: str | None) -> None:
    drive.add(comment, suggestion_threads=NOTED)
    output = drive.sweep(dry_run=False)
    assert [closed["qualified_by"] for closed in output["closed"]] == ([expected] if expected else [])
    assert len(drive.resolved) == len(output["closed"])


def test_a_longer_minimum_age_counts_for_noted_suggestions_too(drive: Drive) -> None:
    drive.add(answered("accepted", *USERS_LAST), suggestion_threads=NOTED)  # accepted 60 hours ago
    assert [how_it_qualified(drive.sweep(min_age_hours=hours)) for hours in (60, 61)] == ["accepted_answer", None]


@pytest.mark.parametrize("replies", [USERS_LAST, ()], ids=["the user has the last word", "no reply"])
def test_the_reply_to_an_answered_thread_gives_the_time_of_the_last_acceptance(
    drive: Drive, machine_zone: Callable[[str], None], replies: tuple[dict[str, Any], ...]
) -> None:
    machine_zone("UTC")
    drive.add(answered("accepted", *replies, by=("suggest.old", "suggest.49"), text_gone=True), suggestion_threads=NOTED)
    drive.sweep(dry_run=False)
    (call,) = drive.resolved
    assert option(call, "--comment_id") == "THREAD_1" and ("--last_reply_post_id" in call) == bool(replies)
    assert not replies or option(call, "--last_reply_post_id") == "last"
    reply = option(call, "--text")
    assert reply.startswith("Auto-resolved by comment-thread-sweep")
    assert all(part in reply for part in ("2026-12-20", "12:00", "2026-12-18", "11:00", "49.0"))
    assert "suggest." not in reply and "gone" not in reply


# The command

FAKE_PROGRAM = """#!{python}
import json, pathlib, sys
here = pathlib.Path(__file__).parent
if sys.argv[1] == "-m":
    (here / "resolved.json").write_text(json.dumps(sys.argv[2:]))
    print("{{}}")
else:
    print((here / ("folder.json" if "list-folder" in sys.argv else "doc.json")).read_text())
"""


@pytest.mark.parametrize("text_gone", [True, False])
def test_the_command_resolves_a_young_thread_only_if_its_text_is_gone(drive: Drive, tmp_path: Path, text_gone: bool) -> None:
    drive.add(thread(hours=1, now=datetime.now(UTC), text_gone=text_gone))
    programs = tmp_path / "bin"
    programs.mkdir()
    for name in ("nn-gdocs", "python"):
        (programs / name).write_text(FAKE_PROGRAM.format(python=sys.executable))
        (programs / name).chmod(0o755)
    (programs / "folder.json").write_text(json.dumps(drive.run_gdocs(["list-folder", "FOLDER"])))
    (programs / "doc.json").write_text(json.dumps(drive.docs["DOC"]))
    command = [sys.executable, "-m", "nn.pinfo.docs_system.comment_thread_sweep", "--apply"]
    options = ["--config", str(tmp_path / "config.json"), "--nn-gdocs-bin", str(programs / "nn-gdocs")]
    done = subprocess.run([*command, *options], check=False, capture_output=True, text=True, timeout=60)
    output = json.loads(done.stdout)
    assert (done.returncode, output["output_state"], output["changed"]) == (0, "swept", text_gone)
    assert [closed["qualified_by"] for closed in output["closed"]] == (["text_gone"] if text_gone else [])
    assert (programs / "resolved.json").exists() is text_gone
    if text_gone:
        call = json.loads((programs / "resolved.json").read_text())
        assert call[:2] == ["nn_gdocs.comment_thread_sweep_resolve", "DOC"]
        assert (option(call, "--comment_id"), option(call, "--last_reply_post_id")) == ("THREAD_1", "last")


# A shell script, because the tests start it over a thousand times and Python takes far longer to start.
# In calls.log, END_ARGUMENT (@ in the script) follows each argument, and END_CALL (~ and a new line) each call. The answer files lack their last "}".
END_ARGUMENT, END_CALL = "\x1f", "\x1e\n"
FAKE_DRIVE = """#!/bin/sh
here=${0%/*}
call=${0##*/}@ command= change= last= before= option=
for argument; do
    call=$call$argument@
    # --pending_suggestions and its value don't count for before and last
    [ "$argument" = --pending_suggestions ] && option=yes && continue
    [ "$option" ] && option= && continue
    before=$last last=$argument
    [ "$argument" = read ] && command=read
    [ "$argument" = notified_agents_change ] && change=yes
done
printf '%s~\\n' "$call" >> "$here/calls.log"
. "$here/settings"
fail() { echo "no access" >&2; exit "$1"; }
if [ "$change" ]; then
    [ "$change_exit" = 0 ] && echo '{"reasons": []}' || echo '{"reasons": ["no change"]}'
    exit "$change_exit"
fi
calls=0 reads=0
if [ "$command" ]; then
    while IFS= read -r line; do
        case $line in *~) calls=$((calls + 1)) ;; esac
        case $line in *@read@*) case $line in *@DOC@*) reads=$((reads + 1)) ;; esac ;; esac
    done < "$here/calls.log"
    case $call in *@DOC@*) [ "$reads" -ge "$failing_from" ] && fail "$failing_exit" ;; esac
fi
case $call in *@BROKEN@*) fail 1 ;; esac
if [ "$command" ]; then
    case $call in *@--pending_suggestions@mark@*) ;; *) echo "read without --pending_suggestions mark" >&2; exit 1 ;; esac
fi
if [ "$1" = -m ]; then
    [ "$resolve_fails" = 0 ] || fail 1
    echo '{}'
    exit
fi
answer="$here/answer $before $last"
[ -f "$answer" ] || answer="$here/answer $last"
[ "$reads" -ge 2 ] && [ -f "$here/answer second read" ] && answer="$here/answer second read"
[ -f "$answer" ] || fail 1
/bin/cat "$answer"
# Each read has a revision ID of its own, the number of the call, unless the test gives one.
[ "$command" ] && ! /bin/grep -q '"revision_id"' "$answer" && printf ', "revision_id": "revision_%s"' "$calls"
echo '}'
""".replace("@", END_ARGUMENT).replace("~", END_CALL[0])


AGENTS = ("agent_systems_manager", "pinfo_manager", "tools_manager", "efficiency_manager")


class Command:
    """The command, run in this process, on fake programs in a folder of their own."""

    def __init__(self, drive: Drive, folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.drive, self.folder, self.capsys = drive, folder / "programs", capsys
        self.config = folder / "command.json"
        self.config.write_text(json.dumps(CONFIG))
        self.install(self.folder)
        self.unanswered_state, self.agents_config = folder / "told.json", folder / "agents.json"
        self.decisions_state, self.notified_state = folder / "decisions.json", folder / "notified_idle.json"
        self.kept_lists = folder / "folder_docs"
        self.agents_config.write_text(json.dumps({"agents": {name: {} for name in AGENTS}}))
        self.messages: list[str] = []
        self.unreachable: set[str] = set()  # agents that no message reaches
        self.arriving = 99  # how many messages of each run may arrive, from the first on
        self.now = datetime.now(UTC)
        self.change_exit = 0  # the exit code of notified_agents_change
        self.failing_reads: tuple[int, int] | None = None  # from which read of DOC in a run the reads fail, and with which exit code
        self.second_read: dict[str, Any] | None = None  # what the reads of DOC give from the second in a run on, if not the same as the first
        self.resolve_fails = False
        self.not_json: set[str] = set()  # docs for which nn-gdocs prints something else than JSON
        self.during_message: Callable[[], None] | None = None  # changes the docs while the next message is sent

    def send(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        assert any("send_named_agent_message" in str(part) for part in command) and option(command, "--from") == "comment_thread_sweep"
        self.messages.append(" ".join([*map(str, command), str(options.get("input", ""))]))
        if self.during_message:
            self.during_message()
            self.during_message = None
            self.show_docs()
        fails = option(command, "--to") in self.unreachable or len(self.messages) > self.arriving
        return subprocess.CompletedProcess(command, int(fails), stdout="{}", stderr="")

    def order(self) -> list[str]:
        """The agents that got a message in the last run, in order."""
        return [message.partition("--to ")[2].split()[0] for message in self.messages]

    def tell(self, *arguments: str, after: timedelta = timedelta(0), mode: tuple[str, ...] = ("--apply",)) -> tuple[int, dict[str, Any]]:
        """A run that tells the owners, some time after the one before. Without --apply in mode, it only shows whom it would tell."""
        return self.run_telling("--tell_owners", *arguments, after=after, mode=mode)

    def tell_decisions(self, *arguments: str, after: timedelta = timedelta(0), mode: tuple[str, ...] = ("--apply",)) -> tuple[int, dict[str, Any]]:
        """The same with --tell_decisions instead of --tell_owners."""
        return self.run_telling("--tell_decisions", *arguments, after=after, mode=mode)

    def run_telling(self, *arguments: str, after: timedelta = timedelta(0), mode: tuple[str, ...] = ("--apply",)) -> tuple[int, dict[str, Any]]:
        self.now += after
        self.messages.clear()
        return self.run(*mode, *self.files(), *arguments)

    def files(self) -> list[str]:
        names = ("unanswered_state", "decisions_state", "notified_state", "agents_config")
        return [part for name in names for part in (f"--{name}", str(getattr(self, name)))]

    def alerts(self) -> list[dict[str, Any]]:
        path = self.unanswered_state.with_suffix(".alerts.jsonl")
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def install(self, folder: Path) -> None:
        folder.mkdir(parents=True)
        for name in ("nn-gdocs", "python"):
            (folder / name).write_text(FAKE_DRIVE)
            (folder / name).chmod(0o755)

    def show_docs(self, folder: str = "FOLDER") -> None:
        """Gives the fake nn-gdocs the docs as they are now."""
        listing = {"files": [{"id": i, "name": doc["title"], "mimeType": GOOGLE_DOC, "folder": ""} for i, doc in self.drive.docs.items()]}
        answers = {folder: listing, **{doc_id: without_closed(doc) for doc_id, doc in self.drive.docs.items()}}
        answers |= {f"{doc_id} --include-closed": doc for doc_id, doc in self.drive.docs.items()}
        if self.second_read is not None:
            answers["second read"] = self.second_read
        for old in self.folder.glob("answer *"):
            old.unlink()
        for name, answer in answers.items():
            (self.folder / f"answer {name}").write_text("not JSON" if name.split()[0] in self.not_json else json.dumps(answer)[:-1])
        failing_from, failing_exit = self.failing_reads or (sys.maxsize, 0)
        settings = {"change_exit": self.change_exit, "resolve_fails": int(self.resolve_fails)}
        settings |= {"failing_from": failing_from, "failing_exit": failing_exit}
        (self.folder / "settings").write_text("".join(f"{name}={value}\n" for name, value in settings.items()))

    def run(self, *arguments: str, folder: str = "FOLDER", named: bool = True) -> tuple[int, dict[str, Any]]:
        (self.folder / "calls.log").write_text("")
        self.show_docs(folder)
        options = ["--config", str(self.config), "--kept_lists", str(self.kept_lists), *(["--nn-gdocs-bin", str(self.folder / "nn-gdocs")] if named else [])]
        code = run_comment_thread_sweep_cli([*arguments, *options], run_message=self.send, now=lambda: self.now)
        captured = self.capsys.readouterr()
        if code == 2:
            assert captured.err.strip() and "Traceback" not in captured.err
        return code, json.loads(captured.out)

    def calls(self, program: str) -> list[list[str]]:
        return [call[1:] for call in self.all_calls() if call[0] == program]

    def listed(self) -> bool:
        """Whether the last run asked nn-gdocs which docs are in the folder."""
        return any("list-folder" in call for call in self.calls("nn-gdocs"))

    def all_calls(self) -> list[list[str]]:
        """The calls of both programs in order, each with the program's name first."""
        calls = (self.folder / "calls.log").read_bytes().decode().split(END_CALL)[:-1]
        return [call.split(END_ARGUMENT)[:-1] for call in calls]


@pytest.fixture
def command(drive: Drive, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Command:
    """The command, on two docs that each have one finished thread."""
    for number in (1, 2):
        drive.add(thread(f"THREAD_{number}", hours=60, now=datetime.now(UTC), text_gone=False), doc_id=f"DOC_{number}", title=f"Page {number}")
    return Command(drive, tmp_path, capsys)


@pytest.mark.parametrize("arguments", [(), ("--dry-run",)])
def test_the_command_only_lists_unless_told_to_apply(command: Command, arguments: tuple[str, ...]) -> None:
    code, output = command.run(*arguments)
    assert (code, output["output_state"], output["dry_run"], output["changed"]) == (0, "swept", True, False)
    assert (ids(output["candidates"]), output["closed"], command.calls("python")) == (["THREAD_1", "THREAD_2"], [], [])


def test_the_command_limits_docs_and_passes_the_account_on(command: Command) -> None:
    code, output = command.run("--apply", "--doc", "DOC_2", "--account", "claude")
    assert (code, ids(output["closed"])) == (0, ["THREAD_2"])
    assert all(call[:2] == ["--account", "claude"] for call in command.calls("nn-gdocs"))
    (call,) = command.calls("python")
    assert option(call, "--account") == "claude"
    code, output = command.run("--apply", "--max-close", "1")
    assert (code, ids(output["closed"]), ids(output["capped_candidates"])) == (0, ["THREAD_1"], ["THREAD_2"])
    assert not any("--account" in call for program in ("nn-gdocs", "python") for call in command.calls(program))


def test_the_command_closes_a_thread_that_names_an_accepted_suggestion(command: Command) -> None:
    """nn-gdocs shows that a suggestion was accepted only with --include-closed."""
    accepted = thread(last="Done, you accepted suggest.one.", hours=60, now=datetime.now(UTC), text_gone=False)
    command.drive.add(accepted, doc_id="DOC_1", title="Page 1", suggestion_threads=(suggestion("suggest.one", 60),))
    code, output = command.run("--apply", "--doc", "DOC_1")
    assert (code, ids(output["closed"])) == (0, ["THREAD_1"])


def test_a_doc_outside_the_folder_stops_the_command_before_it_does_anything(command: Command) -> None:
    for list_is_kept in (False, True):
        assert command.kept_lists.exists() is list_is_kept
        code, output = command.run("--apply", "--doc", "DOC_1", "--doc", "ELSEWHERE", "--doc", "NOWHERE")
        assert (code, output["output_state"], command.calls("python")) == (1, "not_found", [])
        assert "ELSEWHERE" in " ".join(output["reasons"]) and "NOWHERE" in " ".join(output["reasons"])
        shutil.rmtree(command.kept_lists, ignore_errors=True)
        command.run("--apply", "--doc", "DOC_2")


def test_a_run_on_one_doc_uses_the_kept_list_for_an_hour_and_only_if_it_has_the_doc(command: Command) -> None:
    def run(*arguments: str, after: float = 0) -> tuple[int, bool]:
        """The exit code, and whether the run asked which docs are in the folder."""
        command.now += timedelta(minutes=after)
        return command.run(*arguments)[0], command.listed()

    one = ("--doc", "DOC_1")
    assert run(*one) == run(*one) == (0, True)  # a dry run keeps no list
    assert not command.kept_lists.exists()
    assert run("--apply", *one) == (0, True)
    assert (command.kept_lists / "FOLDER.json").exists()
    assert run("--apply", *one, after=59) == run(*one) == (0, False)
    command.drive.docs["DOC_1"]["title"] = "What is NedsNodes (NN)"  # a title to skip, newer than the list
    assert (run("--apply", *one), command.calls("python")) == ((0, False), [])
    command.drive.docs["DOC_1"]["title"] = "Page 1"
    assert (run("--apply", *one)[1], len(command.calls("python"))) == (False, 1)
    assert run() == run("--apply") == (0, True)  # a run on all docs
    del command.drive.docs["DOC_2"]
    command.drive.add(doc_id="DOC_3", title="Page 3")
    assert run("--apply", *one, "--doc", "DOC_3") == (0, True)  # a doc that is newer than the list
    assert run("--apply", *one, "--doc", "DOC_3", after=59) == (0, False)  # the hour counts from the newer list
    assert run("--apply", "--doc", "DOC_2") == (1, True)  # moved out of the folder before that list was kept
    del command.drive.docs["DOC_3"]
    assert run("--apply", "--doc", "DOC_3", after=61) == (1, True)


def test_no_list_of_docs_is_an_error_and_nothing_is_done(command: Command) -> None:
    code, output = command.run("--apply", "--folder", "EMPTY")
    assert (code, output["output_state"], bool(output["reasons"]), command.calls("python")) == (2, "error", True, [])


@pytest.mark.parametrize("missing", ["manifesto_doc_id", "human_user_ids", "agent_user_ids"])
def test_a_config_without_a_required_field_is_an_error_and_nothing_is_done(command: Command, missing: str) -> None:
    command.config.write_text(json.dumps({name: value for name, value in CONFIG.items() if name != missing}))
    code, output = command.run("--apply")
    assert (code, output["output_state"], command.calls("python")) == (2, "error", [])
    assert missing in " ".join(output["reasons"])


@pytest.mark.parametrize("content", [None, b"{", b"\xff\xfe\x00"])
def test_a_config_that_cannot_be_read_is_an_error(command: Command, content: bytes | None) -> None:
    command.config.write_bytes(content) if content else command.config.unlink()
    code, output = command.run("--apply")
    assert (code, command.calls("python")) == (2, [])
    assert "command.json" in " ".join(output["reasons"])


@pytest.mark.parametrize("place", ["variable", "home", "PATH", "variable is wrong", "nowhere"])
def test_nn_gdocs_and_the_python_beside_it_are_found_in_the_promised_places(
    command: Command, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, place: str
) -> None:
    home, elsewhere = tmp_path / "home", tmp_path / "elsewhere"
    folders = {"home": home / ".local/share/nn-gdocs-venv/bin", "nowhere": tmp_path / "unused"}
    command.folder = folders.get(place, elsewhere)
    command.install(command.folder)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", str(tmp_path if place == "nowhere" else elsewhere))
    monkeypatch.delenv("NN_GDOCS_BIN", raising=False)
    if place.startswith("variable"):
        monkeypatch.setenv("NN_GDOCS_BIN", str(elsewhere / ("gone" if "wrong" in place else "nn-gdocs")))
    code, output = command.run("--apply", named=False)
    if place in ("nowhere", "variable is wrong"):
        assert (code, output["output_state"], command.calls("nn-gdocs")) == (2, "error", [])
    else:
        assert (code, ids(output["closed"]), len(command.calls("python"))) == (0, ["THREAD_1", "THREAD_2"], 2)


def test_output_of_nn_gdocs_that_is_no_json_is_a_failure(command: Command) -> None:
    command.not_json = {"DOC_1"}
    code, output = command.run("--apply")
    assert (code, output["output_state"], ids(output["closed"])) == (2, "error", ["THREAD_2"])
    assert [entry["doc_id"] for entry in output["errors"]] == ["DOC_1"]


def test_which_folder_wins(command: Command, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", "FROM_ENVIRONMENT")
    assert command.run()[0] == 0
    assert command.run("--folder", "FROM_OPTION", folder="FROM_OPTION")[0] == 0
    command.config.write_text(json.dumps({name: value for name, value in CONFIG.items() if name != "folder_id"}))
    assert command.run(folder="FROM_ENVIRONMENT")[0] == 0
    monkeypatch.delenv("NN_GDOCS_DEFAULT_FOLDER")
    assert command.run()[0] == 2


def test_a_failure_in_one_thread_gives_the_full_output_and_exit_2(command: Command) -> None:
    command.drive.add(thread("BROKEN", hours=60, now=datetime.now(UTC)), doc_id="DOC_0", title="Page 0")
    code, output = command.run("--apply")
    assert (code, output["output_state"], output["changed"], ids(output["closed"])) == (2, "error", True, ["THREAD_1", "THREAD_2"])
    assert len(output["errors"]) == 1 and "reasons" not in output


@pytest.mark.parametrize("arguments, code", [(["--help"], 0), (["--dry-run", "--apply"], 2), (["--no-such-option"], 2)])
def test_help_and_a_bad_argument_print_no_json_and_do_nothing(command: Command, arguments: list[str], code: int) -> None:
    with pytest.raises(SystemExit) as stopped:
        command.run(*arguments)
    assert stopped.value.code == code and "output_state" not in command.capsys.readouterr().out
    assert (command.calls("nn-gdocs"), command.calls("python")) == ([], [])


# Threads nobody has answered (4.4)


DELETED = "a deleted post"


def waiting(
    thread_id: str, hours: float = 5, *, now: datetime = NOW, kind: str = "comment", words: str = "Why is this here?", by: tuple[str, ...] = (HUMAN,)
) -> dict[str, Any]:
    """An entry of threads_awaiting_agent. by has the author of each post in the thread, or DELETED, for add_waiting."""
    return {"kind": kind, "id": thread_id, "on": f"text of {thread_id}", "last_message": words, "author": "The User", "time": ago(hours, now), "by": by}


def posts_of(entry: dict[str, Any]) -> list[dict[str, Any]]:
    """The thread's posts. The last one that isn't deleted has the entry's words and time, and a deleted one has no author or words, and a later time."""
    last = max((number for number, user in enumerate(entry["by"]) if user != DELETED), default=-1)
    posts = []
    for number, user in enumerate(entry["by"]):
        if user == DELETED:
            posts.append(post("", "", -1, f"post_{number}", deleted=True))
        elif number == last:
            words = {"content": entry["last_message"]} if entry["last_message"] else {}
            made = post(user, "", 0, f"post_{number}", createTime=entry["time"], updateTime=entry["time"])
            posts.append({**{name: value for name, value in made.items() if name != "content"}, **words})
        else:
            posts.append(post(user, "Earlier words.", 900, f"post_{number}"))
    return posts


def add_waiting(
    drive: Drive, doc_id: str, owner: str, *threads: dict[str, Any], finished: tuple[dict[str, Any], ...] = (), notified: tuple[str, ...] = ()
) -> None:
    """A doc with this owner in its header, with these notified agents, and with these threads that wait for an answer, with their posts."""
    comments, suggestions = list(finished), []
    for entry in threads:
        if not entry["by"]:
            continue
        first, *replies = posts_of(entry)
        posts = {"status": "OPEN", "headPost": first, "replies": replies}
        if entry["kind"] == "comment":
            comments.append({"commentId": entry["id"], "plainTextQuote": entry["on"], "text_gone": False, **posts})
        else:
            suggestions.append({"suggestionId": entry["id"], "summaryText": entry["on"], **posts})
    drive.add(*comments, doc_id=doc_id, title=f"Page {doc_id}", suggestion_threads=tuple(suggestions))
    header = f"Parent: x · {f'Owner: {owner} · ' if owner else ''}Status: #not_user_approved\n\n"
    listed = [{name: value for name, value in entry.items() if name != "by"} for entry in threads]
    drive.docs[doc_id] |= {"text": f"{header}---\n\nOwner: quoted_manager\n", "header_before_first_hr": header, "threads_awaiting_agent": listed}
    drive.docs[doc_id]["notified_agents"] = list(notified)


def thread_ids(entries: list[dict[str, Any]]) -> list[str]:
    return sorted(entry["id"] for entry in entries)


@pytest.mark.parametrize("dry_run", [True, False])
def test_every_mode_lists_the_threads_that_wait_for_an_answer(drive: Drive, dry_run: bool) -> None:
    comment, suggested = waiting("AAAA"), waiting("suggest.b", kind="suggestion")
    add_waiting(drive, "DOC_1", "tools_manager", comment, suggested)
    add_waiting(drive, "DOC_2", "", waiting("CCCC"))
    output = drive.sweep(dry_run=dry_run)
    assert (output["output_state"], output["changed"], output["counts"]["unanswered"], drive.resolved) == ("swept", False, 3, [])
    found = {entry["id"]: entry for entry in output["unanswered"]}
    for expected in (comment, suggested):
        fields = {name: expected[name] for name in ("kind", "id", "on", "last_message")}
        entry = found[expected["id"]]
        assert {**fields, "doc_id": "DOC_1", "doc_title": "Page DOC_1", "owner": "tools_manager"}.items() <= entry.items()
        assert datetime.fromisoformat(entry["time"]) == datetime.fromisoformat(expected["time"])
    assert found["CCCC"]["owner"] == ""


@pytest.mark.parametrize("hours, listed", [(1.9, False), (2, False), (2.01, True), (900, True)])
def test_a_thread_is_listed_after_more_than_2_hours(drive: Drive, hours: float, listed: bool) -> None:
    add_waiting(drive, "DOC", "tools_manager", waiting("AAAA", hours))
    assert thread_ids(drive.sweep()["unanswered"]) == (["AAAA"] if listed else [])


@pytest.mark.parametrize("kind", ["comment", "suggestion"])
@pytest.mark.parametrize(
    "by, listed",
    [((HUMAN,), True), ((HUMAN, CLAUDE, HUMAN), True), ((STRANGER, HUMAN), True), ((STRANGER,), False), ((HUMAN, STRANGER), False), ((), False)],
)
def test_a_thread_is_listed_only_if_its_last_post_is_the_users(drive: Drive, kind: str, by: tuple[str, ...], listed: bool) -> None:
    add_waiting(drive, "DOC", "tools_manager", waiting("AAAA", kind=kind, by=by))
    assert thread_ids(drive.sweep()["unanswered"]) == (["AAAA"] if listed else [])


@pytest.mark.parametrize("kind", ["comment", "suggestion"])
@pytest.mark.parametrize(
    "by, listed",
    [((HUMAN, DELETED), True), ((HUMAN, CLAUDE, HUMAN, DELETED, DELETED), True), ((DELETED, HUMAN), True)]
    + [((HUMAN, CLAUDE, DELETED), False), ((HUMAN, STRANGER, DELETED), False), ((DELETED,), False), ((DELETED, DELETED), False)],
)
def test_a_deleted_post_is_not_the_last_post(drive: Drive, kind: str, by: tuple[str, ...], listed: bool) -> None:
    entry = waiting("AAAA", kind=kind, by=by)
    add_waiting(drive, "DOC", "tools_manager", entry)
    if by[-1] == DELETED:
        drive.docs["DOC"]["threads_awaiting_agent"][0] |= {"last_message": "", "author": "", "time": ago(-1)}
    found = [(found["id"], found["last_message"], datetime.fromisoformat(found["time"])) for found in drive.sweep()["unanswered"]]
    assert found == ([("AAAA", entry["last_message"], datetime.fromisoformat(entry["time"]))] if listed else [])


@pytest.mark.parametrize(
    "owner",
    [
        "[+SUGGESTED_INS:agy][-SUGGESTED_DEL:tools_manager]",
        "[-SUGGESTED_DEL:tools_manager][+SUGGESTED_INS:agy]",
        "[-SUGGESTED_DEL:tools][+SUGGESTED_INS:pinfo]_manager",
        "[+SUGGESTED_INS:pinfo][-SUGGESTED_DEL:tools]_manager",
        "tools_[-SUGGESTED_DEL:manager][+SUGGESTED_INS:tester]",
    ],
)
def test_while_a_new_owner_is_only_suggested_the_present_one_counts(drive: Drive, owner: str) -> None:
    add_waiting(drive, "DOC", owner, waiting("AAAA"))
    assert [entry["owner"] for entry in drive.sweep()["unanswered"]] == ["tools_manager"]


@pytest.mark.parametrize(
    "header",
    [
        "[+SUGGESTED_INS:Parent: [[x_y__AA]] · Owner: agy ·] Owner: tools_manager · Status: #not_user_approved",
        "[+SUGGESTED_INS:Parent: [x](https://example.com/x) · Owner: agy · ]Owner: tools_manager · Status: #not_user_approved",
        "Parent: x · Owner: tools_manager[-SUGGESTED_DEL: · Related: [[y__AA]]][+SUGGESTED_INS: · Related: [z] · Owner: agy] · Status: #not_user_approved",
    ],
)
def test_a_suggestion_with_brackets_in_it_does_not_hide_the_present_owner(drive: Drive, header: str) -> None:
    add_waiting(drive, "DOC", "", waiting("AAAA"))
    drive.docs["DOC"] |= {"text": f"{header}\n\n---\n\nWords.\n", "header_before_first_hr": f"{header}\n\n"}
    assert [entry["owner"] for entry in drive.sweep()["unanswered"]] == ["tools_manager"]


def owners_shown(message: str) -> list[str]:
    """What stands beside each link to DOC in the message."""
    return re.findall(r"\[Page DOC\]\([^)]*\)(.*)", message)


@pytest.mark.parametrize("header", ["tools_manager", ""])
def test_the_owner_that_drive_holds_counts_before_the_header(command: Command, header: str) -> None:
    """In all that names or tells an owner: unanswered threads, questions on gone text, decided suggestions and new comments."""
    decided = suggested("suggest.a", (HUMAN, "ACCEPT", 1), now=command.now)
    set_doc(command, decided, owner=header, waits=(waiting("AAAA", now=command.now),), comments=(asked(command),))
    command.drive.docs["DOC"] |= {"owner": "nn-leader", "owner_from": "drive"}
    output = command.tell()[1]
    entries = [*output["unanswered"], *output["questions_on_gone_text"], *output["decided_suggestions"]]
    assert [entry["owner"] for entry in entries] == ["nn-leader"] * 3
    assert [entry["to"] for entry in output["told"]] == ["agent_systems_manager"] * 2 and command.order() == ["agent_systems_manager"]
    assert ["nn-leader" in shown for shown in owners_shown(command.messages[0])] == [True, True]
    output = command.tell_decisions()[1]
    assert told_to(output) == {name: ["AAAA", "suggest.a"] for name in ("agent_systems_manager", "efficiency_manager")}
    for to, message in zip(command.order(), command.messages, strict=True):
        assert ["nn-leader" in shown for shown in owners_shown(message)] == [True]
        assert ("you own the doc" in message) == (to == "agent_systems_manager")


def test_without_an_owner_in_drive_the_present_one_in_the_header_counts(drive: Drive) -> None:
    add_waiting(drive, "DOC", "[-SUGGESTED_DEL:tools_manager][+SUGGESTED_INS:agy]", waiting("AAAA"))
    drive.docs["DOC"] |= {"owner": "tools_manager", "owner_from": "header"}
    assert [entry["owner"] for entry in drive.sweep()["unanswered"]] == ["tools_manager"]


def test_only_docs_that_were_read_are_listed(drive: Drive) -> None:
    for doc_id in ("MANIFESTO", "BROKEN", "DOC"):
        add_waiting(drive, doc_id, "tools_manager", waiting(f"in_{doc_id}"))
        drive.docs[doc_id]["suggestion_threads"].append(suggested("suggest.a", (HUMAN, "ACCEPT", 1)))
    drive.fails = {"BROKEN"}
    output = drive.sweep()
    assert (output["output_state"], thread_ids(output["unanswered"])) == ("error", ["in_DOC"])
    assert [entry["doc_id"] for entry in output["decided_suggestions"]] == ["DOC"]


def test_each_owner_gets_one_message_about_all_their_threads(command: Command) -> None:
    threads = [waiting(name, now=command.now, words=f"Words in {name}.") for name in ("AAAA", "BBBB", "CCCC", "DDDD", "EEEE", "FFFF", "GGGG")]
    owners = ["tools_manager", "tools-manager", "efficiency_manager", "", "retired_manager", "nn-leader"]
    add_waiting(command.drive, "DOC_1", owners[0], *threads[:2])
    for number, owner in enumerate(owners[1:], start=2):
        add_waiting(command.drive, f"DOC_{number}", owner, threads[number])
    code, output = command.tell()
    assert (code, output["output_state"], output["closed"], output["changed"]) == (0, "swept", [], True)
    expected = {"AAAA": "tools_manager", "BBBB": "tools_manager", "CCCC": "tools_manager"}
    expected |= {"DDDD": "efficiency_manager", "EEEE": "pinfo_manager", "FFFF": "pinfo_manager", "GGGG": "agent_systems_manager"}
    assert {entry["id"]: entry["to"] for entry in output["told"]} == expected
    assert len(command.messages) == 4
    docs = {"AAAA": "DOC_1", "BBBB": "DOC_1", "CCCC": "DOC_2", "DDDD": "DOC_3", "EEEE": "DOC_4", "FFFF": "DOC_5", "GGGG": "DOC_6"}
    for thread_id, agent in expected.items():
        (message,) = [message for message in command.messages if f"--to {agent}" in message]
        link = f"[Page {docs[thread_id]}](https://docs.google.com/document/d/{docs[thread_id]}"
        assert all(part in message for part in (link, f"text of {thread_id}", f"Words in {thread_id}."))
        assert all((other in message) == (expected[other] == agent) for other in expected)
        assert (owners[int(docs[thread_id][-1]) - 1] or "none") in message.partition(f"--to {agent}")[2]
        assert all(words in message for words in ("Done", "Question", "Deferred", "Answered", "leave the thread open", "docs_manager"))
    assert sorted(entry["id"] for entry in command.alerts()) == sorted(expected)
    assert all(entry["told_at"] for entry in command.alerts())


def test_without_the_option_nobody_is_told(command: Command) -> None:
    add_waiting(command.drive, "DOC_1", "tools_manager", waiting("AAAA", now=command.now))
    for arguments in ((), ("--apply",), ("--apply", "--unanswered_state", str(command.unanswered_state))):
        code, output = command.run(*arguments)
        assert (code, thread_ids(output["unanswered"]), output["told"], command.messages) == (0, ["AAAA"], [], [])
    assert not command.unanswered_state.exists()
    assert thread_ids(command.tell()[1]["told"]) == ["AAAA"]


def test_a_thread_is_reported_again_after_20_hours_until_it_is_answered(command: Command) -> None:
    first, second = waiting("AAAA", now=command.now), waiting("BBBB", now=command.now)
    add_waiting(command.drive, "DOC_1", "tools_manager", first)
    assert thread_ids(command.tell()[1]["told"]) == ["AAAA"]
    add_waiting(command.drive, "DOC_1", "tools_manager", {**first, "last_message": "Hello?"}, second)
    code, output = command.tell(after=timedelta(hours=19, minutes=59))
    assert (code, thread_ids(output["unanswered"]), thread_ids(output["told"])) == (0, ["AAAA", "BBBB"], ["BBBB"])
    assert len(command.messages) == 1 and "AAAA" not in command.messages[0]
    assert thread_ids(command.tell(after=timedelta(minutes=2))[1]["told"]) == ["AAAA"]
    add_waiting(command.drive, "DOC_1", "tools_manager", second)
    assert thread_ids(command.tell(after=timedelta(hours=21))[1]["told"]) == ["BBBB"]
    assert len(command.alerts()) == 4


def test_a_run_on_one_doc_does_not_forget_what_was_reported_in_the_others(command: Command) -> None:
    for number, name in ((1, "AAAA"), (2, "BBBB")):
        add_waiting(command.drive, f"DOC_{number}", "tools_manager", waiting(name, now=command.now))
    assert len(command.tell()[1]["told"]) == 2
    assert command.tell("--doc", "DOC_1", after=timedelta(hours=1))[0] == 0
    code, output = command.tell(after=timedelta(hours=1))
    assert (code, len(output["unanswered"]), output["told"], command.messages) == (0, 2, [], [])


@pytest.mark.parametrize("failed, arrived", [("tools_manager", "efficiency_manager"), ("efficiency_manager", "tools_manager")])
def test_a_failed_message_is_tried_again_and_the_other_owner_is_told_once(command: Command, failed: str, arrived: str) -> None:
    for number, owner in ((1, "tools_manager"), (2, "efficiency_manager")):
        add_waiting(command.drive, f"DOC_{number}", owner, waiting(f"for_{owner}", now=command.now))
    command.unreachable = {failed}
    code, output = command.tell()
    assert (code, output["output_state"], output["changed"], thread_ids(output["told"])) == (2, "error", True, [f"for_{arrived}"])
    assert len(command.messages) == 2
    assert failed in json.dumps(output["errors"]) and arrived not in json.dumps(output["errors"])
    assert [set(entry) for entry in output["errors"]] == [{"error"}] and output["counts"]["errors"] == 1
    assert thread_ids(command.alerts()) == [f"for_{arrived}"]
    command.unreachable = set()
    code, output = command.tell(after=timedelta(minutes=5))
    assert (code, thread_ids(output["told"]), len(command.messages)) == (0, [f"for_{failed}"], 1)
    assert f"--to {failed}" in command.messages[0]


def test_the_owners_who_have_waited_longest_are_told_first(command: Command) -> None:
    for number, owner in enumerate(("tools_manager", "pinfo_manager", "efficiency_manager", "nn-leader"), start=1):
        add_waiting(command.drive, f"DOC_{number}", owner, waiting(f"for_{owner}", now=command.now))
    command.arriving = 2
    first, second = ["agent_systems_manager", "efficiency_manager"], ["pinfo_manager", "tools_manager"]
    for expected in (first, second, first, second):
        code, output = command.tell(after=timedelta(days=1))
        assert (code, command.order()[:2], [entry["to"] for entry in output["told"]]) == (2, expected, expected)


# Telling owners about questions on text that is gone (4.5)


def asked(command: Command, thread_id: str = "GONE", words: str = "Question: keep it or cut it", hours: float = 0.1) -> dict[str, Any]:
    """The user's thread on text that is gone, whose last post is claude's question."""
    return thread(thread_id, last=words, hours=hours, now=command.now)


def test_an_owner_is_told_of_a_question_on_gone_text_once_in_30_days(command: Command) -> None:
    add_waiting(command.drive, "DOC_1", "tools_manager", finished=(asked(command),))
    add_waiting(command.drive, "DOC_2", "tools_manager")
    code, output = command.tell()
    assert (code, output["changed"], output["closed"], command.calls("python")) == (0, True, [], [])
    assert [(entry["id"], entry["to"]) for entry in output["told"]] == [("GONE", "tools_manager")]
    (message,) = command.messages
    words = (
        "[Page DOC_1](https://docs.google.com/document/d/DOC_1",
        "GONE",
        "some text",
        "Question: keep it or cut it",
        "Done",
        "question mark",
        "again",
        "in the doc",
    )
    assert all(part in message for part in words), message
    assert thread_ids(command.alerts()) == ["GONE"]
    add_waiting(command.drive, "DOC_1", "tools_manager", finished=(asked(command, words="Question: or move it"),))  # another question in the same thread
    for after in (timedelta(hours=21), timedelta(days=28), timedelta(hours=26, minutes=59)):  # up to a minute before 30 days
        code, output = command.tell(after=after)
        assert (code, thread_ids(output["questions_on_gone_text"]), output["told"], output["changed"], command.messages) == (0, ["GONE"], [], False, [])
    code, output = command.tell(after=timedelta(minutes=2))
    assert (code, thread_ids(output["told"]), len(command.messages)) == (0, ["GONE"], 1)


def test_an_owner_with_both_kinds_of_threads_gets_one_message(command: Command) -> None:
    add_waiting(command.drive, "DOC_1", "tools_manager", waiting("AAAA", now=command.now), finished=(asked(command),))
    add_waiting(command.drive, "DOC_2", "tools_manager", finished=(asked(command, "GONE_2", "Cut it?"),))
    code, output = command.tell()
    assert (code, thread_ids(output["unanswered"]), thread_ids(output["questions_on_gone_text"])) == (0, ["AAAA"], ["GONE", "GONE_2"])
    assert thread_ids(output["told"]) == ["AAAA", "GONE", "GONE_2"]
    (message,) = command.messages
    assert all(part in message for part in ("AAAA", "Why is this here?", "leave the thread open", "GONE", "Question: keep it or cut it", "GONE_2", "Cut it?"))
    output = command.tell(after=timedelta(hours=21))[1]
    assert thread_ids(output["told"]) == ["AAAA"] and "GONE" not in command.messages[0]


def test_a_question_on_gone_text_is_told_also_while_a_suggestion_for_the_thread_is_pending(command: Command) -> None:
    pending = {"answered_by": {"suggestion_ids": ["suggest.pending"], "state": "pending"}}
    agents = asked(command, "AGENTS", "Cut it?") | {"headPost": post(AGY, "I cut this.", 100, "head", command.now)}
    agents["replies"].insert(0, post(HUMAN, "Say it shorter.", 80, "r1", command.now))
    add_waiting(command.drive, "DOC_1", "tools_manager", finished=(asked(command) | pending, agents | pending))
    command.drive.docs["DOC_1"]["suggestion_threads"].append(suggestion("suggest.pending", None, "OPEN"))
    code, output = command.tell()
    assert (code, thread_ids(output["questions_on_gone_text"])) == (0, ["AGENTS", "GONE"]) and not {"AGENTS", "GONE"} & {*ids(output["closed"])}
    (message,) = command.messages
    assert thread_ids(output["told"]) == ["AGENTS", "GONE"] and "Question: keep it or cut it" in message and "Cut it?" in message


A_MINUTE, AN_HOUR, A_DAY = timedelta(minutes=1), timedelta(hours=1), timedelta(days=1)
TURNS = {  # for each run: the time since the run before, who has the last word, how many hours ago they wrote it, and whether the owner is told
    "unanswered first": [
        (timedelta(0), HUMAN, 3, True),
        (5 * A_MINUTE, CLAUDE, 0.05, True),
        (19 * AN_HOUR, HUMAN, 3, False),
        (AN_HOUR, HUMAN, 4, True),  # 20 hours and 5 minutes after the first report
        (A_DAY, CLAUDE, 0.1, False),
        (28 * A_DAY + 4 * AN_HOUR - A_MINUTE, CLAUDE, 0.1, False),  # a minute before the 30 days are over
        (2 * A_MINUTE, CLAUDE, 0.1, True),
    ],
    "question first": [
        (timedelta(0), CLAUDE, 0.1, True),
        (2 * AN_HOUR, HUMAN, 1.9, False),
        (15 * A_MINUTE, HUMAN, 2.1, True),
        (AN_HOUR, CLAUDE, 0.1, False),
        (30 * A_DAY - 3 * AN_HOUR - 16 * A_MINUTE, CLAUDE, 0.1, False),  # a minute before the 30 days are over
        (2 * A_MINUTE, CLAUDE, 0.1, True),
    ],
}


@pytest.mark.parametrize("turns", TURNS.values(), ids=TURNS.keys())
def test_reports_of_a_thread_as_unanswered_and_as_a_question_do_not_delay_each_other(command: Command, turns: list[tuple[timedelta, str, float, bool]]) -> None:
    add_waiting(command.drive, "DOC_2", "tools_manager")
    for number, (after, last, hours, told) in enumerate(turns):
        now = command.now + after
        words = "Question: keep it" if last == CLAUDE else "Keep it, please."
        if last == CLAUDE:
            add_waiting(command.drive, "DOC_1", "tools_manager", finished=(thread("GONE", last=words, hours=hours, now=now),))
        else:
            add_waiting(command.drive, "DOC_1", "tools_manager", waiting("GONE", hours, now=now, words=words, by=(HUMAN, CLAUDE, HUMAN)))
            command.drive.docs["DOC_1"]["comments"][0]["text_gone"] = True
        code, output = command.tell(after=after)
        assert (code, thread_ids(output["told"]), output["changed"]) == (0, ["GONE"] if told else [], told), f"run {number}"
        assert [words in message for message in command.messages] == ([True] if told else []), f"run {number}"


@pytest.mark.parametrize("owner, to", [("", "pinfo_manager"), ("retired_manager", "pinfo_manager"), ("nn-leader", "agent_systems_manager")])
def test_a_question_on_gone_text_goes_to_the_same_agent_as_an_unanswered_thread(command: Command, owner: str, to: str) -> None:
    add_waiting(command.drive, "DOC_1", owner, finished=(asked(command),))
    assert [entry["to"] for entry in command.tell()[1]["told"]] == command.order() == [to]


def test_a_question_on_gone_text_is_told_again_only_if_the_message_failed(command: Command) -> None:
    add_waiting(command.drive, "DOC_1", "tools_manager", finished=(asked(command),))
    command.unreachable = {"tools_manager"}
    code, output = command.tell()
    assert (code, output["told"], command.alerts()) == (2, [], []) and "tools_manager" in json.dumps(output["errors"])
    command.unreachable = set()
    for expected in (["GONE"], []):
        code, output = command.tell(after=timedelta(minutes=5))
        assert (code, thread_ids(output["told"])) == (0, expected)


def test_a_question_on_gone_text_is_told_only_with_apply_and_tell_owners(command: Command, tmp_path: Path) -> None:
    add_waiting(command.drive, "DOC_1", "tools_manager", finished=(asked(command),))
    add_waiting(command.drive, "DOC_2", "tools_manager")
    code, output = command.run("--apply")
    assert (code, thread_ids(output["questions_on_gone_text"]), output["told"], command.messages) == (0, ["GONE"], [], [])
    before = files_in(tmp_path)
    code, output = command.tell(mode=())
    assert (code, [(entry["id"], entry["to"]) for entry in output["told"]], output["changed"]) == (0, [("GONE", "tools_manager")], True)
    assert (command.messages, files_in(tmp_path)) == ([], before)
    assert thread_ids(command.tell()[1]["told"]) == ["GONE"]
    output = command.tell(mode=(), after=timedelta(days=1))[1]
    assert (output["told"], output["changed"]) == ([], False)


def files_in(folder: Path) -> dict[str, bytes]:
    """Every file but those that the fake programs use."""
    return {str(path): path.read_bytes() for path in folder.rglob("*") if path.is_file() and path.parent.name != "programs"}


@pytest.mark.parametrize("mode", [(), ("--dry-run",)])
def test_without_apply_it_shows_whom_it_would_tell_and_the_real_run_tells_them(command: Command, tmp_path: Path, mode: tuple[str, ...]) -> None:
    for number, owner in enumerate(("tools_manager", "efficiency_manager", "nn-leader"), start=1):
        add_waiting(command.drive, f"DOC_{number}", owner, waiting(f"for_{owner}", now=command.now))
    for after in (timedelta(0), timedelta(days=1)):
        before = files_in(tmp_path)
        code, planned = command.tell(after=after, mode=mode)
        assert (code, planned["changed"], len(planned["told"]), command.messages, files_in(tmp_path)) == (0, True, 3, [], before)
        code, output = command.tell()
        assert [(entry["id"], entry["to"]) for entry in planned["told"]] == [(entry["id"], entry["to"]) for entry in output["told"]]
        assert (code, command.order()) == (0, [entry["to"] for entry in planned["told"]])


def test_without_apply_a_thread_reported_less_than_20_hours_ago_is_left_out(command: Command) -> None:
    add_waiting(command.drive, "DOC_1", "tools_manager", waiting("AAAA", now=command.now))
    command.tell()
    code, output = command.tell(after=timedelta(hours=19), mode=())
    assert (code, thread_ids(output["unanswered"]), output["told"], output["changed"]) == (0, ["AAAA"], [], False)
    add_waiting(command.drive, "DOC_2", "efficiency_manager", waiting("BBBB", now=command.now))
    output = command.tell(mode=())[1]
    assert (thread_ids(output["told"]), output["changed"]) == (["BBBB"], True)


@pytest.mark.parametrize("reported", [False, True])
def test_of_owners_who_have_waited_equally_long_the_one_with_the_oldest_thread_is_first(command: Command, reported: bool) -> None:
    hours = {"efficiency_manager": 5, "pinfo_manager": 90, "tools_manager": 50, "nn-leader": 5}
    for number, (owner, age) in enumerate(hours.items(), start=1):
        add_waiting(command.drive, f"DOC_{number}", owner, waiting(f"for_{owner}", age, now=command.now))
    if reported:
        command.tell()
    command.tell(after=timedelta(days=1))
    assert command.order() == ["pinfo_manager", "tools_manager", "agent_systems_manager", "efficiency_manager"]


def test_an_owner_with_a_thread_that_was_never_reported_comes_first(command: Command) -> None:
    add_waiting(command.drive, "DOC_1", "tools_manager", waiting("AAAA", now=command.now))
    add_waiting(command.drive, "DOC_2", "efficiency_manager", waiting("BBBB", now=command.now))
    command.tell()
    assert command.order() == ["efficiency_manager", "tools_manager"]
    add_waiting(command.drive, "DOC_1", "tools_manager", waiting("AAAA", now=command.now), waiting("CCCC", now=command.now))
    command.tell(after=timedelta(days=1))
    assert command.order() == ["tools_manager", "efficiency_manager"]


def test_the_time_of_a_report_is_kept_for_30_days(command: Command) -> None:
    old, other = waiting("AAAA", now=command.now), waiting("BBBB", now=command.now)
    add_waiting(command.drive, "DOC_1", "tools_manager", old)
    add_waiting(command.drive, "DOC_2", "efficiency_manager")
    command.tell()
    add_waiting(command.drive, "DOC_2", "efficiency_manager", other)
    command.tell("--doc", "DOC_2", after=timedelta(days=1))
    assert command.order() == ["efficiency_manager"]
    command.unreachable = {"tools_manager"}
    command.tell(after=timedelta(days=28))
    assert command.order() == ["tools_manager", "efficiency_manager"]
    assert "AAAA" in command.unanswered_state.read_text()
    add_waiting(command.drive, "DOC_1", "tools_manager")
    command.tell(after=timedelta(days=2))
    assert "AAAA" not in command.unanswered_state.read_text() and "BBBB" in command.unanswered_state.read_text()


def test_a_suggested_edit_without_words_is_shown_as_one(command: Command) -> None:
    add_waiting(command.drive, "DOC_1", "tools_manager", waiting("suggest.a", now=command.now, kind="suggestion", words=""))
    add_waiting(command.drive, "DOC_2", "efficiency_manager", waiting("BBBB", now=command.now, words=""))
    assert command.tell()[0] == 0
    of_comment, of_suggestion = command.messages
    assert "suggested edit" in of_suggestion and "suggested edit" not in of_comment


@pytest.mark.parametrize("finished", [True, False])
def test_when_no_message_arrives_only_a_resolved_thread_makes_changed_true(command: Command, finished: bool) -> None:
    old = thread("OLD", hours=60, now=command.now, text_gone=False)
    add_waiting(command.drive, "DOC_1", "tools_manager", waiting("AAAA", now=command.now), finished=(old,) if finished else ())
    add_waiting(command.drive, "DOC_2", "tools_manager")
    command.unreachable = {"tools_manager"}
    code, output = command.tell()
    assert (code, output["told"], output["changed"], ids(output["closed"])) == (2, [], finished, ["OLD"] if finished else [])


@pytest.mark.parametrize("mode", [("--apply",), ()])
@pytest.mark.parametrize("bad, content", [("agents_config", None), ("agents_config", b"{"), ("unanswered_state", b"{")])
def test_a_bad_file_ends_the_run_and_nobody_is_told(command: Command, bad: str, content: bytes | None, mode: tuple[str, ...]) -> None:
    finished = thread("OLD", hours=60, now=command.now, text_gone=False)
    add_waiting(command.drive, "DOC_1", "tools_manager", waiting("AAAA", now=command.now), finished=(finished,))
    path = getattr(command, bad)
    path.write_bytes(content) if content is not None else path.unlink()
    code, output = command.tell("--doc", "DOC_1", mode=mode)
    assert (code, output["output_state"], bool(output["reasons"]), command.messages) == (2, "error", True, [])
    assert ids(output["closed"]) == (["OLD"] if mode else []) and "unanswered" not in output
    assert (output["decisions_told"], output["changed"]) == ([], bool(mode))


def test_a_state_file_that_cannot_be_written_ends_the_run(command: Command, tmp_path: Path) -> None:
    add_waiting(command.drive, "DOC_1", "tools_manager", waiting("AAAA", now=command.now))
    (tmp_path / "a file").touch()
    command.unanswered_state = tmp_path / "a file" / "told.json"
    code, output = command.tell()
    assert (code, output["output_state"], bool(output["reasons"]), "closed" in output) == (2, "error", True, True)


def test_only_this_account_can_read_the_files_with_the_users_words(command: Command) -> None:
    add_waiting(command.drive, "DOC_1", "tools_manager", waiting("AAAA", now=command.now))
    mask = os.umask(0o022)
    try:
        assert command.tell()[0] == 0
    finally:
        os.umask(mask)
    for path in (command.unanswered_state, command.unanswered_state.with_suffix(".alerts.jsonl")):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_telling_owners_uses_the_promised_default_paths(command: Command) -> None:
    home = Path.home()
    assert "nn-tests-" in str(home), "conftest.py gives the tests an empty home folder"
    config, state = home / ".config/nn-agents/nn-agents.json", home / ".local/state/nn-agents/comment_thread_sweep"
    config.parent.mkdir(parents=True, exist_ok=True)
    add_waiting(command.drive, "DOC_1", "tools_manager", waiting("AAAA", now=command.now))
    try:
        config.write_text(command.agents_config.read_text())
        code, output = command.run("--apply", "--tell_owners")
        assert (code, [entry["to"] for entry in output["told"]]) == (0, ["tools_manager"])
        assert (state / "unanswered_told.json").exists() and (state / "unanswered_told.alerts.jsonl").exists()
    finally:
        config.unlink()
        shutil.rmtree(state, ignore_errors=True)


# Suggestions the user has decided (4.6)


def suggested(suggestion_id: str, *replies: tuple[str, str, float], by: str = CLAUDE, now: datetime = NOW, **more: Any) -> dict[str, Any]:
    """An agent's suggestion. Each reply has its author, its suggestionAction and how many hours ago it was written. The last decision gives the status."""
    states = [{"ACCEPT": "ACCEPTED", "REJECT": "REJECTED"}[action] for _, action, _ in replies if action in ("ACCEPT", "REJECT")]
    posts = [post(user, "", hours, f"reply_{number}", now, suggestionAction=action) for number, (user, action, hours) in enumerate(replies)]
    base = {"suggestionId": suggestion_id, "status": states[-1] if states else "OPEN", "summaryText": f"Summary of {suggestion_id}"}
    return {**base, "headPost": post(by, "", 900, "head", now), "replies": posts, **more}


def add_suggested(drive: Drive, doc_id: str, owner: str, *threads: dict[str, Any], pending: tuple[tuple[str, ...], ...] = ()) -> None:
    """A doc with these suggestion threads. pending has the IDs of each suggestion that is still in the text."""
    add_waiting(drive, doc_id, owner)
    in_text = [{"ids": list(ids), "type": "insertion", "text": "new words", "start": number} for number, ids in enumerate(pending)]
    drive.docs[doc_id] |= {"suggestion_threads": list(threads), "suggestions": in_text}


def decision_ids(entries: list[dict[str, Any]]) -> list[tuple[str, list[str]]]:
    return sorted((entry["doc_id"], [decision["id"] for decision in entry["decisions"]]) for entry in entries)


@pytest.mark.parametrize("dry_run", [True, False])
def test_every_mode_lists_what_the_user_decided_in_each_doc(drive: Drive, dry_run: bool) -> None:
    without_summary = suggested("suggest.none", (HUMAN, "ACCEPT", 2))
    del without_summary["summaryText"]
    decided = [
        suggested("suggest.new", (HUMAN, "REJECT", 1), summaryText="The user&#39;s &lt;R&amp;D&gt; &quot;rule&quot;"),
        suggested("suggest.old", (HUMAN, "ACCEPT", 30)),
        without_summary,
    ]
    add_suggested(drive, "DOC_1", "tools_manager", *decided)
    add_suggested(drive, "DOC_2", "", suggested("suggest.other", (HUMAN, "ACCEPT", 3)))
    add_suggested(drive, "DOC_3", "tools_manager", suggested("suggest.open"), pending=(("suggest.open",),))
    output = drive.sweep(dry_run=dry_run)
    assert (output["output_state"], output["changed"], output["decisions_told"], output["counts"]["decided_suggestions"]) == ("swept", False, [], 4)
    first, second = sorted(output["decided_suggestions"], key=lambda entry: entry["doc_id"])
    assert {"doc_id": "DOC_1", "doc_title": "Page DOC_1", "owner": "tools_manager", "still_open": 0}.items() <= first.items()
    assert {"doc_id": "DOC_2", "doc_title": "Page DOC_2", "owner": "", "still_open": 0}.items() <= second.items()
    expected = [
        ("suggest.old", "accepted", "Summary of suggest.old", 30),
        ("suggest.none", "accepted", "", 2),
        ("suggest.new", "rejected", 'The user\'s <R&D> "rule"', 1),
    ]
    assert [(entry["id"], entry["decision"], entry["summary"]) for entry in first["decisions"]] == [row[:3] for row in expected]
    assert [datetime.fromisoformat(entry["time"]) for entry in first["decisions"]] == [NOW - timedelta(hours=row[3]) for row in expected]


@pytest.mark.parametrize(
    "entry, decision",
    [
        (suggested("suggest.a", (HUMAN, "ACCEPT", 47.9)), "accepted"),
        (suggested("suggest.a", (HUMAN, "ACCEPT", 48)), None),
        (suggested("suggest.a", (HUMAN, "REJECT", 1), by=AGY), "rejected"),
        (suggested("suggest.a", (HUMAN, "ACCEPT", 1), by=HUMAN), None),
        (suggested("suggest.a", (HUMAN, "ACCEPT", 1), by=STRANGER), None),
        (suggested("suggest.a", (CLAUDE, "ACCEPT", 1)), None),
        (suggested("suggest.a", (AGY, "REJECT", 1)), None),
        (suggested("suggest.a", (STRANGER, "ACCEPT", 1)), None),
        (suggested("suggest.a", (CLAUDE, "ACCEPT", 5), (HUMAN, "REJECT", 3)), "rejected"),
        (suggested("suggest.a", (HUMAN, "ACCEPT", 5), (CLAUDE, "REJECT", 3)), None),
        (suggested("suggest.a", (HUMAN, "REJECT", 60), (HUMAN, "ACCEPT", 3)), "accepted"),
        (suggested("suggest.a", (HUMAN, "ACCEPT", 5), (CLAUDE, "ANOTHER", 3)), "accepted"),
        (suggested("suggest.a", (HUMAN, "ACCEPT", 60), (HUMAN, "ANOTHER", 3)), None),
        (suggested("suggest.a", (HUMAN, "ACCEPT", 3), status="OPEN"), None),
        (suggested("suggest.a", (HUMAN, "ANOTHER", 3)), None),
    ],
)
def test_which_suggestions_count_as_decided_by_the_user(drive: Drive, entry: dict[str, Any], decision: str | None) -> None:
    add_suggested(drive, "DOC", "tools_manager", entry, suggested("suggest.control", (HUMAN, "ACCEPT", 4)))
    output = drive.sweep()
    found = {found["id"]: found["decision"] for doc in output["decided_suggestions"] for found in doc["decisions"]}
    assert found == {"suggest.control": "accepted", **({"suggest.a": decision} if decision else {})}
    assert output["counts"]["decided_suggestions"] == len(found)


def test_only_agents_open_suggestions_that_are_still_in_the_text_count_as_still_open(drive: Drive) -> None:
    decided = suggested("suggest.done", (HUMAN, "ACCEPT", 1))
    waiting_ones = [suggested("suggest.a"), suggested("suggest.b", (HUMAN, "ANOTHER", 1), by=AGY)]
    others = [suggested("suggest.gone"), suggested("suggest.the_users", by=HUMAN), suggested("suggest.strangers", by=STRANGER)]
    pending = (("suggest.a",), ("suggest.a",), ("suggest.x", "suggest.b"), ("suggest.the_users",), ("suggest.strangers",), ("suggest.done",))
    add_suggested(drive, "DOC", "tools_manager", decided, *waiting_ones, *others, pending=pending)
    assert [entry["still_open"] for entry in drive.sweep()["decided_suggestions"]] == [2]


def under(heading: str, message: str) -> str:
    """The part of the message from this heading to the other one, or to the end."""
    other = {"Accepted:": "Rejected:", "Rejected:": "Accepted:"}[heading]
    return message.partition(heading)[2].partition(other)[0]


def test_each_doc_gets_one_message_about_its_decisions(command: Command) -> None:
    owners = {"tools_manager": "tools_manager", "tools-manager": "tools_manager", "": "pinfo_manager"}
    owners |= {"retired_manager": "pinfo_manager", "nn-leader": "agent_systems_manager"}
    open_ones = [f"suggest.open_{number}" for number in range(137)]
    for number, owner in enumerate(owners, start=1):
        yes, no = (
            suggested(f"suggest.yes_{number}", (HUMAN, "ACCEPT", 2), now=command.now),
            suggested(f"suggest.no_{number}", (HUMAN, "REJECT", 1), now=command.now),
        )
        still_open = [suggested(name, now=command.now) for name in open_ones]
        add_suggested(command.drive, f"DOC_{number}", owner, yes, no, *still_open, pending=tuple((name,) for name in open_ones))
    code, output = command.tell_decisions()
    assert (code, output["output_state"], output["changed"], output["told"], len(command.messages)) == (0, "swept", True, [], 5)
    assert {entry["doc_id"]: entry["to"] for entry in output["decisions_told"]} == {f"DOC_{number}": to for number, to in enumerate(owners.values(), start=1)}
    listed = {entry["doc_id"]: entry for entry in output["decided_suggestions"]}
    for entry in output["decisions_told"]:
        assert listed[entry["doc_id"]].items() <= entry.items()
    for number, (owner, to) in enumerate(owners.items(), start=1):
        (message,) = [message for message in command.messages if f"[Page DOC_{number}](https://docs.google.com/document/d/DOC_{number}" in message]
        assert f"--to {to} " in message and (owner or "none") in message.partition(f"--to {to} ")[2]
        assert "137" in message and "tell that agent" in message
        assert ("pass it on" in message, "meant for nn-leader" in message) == (owner == "nn-leader",) * 2
        assert "go on with whatever waited" in message and "you own the doc" in message and WHY_NOT_THE_OWNER not in message
        assert not has_advice(message)  # the user wrote nothing
        for heading, name, other in (("Accepted:", "yes", "no"), ("Rejected:", "no", "yes")):
            part = under(heading, message)
            assert f"suggest.{name}_{number}" in part and f"Summary of suggest.{name}_{number}" in part and f"suggest.{other}_" not in part
        assert not any(f"suggest.yes_{other}" in message for other in range(1, 6) if other != number)


@pytest.mark.parametrize("action, heading, other", [("ACCEPT", "Accepted:", "Rejected:"), ("REJECT", "Rejected:", "Accepted:")])
def test_a_message_has_only_the_headings_it_needs_and_readable_summaries(command: Command, action: str, heading: str, other: str) -> None:
    summaries = {"suggest.a": "The user&#39;s R&amp;D rule", "suggest.b": ""}
    decided = [suggested(name, (HUMAN, action, 1), now=command.now, summaryText=summary) for name, summary in summaries.items()]
    add_suggested(command.drive, "DOC_1", "tools_manager", *decided)
    assert command.tell_decisions()[0] == 0
    (message,) = command.messages
    part = under(heading, message)
    assert other not in message and "suggest.a" in part and "suggest.b" in part
    assert "The user's R&D rule" in part and part.count("(no summary)") == 1


def test_a_decision_is_reported_once_and_a_later_one_on_the_same_suggestion_again(command: Command) -> None:
    start = command.now
    add_suggested(command.drive, "DOC_2", "tools_manager")

    def decide(**decisions: list[tuple[str, float]]) -> None:
        """The user's decisions on each suggestion, each with the hours from the start of the test."""
        threads = [suggested(f"suggest.{name}", *((HUMAN, action, -hours) for action, hours in made), now=start) for name, made in decisions.items()]
        add_suggested(command.drive, "DOC_1", "tools_manager", *threads)

    def run(after: float, expected: list[str], **options: Any) -> None:
        code, output = command.tell_decisions(after=timedelta(hours=after), **options)
        assert (code, decision_ids(output["decisions_told"]), output["changed"]) == (0, [("DOC_1", expected)] if expected else [], bool(expected))
        sent = [name for name in ("suggest.a", "suggest.b") if any(name in message for message in command.messages)]
        assert sent == ([] if "mode" in options else expected)

    decide(a=[("ACCEPT", -1)])
    run(0, ["suggest.a"])
    run(1, [])
    decide(a=[("ACCEPT", -1)], b=[("REJECT", 1.5)])
    run(1, ["suggest.b"], mode=())
    run(0, ["suggest.b"])
    decide(a=[("ACCEPT", -1), ("REJECT", 2.5)], b=[("REJECT", 1.5)])
    run(1, ["suggest.a"])
    decide(a=[("ACCEPT", -1), ("REJECT", 2.5)], b=[("REJECT", 1.5), ("REJECT", 3.5)])  # the same decision, at another time
    run(1, ["suggest.b"])
    run(1, [])
    assert command.messages == []


def test_an_older_decision_is_not_reported_after_a_newer_one(command: Command) -> None:
    """A run can read a doc before the user decides again, and report after another run has reported the new decision."""
    early, late = (HUMAN, "ACCEPT", 2), (HUMAN, "REJECT", 1)
    before, after = suggested("suggest.a", early, now=command.now), suggested("suggest.a", early, late, now=command.now)
    add_suggested(command.drive, "DOC_1", "tools_manager", after)
    add_suggested(command.drive, "DOC_2", "tools_manager")
    assert decision_ids(command.tell_decisions()[1]["decisions_told"]) == [("DOC_1", ["suggest.a"])]
    for shown in (before, after):  # the second run would report the new decision again if the first had replaced it in the state file
        add_suggested(command.drive, "DOC_1", "tools_manager", shown)
        for mode in ((), ("--apply",)):
            code, output = command.tell_decisions(mode=mode)
            assert (code, output["decisions_told"], output["changed"], command.messages) == (0, [], False, [])


def test_times_with_and_without_fractions_of_a_second_are_compared_as_times(command: Command) -> None:
    second = (command.now - AN_HOUR).strftime("%Y-%m-%dT%H:%M:%S")

    def decided(name: str, action: str, time: str) -> dict[str, Any]:
        entry = suggested(name, (HUMAN, action, 1), now=command.now)
        entry["replies"][0]["createTime"] = time
        return entry

    first = decided("suggest.first", "ACCEPT", f"{second}Z")
    add_suggested(command.drive, "DOC_1", "tools_manager", decided("suggest.second", "ACCEPT", f"{second}.500Z"), first)
    assert decision_ids(command.tell_decisions()[1]["decisions_told"]) == [("DOC_1", ["suggest.first", "suggest.second"])]
    add_suggested(command.drive, "DOC_1", "tools_manager", decided("suggest.first", "REJECT", f"{second}.500Z"))
    assert decision_ids(command.tell_decisions()[1]["decisions_told"]) == [("DOC_1", ["suggest.first"])]


def test_a_run_on_one_doc_does_not_forget_the_decisions_told_in_the_others(command: Command) -> None:
    for number in (1, 2):
        add_suggested(command.drive, f"DOC_{number}", "tools_manager", suggested(f"suggest.{number}", (HUMAN, "ACCEPT", 1), now=command.now))
    assert len(command.tell_decisions()[1]["decisions_told"]) == 2
    assert command.tell_decisions("--doc", "DOC_1", after=AN_HOUR)[0] == 0
    code, output = command.tell_decisions(after=AN_HOUR)
    assert (code, len(output["decided_suggestions"]), output["decisions_told"], command.messages) == (0, 2, [], [])


def test_a_decision_that_was_told_is_kept_for_2_days(command: Command) -> None:
    add_suggested(command.drive, "DOC_1", "tools_manager", suggested("suggest.a", (HUMAN, "ACCEPT", 0.1), now=command.now))
    add_suggested(command.drive, "DOC_2", "tools_manager")
    command.tell_decisions()
    later = command.now + timedelta(hours=47)
    add_suggested(command.drive, "DOC_2", "tools_manager", suggested("suggest.b", (HUMAN, "ACCEPT", 0.1), now=later))
    assert decision_ids(command.tell_decisions(after=timedelta(hours=47))[1]["decisions_told"]) == [("DOC_2", ["suggest.b"])]
    assert "suggest.a" in command.decisions_state.read_text()
    later += timedelta(hours=2)
    add_suggested(command.drive, "DOC_2", "tools_manager", suggested("suggest.c", (HUMAN, "ACCEPT", 0.1), now=later))
    command.tell_decisions(after=timedelta(hours=2))
    state = command.decisions_state.read_text()
    assert "suggest.a" not in state and "suggest.c" in state


@pytest.mark.parametrize("failed, arrived", [(1, 2), (2, 1)])
def test_decisions_whose_message_failed_are_tried_again_and_the_other_doc_is_told_once(command: Command, failed: int, arrived: int) -> None:
    owners = {1: "tools_manager", 2: "efficiency_manager"}
    for number, owner in owners.items():
        add_suggested(command.drive, f"DOC_{number}", owner, suggested(f"suggest.{number}", (HUMAN, "ACCEPT", 1), now=command.now))
    command.unreachable = {owners[failed]}
    code, output = command.tell_decisions()
    assert (code, output["output_state"], output["changed"], len(command.messages)) == (2, "error", True, 2)
    assert decision_ids(output["decisions_told"]) == [(f"DOC_{arrived}", [f"suggest.{arrived}"])]
    (error,) = output["errors"]
    assert set(error) == {"error"} and owners[failed] in error["error"] and f"DOC_{failed}" in error["error"]
    command.unreachable = set()
    code, output = command.tell_decisions(after=5 * A_MINUTE)
    assert (code, decision_ids(output["decisions_told"]), command.order()) == (0, [(f"DOC_{failed}", [f"suggest.{failed}"])], [owners[failed]])


def test_when_no_message_about_decisions_arrives_nothing_changed(command: Command) -> None:
    add_suggested(command.drive, "DOC_1", "tools_manager", suggested("suggest.a", (HUMAN, "ACCEPT", 1), now=command.now))
    add_suggested(command.drive, "DOC_2", "tools_manager")
    command.unreachable = {"tools_manager"}
    code, output = command.tell_decisions()
    assert (code, output["decisions_told"], output["changed"], len(output["errors"])) == (2, [], False, 1)


def test_telling_decisions_and_telling_owners_work_without_each_other(command: Command) -> None:
    add_waiting(command.drive, "DOC_1", "tools_manager", waiting("AAAA", 60, now=command.now))  # too old to be told with the decisions
    command.drive.docs["DOC_1"]["suggestion_threads"].append(suggested("suggest.a", (HUMAN, "ACCEPT", 1), now=command.now))
    add_waiting(command.drive, "DOC_2", "tools_manager")
    code, output = command.run_telling()
    assert (code, decision_ids(output["decided_suggestions"]), output["decisions_told"], command.messages) == (0, [("DOC_1", ["suggest.a"])], [], [])
    code, output = command.tell_decisions()
    assert (code, output["told"], decision_ids(output["decisions_told"])) == (0, [], [("DOC_1", ["suggest.a"])])
    assert ["AAAA" in message for message in command.messages] == [False] and not command.unanswered_state.exists()
    command.decisions_state.unlink()
    code, output = command.tell()
    assert (code, thread_ids(output["told"]), output["decisions_told"]) == (0, ["AAAA"], [])
    assert ["suggest.a" in message for message in command.messages] == [False] and not command.decisions_state.exists()
    command.unanswered_state.unlink()
    code, output = command.run_telling("--tell_owners", "--tell_decisions")
    assert (code, thread_ids(output["told"]), decision_ids(output["decisions_told"])) == (0, ["AAAA"], [("DOC_1", ["suggest.a"])])
    assert sorted(("AAAA" in message, "suggest.a" in message) for message in command.messages) == [(False, True), (True, False)]


@pytest.mark.parametrize("mode", [(), ("--dry-run",)])
def test_without_apply_it_shows_the_decisions_it_would_tell_and_writes_no_file(command: Command, tmp_path: Path, mode: tuple[str, ...]) -> None:
    for number, owner in ((1, "tools_manager"), (2, "nn-leader")):
        add_suggested(command.drive, f"DOC_{number}", owner, suggested(f"suggest.{number}", (HUMAN, "ACCEPT", 1), now=command.now))
    before = files_in(tmp_path)
    code, planned = command.tell_decisions(mode=mode)
    assert (code, planned["changed"], len(planned["decisions_told"]), command.messages, files_in(tmp_path)) == (0, True, 2, [], before)
    assert command.tell_decisions()[1]["decisions_told"] == planned["decisions_told"]
    before = files_in(tmp_path)
    code, planned = command.tell_decisions(mode=mode)
    assert (code, planned["changed"], planned["decisions_told"], files_in(tmp_path)) == (0, False, [], before)


@pytest.mark.parametrize("mode", [("--apply",), ()])
@pytest.mark.parametrize("bad, content", [("agents_config", None), ("agents_config", b"{"), ("decisions_state", b"{")])
def test_a_bad_file_ends_the_run_and_no_decision_is_told(command: Command, bad: str, content: bytes | None, mode: tuple[str, ...]) -> None:
    add_suggested(command.drive, "DOC_1", "tools_manager", suggested("suggest.a", (HUMAN, "ACCEPT", 1), now=command.now))
    command.drive.docs["DOC_1"]["comments"].append(thread("OLD", hours=60, now=command.now, text_gone=False))
    path = getattr(command, bad)
    path.write_bytes(content) if content is not None else path.unlink()
    code, output = command.tell_decisions("--doc", "DOC_1", mode=mode)
    assert (code, output["output_state"], bool(output["reasons"]), command.messages) == (2, "error", True, [])
    assert ids(output["closed"]) == (["OLD"] if mode else [])
    assert (output["decisions_told"], output["changed"]) == ([], bool(mode))


@pytest.mark.parametrize("mode", [("--apply",), ()])
def test_a_damaged_decisions_state_ends_the_run_though_there_is_nothing_to_tell(command: Command, mode: tuple[str, ...]) -> None:
    command.decisions_state.write_text("{")
    code, output = command.tell_decisions(mode=mode)
    assert (code, output["output_state"], bool(output["reasons"]), command.messages) == (2, "error", True, [])


def test_a_run_that_stops_after_telling_decisions_still_lists_them(command: Command) -> None:
    add_waiting(command.drive, "DOC_1", "tools_manager", waiting("AAAA", now=command.now))
    command.drive.docs["DOC_1"]["suggestion_threads"].append(suggested("suggest.a", (HUMAN, "ACCEPT", 1), now=command.now))
    command.unanswered_state.write_text("{")
    code, output = command.run_telling("--tell_owners", "--tell_decisions", "--doc", "DOC_1")
    assert (code, output["output_state"], bool(output["reasons"]), output["closed"], output["changed"]) == (2, "error", True, [], True)
    assert [(entry["to"], decision_ids([entry])) for entry in output["decisions_told"]] == [("tools_manager", [("DOC_1", ["suggest.a"])])]
    assert ["suggest.a" in message for message in command.messages] == [True]


def test_a_decisions_state_whose_name_ends_in_lock_keeps_its_content(command: Command) -> None:
    command.decisions_state = command.decisions_state.with_name("history.lock")
    add_suggested(command.drive, "DOC_1", "tools_manager", suggested("suggest.a", (HUMAN, "ACCEPT", 1), now=command.now))
    assert len(command.tell_decisions()[1]["decisions_told"]) == 1
    code, output = command.tell_decisions()
    assert (code, output["decisions_told"], "suggest.a" in command.decisions_state.read_text()) == (0, [], True)


def test_a_decisions_state_that_cannot_be_written_ends_the_run(command: Command, tmp_path: Path) -> None:
    add_suggested(command.drive, "DOC_1", "tools_manager", suggested("suggest.a", (HUMAN, "ACCEPT", 1), now=command.now))
    (tmp_path / "a file").touch()
    command.decisions_state = tmp_path / "a file" / "decisions.json"
    code, output = command.tell_decisions()
    assert (code, output["output_state"], bool(output["reasons"]), command.messages) == (2, "error", True, [])


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write to a read-only folder")
def test_nobody_is_told_of_a_decision_that_cannot_be_saved(command: Command, tmp_path: Path) -> None:
    """The first run makes the state file and its lock, so that only saving the second decision fails."""
    folder = tmp_path / "read_only"
    folder.mkdir()
    command.decisions_state = folder / "decisions.json"
    set_doc(command, accepted(command))
    assert command.tell_decisions()[0] == 0
    set_doc(command, suggested("suggest.b", (HUMAN, "ACCEPT", 1), now=command.now))
    before = command.decisions_state.read_text()
    command.decisions_state.chmod(0o400)
    folder.chmod(0o500)
    try:
        code, output = command.tell_decisions(after=A_MINUTE)
    finally:
        folder.chmod(0o700)
    assert (code, output["output_state"], bool(output["reasons"]), command.messages, output["decisions_told"]) == (2, "error", True, [], [])
    assert command.decisions_state.read_text() == before
    command.decisions_state.chmod(0o600)
    assert set(told_to(command.tell_decisions(after=A_MINUTE)[1])) == {"tools_manager", "efficiency_manager"}


def test_a_decision_is_in_the_state_before_anyone_is_told(command: Command) -> None:
    set_doc(command, accepted(command))
    seen = []
    command.during_message = lambda: seen.append("suggest.a" in command.decisions_state.read_text())
    assert command.tell_decisions()[0] == 0
    assert seen and all(seen)


def test_telling_decisions_uses_the_promised_default_path(command: Command) -> None:
    home = Path.home()
    assert "nn-tests-" in str(home), "conftest.py gives the tests an empty home folder"
    state = home / ".local/state/nn-agents/comment_thread_sweep"
    add_suggested(command.drive, "DOC_1", "tools_manager", suggested("suggest.a", (HUMAN, "ACCEPT", 1), now=command.now))
    try:
        code, output = command.run("--apply", "--tell_decisions", "--agents_config", str(command.agents_config))
        assert (code, decision_ids(output["decisions_told"])) == (0, [("DOC_1", ["suggest.a"])])
        assert "suggest.a" in (state / "decisions_told.json").read_text()
    finally:
        shutil.rmtree(state, ignore_errors=True)


# The agents that hear about the user's edits (4.7)


def set_doc(
    command: Command,
    *decided: dict[str, Any],
    owner: str = "tools_manager",
    notified: tuple[str, ...] = ("efficiency_manager",),
    waits: tuple[dict[str, Any], ...] = (),
    comments: tuple[dict[str, Any], ...] = (),
    pending: tuple[str, ...] = (),
) -> None:
    """Makes DOC the only doc: decided has suggestion threads, waits the user's posts without an answer, and pending the suggestions still in the text."""
    command.drive.docs.clear()
    add_waiting(command.drive, "DOC", owner, *waits, finished=comments, notified=notified)
    doc = command.drive.docs["DOC"]
    doc["suggestion_threads"] += decided
    doc["suggestions"] = [{"ids": [name], "type": "insertion", "text": "new words", "start": number} for number, name in enumerate(pending)]


def accepted(command: Command, name: str = "suggest.a", hours: float = 1) -> dict[str, Any]:
    return suggested(name, (HUMAN, "ACCEPT", hours), now=command.now)


def told_to(output: dict[str, Any]) -> dict[str, list[str]]:
    """The IDs of the decisions and comments that each agent was told of, by one entry for each agent."""
    entries = {entry["to"]: sorted(part["id"] for name in ("decisions", "new_comments") for part in entry[name]) for entry in output["decisions_told"]}
    assert len(entries) == len(output["decisions_told"])
    return entries


def removals(command: Command) -> int:
    """How often the last run called for the entry's removal. Each call must name the revision of the last read of the doc before it."""
    calls, number, revision = command.calls("nn-gdocs"), 0, ""
    for position, call in enumerate(command.all_calls()):
        if "read" in call:
            revision = f"revision_{position + 1}"
        elif "notified_agents_change" in call:
            number += 1
            assert call[1:] == ["notified_agents_change", "DOC", "--remove_all", "--if_revision_id", revision]
    assert number == sum("notified_agents_change" in call for call in calls)
    return number


WHY_NOT_THE_OWNER = "the agents to tell about this doc include"
ADVICE = " ".join((Path(__file__).parents[1] / "user_edits_message__prompt.md").read_text(encoding="utf-8").split())


def has_advice(message: str) -> bool:
    """Whether the message says who answers the user's words and how."""
    assert ADVICE
    return ADVICE in " ".join(message.split())


REMOVED = [{"doc_id": "DOC", "doc_title": "Page DOC", "notified_agents": ["efficiency_manager"]}]


@pytest.mark.parametrize(
    "owner, notified, recipients",
    [
        ("tools_manager", ("efficiency_manager", "pinfo_manager"), {"tools_manager", "efficiency_manager", "pinfo_manager"}),
        ("tools_manager", ("tools_manager", "efficiency_manager"), {"tools_manager", "efficiency_manager"}),
        ("", ("pinfo_manager",), {"pinfo_manager"}),
        ("nn-leader", ("agent_systems_manager",), {"agent_systems_manager"}),
        ("agent_systems_manager", ("nn-leader",), {"agent_systems_manager"}),
        ("agent_systems_manager", ("pinfo_manager",), {"agent_systems_manager", "pinfo_manager"}),
        ("tools_manager", ("agent_systems_manager",), {"tools_manager", "agent_systems_manager"}),
        ("tools_manager", ("nn-leader", "agent_systems_manager"), {"tools_manager", "agent_systems_manager"}),
        ("tools_manager", ("retired_manager",), {"tools_manager"}),
        ("tools_manager", ("efficiency-manager", "efficiency_manager", "tools-manager"), {"tools_manager", "efficiency_manager"}),
    ],
)
def test_the_owner_and_each_agent_in_the_entry_get_one_message(command: Command, owner: str, notified: tuple[str, ...], recipients: set[str]) -> None:
    set_doc(command, accepted(command), owner=owner, notified=notified, waits=(waiting("AAAA", 0.1, now=command.now),))
    code, output = command.tell_decisions()
    assert (code, output["changed"], output["errors"]) == (0, True, [])
    assert told_to(output) == {name: ["AAAA", "suggest.a"] for name in recipients}
    assert sorted(command.order()) == sorted(recipients)
    owners = {"nn-leader": "agent_systems_manager", "": "pinfo_manager"}
    for to, message in zip(command.order(), command.messages, strict=True):
        owns = to == owners.get(owner, owner)
        assert ("you own the doc" in message, WHY_NOT_THE_OWNER in message, "go on with whatever waited" in message) == (owns, not owns, True)
        for_leader = to == "agent_systems_manager" and "nn-leader" in (owner, *notified)
        assert ("pass it on" in message, "meant for nn-leader" in message, "tell that agent" in message) == (for_leader, for_leader, owns)
    assert [entry["notified_agents"] for entry in output["entries_removed"]] == [list(notified)] and removals(command) == 1


# What a read has when Drive didn't say which agents to tell. The second has no such field at all.
NO_ANSWER_ON_WHO_IS_NOTIFIED: list[dict[str, Any]] = [{"notified_agents": None, "drive_values_error": "Drive did not answer"}, {}]


def without_notified_agents(command: Command, instead: dict[str, Any]) -> dict[str, Any]:
    """DOC as nn-gdocs then reads it."""
    return {name: value for name, value in command.drive.docs["DOC"].items() if name != "notified_agents"} | instead


@pytest.mark.parametrize("instead", NO_ANSWER_ON_WHO_IS_NOTIFIED, ids=["null", "missing"])
def test_a_doc_whose_notified_agents_are_unknown_counts_as_not_read(command: Command, instead: dict[str, Any]) -> None:
    def docs() -> None:
        finished = [thread(name, hours=60, now=command.now) for name in ("IN_DOC", "IN_DOC_2")]
        set_doc(command, accepted(command), waits=(waiting("AAAA", 5, now=command.now),), comments=(finished[0],))
        add_waiting(command.drive, "DOC_2", "pinfo_manager", finished=(finished[1],))
        command.drive.docs["DOC_2"]["suggestion_threads"].append(accepted(command, "suggest.b"))

    docs()
    command.drive.docs["DOC"] = without_notified_agents(command, instead)
    code, output = command.tell_decisions("--tell_owners")
    assert (code, output["output_state"], removals(command)) == (2, "error", 0)
    (error,) = output["errors"]
    assert (error["doc_id"], error["doc_title"]) == ("DOC", "Page DOC") and error["error"]
    assert instead.get("drive_values_error", "") in error["error"]
    assert (ids(output["closed"]), command.order(), told_to(output)) == (["IN_DOC_2"], ["pinfo_manager"], {"pinfo_manager": ["suggest.b"]})
    docs()
    code, output = command.tell_decisions(after=A_MINUTE)
    assert (code, output["errors"], told_to(output)) == (0, [], {name: ["AAAA", "suggest.a"] for name in ("tools_manager", "efficiency_manager")})


@pytest.mark.parametrize("dry_run", [True, False])
@pytest.mark.parametrize("instead", NO_ANSWER_ON_WHO_IS_NOTIFIED, ids=["null", "missing"])
def test_without_telling_decisions_too_such_a_doc_counts_as_not_read(command: Command, instead: dict[str, Any], dry_run: bool) -> None:
    set_doc(command, suggested("suggest.a", (HUMAN, "ACCEPT", 1)), waits=(waiting("AAAA"),), comments=(thread(hours=60),))
    command.drive.docs["DOC"] = without_notified_agents(command, instead)
    output = command.drive.sweep(dry_run=dry_run)
    assert (output["output_state"], [error["doc_id"] for error in output["errors"]]) == ("error", ["DOC"])
    assert (output["closed"], output["unanswered"], output["decided_suggestions"], command.drive.resolved) == ([], [], [], [])


def test_a_message_has_the_decisions_and_the_comments_and_names_the_others(command: Command) -> None:
    waits = (
        waiting("AAAA", 0.1, now=command.now, words="Why cut this?"),
        waiting("suggest.b", 3, now=command.now, kind="suggestion", words="Say it shorter.", by=(CLAUDE, HUMAN)),
    )
    set_doc(command, accepted(command), notified=("efficiency_manager", "pinfo_manager"), waits=waits)
    code, output = command.tell_decisions()
    names = {"tools_manager", "efficiency_manager", "pinfo_manager"}
    assert (code, len(command.messages), set(told_to(output))) == (0, 3, names)
    for message in command.messages:
        text = message.partition("--to ")[2].partition(" ")[2]
        assert "Page DOC" in text and "Summary of suggest.a" in text
        assert ("tell that agent" in text) is (option(message.split(), "--to") == "tools_manager")
        for part in ("AAAA", "text of AAAA", "Why cut this?", "suggest.b", "text of suggest.b", "Say it shorter."):
            assert part in text
        assert has_advice(text)
        assert all(name in text for name in names - {option(message.split(), "--to")})
    (listed,) = output["decided_suggestions"]
    assert output["counts"]["new_comments"] == 2
    for entry in (listed, *output["decisions_told"]):
        shown = sorted(entry["new_comments"], key=lambda comment: comment["id"])
        for comment, wait in zip(shown, waits, strict=True):
            assert {name: comment[name] for name in ("kind", "id", "on", "last_message")} == {name: wait[name] for name in ("kind", "id", "on", "last_message")}
            assert datetime.fromisoformat(comment["time"]) == datetime.fromisoformat(wait["time"])


@pytest.mark.parametrize("notified, others", [(("nn-leader",), ["agent_systems_manager"]), ((), [])])
def test_a_message_with_only_comments_has_only_the_parts_for_comments(command: Command, notified: tuple[str, ...], others: list[str]) -> None:
    set_doc(command, notified=notified, waits=(waiting("AAAA", 0.1, now=command.now),))
    assert command.tell_decisions()[0] == 0
    assert sorted(command.order()) == [*others, "tools_manager"]
    for to, message in zip(command.order(), command.messages, strict=True):
        assert "[Page DOC](https://docs.google.com/document/d/DOC" in message and "tools_manager" in message and "Why is this here?" in message
        assert has_advice(message)
        assert not any(part in message for part in ("Accepted:", "Rejected:", "(no summary)", "go on with whatever waited"))
        assert ("tell that agent" in message) is (to == "tools_manager")
        assert ("you own the doc" in message, WHY_NOT_THE_OWNER in message) == (to == "tools_manager", to != "tools_manager")
        assert ("pass it on" in message, "meant for nn-leader" in message) == (to == "agent_systems_manager",) * 2


@pytest.mark.parametrize("kind", ["comment", "suggestion"])
def test_a_message_has_all_that_the_user_wrote_since_the_last_answer(command: Command, kind: str) -> None:
    """A deleted post between the user's posts is no answer."""
    words = ["Cut  this.\nIt is\n\ntoo  long.", "And  this\ntoo."]
    set_doc(command, waits=(waiting("AAAA", 1, now=command.now, kind=kind, words=words[1], by=(HUMAN, CLAUDE, HUMAN, DELETED, HUMAN)),))
    doc = command.drive.docs["DOC"]
    (entry,) = doc["comments"] or doc["suggestion_threads"]
    entry["headPost"]["content"] = "Answered long ago."
    entry["replies"][1]["content"] = words[0]
    code, output = command.tell_decisions()
    assert (code, len(command.messages), output["counts"]["new_comments"]) == (0, 2, 1)
    for listed in (*output["decided_suggestions"], *output["decisions_told"]):
        assert [(comment["messages"], comment["last_message"]) for comment in listed["new_comments"]] == [(words, words[1])]
    for message in command.messages:
        lines = iter(message.splitlines())
        assert all(any(part in line for line in lines) for part in "\n".join(words).split("\n")), (
            "each line of the user's stands on a line of its own, in order"
        )
        assert "Answered long ago." not in message


@pytest.mark.parametrize("action", ["ACCEPT", "REJECT"])
def test_a_decision_comes_with_what_the_user_wrote_on_that_suggestion(command: Command, action: str) -> None:
    words = ["Cut  this.\nIt is too  long.", "And  this\ntoo.", "Written after the decision."]
    posts = [(HUMAN, "Answered long ago."), (CLAUDE, "The answer."), (HUMAN, words[0]), (HUMAN, words[1]), (HUMAN, ""), (HUMAN, words[2])]
    replies = [post(user, content, 3 - number / 10, f"reply_{number}", command.now) for number, (user, content) in enumerate(posts)]
    replies[4]["suggestionAction"] = action
    status = {"ACCEPT": "ACCEPTED", "REJECT": "REJECTED"}[action]
    with_words = suggested("suggest.a", now=command.now, status=status, replies=replies)
    without = [suggested(name, (HUMAN, action, hours), now=command.now) for name, hours in (("suggest.b", 2), ("suggest.c", 1))]
    set_doc(command, with_words, *without)
    code, output = command.tell_decisions()
    assert (code, len(command.messages), output["counts"]["new_comments"]) == (0, 2, 0)
    for listed in (*output["decided_suggestions"], *output["decisions_told"]):
        assert [(decision["id"], decision["messages"]) for decision in listed["decisions"]] == [("suggest.a", words), ("suggest.b", []), ("suggest.c", [])]
    for message in command.messages:
        assert "Answered long ago." not in message and "The answer." not in message
        assert has_advice(message)
        lines = [line for line in message.splitlines() if line.strip()]
        a, b, c = (next(number for number, line in enumerate(lines) if name in line) for name in ("suggest.a", "suggest.b", "suggest.c"))
        between = iter(lines[a + 1 : b])
        assert all(any(part in line for line in between) for part in "\n".join(words).split("\n"))
        assert c == b + 1  # nothing stands under a decision without words


def decided_with_posts(now: datetime, decided: float, *posts: tuple[str, float]) -> dict[str, Any]:
    """A suggestion that the user accepted so many hours ago, and posts with words on it, each with its author and how many hours ago it was written."""
    replies = [post(HUMAN, "", decided, "decision", now, suggestionAction="ACCEPT")]
    replies += [post(user, f"Words of {hours}.", hours, f"post_{hours}", now) for user, hours in posts]
    return suggested("suggest.a", now=now, status="ACCEPTED", replies=sorted(replies, key=lambda reply: reply["createTime"]))


@pytest.mark.parametrize(
    "decided, posts, time, words",
    [
        (3, [(HUMAN, 5)], 3, ["Words of 5."]),
        (3, [(HUMAN, 5), (HUMAN, 1)], 1, ["Words of 5.", "Words of 1."]),
        (3, [(HUMAN, 2), (HUMAN, 1)], 1, ["Words of 2.", "Words of 1."]),
        (3, [(HUMAN, 2), (CLAUDE, 1)], 3, []),
        (60, [(HUMAN, 47.9)], 47.9, ["Words of 47.9."]),
        (60, [(HUMAN, 48)], None, []),
        (60, [(HUMAN, 2), (CLAUDE, 1)], None, []),
    ],
)
def test_the_users_last_words_after_a_decision_give_its_time(
    command: Command, decided: float, posts: list[tuple[str, float]], time: float | None, words: list[str]
) -> None:
    set_doc(command, decided_with_posts(command.now, decided, *posts))
    code, output = command.tell_decisions()
    found = [(datetime.fromisoformat(entry["time"]), entry["messages"]) for doc in output["decided_suggestions"] for entry in doc["decisions"]]
    assert (code, found) == (0, [] if time is None else [(command.now - timedelta(hours=time), words)])
    assert told_to(output) == ({} if time is None else {"tools_manager": ["suggest.a"], "efficiency_manager": ["suggest.a"]})


def test_words_after_a_decision_that_was_told_are_told_once(command: Command) -> None:
    both = {"tools_manager": ["suggest.a"], "efficiency_manager": ["suggest.a"]}
    start = command.now

    def run(after: timedelta, *posts: tuple[str, float]) -> dict[str, list[str]]:
        """Who is told when the suggestion, accepted an hour before the start, has these posts. An open suggestion keeps the entry in the header."""
        set_doc(command, decided_with_posts(start, 1, *posts), suggested("suggest.open"))
        code, output = command.tell_decisions(after=after)
        assert code == 0
        return told_to(output)

    assert run(timedelta(0)) == both
    assert run(AN_HOUR, (HUMAN, -0.5)) == both
    assert ["Words of -0.5." in message for message in command.messages] == [True, True]
    assert run(A_MINUTE, (HUMAN, -0.5)) == {}
    assert run(AN_HOUR, (HUMAN, -0.5), (CLAUDE, -1.5)) == {}
    assert run(AN_HOUR, (HUMAN, -0.5), (CLAUDE, -1.5), (HUMAN, -2.5)) == both
    assert ["Words of -2.5." in message and "Words of -0.5." not in message for message in command.messages] == [True, True]
    assert run(AN_HOUR, (HUMAN, -0.5), (CLAUDE, -1.5), (HUMAN, -2.5)) == {}


@pytest.mark.parametrize("hours, reopened_by, told", [(2, HUMAN, True), (47.9, HUMAN, True), (48, HUMAN, False), (2, STRANGER, False)])
def test_reopening_a_thread_without_words_does_not_hide_the_users_words(command: Command, hours: float, reopened_by: str, told: bool) -> None:
    """The age that counts is that of the words."""
    set_doc(command, waits=(waiting("AAAA", 0.1, now=command.now, words="", by=(HUMAN, reopened_by, reopened_by)),))
    (entry,) = command.drive.docs["DOC"]["comments"]
    entry["headPost"] = post(HUMAN, "Cut this.", hours, "post_0", command.now)
    entry["replies"][0] |= {"createTime": ago(0.2, command.now), "updateTime": ago(0.2, command.now), "commentAction": "RESOLVE"}
    entry["replies"][0].pop("content", None)
    entry["replies"][1]["commentAction"] = "REOPEN"
    code, output = command.tell_decisions()
    assert (code, output["counts"]["new_comments"]) == (0, int(told))
    assert told_to(output) == ({"tools_manager": ["AAAA"], "efficiency_manager": ["AAAA"]} if told else {})
    assert all(comment["messages"] == ["Cut this."] for listed in output["decisions_told"] for comment in listed["new_comments"])
    assert ["Cut this." in message for message in command.messages] == ([True, True] if told else [])
    assert told_to(command.tell_decisions(after=A_MINUTE)[1]) == {}


@pytest.mark.parametrize("dry_run", [True, False])
def test_new_comments_are_listed_in_every_mode(drive: Drive, dry_run: bool) -> None:
    add_waiting(drive, "DOC", "tools_manager", waiting("AAAA", 1), notified=("efficiency_manager",))
    output = drive.sweep(dry_run=dry_run)
    assert [[comment["id"] for comment in entry["new_comments"]] for entry in output["decided_suggestions"]] == [["AAAA"]]
    assert (output["counts"]["new_comments"], output["decisions_told"], output["changed"]) == (1, [], False)


@pytest.mark.parametrize(
    "hours, options, told",
    [
        (0.01, {}, True),
        (47.9, {}, True),
        (48, {}, False),
        (1, {"by": (CLAUDE, HUMAN)}, True),
        (1, {"by": (HUMAN, CLAUDE)}, False),
        (1, {"by": (HUMAN, STRANGER)}, False),
        (1, {"by": (HUMAN, DELETED)}, True),
        (1, {"words": ""}, False),
        (1, {"kind": "suggestion", "words": ""}, False),
        (1, {"kind": "suggestion", "by": (CLAUDE, HUMAN)}, True),
    ],
)
def test_which_posts_count_as_new_comments(command: Command, hours: float, options: dict[str, Any], told: bool) -> None:
    set_doc(command, waits=(waiting("AAAA", hours, now=command.now, **options),))
    code, output = command.tell_decisions()
    assert (code, output["counts"]["new_comments"], output["counts"]["decided_suggestions"]) == (0, int(told), 0)
    listed = [(entry["doc_id"], entry["decisions"], [comment["id"] for comment in entry["new_comments"]]) for entry in output["decided_suggestions"]]
    assert listed == ([("DOC", [], ["AAAA"])] if told else [])
    assert told_to(output) == ({"tools_manager": ["AAAA"], "efficiency_manager": ["AAAA"]} if told else {})


def test_a_comment_is_told_once_and_a_later_post_in_its_thread_again(command: Command) -> None:
    both = ("tools_manager", "efficiency_manager")
    first = waiting("AAAA", 1, now=command.now)
    set_doc(command, suggested("suggest.open"), waits=(first,))
    assert told_to(command.tell_decisions()[1]) == {name: ["AAAA"] for name in both}
    assert told_to(command.tell_decisions(after=AN_HOUR)[1]) == {} and command.messages == []
    set_doc(command, suggested("suggest.open"), waits=(waiting("AAAA", 0.5, now=command.now, by=(HUMAN, HUMAN)),))
    assert told_to(command.tell_decisions()[1]) == {name: ["AAAA"] for name in both}
    assert told_to(command.tell_decisions()[1]) == {}


def test_a_comment_told_as_new_is_still_reported_as_unanswered(command: Command) -> None:
    set_doc(command, waits=(waiting("AAAA", 1, now=command.now),))
    for after, unanswered, new in ((timedelta(0), [], True), (2 * AN_HOUR, ["AAAA"], False), (19 * AN_HOUR, [], False), (2 * AN_HOUR, ["AAAA"], False)):
        code, output = command.run_telling("--tell_owners", "--tell_decisions", after=after)
        assert (code, thread_ids(output["told"])) == (0, unanswered)
        assert told_to(output) == ({"tools_manager": ["AAAA"], "efficiency_manager": ["AAAA"]} if new else {})
        assert sorted(command.order()) == sorted([*(["tools_manager"] if unanswered else []), *told_to(output)])


@pytest.mark.parametrize("missed, reached", [("tools_manager", "efficiency_manager"), ("efficiency_manager", "tools_manager")])
def test_only_the_agent_that_was_not_reached_is_told_again(command: Command, missed: str, reached: str) -> None:
    set_doc(command, accepted(command), waits=(waiting("AAAA", now=command.now),))
    command.unreachable = {missed}
    code, output = command.tell_decisions()
    assert (code, output["changed"], told_to(output)) == (2, True, {reached: ["AAAA", "suggest.a"]})
    (error,) = output["errors"]
    assert missed in error["error"] and "DOC" in error["error"]
    (arrived,) = [message for to, message in zip(command.order(), command.messages, strict=True) if to == reached]
    assert missed in arrived
    assert (output["entries_removed"], removals(command)) == ([], 0)
    code, output = command.tell_decisions(after=AN_HOUR)
    assert (code, told_to(output), command.order(), output["entries_removed"]) == (2, {}, [missed], [])
    command.unreachable = set()
    code, output = command.tell_decisions(after=AN_HOUR)
    assert (code, told_to(output), command.order()) == (0, {missed: ["AAAA", "suggest.a"]}, [missed])
    assert (output["entries_removed"], removals(command)) == (REMOVED, 1)


@pytest.mark.parametrize("owner_reached", [True, False])
def test_an_agent_that_joins_the_entry_later_is_told_only_of_what_is_new(command: Command, owner_reached: bool) -> None:
    first = accepted(command)
    set_doc(command, first, notified=())
    command.unreachable = set() if owner_reached else {"tools_manager"}
    command.tell_decisions()
    command.unreachable = set()
    set_doc(command, first)
    assert told_to(command.tell_decisions(after=AN_HOUR)[1]) == ({} if owner_reached else {"tools_manager": ["suggest.a"]})
    set_doc(command, first, accepted(command, "suggest.b", 0.1))
    assert told_to(command.tell_decisions()[1]) == {"tools_manager": ["suggest.b"], "efficiency_manager": ["suggest.b"]}


def test_a_run_without_apply_does_not_settle_who_is_told(command: Command) -> None:
    set_doc(command, accepted(command), notified=())
    assert told_to(command.tell_decisions(mode=())[1]) == {"tools_manager": ["suggest.a"]}
    set_doc(command, accepted(command))
    code, planned = command.tell_decisions(mode=())
    assert (code, planned["changed"], planned["entries_removed"], removals(command), command.messages) == (0, True, REMOVED, 0, [])
    code, output = command.tell_decisions()
    assert (code, planned["decisions_told"]) == (0, output["decisions_told"])
    assert set(told_to(output)) == {"tools_manager", "efficiency_manager"}


def test_a_decision_of_2_days_ago_no_longer_waits_for_an_agent_that_was_never_reached(command: Command) -> None:
    old = accepted(command)
    set_doc(command, old)
    command.unreachable = {"efficiency_manager"}
    assert command.tell_decisions()[0] == 2
    code, output = command.tell_decisions(after=timedelta(hours=47))
    assert (code, told_to(output), command.messages, output["entries_removed"]) == (0, {}, [], [])
    command.unreachable = set()
    set_doc(command, old, accepted(command, "suggest.b"))
    code, output = command.tell_decisions()
    assert (code, told_to(output)) == (0, {"tools_manager": ["suggest.b"], "efficiency_manager": ["suggest.b"]})
    assert output["entries_removed"] == REMOVED


def test_what_an_old_state_file_lists_was_told_to_everyone(command: Command) -> None:
    known = accepted(command, hours=2)
    set_doc(command, known)
    command.decisions_state.write_text(json.dumps({"suggest.a": known["replies"][0]["createTime"]}))
    code, output = command.tell_decisions()
    assert (code, told_to(output), command.messages, output["entries_removed"], output["changed"]) == (0, {}, [], REMOVED, True)
    later = suggested("suggest.a", (HUMAN, "ACCEPT", 3), (HUMAN, "REJECT", 0.1), now=command.now + AN_HOUR)
    set_doc(command, later)
    assert told_to(command.tell_decisions(after=AN_HOUR)[1]) == {"tools_manager": ["suggest.a"], "efficiency_manager": ["suggest.a"]}


def asking(words: str = "Question: keep it", by: str = CLAUDE, **more: Any) -> dict[str, Any]:
    return {"commentId": "ASKS", "status": "OPEN", "plainTextQuote": "x", "text_gone": False, "headPost": post(by, words, 200, "head"), "replies": [], **more}


OPEN_OR_NOT: dict[str, tuple[dict[str, Any], bool]] = {
    "an agent's suggestion": ({"decided": suggested("suggest.open", by=AGY), "pending": ("suggest.open",)}, True),
    "an agent's suggestion that is not in the text": ({"decided": suggested("suggest.open")}, True),
    "the user's own suggestion": ({"decided": suggested("suggest.open", by=HUMAN), "pending": ("suggest.open",)}, False),
    "an agent's comment that starts with Question": ({"comment": asking()}, True),
    "an agent's comment with a question mark": ({"comment": asking("Keep it? I would.")}, True),
    "an agent's reply that asks": ({"comment": asking("Fix it.", HUMAN, replies=[post(CLAUDE, "Which one?", 100, "last")])}, True),
    "an agent's question before a deleted reply": ({"comment": asking(replies=[post("", "", 100, "last", deleted=True)])}, True),
    "an agent's question on the user's suggestion": (
        {"decided": {**suggested("suggest.open", by=HUMAN), "replies": [post(CLAUDE, "Which one?", 100, "last")]}, "pending": ("suggest.open",)},
        True,
    ),
    "an agent's comment that asks nothing": ({"comment": asking("I cut this.")}, False),
    "a resolved question": ({"comment": asking(status="RESOLVED")}, False),
    "a stranger's question": ({"comment": asking(by=STRANGER)}, False),
    "a question that the user answered long ago": ({"comment": asking(replies=[post(HUMAN, "Keep it.", 100, "last")])}, False),
}


def with_open(command: Command, name: str, *decided: dict[str, Any]) -> None:
    """DOC with one of the cases of OPEN_OR_NOT, and these decided suggestions."""
    case = OPEN_OR_NOT[name][0]
    suggestions = [case["decided"]] if "decided" in case else []
    comments = (case["comment"],) if "comment" in case else ()
    set_doc(command, *decided, *suggestions, comments=comments, pending=case.get("pending", ()))


@pytest.mark.parametrize("name", OPEN_OR_NOT)
def test_the_entry_is_removed_only_when_nothing_by_an_agent_is_open(command: Command, name: str) -> None:
    decided, kept = accepted(command), OPEN_OR_NOT[name][1]
    with_open(command, name, decided)
    assert command.tell_decisions(mode=())[1]["entries_removed"] == ([] if kept else REMOVED)
    code, output = command.tell_decisions()
    assert (code, len(told_to(output)), output["entries_removed"], removals(command)) == (0, 2, [] if kept else REMOVED, int(not kept))
    if kept:  # it is removed as soon as nothing is open, though everybody was told long before
        set_doc(command, decided)
        code, planned = command.tell_decisions(mode=())
        assert (code, planned["decisions_told"], planned["entries_removed"], planned["changed"], removals(command)) == (0, [], REMOVED, True, 0)
        code, output = command.tell_decisions(after=AN_HOUR)
        assert (code, told_to(output), output["entries_removed"], output["changed"]) == (0, {}, REMOVED, True)


def test_the_entry_stays_without_a_decision_or_an_entry_or_the_option(command: Command) -> None:
    set_doc(command)
    code, output = command.tell_decisions()
    assert (code, output["entries_removed"], output["changed"], removals(command)) == (0, [], False, 0)
    set_doc(command, accepted(command))
    assert command.run_telling()[0] == 0 and removals(command) == 0
    assert command.tell()[0] == 0 and removals(command) == 0
    set_doc(command, accepted(command), notified=())
    code, output = command.tell_decisions()
    assert (code, output["entries_removed"], removals(command)) == (0, [], 0)


@pytest.mark.parametrize("change", ["an agent asks", "the user decides", "the user writes"])
def test_a_doc_that_changes_after_the_message_keeps_its_entry(command: Command, change: str) -> None:
    first, second = accepted(command), accepted(command, "suggest.b", 0)
    changed: dict[str, dict[str, Any]] = {
        "an agent asks": {"comments": (asking(),)},
        "the user decides": {},
        "the user writes": {"waits": (waiting("AAAA", 0, now=command.now),)},
    }
    decided = [first, second] if change == "the user decides" else [first]
    set_doc(command, first)
    command.during_message = lambda: set_doc(command, *decided, **changed[change])
    code, output = command.tell_decisions()
    assert (code, set(told_to(output)), output["entries_removed"], removals(command)) == (0, {"tools_manager", "efficiency_manager"}, [], 0)
    if change != "an agent asks":
        new = "suggest.b" if change == "the user decides" else "AAAA"
        code, output = command.tell_decisions(after=A_MINUTE)
        assert (code, told_to(output)) == (0, {"tools_manager": [new], "efficiency_manager": [new]})
        assert output["entries_removed"] == REMOVED


@pytest.mark.parametrize("change_exit, code", [(1, 0), (2, 2)])
def test_a_removal_that_fails_is_tried_again(command: Command, change_exit: int, code: int) -> None:
    set_doc(command, accepted(command))
    command.change_exit = change_exit
    for told in (2, 0):
        done, output = command.tell_decisions(after=A_MINUTE)
        assert (done, len(told_to(output)), output["entries_removed"], len(output["errors"])) == (code, told, [], int(code == 2))
        assert (removals(command), output["changed"]) == (1, bool(told))
        not_removed = [(entry["doc_id"], entry["doc_title"], bool(entry["why"])) for entry in output["entries_not_removed"]]
        assert not_removed == ([("DOC", "Page DOC", True)] if change_exit == 1 else [])
    command.change_exit = 0
    done, output = command.tell_decisions(after=A_MINUTE)
    assert (done, told_to(output), output["entries_removed"], output["entries_not_removed"], output["changed"]) == (0, {}, REMOVED, [], True)


@pytest.mark.parametrize("read_exit, after_7_days", [(1, True), (2, False)])
def test_a_second_read_that_fails_is_an_error_and_the_removal_is_tried_again(command: Command, read_exit: int, after_7_days: bool) -> None:
    set_doc(command, *([] if after_7_days else [accepted(command)]))
    if after_7_days:
        command.tell_decisions()
    command.failing_reads = (2, read_exit)
    code, output = command.tell_decisions(after=7 * A_DAY if after_7_days else timedelta(0))
    assert (code, output["output_state"], output["entries_removed"], removals(command)) == (2, "error", [], 0)
    (error,) = output["errors"]
    assert "no access" in error["error"] and "DOC" in json.dumps(error)
    command.failing_reads = None
    code, output = command.tell_decisions(after=A_MINUTE)
    assert (code, told_to(output), output["entries_removed"], removals(command)) == (0, {}, REMOVED, 1)


@pytest.mark.parametrize("after_7_days", [True, False])
@pytest.mark.parametrize("instead", NO_ANSWER_ON_WHO_IS_NOTIFIED, ids=["null", "missing"])
def test_a_second_read_without_notified_agents_is_an_error_and_the_removal_is_tried_again(
    command: Command, instead: dict[str, Any], after_7_days: bool
) -> None:
    set_doc(command, *([] if after_7_days else [accepted(command)]))
    if after_7_days:
        command.tell_decisions()
    command.second_read = without_notified_agents(command, instead)
    code, output = command.tell_decisions(after=7 * A_DAY if after_7_days else timedelta(0))
    assert (code, output["output_state"], output["entries_removed"], removals(command)) == (2, "error", [], 0)
    (error,) = output["errors"]
    assert "Page DOC" in json.dumps(error) and instead.get("drive_values_error", "") in error["error"]
    command.second_read = None
    code, output = command.tell_decisions(after=A_MINUTE)
    assert (code, told_to(output), output["entries_removed"], removals(command)) == (0, {}, REMOVED, 1)


@pytest.mark.parametrize("mode", [("--apply",), ()], ids=["apply", "dry_run"])
def test_a_doc_without_a_revision_id_keeps_its_agents_and_stops_no_other_work(command: Command, mode: tuple[str, ...]) -> None:
    set_doc(command, accepted(command))
    command.drive.docs["DOC"]["revision_id"] = None
    code, output = command.tell_decisions(mode=mode)
    assert (code, output["entries_removed"], output["errors"], removals(command)) == (0, [], [], 0)
    assert [entry["doc_id"] for entry in output["entries_not_removed"]] == ["DOC"]


def test_a_run_that_stops_after_a_removal_still_lists_it(command: Command) -> None:
    """The removal is all that the run changes: the decision was told before, and the comment is too old to be new."""
    known = accepted(command)
    set_doc(command, known, waits=(waiting("AAAA", 60, now=command.now),))
    command.decisions_state.write_text(json.dumps({"suggest.a": known["replies"][0]["createTime"]}))
    command.unanswered_state.write_text("{")
    code, output = command.run_telling("--tell_owners", "--tell_decisions")
    assert (code, output["output_state"], bool(output["reasons"]), command.messages, removals(command)) == (2, "error", True, [], 1)
    assert (output["entries_removed"], output["closed"], output["decisions_told"], output["changed"]) == (REMOVED, [], [], True)


def test_an_entry_with_nothing_open_for_7_days_is_removed(command: Command, tmp_path: Path) -> None:
    set_doc(command)
    for after in (timedelta(0), 7 * A_DAY - AN_HOUR):
        code, output = command.tell_decisions(after=after)
        assert (code, output["entries_removed"], output["changed"], removals(command)) == (0, [], False, 0)
    before = files_in(tmp_path)
    code, planned = command.tell_decisions(after=AN_HOUR, mode=())  # 7 days to the second
    assert (code, planned["entries_removed"], planned["changed"], removals(command), files_in(tmp_path)) == (0, REMOVED, True, 0, before)
    code, output = command.tell_decisions()
    assert (code, output["entries_removed"], output["changed"], removals(command), command.messages) == (0, REMOVED, True, 1, [])


@pytest.mark.parametrize("name", OPEN_OR_NOT)
def test_what_is_open_starts_the_7_days_again(command: Command, name: str) -> None:
    """Here an agent's suggestion counts only if it is still in the text."""
    counts = OPEN_OR_NOT[name][1] and name != "an agent's suggestion that is not in the text"
    set_doc(command)
    command.tell_decisions()
    with_open(command, name)
    assert command.tell_decisions(after=3 * A_DAY)[1]["entries_removed"] == []
    set_doc(command)
    assert command.tell_decisions(after=A_DAY)[1]["entries_removed"] == []
    assert command.tell_decisions(after=3 * A_DAY + AN_HOUR)[1]["entries_removed"] == ([] if counts else REMOVED)
    if counts:
        assert command.tell_decisions(after=4 * A_DAY)[1]["entries_removed"] == REMOVED


def test_after_7_days_the_entry_still_waits_for_an_agent_that_was_not_reached(command: Command) -> None:
    set_doc(command)
    command.tell_decisions()
    set_doc(command, suggested("suggest.a", (HUMAN, "ACCEPT", 1), now=command.now + 8 * A_DAY))
    command.unreachable = {"efficiency_manager"}
    code, output = command.tell_decisions(after=8 * A_DAY)
    assert (code, output["entries_removed"], removals(command)) == (2, [], 0)
    assert command.tell_decisions(after=2 * A_DAY)[1]["entries_removed"] == REMOVED  # the decision is too old to wait for


def test_a_doc_that_changes_after_the_message_keeps_its_entry_after_7_days_too(command: Command) -> None:
    set_doc(command)
    command.tell_decisions()
    decided = suggested("suggest.a", (HUMAN, "ACCEPT", 1), now=command.now + 8 * A_DAY)
    set_doc(command, decided)
    command.during_message = lambda: set_doc(command, decided, comments=(asking(),))
    code, output = command.tell_decisions(after=8 * A_DAY)
    assert (code, len(command.messages), output["entries_removed"], removals(command)) == (0, 2, [], 0)
    set_doc(command)
    assert command.tell_decisions(after=A_DAY)[1]["entries_removed"] == []  # the 7 days start here
    assert command.tell_decisions(after=7 * A_DAY - AN_HOUR)[1]["entries_removed"] == []
    assert command.tell_decisions(after=AN_HOUR)[1]["entries_removed"] == REMOVED


def test_runs_on_one_doc_and_runs_without_the_option_or_apply_do_not_count_for_the_7_days(command: Command) -> None:
    set_doc(command)
    command.tell_decisions("--doc", "DOC")
    command.tell_decisions(mode=())
    command.run_telling()
    assert not command.notified_state.exists()
    assert command.tell_decisions(after=8 * A_DAY)[1]["entries_removed"] == []  # the 7 days start here
    with_open(command, "an agent's comment that starts with Question")
    command.tell_decisions("--doc", "DOC", after=A_DAY)
    set_doc(command)
    assert command.tell_decisions("--doc", "DOC", after=7 * A_DAY)[1]["entries_removed"] == []
    assert command.tell_decisions()[1]["entries_removed"] == REMOVED


def test_without_a_notified_state_the_7_days_start_again(command: Command) -> None:
    set_doc(command)
    command.tell_decisions()
    command.notified_state.unlink()
    code, output = command.tell_decisions(after=8 * A_DAY)
    assert (code, output["entries_removed"], output["errors"]) == (0, [], [])
    assert command.tell_decisions(after=7 * A_DAY + AN_HOUR)[1]["entries_removed"] == REMOVED


@pytest.mark.parametrize("content, mode", [("{", ("--apply",)), ("[]", ())])
def test_a_damaged_notified_state_ends_the_run_after_the_messages(command: Command, content: str, mode: tuple[str, ...]) -> None:
    command.notified_state.write_text(content)
    set_doc(command, accepted(command))
    code, output = command.tell_decisions(mode=mode)
    assert (code, output["output_state"], bool(output["reasons"]), len(command.messages)) == (2, "error", True, 2 if mode else 0)
    if mode:
        assert (set(told_to(output)), output["changed"]) == ({"tools_manager", "efficiency_manager"}, True)
    assert command.notified_state.read_text() == content
    assert command.tell_decisions("--doc", "DOC", mode=mode)[0] == 0  # such a run doesn't read the file


@pytest.mark.parametrize("content", ["{", "[]"])
def test_a_damaged_notified_state_ends_the_run_though_no_doc_has_the_entry(command: Command, content: str) -> None:
    command.notified_state.write_text(content)
    set_doc(command, notified=())
    code, output = command.tell_decisions()
    assert (code, output["output_state"], bool(output["reasons"]), command.notified_state.read_text()) == (2, "error", True, content)


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write to a read-only folder")
def test_a_notified_state_that_cannot_be_written_ends_the_run_after_the_messages_and_the_removal(command: Command, tmp_path: Path) -> None:
    folder = tmp_path / "read_only"
    folder.mkdir()
    command.notified_state = folder / "idle.json"
    set_doc(command)
    assert command.tell_decisions()[0] == 0
    set_doc(command, accepted(command))
    command.notified_state.chmod(0o400)
    folder.chmod(0o500)
    try:
        code, output = command.tell_decisions(after=A_MINUTE)
    finally:
        folder.chmod(0o700)
    assert (code, output["output_state"], len(command.messages), removals(command)) == (2, "error", 2, 1)
    assert (output["entries_removed"], output["changed"]) == (REMOVED, True)


@pytest.mark.parametrize("instead", [None, *NO_ANSWER_ON_WHO_IS_NOTIFIED], ids=["the read fails", "null", "missing"])
def test_a_doc_that_could_not_be_read_keeps_its_time(command: Command, instead: dict[str, Any] | None) -> None:
    set_doc(command)
    command.tell_decisions()
    if instead is None:
        command.failing_reads = (1, 2)
    else:
        command.drive.docs["DOC"] = without_notified_agents(command, instead)
    assert command.tell_decisions(after=3 * A_DAY)[0] == 2
    command.failing_reads = None
    set_doc(command)
    assert command.tell_decisions(after=4 * A_DAY)[1]["entries_removed"] == REMOVED


def test_a_thread_that_cannot_be_resolved_does_not_bring_an_old_time_back(command: Command) -> None:
    set_doc(command)
    command.tell_decisions()
    command.resolve_fails = True
    set_doc(command, comments=(asking(), thread(hours=1, now=command.now + 3 * A_DAY)))
    code, output = command.tell_decisions(after=3 * A_DAY)
    assert (code, output["closed"], len(output["errors"])) == (2, [], 1)
    command.resolve_fails = False
    set_doc(command)
    assert command.tell_decisions(after=A_DAY)[1]["entries_removed"] == []  # the 7 days start here
    assert command.tell_decisions(after=4 * A_DAY)[1]["entries_removed"] == []
    assert command.tell_decisions(after=3 * A_DAY)[1]["entries_removed"] == REMOVED


@pytest.mark.parametrize("after_7_days", [True, False])
def test_an_entry_that_comes_back_after_its_removal_gets_7_new_days(command: Command, after_7_days: bool) -> None:
    set_doc(command)
    command.tell_decisions()
    days = 7 if after_7_days else 3
    if not after_7_days:
        set_doc(command, suggested("suggest.a", (HUMAN, "ACCEPT", 1), now=command.now + days * A_DAY))
    assert command.tell_decisions(after=days * A_DAY)[1]["entries_removed"] == REMOVED
    set_doc(command)
    assert command.tell_decisions(after=A_MINUTE)[1]["entries_removed"] == []  # the 7 days start here
    assert command.tell_decisions(after=7 * A_DAY - AN_HOUR)[1]["entries_removed"] == []
    assert command.tell_decisions(after=AN_HOUR)[1]["entries_removed"] == REMOVED


def test_a_run_that_changes_nothing_does_not_write_the_notified_state(command: Command) -> None:
    set_doc(command, notified=())
    command.tell_decisions()
    assert not command.notified_state.exists()
    set_doc(command)
    command.tell_decisions()
    before = command.notified_state.stat()
    command.tell_decisions(after=A_DAY)
    after = command.notified_state.stat()
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns)


def test_an_entry_that_was_gone_for_a_while_gets_7_new_days(command: Command) -> None:
    for after, notified in (
        (timedelta(0), ("efficiency_manager",)),
        (3 * A_DAY, ()),
        (2 * A_DAY, ("efficiency_manager",)),
        (3 * A_DAY, ("efficiency_manager",)),
    ):
        set_doc(command, notified=notified)
        code, output = command.tell_decisions(after=after)
        assert (code, output["entries_removed"]) == (0, [])
    assert command.tell_decisions(after=5 * A_DAY)[1]["entries_removed"] == REMOVED


def test_the_7_days_are_kept_in_the_promised_default_path(command: Command) -> None:
    state = Path.home() / ".local/state/nn-agents/comment_thread_sweep"
    assert "nn-tests-" in str(state), "conftest.py gives the tests an empty home folder"
    set_doc(command)
    try:
        assert command.run("--apply", "--tell_decisions", "--agents_config", str(command.agents_config))[0] == 0
        assert "DOC" in (state / "notified_idle_since.json").read_text()
    finally:
        shutil.rmtree(state, ignore_errors=True)


SLOW_SENDER = """
import pathlib, subprocess, sys, time
from datetime import datetime
from nn.pinfo.docs_system.comment_thread_sweep.comment_thread_sweep import run_comment_thread_sweep_cli
folder, now, *arguments = sys.argv[1:]
folder = pathlib.Path(folder)

def send(command, **options):
    with open(folder / "sent", "a") as sent:
        sent.write("one message\\n")
    end = time.monotonic() + 30
    while not (folder / "go_on").exists() and time.monotonic() < end:
        time.sleep(0.02)
    return subprocess.CompletedProcess(command, 0, stdout="{}", stderr="")

sys.exit(run_comment_thread_sweep_cli(arguments, run_message=send, now=lambda: datetime.fromisoformat(now)))
"""


def wait_until(true: Callable[[], bool]) -> None:
    end = time.monotonic() + 30
    while not true():
        assert time.monotonic() < end, "waited 30 seconds"
        time.sleep(0.02)


def test_two_runs_at_the_same_time_report_a_decision_once(command: Command, tmp_path: Path) -> None:
    """The second run starts while the first one is sending its message."""
    add_suggested(command.drive, "DOC_1", "tools_manager", suggested("suggest.a", (HUMAN, "ACCEPT", 1), now=command.now))
    add_suggested(command.drive, "DOC_2", "tools_manager")
    command.run()  # gives the fake nn-gdocs its answers
    (command.folder / "calls.log").write_text("")
    options = ["--apply", "--tell_decisions", *command.files(), "--config", str(command.config), "--nn-gdocs-bin", str(command.folder / "nn-gdocs")]
    program = [sys.executable, "-c", SLOW_SENDER, str(tmp_path), command.now.isoformat(), *options]
    runs = [subprocess.Popen(program, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)]
    try:
        wait_until((tmp_path / "sent").exists)
        assert command.decisions_state.with_name(f"{command.decisions_state.name}.lock").exists()
        calls = len(command.calls("nn-gdocs"))
        runs.append(subprocess.Popen(program, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
        wait_until(lambda: len(command.calls("nn-gdocs")) == 2 * calls)
        time.sleep(1)  # the second run has read the docs: without a lock, it would now send its message too
        (tmp_path / "go_on").touch()
        printed = [run.communicate(timeout=60) for run in runs]
    finally:
        for run in runs:
            run.kill()
            run.wait()
    assert [run.returncode for run in runs] == [0, 0], printed
    assert [decision_ids(json.loads(stdout)["decisions_told"]) for stdout, _ in printed] == [[("DOC_1", ["suggest.a"])], []]
    assert (tmp_path / "sent").read_text().splitlines() == ["one message"]
