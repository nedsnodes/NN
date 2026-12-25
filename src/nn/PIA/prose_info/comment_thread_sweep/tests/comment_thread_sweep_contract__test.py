"""Tests of comment_thread_sweep against section 4 of prose_info__contract: a thread whose text is gone from the doc needn't wait 48 hours.

run_gdocs is a fake. One test runs the command as a real process, with fake nn-gdocs and python programs.
"""

from __future__ import annotations

import copy
import json
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from nn.PIA.prose_info.comment_thread_sweep.comment_thread_sweep import load_sweep_config, sweep_comment_threads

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


class Drive:
    """A fake nn-gdocs with some docs. later holds what a doc becomes after its first read."""

    def __init__(self, tmp_path: Path) -> None:
        path = tmp_path / "config.json"
        path.write_text(json.dumps(CONFIG))
        self.config = load_sweep_config(path)
        self.docs: dict[str, dict[str, Any]] = {}
        self.later: dict[str, dict[str, Any]] = {}
        self.resolved: list[list[str]] = []

    def add(self, *threads: dict[str, Any], doc_id: str = "DOC", title: str = "A doc", suggestion_threads: tuple[dict[str, Any], ...] = ()) -> None:
        self.docs[doc_id] = {"title": title, "text": "", "suggestions": [], "comments": list(threads), "suggestion_threads": list(suggestion_threads)}

    def run_gdocs(self, arguments: list[str]) -> dict[str, Any]:
        command, target = arguments[:2]
        if command == "list-folder":
            return {"files": [{"id": doc_id, "name": doc["title"], "mimeType": GOOGLE_DOC, "folder": ""} for doc_id, doc in self.docs.items()]}
        if command == "read":
            doc = copy.deepcopy(self.docs[target])
            self.docs[target] = self.later.get(target, self.docs[target])
            return doc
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
    "last reply reopens": thread(replies=[post(CLAUDE, "Done.", 1, "last", commentAction="REOPEN")]),
    "done in small letters": thread(last="done."),
    "Donething": thread(last="Donething."),
    "Not Done": thread(last="Not Done."),
    "a question to the user": thread(last="Question: keep it or cut it"),
    "Deferred": thread(last="Deferred: waits for a pull request."),
    "an earlier reply by a stranger": thread(replies=[post(STRANGER, "Hm.", 2, "r1"), DONE]),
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
SUGGESTIONS = (suggestion("suggest.pending", None, "OPEN"), suggestion("suggest.rejected", None, "REJECTED"), suggestion("suggest.no_time", None))


@pytest.mark.parametrize("comment", BROKEN_RULES.values(), ids=BROKEN_RULES.keys())
def test_a_thread_that_breaks_another_rule_does_not_qualify_though_its_text_is_gone(drive: Drive, comment: dict[str, Any]) -> None:
    drive.add(comment, suggestion_threads=SUGGESTIONS)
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


# The command as a real process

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
