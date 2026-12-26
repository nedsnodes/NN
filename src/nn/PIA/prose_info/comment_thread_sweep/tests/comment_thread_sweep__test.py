"""Tests of comment_thread_sweep against section 4 of prose_info__contract.

run_gdocs is a fake. The tests of the command use fake nn-gdocs and python programs, and one runs it as a real process.
"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from nn.PIA.prose_info.comment_thread_sweep.comment_thread_sweep import (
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


PENDING = [{"ids": ["suggest.both"], "type": "insertion", "text": "new"}]


def without_closed(doc: dict[str, Any]) -> dict[str, Any]:
    """What nn-gdocs reads without --include-closed: closed comment threads and decided suggestions are left out."""
    kept = {name: [entry for entry in doc[name] if entry["status"] == "OPEN"] for name in ("comments", "suggestion_threads")}
    return {**doc, **kept}


class Drive:
    """A fake nn-gdocs with some docs. later holds what a doc becomes after its first read."""

    def __init__(self, tmp_path: Path) -> None:
        path = tmp_path / "config.json"
        path.write_text(json.dumps(CONFIG))
        self.config = load_sweep_config(path)
        self.docs: dict[str, dict[str, Any]] = {}
        self.later: dict[str, dict[str, Any]] = {}
        self.resolved: list[list[str]] = []
        self.fails: set[str] = set()  # "list-folder", a doc's ID when it is read, or a thread's ID when it is resolved

    def add(
        self,
        *threads: dict[str, Any],
        doc_id: str = "DOC",
        title: str = "A doc",
        suggestion_threads: tuple[dict[str, Any], ...] = (),
        pending: list[dict[str, Any]] | None = None,
    ) -> None:
        self.docs[doc_id] = {
            "title": title,
            "text": "",
            "suggestions": pending or [],
            "comments": list(threads),
            "suggestion_threads": list(suggestion_threads),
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
            doc = copy.deepcopy(self.docs[target])
            self.docs[target] = self.later.get(target, self.docs[target])
            return doc if "--include-closed" in arguments else without_closed(doc)
        assert command == "comment_thread_sweep_resolve"
        self.resolved.append(arguments[1:])
        return {}

    def sweep(self, **options: Any) -> dict[str, Any]:
        return sweep_comment_threads(config=self.config, run_gdocs=self.run_gdocs, now=NOW, tz_name="UTC", **options)


@pytest.fixture
def drive(tmp_path: Path) -> Drive:
    return Drive(tmp_path)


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
    drive.add(thread(last=last, hours=47.9))
    assert how_it_qualified(drive.sweep()) is None
    drive.add(thread(last=last, hours=48))
    assert how_it_qualified(drive.sweep()) == "age"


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


# Text that is gone replaces only the wait: every other rule still holds

DONE = post(CLAUDE, "Done.", 1, "last")
BROKEN_RULES = {
    "resolved already": thread(status="RESOLVED"),
    "started by an agent": thread(headPost=post(AGY, "Fix this.", 100, "head")),
    "started by a stranger": thread(headPost=post(STRANGER, "Fix this.", 100, "head")),
    "first comment deleted": thread(headPost=post(HUMAN, "", 100, "head", deleted=True)),
    "no reply": thread(replies=[]),
    "last reply by the user": thread(replies=[DONE, post(HUMAN, "Done.", 0.5, "r2")]),
    "last reply by a stranger": thread(replies=[post(STRANGER, "Done.", 1, "last")]),
    "last reply deleted": thread(replies=[post(CLAUDE, "Done.", 1, "last", deleted=True)]),
    "last reply resolves": thread(replies=[post(CLAUDE, "Done.", 1, "last", commentAction="RESOLVE")]),
    "last reply reopens": thread(replies=[post(CLAUDE, "Done.", 1, "last", commentAction="REOPEN")]),
    "done in small letters": thread(last="done."),
    "Donething": thread(last="Donething."),
    "Not Done": thread(last="Not Done."),
    "a question to the user": thread(last="Question: keep it or cut it"),
    "Deferred": thread(last="Deferred: waits for a pull request."),
    "an earlier reply by a stranger": thread(replies=[post(STRANGER, "Hm.", 2, "r1"), DONE]),
    "an earlier reply without an author": thread(replies=[post("", "Hm.", 2, "r1"), DONE]),
    "last reply at a time that is no time": thread(replies=[post(CLAUDE, "Done.", 1, "last", createTime="not-a-date")]),
    "the word suggested": thread(last="Done. #draft is a suggested row in the table."),
    "suggestion accepted and still pending": thread(last="Done, see suggest.both."),
    "suggested in small letters": thread(last="suggested: suggest.fine."),
    "an earlier reply without a time": thread(replies=[post(HUMAN, "Hm.", 2, "r1", createTime=None), DONE]),
    "last reply without a time": thread(replies=[post(CLAUDE, "Done.", 1, "last", createTime=None)]),
    "first comment edited since": thread(headPost=post(HUMAN, "Fix this too.", 100, "head", updateTime=ago(0.5))),
    "the user's reply edited since": thread(replies=[post(HUMAN, "And this.", 2, "r1", updateTime=ago(0.5)), DONE]),
    "Suggested without an ID": thread(last="Suggested: a new sentence."),
    "a suggestion without an ID": thread(last="Done, and I left a suggestion below."),
    "suggestion pending": thread(last="Suggested: suggest.pending."),
    "suggestion rejected": thread(last="Done, see suggest.rejected."),
    "suggestion not found": thread(last="Done, see suggest.nowhere."),
    "suggestion accepted at an unknown time": thread(last="Done, see suggest.no_time."),
}
SUGGESTIONS = (
    suggestion("suggest.pending", None, "OPEN"),
    suggestion("suggest.rejected", None, "REJECTED"),
    {**suggestion("suggest.no_time", None), "headPost": post(CLAUDE, "", 90, "head")},
    suggestion("suggest.both", 60),
    suggestion("suggest.fine", 60),
)


@pytest.mark.parametrize("comment", BROKEN_RULES.values(), ids=BROKEN_RULES.keys())
def test_a_thread_that_breaks_another_rule_does_not_qualify_though_its_text_is_gone(drive: Drive, comment: dict[str, Any]) -> None:
    drive.add(comment, suggestion_threads=SUGGESTIONS, pending=PENDING)
    output = drive.sweep(dry_run=False)
    assert output["candidates"] == output["closed"] == drive.resolved == []


@pytest.mark.parametrize("doc_id, title", [("MANIFESTO", "Renamed"), ("OTHER", "What is NedsNodes (NN)")])
def test_the_manifesto_is_never_touched_though_the_text_is_gone(drive: Drive, doc_id: str, title: str) -> None:
    drive.add(thread(), doc_id=doc_id, title=title)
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


def text_is_back(comment: dict[str, Any]) -> None:
    comment["text_gone"] = False


def text_gone_is_missing(comment: dict[str, Any]) -> None:
    del comment["text_gone"]


def last_reply_asks(comment: dict[str, Any]) -> None:
    comment["replies"][-1]["content"] = "Done. Or did you mean the other one?"


def user_replied(comment: dict[str, Any]) -> None:
    comment["replies"].append(post(HUMAN, "Wait.", 0, "new"))


def agent_replied(comment: dict[str, Any]) -> None:
    comment["replies"].append(post(CLAUDE, "Done, once more.", 0, "new"))


@pytest.mark.parametrize("change", [text_is_back, text_gone_is_missing, last_reply_asks, user_replied, agent_replied])
def test_a_thread_that_changed_since_the_first_look_is_left_alone(drive: Drive, change: Callable[[dict[str, Any]], None]) -> None:
    drive.add(thread())
    drive.later["DOC"] = copy.deepcopy(drive.docs["DOC"])
    change(drive.later["DOC"]["comments"][0])
    output = drive.sweep(dry_run=False)
    assert (drive.resolved, output["closed"], len(output["aborted"]), output["changed"]) == ([], [], 1, False)


def test_threads_over_the_limit_say_how_they_qualified_too(drive: Drive) -> None:
    drive.add(thread("THREAD_1"), doc_id="DOC_1", title="A")
    drive.add(thread("THREAD_2"), doc_id="DOC_2", title="B")
    drive.add(thread("THREAD_3", hours=50), doc_id="DOC_3", title="C")
    output = drive.sweep(dry_run=False, max_close=1)
    assert [closed["qualified_by"] for closed in output["closed"]] == ["text_gone"]
    assert [capped["qualified_by"] for capped in output["capped_candidates"]] == ["text_gone", "age"]
    assert [option(call, "--comment_id") for call in drive.resolved] == ["THREAD_1"]


def test_a_thread_that_is_gone_at_the_second_look_is_left_alone(drive: Drive) -> None:
    drive.add(thread())
    drive.later["DOC"] = {**drive.docs["DOC"], "comments": []}
    output = drive.sweep(dry_run=False)
    assert (drive.resolved, output["closed"], len(output["aborted"]), output["errors"]) == ([], [], 1, [])


def test_a_second_look_that_fails_is_an_error_and_the_thread_is_left_alone(drive: Drive) -> None:
    drive.add(thread("THREAD_1"), doc_id="DOC_1", title="A")
    drive.add(thread("THREAD_2"), doc_id="DOC_2", title="B")
    run_gdocs, reads = drive.run_gdocs, []

    def fail_at_the_second_look(arguments: list[str]) -> dict[str, Any]:
        reads.append(arguments[:2])
        if arguments[:2] == ["read", "DOC_1"] and reads.count(arguments[:2]) == 2:
            raise SweepError("no access")
        return run_gdocs(arguments)

    drive.run_gdocs = fail_at_the_second_look  # type: ignore[method-assign]
    output = drive.sweep(dry_run=False)
    assert (output["output_state"], ids(output["closed"])) == ("error", ["THREAD_2"])
    assert [(entry["doc_id"], entry["comment_id"]) for entry in output["errors"]] == [("DOC_1", "THREAD_1")]


# Every rule when the text is still there and all of it is old


def older(comment: dict[str, Any], hours: float) -> dict[str, Any]:
    """The same thread with every time in it moved back, and with its text still in the doc."""

    def move_back(time: re.Match[str]) -> str:
        return (datetime.fromisoformat(time[0]) - timedelta(hours=hours)).isoformat().replace("+00:00", "Z")

    text = json.dumps({**comment, "text_gone": False})
    return json.loads(re.sub(r"2026-12-\d\dT[\d:.]+Z", move_back, text))


@pytest.mark.parametrize("comment", BROKEN_RULES.values(), ids=BROKEN_RULES.keys())
def test_a_thread_that_breaks_one_rule_never_qualifies_however_old_it_is(drive: Drive, comment: dict[str, Any]) -> None:
    drive.add(older(comment, 100), older(thread("CONTROL"), 100), suggestion_threads=SUGGESTIONS, pending=PENDING)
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
    drive.add(thread(replies=posts, text_gone=False), suggestion_threads=(*ACCEPTED, *SUGGESTIONS), pending=PENDING)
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
    drive.add(thread("ONE", hours=60), thread("TWO", hours=60), thread("THREE", last="Later."))
    drive.add(thread(), doc_id="MANIFESTO", title="M")
    output = drive.sweep(dry_run=False, max_close=1, min_age_hours=50)
    assert (output["dry_run"], output["max_close"], output["min_age_hours"]) == (False, 1, 50)
    assert datetime.fromisoformat(output["run_at_utc"]) == NOW
    counts = output["counts"]
    assert {name: counts[name] for name in ("closed", "aborted", "skipped", "errors")} == {"closed": 1, "aborted": 0, "skipped": 1, "errors": 0}
    assert (counts["eligible_to_close"], counts["capped"], len(output["candidates"]), len(output["capped_candidates"])) == (2, 1, 1, 1)
    assert (counts["docs_scanned"], counts["human_open_threads"], counts["docs_skipped"], len(output["skipped_docs"])) == (1, 3, 1, 1)
    assert (len(output["closed"]), len(output["skipped"])) == (1, 1)


def test_the_users_open_threads_that_do_not_qualify_are_listed_and_no_others(drive: Drive) -> None:
    drive.add(
        thread("OPEN", last="Question: keep it?"),
        thread("RESOLVED", status="RESOLVED"),
        thread("BY_AN_AGENT", headPost=post(AGY, "Fix this.", 100, "head")),
    )
    output = drive.sweep()
    assert ids(output["skipped"]) == ["OPEN"] and output["skipped"][0]["skip_reasons"]
    assert output["counts"]["human_open_threads"] == 1


@pytest.mark.parametrize(
    "now, times",
    [("2026-12-20T20:00Z", ("2026-12-20 12:00 PST", "2026-12-18 10:00 PST")), ("2026-07-08T19:00Z", ("2026-07-08 12:00 PDT", "2026-07-06 10:00 PDT"))],
)
def test_the_times_in_the_reply_are_converted_to_the_zone(drive: Drive, now: str, times: tuple[str, str]) -> None:
    moment = datetime.fromisoformat(now)
    drive.add(thread(hours=50, now=moment))
    sweep_comment_threads(config=drive.config, run_gdocs=drive.run_gdocs, now=moment, tz_name="America/Los_Angeles", dry_run=False)
    assert all(time in option(drive.resolved[0], "--text") for time in times)


def test_a_reply_by_another_agent_counts_too_and_names_it(drive: Drive) -> None:
    drive.add(thread(replies=[post(AGY, "Done.", 60, "last")]))
    assert ids(drive.sweep(dry_run=False)["closed"]) == ["THREAD_1"]
    assert "agy" in option(drive.resolved[0], "--text") and "claude" not in option(drive.resolved[0], "--text")


@pytest.mark.parametrize("hours, replied, elapsed", [(72, "2026-12-17", "50.0"), (49, "2026-12-18", "49.0")])
def test_the_reply_gives_the_times_the_agent_the_suggestions_and_the_hours(drive: Drive, hours: float, replied: str, elapsed: str) -> None:
    """The suggestions were accepted 60 and 50 hours ago. The hours count from the last reply or the last acceptance, whichever is later."""
    drive.add(thread(last="Suggested: suggest.one and suggest.two.", hours=hours), suggestion_threads=ACCEPTED)
    drive.sweep(dry_run=False)
    (call,) = drive.resolved
    reply = option(call, "--text")
    assert all(part in reply for part in ("12:00", "2026-12-20", replied, "claude", "suggest.one", "suggest.two", "UTC", elapsed))
    assert not any(other in reply for other in {"72.0", "60.0", "50.0", "49.0"} - {elapsed})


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
    command = [sys.executable, "-m", "nn.PIA.prose_info.comment_thread_sweep", "--apply", "--tz", "UTC"]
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


FAKE_DRIVE = """#!{python}
import json, pathlib, sys
here = pathlib.Path(__file__).parent
with open(here / "calls.jsonl", "a") as calls:
    calls.write(json.dumps([pathlib.Path(sys.argv[0]).name, *sys.argv[1:]]) + "\\n")
answers = json.loads((here / "answers.json").read_text())
answer = "{{}}" if sys.argv[1] == "-m" else answers.get(" ".join(sys.argv[-2:])) or answers.get(sys.argv[-1])
if not answer or "BROKEN" in sys.argv:
    sys.exit("no access")
print(answer)
"""


AGENTS = ("nn-leader", "agent_systems_manager", "pia_manager", "tools_manager", "efficiency_manager")


class Command:
    """The command, run in this process, on fake programs in a folder of their own."""

    def __init__(self, drive: Drive, folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.drive, self.folder, self.capsys = drive, folder / "programs", capsys
        self.config = folder / "command.json"
        self.config.write_text(json.dumps(CONFIG))
        self.install(self.folder)
        self.unanswered_state, self.agents_config = folder / "told.json", folder / "agents.json"
        self.agents_config.write_text(json.dumps({"agents": {name: {} for name in AGENTS}}))
        self.messages: list[str] = []
        self.unreachable: set[str] = set()  # agents that no message reaches
        self.arriving = 99  # how many messages of each run may arrive, from the first on
        self.now = datetime.now(UTC)

    def send(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        assert any("send_named_agent_message" in str(part) for part in command) and option(command, "--from") == "comment_thread_sweep"
        self.messages.append(" ".join([*map(str, command), str(options.get("input", ""))]))
        fails = option(command, "--to") in self.unreachable or len(self.messages) > self.arriving
        return subprocess.CompletedProcess(command, int(fails), stdout="{}", stderr="")

    def order(self) -> list[str]:
        """The agents that got a message in the last run, in order."""
        return [message.partition("--to ")[2].split()[0] for message in self.messages]

    def tell(self, *arguments: str, after: timedelta = timedelta(0), mode: tuple[str, ...] = ("--apply",)) -> tuple[int, dict[str, Any]]:
        """A run that tells the owners, some time after the one before. Without --apply in mode, it only shows whom it would tell."""
        self.now += after
        self.messages.clear()
        files = ("--unanswered_state", str(self.unanswered_state), "--agents_config", str(self.agents_config))
        return self.run(*mode, "--tell_owners", *files, *arguments)

    def alerts(self) -> list[dict[str, Any]]:
        path = self.unanswered_state.with_suffix(".alerts.jsonl")
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def install(self, folder: Path) -> None:
        folder.mkdir(parents=True)
        for name in ("nn-gdocs", "python"):
            (folder / name).write_text(FAKE_DRIVE.format(python=sys.executable))
            (folder / name).chmod(0o755)

    def run(self, *arguments: str, folder: str = "FOLDER", named: bool = True) -> tuple[int, dict[str, Any]]:
        (self.folder / "calls.jsonl").write_text("")
        listing = {"files": [{"id": i, "name": doc["title"], "mimeType": GOOGLE_DOC, "folder": ""} for i, doc in self.drive.docs.items()]}
        answers = {folder: json.dumps(listing), **{doc_id: json.dumps(without_closed(doc)) for doc_id, doc in self.drive.docs.items()}}
        answers |= {f"{doc_id} --include-closed": json.dumps(doc) for doc_id, doc in self.drive.docs.items()}
        (self.folder / "answers.json").write_text(json.dumps(answers))
        options = ["--config", str(self.config), *(["--nn-gdocs-bin", str(self.folder / "nn-gdocs")] if named else [])]
        code = run_comment_thread_sweep_cli([*arguments, *options], run_message=self.send, now=lambda: self.now)
        captured = self.capsys.readouterr()
        if code == 2:
            assert captured.err.strip() and "Traceback" not in captured.err
        return code, json.loads(captured.out)

    def calls(self, program: str) -> list[list[str]]:
        calls = [json.loads(line) for line in (self.folder / "calls.jsonl").read_text().splitlines()]
        return [call[1:] for call in calls if call[0] == program]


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
    """nn-gdocs shows that a suggestion was accepted only with --include-closed, in the first read and in the one before the closing."""
    accepted = thread(last="Done, you accepted suggest.one.", hours=60, now=datetime.now(UTC), text_gone=False)
    command.drive.add(accepted, doc_id="DOC_1", title="Page 1", suggestion_threads=(suggestion("suggest.one", 60),))
    code, output = command.run("--apply", "--doc", "DOC_1")
    assert (code, ids(output["closed"]), output["aborted"]) == (0, ["THREAD_1"], [])


def test_a_doc_outside_the_folder_stops_the_command_before_it_does_anything(command: Command) -> None:
    code, output = command.run("--apply", "--doc", "DOC_1", "--doc", "ELSEWHERE", "--doc", "NOWHERE")
    assert (code, output["output_state"], command.calls("python")) == (1, "not_found", [])
    assert "ELSEWHERE" in " ".join(output["reasons"]) and "NOWHERE" in " ".join(output["reasons"])


@pytest.mark.parametrize(
    "arguments",
    [("--min-age-hours", "1"), ("--min-age-hours", "47.9"), ("--max-close", "0"), ("--max-close", "-1"), ("--tz", "Mars/Base"), ("--folder", "EMPTY")],
)
def test_a_bad_value_or_no_list_of_docs_is_an_error_and_nothing_is_done(command: Command, arguments: tuple[str, ...]) -> None:
    code, output = command.run("--apply", *arguments)
    assert (code, output["output_state"], bool(output["reasons"]), command.calls("python")) == (2, "error", True, [])
    assert arguments[0] != "--min-age-hours" or "48" in " ".join(output["reasons"]).replace("47.9", "")


@pytest.mark.parametrize(
    "change",
    [
        *({name: None} for name in ("manifesto_doc_id", "human_user_ids", "agent_user_ids")),
        {"agent_user_ids": {CLAUDE: "claude", HUMAN: "agy"}},
        {"human_user_ids": HUMAN},
        {"agent_user_ids": [CLAUDE]},
    ],
)
def test_a_bad_config_is_an_error_and_nothing_is_done(command: Command, change: dict[str, Any]) -> None:
    command.config.write_text(json.dumps({name: value for name, value in {**CONFIG, **change}.items() if value is not None}))
    code, output = command.run("--apply")
    assert (code, output["output_state"], command.calls("python")) == (2, "error", [])
    assert any(name in " ".join(output["reasons"]) for name in change)


@pytest.mark.parametrize("content", [None, b"{", b"[]", b"\xff\xfe\x00"])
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


@pytest.mark.parametrize("printed", ["not JSON", "[1]"])
def test_output_of_nn_gdocs_that_is_no_json_object_is_a_failure(command: Command, printed: str) -> None:
    program = command.folder / "nn-gdocs"
    program.write_text(program.read_text().replace("print(answer)", f'print({printed!r} if "DOC_1" in sys.argv else answer)'))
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


@pytest.mark.parametrize("environment, option_zone, zone", [("Asia/Tokyo", None, "JST"), ("Asia/Tokyo", "UTC", "UTC")])
def test_times_are_in_the_zone_asked_for(command: Command, monkeypatch: pytest.MonkeyPatch, environment: str, option_zone: str | None, zone: str) -> None:
    monkeypatch.setenv("TZ", environment)
    command.run("--apply", *(["--tz", option_zone] if option_zone else []))
    assert all(zone in option(call, "--text") for call in command.calls("python")) and len(command.calls("python")) == 2


@pytest.mark.parametrize("arguments, code", [(["--help"], 0), (["--dry-run", "--apply"], 2), (["--no-such-option"], 2)])
def test_help_and_a_bad_argument_print_no_json_and_do_nothing(command: Command, arguments: list[str], code: int) -> None:
    with pytest.raises(SystemExit) as stopped:
        command.run(*arguments)
    assert stopped.value.code == code and "output_state" not in command.capsys.readouterr().out
    assert (command.calls("nn-gdocs"), command.calls("python")) == ([], [])


# Threads nobody has answered (4.4)


DELETED = "a deleted post"


def waiting(
    thread_id: str, hours: float | None = 5, *, now: datetime = NOW, kind: str = "comment", words: str = "Why is this here?", by: tuple[str, ...] = (HUMAN,)
) -> dict[str, Any]:
    """An entry of threads_awaiting_agent. by has the author of each post in the thread, or DELETED, for add_waiting."""
    time = "" if hours is None else ago(hours, now)
    return {"kind": kind, "id": thread_id, "on": f"text of {thread_id}", "last_message": words, "author": "The User", "time": time, "by": by}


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


def add_waiting(drive: Drive, doc_id: str, owner: str, *threads: dict[str, Any], finished: tuple[dict[str, Any], ...] = ()) -> None:
    """A doc with this owner in its header, and with these threads that wait for an answer, with their posts."""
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
    header = f"Parent: x · {f'Owner: {owner} · ' if owner else ''}Status: #raw\n\n"
    listed = [{name: value for name, value in entry.items() if name != "by"} for entry in threads]
    drive.docs[doc_id] |= {"text": f"{header}---\n\nOwner: quoted_manager\n", "header_before_first_hr": header, "threads_awaiting_agent": listed}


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


@pytest.mark.parametrize("hours, listed", [(1.9, False), (2, False), (2.01, True), (900, True), (None, True)])
def test_a_thread_is_listed_after_more_than_2_hours_or_without_a_time(drive: Drive, hours: float | None, listed: bool) -> None:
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


def test_a_thread_whose_time_cannot_be_read_is_listed(drive: Drive) -> None:
    add_waiting(drive, "DOC", "tools_manager", *({**waiting(f"T{number}"), "time": time} for number, time in enumerate(["soon", "2026-13-45T10:00Z"])))
    assert thread_ids(drive.sweep()["unanswered"]) == ["T0", "T1"]


@pytest.mark.parametrize(
    "owner",
    [
        "[+SUGGESTED_INS:agy][-SUGGESTED_DEL:tools_manager]",
        "[-SUGGESTED_DEL:tools_manager][+SUGGESTED_INS:agy]",
        "[-SUGGESTED_DEL:tools][+SUGGESTED_INS:pia]_manager",
        "[+SUGGESTED_INS:pia][-SUGGESTED_DEL:tools]_manager",
        "tools_[-SUGGESTED_DEL:manager][+SUGGESTED_INS:tester]",
    ],
)
def test_while_a_new_owner_is_only_suggested_the_present_one_counts(drive: Drive, owner: str) -> None:
    add_waiting(drive, "DOC", owner, waiting("AAAA"))
    assert [entry["owner"] for entry in drive.sweep()["unanswered"]] == ["tools_manager"]


def test_docs_whose_read_has_a_warning_are_errors_and_only_the_users_threads_are_listed(drive: Drive) -> None:
    for number in range(7):
        threads = (waiting(f"in_W{number}"), waiting("by_an_agent", by=(HUMAN, CLAUDE)), waiting("an_agents", by=(AGY,)))
        add_waiting(drive, f"W{number}", "tools_manager", *threads, finished=(thread(f"OLD_{number}", hours=60),))
        drive.docs[f"W{number}"]["threads_awaiting_agent_warning"] = "another warning" if number == 6 else "agents are unknown"
    add_waiting(drive, "DOC", "tools_manager", waiting("AAAA"))
    output = drive.sweep(dry_run=False)
    assert (output["output_state"], len(output["closed"])) == ("error", 7)
    assert thread_ids(output["unanswered"]) == ["AAAA", *(f"in_W{number}" for number in range(7))]
    one, many = sorted((json.dumps(entry) for entry in output["errors"]), key=lambda text: text.count("Page W"))
    assert "Page W6" in one and "Page W6" not in many
    named = set(re.findall(r"Page W\d", many))
    assert len(named) == 5 and "6" in re.sub(r"W\d", "", many)


def test_only_docs_that_were_read_are_listed(drive: Drive) -> None:
    for doc_id in ("MANIFESTO", "BROKEN", "DOC"):
        add_waiting(drive, doc_id, "tools_manager", waiting(f"in_{doc_id}"))
    drive.fails = {"BROKEN"}
    output = drive.sweep()
    assert (output["output_state"], thread_ids(output["unanswered"])) == ("error", ["in_DOC"])


def test_each_owner_gets_one_message_about_all_their_threads(command: Command) -> None:
    threads = [waiting(name, now=command.now, words=f"Words in {name}.") for name in ("AAAA", "BBBB", "CCCC", "DDDD", "EEEE", "FFFF", "GGGG")]
    owners = ["tools_manager", "tools-manager", "efficiency_manager", "", "retired_manager", "nn-leader"]
    add_waiting(command.drive, "DOC_1", owners[0], *threads[:2])
    for number, owner in enumerate(owners[1:], start=2):
        add_waiting(command.drive, f"DOC_{number}", owner, threads[number])
    code, output = command.tell()
    assert (code, output["output_state"], output["closed"], output["changed"]) == (0, "swept", [], True)
    expected = {"AAAA": "tools_manager", "BBBB": "tools_manager", "CCCC": "tools_manager"}
    expected |= {"DDDD": "efficiency_manager", "EEEE": "pia_manager", "FFFF": "pia_manager", "GGGG": "agent_systems_manager"}
    assert {entry["id"]: entry["to"] for entry in output["told"]} == expected
    assert len(command.messages) == 4
    docs = {"AAAA": "DOC_1", "BBBB": "DOC_1", "CCCC": "DOC_2", "DDDD": "DOC_3", "EEEE": "DOC_4", "FFFF": "DOC_5", "GGGG": "DOC_6"}
    for thread_id, agent in expected.items():
        (message,) = [message for message in command.messages if f"--to {agent}" in message]
        link = f"[Page {docs[thread_id]}](https://docs.google.com/document/d/{docs[thread_id]}"
        assert all(part in message for part in (link, f"text of {thread_id}", f"Words in {thread_id}."))
        assert all((other in message) == (expected[other] == agent) for other in expected)
        assert (owners[int(docs[thread_id][-1]) - 1] or "none") in message.partition(f"--to {agent}")[2]
        assert all(words in message for words in ("Done", "Suggested", "Question", "Deferred", "leave the thread open", "prose_info_manager"))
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
    for number, owner in enumerate(("tools_manager", "pia_manager", "efficiency_manager", "nn-leader"), start=1):
        add_waiting(command.drive, f"DOC_{number}", owner, waiting(f"for_{owner}", now=command.now))
    command.arriving = 2
    first, second = ["agent_systems_manager", "efficiency_manager"], ["pia_manager", "tools_manager"]
    for expected in (first, second, first, second):
        code, output = command.tell(after=timedelta(days=1))
        assert (code, command.order()[:2], [entry["to"] for entry in output["told"]]) == (2, expected, expected)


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


@pytest.mark.parametrize("bad", ["agents_config", "unanswered_state"])
@pytest.mark.parametrize("content", [None, b"{", b"[]"])
def test_without_apply_a_bad_file_gives_the_same_error(command: Command, tmp_path: Path, bad: str, content: bytes | None) -> None:
    add_waiting(command.drive, "DOC_1", "tools_manager", waiting("AAAA", now=command.now))
    add_waiting(command.drive, "DOC_2", "tools_manager")
    path = getattr(command, bad)
    path.write_bytes(content) if content is not None else path.unlink(missing_ok=True)
    before = files_in(tmp_path)
    code, planned = command.tell(mode=())
    assert (command.messages, files_in(tmp_path)) == ([], before)
    if bad == "unanswered_state" and content is None:
        assert (code, thread_ids(planned["told"])) == (0, ["AAAA"])
        return
    assert (code, planned["told"], planned["changed"]) == (2, [], False) and str(path) in json.dumps(planned["errors"])
    assert command.tell()[1]["errors"] == planned["errors"]


@pytest.mark.parametrize("reported", [False, True])
def test_of_owners_who_have_waited_equally_long_the_one_with_the_oldest_thread_is_first(command: Command, reported: bool) -> None:
    hours = {"efficiency_manager": 5, "pia_manager": 90, "tools_manager": 50, "nn-leader": 5}
    for number, (owner, age) in enumerate(hours.items(), start=1):
        add_waiting(command.drive, f"DOC_{number}", owner, waiting(f"for_{owner}", age, now=command.now))
    if reported:
        command.tell()
    command.tell(after=timedelta(days=1))
    assert command.order() == ["pia_manager", "tools_manager", "agent_systems_manager", "efficiency_manager"]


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


@pytest.mark.parametrize("damage", [b"", b"{", b"[]", b'"x"', b'{"caf\xe9": 1}'])
def test_with_a_damaged_state_file_nobody_is_told_and_it_is_kept(command: Command, damage: bytes) -> None:
    finished = thread("OLD", hours=60, now=command.now, text_gone=False)
    add_waiting(command.drive, "DOC_1", "tools_manager", waiting("AAAA", now=command.now), finished=(finished,))
    command.unanswered_state.write_bytes(damage)
    code, output = command.tell()
    assert (code, command.messages, command.unanswered_state.read_bytes(), command.alerts()) == (2, [], damage, [])
    assert "OLD" in ids(output["closed"]) and thread_ids(output["unanswered"]) == ["AAAA"]
    assert str(command.unanswered_state) in json.dumps(output["errors"])


@pytest.mark.parametrize("content", [None, b"", b"{", b"[]", b"\xff", b"{}", b'{"agents": []}', b'{"agents": {}}'])
def test_without_a_usable_list_of_agents_nobody_is_told(command: Command, content: bytes | None) -> None:
    finished = thread("OLD", hours=60, now=command.now, text_gone=False)
    add_waiting(command.drive, "DOC_1", "tools_manager", waiting("AAAA", now=command.now), finished=(finished,))
    good = command.agents_config.read_bytes()
    command.agents_config.write_bytes(content) if content is not None else command.agents_config.unlink()
    assert command.run("--agents_config", str(command.agents_config), "--apply", "--doc", "DOC_2")[0] == 0
    code, output = command.tell()
    assert (code, output["output_state"], output["told"], command.messages, command.alerts()) == (2, "error", [], [], [])
    assert "OLD" in ids(output["closed"]) and thread_ids(output["unanswered"]) == ["AAAA"]
    assert str(command.agents_config) in json.dumps(output["errors"])
    command.agents_config.write_bytes(good)
    assert thread_ids(command.tell()[1]["told"]) == ["AAAA"]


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
