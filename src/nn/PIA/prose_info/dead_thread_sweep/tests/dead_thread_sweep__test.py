"""Tests of dead_thread_sweep against sections 8 and 10 of prose_info__contract.

nn-gdocs is a fake program that keeps its docs in a file. No test reaches Google or the real copies: run always passes the fake and --copies-dir.
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from nn.PIA.prose_info.dead_thread_sweep.dead_thread_sweep import run_dead_thread_sweep_cli

HUMAN, CLAUDE, AGY, STRANGER = "users/1", "users/2", "users/3", "users/9"  # the sweep runs as claude
CONFIG = {"folder_id": "FOLDER", "manifesto_doc_id": "MANIFESTO", "human_user_ids": [HUMAN], "agent_user_ids": {CLAUDE: "claude", AGY: "agy"}}
GOOGLE_DOC = "application/vnd.google-apps.document"
START = datetime.now(UTC)

FAKE_NN_GDOCS = """#!{python} -IS
import datetime, json, pathlib, sys
here = pathlib.Path(__file__).parent
arguments = sys.argv[1:]
with open(here / "calls.jsonl", "a") as calls:
    calls.write(json.dumps(arguments) + "\\n")
if arguments[0] == "--account":
    arguments = arguments[2:]
state = json.loads((here / "state.json").read_text())
docs, plans = state["docs"], state["plans"]
KEYS = dict(comments="commentId", suggestion_threads="suggestionId")

def keep(doc, wanted):
    for name, key in KEYS.items():
        doc[name] = [thread for thread in doc[name] if wanted(thread, thread[key])]

if arguments[0] == "list-folder":
    if arguments[1] != "FOLDER":
        sys.exit("no such folder")
    print(json.dumps(dict(files=[dict(id=i, name=d["title"], mimeType=d["mimeType"], folder="") for i, d in docs.items()])))
elif arguments[0] == "read":
    doc = docs[arguments[1]]
    if doc.pop("fails", False):
        sys.exit("no access")
    if "--include-closed" not in arguments:
        keep(doc, lambda thread, _: thread["status"] == "OPEN")
    print(json.dumps(doc))
elif arguments[0] == "delete-dead-threads":
    _, doc_id, option, thread_id, newest, limit = arguments
    assert newest == "--not-newer-than"
    kind = dict([("--comment-id", "comment"), ("--suggestion-id", "suggestion")])[option]
    saved = [path.read_text() for path in pathlib.Path(state["copies"]).rglob("*.json")]
    with open(here / "saved.jsonl", "a") as log:
        log.write(json.dumps([thread_id, saved]) + "\\n")
    plan, doc = plans.get(thread_id, dict()), docs[doc_id]
    status = plan.get("status", "deleted")
    for thread in doc["comments"] + doc["suggestion_threads"]:
        if thread_id in (thread.get("commentId"), thread.get("suggestionId")):
            thread["replies"] += plan.get("replies", [])
            thread["headPost"].update(plan.get("head", dict()))
            times = [post[name] for post in [thread["headPost"], *thread["replies"]] for name in ("createTime", "updateTime") if name in post]
            if max(map(datetime.datetime.fromisoformat, times)) > datetime.datetime.fromisoformat(limit):
                status = "refused"
    gone = [thread_id] if plan.get("gone", status == "deleted") else []
    keep(doc, lambda _, i: i not in gone + plan.get("others_gone", []))
    for name, threads in plan.get("new", dict()).items():
        doc[name] += threads
    doc.update(plan.get("doc", dict()))
    (here / "state.json").write_text(json.dumps(state))
    result = dict(id=thread_id, kind=kind, status=status, **(dict() if status == "deleted" else dict(reason="because")))
    print(plan.get("prints", json.dumps(dict(threads=[result]))))
    sys.exit(plan.get("exit", dict(deleted=0, refused=1, not_found=1).get(status, 2)))
else:
    sys.exit("unknown command")
"""


def ago(hours: float, now: datetime = START) -> str:
    return (now - timedelta(hours=hours)).isoformat().replace("+00:00", "Z")


def post(user: str, content: str | None = None, hours: float = 50, **more: Any) -> dict[str, Any]:
    """A post, by the calling account if user is claude. Without content, the field is missing, as in a post without words."""
    author = {"user": user, **({"me": True} if user == CLAUDE else {})}
    words = {} if content is None else {"content": content}
    return {"postId": f"post-{hours}", "author": author, **words, "createTime": ago(hours), "updateTime": ago(hours), **more}


def comment(thread_id: str, *replies: dict[str, Any], status: str | None = "RESOLVED", head: dict[str, Any] | None = None, **more: Any) -> dict[str, Any]:
    first = head or post(CLAUDE, "Question: keep this?", 100)
    actions = [{"commentAction": "NO_COMMENT_ACTION_CHANGE", **reply} for reply in replies]
    return {"commentId": thread_id, "status": status, "plainTextQuote": "some text", "text_gone": False, "headPost": first, "replies": actions, **more}


def suggestion(thread_id: str, *replies: dict[str, Any], status: str = "ACCEPTED", head: dict[str, Any] | None = None) -> dict[str, Any]:
    first = head or post(CLAUDE, None, 100)
    return {"suggestionId": thread_id, "status": status, "summaryText": "Add: words", "headPost": first, "replies": list(replies)}


def gone(thread_id: str, *replies: dict[str, Any], **more: Any) -> dict[str, Any]:
    """An open comment thread whose text is gone from the doc."""
    return comment(thread_id, *replies, status="OPEN", **{"text_gone": True, **more})


DONE = post(CLAUDE, "Done.")
DELETED = {**post(HUMAN, None, 45, deleted=True), "author": {}}  # as Google shows a deleted reply: without author and text
RESOLVE = post(HUMAN, None, 40, commentAction="RESOLVE")
ACCEPT, REJECT = post(HUMAN, None, 40, suggestionAction="ACCEPT"), post(HUMAN, None, 40, suggestionAction="REJECT")


def ids(entries: list[dict[str, Any]]) -> list[str]:
    return [entry["id"] for entry in entries]


class World:
    """Some docs, the fake nn-gdocs that serves them, and a folder for the copies."""

    def __init__(self, folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.capsys, self.programs, self.copies = capsys, folder / "programs", folder / "copies"
        self.config = folder / "config.json"
        self.config.write_text(json.dumps(CONFIG))
        self.programs.mkdir()
        self.program = self.programs / "nn-gdocs"
        self.program.write_text(FAKE_NN_GDOCS.format(python=sys.executable))
        self.program.chmod(0o755)
        self.stderr = ""  # what the last run wrote there
        self.docs: dict[str, dict[str, Any]] = {}
        self.plans: dict[str, dict[str, Any]] = {}  # what happens when a thread is to be deleted; by default it is deleted

    def add(self, doc_id: str, *threads: dict[str, Any], title: str | None = None, **more: Any) -> None:
        comments = [thread for thread in threads if "commentId" in thread]
        suggestions = [thread for thread in threads if "suggestionId" in thread]
        base = {"title": title or f"Page {doc_id}", "text": f"The text of {doc_id}.", "suggestions": [], "mimeType": GOOGLE_DOC}
        self.docs[doc_id] = {**base, "comments": comments, "suggestion_threads": suggestions, **more}

    def options(self) -> list[str]:
        return ["--config", str(self.config), "--nn-gdocs-bin", str(self.program), "--copies-dir", str(self.copies)]

    def prepare(self) -> None:
        (self.programs / "state.json").write_text(json.dumps({"docs": self.docs, "plans": self.plans, "copies": str(self.copies)}))
        for log in ("calls.jsonl", "saved.jsonl"):
            (self.programs / log).write_text("")

    def run(self, *arguments: str) -> tuple[int, dict[str, Any]]:
        self.prepare()
        return self.run_on_what_is_left(*arguments)

    def run_on_what_is_left(self, *arguments: str) -> tuple[int, dict[str, Any]]:
        """Run on the docs as the last run left them."""
        code = run_dead_thread_sweep_cli([*self.options(), *arguments])
        captured = self.capsys.readouterr()
        output, self.stderr = json.loads(captured.out), captured.err
        assert "Traceback" not in captured.err
        assert output["output_state"] in {0: ["swept"], 1: ["not_found", "refused"], 2: ["error"]}[code]
        return code, output

    def calls(self) -> list[list[str]]:
        return [json.loads(line) for line in (self.programs / "calls.jsonl").read_text().splitlines()]

    def deletions(self) -> list[str]:
        """The IDs that nn-gdocs was told to delete, in order."""
        return [call[-3] for call in self.calls() if "delete-dead-threads" in call]

    def left(self, doc_id: str) -> set[str]:
        doc = json.loads((self.programs / "state.json").read_text())["docs"][doc_id]
        return {thread["commentId"] for thread in doc["comments"]} | {thread["suggestionId"] for thread in doc["suggestion_threads"]}

    def copied(self) -> list[Path]:
        return sorted(path for path in self.copies.rglob("*") if path.is_file())


@pytest.fixture
def world(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> World:
    return World(tmp_path, capsys)


# Which threads are dead (10.1)

DEAD = {
    "resolved": comment("X", DONE),
    "resolved without words after Done": comment("X", DONE, RESOLVE),
    "resolved, and only its first post has words": comment("X", RESOLVE),
    "resolved after another agent's words": comment("X", post(HUMAN, "Yes."), post(AGY, "Deferred?", 45), RESOLVE),
    "resolved after a reply that was deleted": comment("X", DONE, DELETED, RESOLVE),
    "resolved, with no words at all": comment("X", RESOLVE, head=post(CLAUDE)),
    "accepted": suggestion("suggest.x", ACCEPT),
    "rejected": suggestion("suggest.x", REJECT, status="REJECTED"),
    "accepted after an agent's words": suggestion("suggest.x", post(HUMAN, "Why?", 60), DONE, ACCEPT),
    "text gone and Done": gone("X", DONE),
    "text gone and Done by another agent": gone("X", post(HUMAN, "Is it done?", 60), post(AGY, "Done: moved.")),
    "text gone, an earlier post listed after Done": gone("X", DONE, post(HUMAN, "Is it done?", 60)),
    "the user edited a post before the agent's answer": comment("X", post(HUMAN, "Is it done?", 60, updateTime=ago(55)), DONE),
    "a post of the user without words was edited later": comment("X", post(HUMAN, None, 60, updateTime=ago(45)), DONE),
    "the agent edited its own answer": comment("X", post(HUMAN, "Is it done?", 60), post(CLAUDE, "Done.", updateTime=ago(45))),
    "a post without updateTime": comment("X", {name: value for name, value in DONE.items() if name != "updateTime"}),
}


@pytest.mark.parametrize("thread", DEAD.values(), ids=DEAD.keys())
def test_a_finished_thread_of_the_calling_account_is_dead(world: World, thread: dict[str, Any]) -> None:
    world.add("DOC", thread)
    code, output = world.run()
    assert (code, len(output["dead"]), output["kept"], output["errors"]) == (0, 1, [], [])


def by(me: Any, user: str = CLAUDE) -> dict[str, Any]:
    author = {"user": user} if me is None else {"user": user, "me": me}
    return {**post(CLAUDE, "Question: keep this?", 100), "author": author}


NOT_MINE = {
    "started by the user": comment("NOT_MINE_1", DONE, head=post(HUMAN, "Please fix.", 100)),
    "started by another agent": comment("NOT_MINE_2", DONE, head=post(AGY, "Question?", 100)),
    "me is missing": comment("NOT_MINE_3", DONE, head=by(None)),
    "me is false": comment("NOT_MINE_4", DONE, head=by(False)),
    "me is a word": comment("NOT_MINE_5", DONE, head=by("true")),
    "me is true, but it isn't an agent": comment("NOT_MINE_6", DONE, head=by(True, STRANGER)),
    "me is true, but it is the user": suggestion("suggest.not_mine_3", ACCEPT, head=by(True, HUMAN)),
    "the user's suggestion": suggestion("suggest.not_mine_1", ACCEPT, head=post(HUMAN, None, 100)),
    "another agent's suggestion": suggestion("suggest.not_mine_2", REJECT, status="REJECTED", head=post(AGY, None, 100)),
    "the user's, with its text gone": gone("NOT_MINE_7", DONE, head=post(HUMAN, "Please fix.", 100)),
}
OPEN = {
    "open": comment("OPEN_1", DONE, status="OPEN"),
    "pending": suggestion("suggest.open_1", status="OPEN"),
    "pending, with words": suggestion("suggest.open_2", DONE, status="OPEN"),
    **{f"text_gone is {value!r}": gone(f"OPEN_GONE_{number}", DONE, text_gone=value) for number, value in enumerate([None, False, "true"])},
}
KEPT = {
    "resolved after the user's words": comment("KEPT_1", DONE, post(HUMAN, "Thanks, but why?", 45), RESOLVE),
    "resolved with the user's words": comment("KEPT_2", DONE, post(HUMAN, "No.", 40, commentAction="RESOLVE")),
    "resolved after a stranger's words": comment("KEPT_3", DONE, post(STRANGER, "Hm.", 45), RESOLVE),
    "last words by nobody": comment("KEPT_4", {**DONE, "author": {}}),
    "accepted with the user's words": suggestion("suggest.kept_1", post(HUMAN, "Yes, but shorter.", 40, suggestionAction="ACCEPT")),
    "rejected after the user's words": suggestion("suggest.kept_2", post(HUMAN, "Not like this.", 45), REJECT, status="REJECTED"),
    "the user edited an earlier post after the agent's answer": comment("EDIT_1", post(HUMAN, "Is it done? And that?", 60, updateTime=ago(45)), DONE, RESOLVE),
    "a stranger edited an earlier post": comment("EDIT_2", post(STRANGER, "Hm.", 60, updateTime=ago(45)), DONE),
    "the user edited between the agent's answer and its edit": comment(
        "EDIT_3", post(HUMAN, "And that?", 60, updateTime=ago(45)), post(CLAUDE, "Done.", updateTime=ago(42))
    ),
    "a suggestion's earlier post was edited": suggestion("suggest.edit_1", post(HUMAN, "Why not that?", 60, updateTime=ago(45)), DONE, ACCEPT),
    "text gone, an earlier post was edited": gone("EDIT_4", post(HUMAN, "And that?", 60, updateTime=ago(45)), DONE),
    "text gone, no reply": gone("GONE_1"),
    "text gone, last post by the user": gone("GONE_2", DONE, post(HUMAN, "Done?", 45)),
    "text gone, last post the user's without words": gone("GONE_3", DONE, post(HUMAN, None, 45)),
    "text gone, last post an agent's without words": gone("GONE_4", DONE, post(CLAUDE, None, 45)),
    "text gone, last post by a stranger": gone("GONE_5", post(STRANGER, "Done.")),
    "text gone, a question": gone("GONE_6", post(CLAUDE, "Done. Is that right?")),
    "text gone, done in small letters": gone("GONE_7", post(CLAUDE, "done.")),
    "text gone, Donething": gone("GONE_8", post(CLAUDE, "Donething.")),
    "text gone, Not Done": gone("GONE_9", post(CLAUDE, "Not Done.")),
    "text gone, Suggested": gone("GONE_10", post(CLAUDE, "Suggested: see there.")),
    "text gone, a reply after Done was deleted": gone("GONE_15", DONE, DELETED),
    "text gone, Done was deleted": gone("GONE_11", post(CLAUDE, "Done.", deleted=True)),
    "text gone, Done reopens": gone("GONE_12", post(CLAUDE, "Done.", commentAction="REOPEN")),
    "a reply without createTime": comment("TIME_1", {name: value for name, value in DONE.items() if name != "createTime"}),
    "a createTime that is no time": comment("TIME_2", post(CLAUDE, "Done.", createTime="yesterday")),
    "a first post without createTime": suggestion("suggest.time_1", ACCEPT, head={"author": {"user": CLAUDE, "me": True}}),
    "an updateTime that is no time": comment("TIME_3", post(CLAUDE, "Done.", updateTime="yesterday")),
    "the user's later words listed before Done": comment("ORDER_1", post(HUMAN, "No, wait.", 45), DONE, RESOLVE),
    "text gone, the user's later post listed before Done": gone("ORDER_2", post(HUMAN, "No, wait.", 45), DONE),
    "text gone, Deferred": gone("GONE_13", post(CLAUDE, "Deferred: later.")),
    "text gone, Done?": gone("GONE_14", post(CLAUDE, "Done?")),
    "an updateTime that is a number": suggestion("suggest.time_2", {**ACCEPT, "updateTime": 5}),
}
ALIVE = {**NOT_MINE, **OPEN, **KEPT}


@pytest.mark.parametrize("name", ALIVE)
def test_any_other_thread_is_kept_and_listed_only_if_it_is_finished_and_ours(world: World, name: str) -> None:
    thread = ALIVE[name]
    world.add("DOC", thread, comment("CONTROL", DONE))
    code, output = world.run()
    assert (code, ids(output["dead"])) == (0, ["CONTROL"])
    assert ids(output["kept"]) == ([thread.get("commentId") or thread["suggestionId"]] if name in KEPT else [])
    assert all(isinstance(entry["why"], list) and entry["why"] for entry in output["kept"])


def test_apply_deletes_the_dead_thread_among_all_that_must_be_kept(world: World) -> None:
    world.add("DOC", *ALIVE.values(), comment("CONTROL", DONE))
    code, output = world.run("--apply")
    assert (code, world.deletions(), ids(output["deleted"]), output["stopped"]) == (0, ["CONTROL"], ["CONTROL"], False)
    assert len(world.left("DOC")) == len(ALIVE)


def test_a_status_that_cannot_be_told_keeps_the_thread(world: World) -> None:
    unknown = comment("NO_STATUS", DONE)
    del unknown["status"]
    world.add("DOC", unknown, suggestion("suggest.odd", ACCEPT, status="SOMETHING"), comment("CONTROL", DONE))
    world.run("--apply")
    assert world.deletions() == ["CONTROL"]


NAMES_IT = "Done, see suggest.x for the words."


@pytest.mark.parametrize(
    "other, kept",
    [
        (comment("OTHER", status="OPEN", head=post(HUMAN, NAMES_IT, 100)), True),
        (comment("OTHER", post(HUMAN, "Hm."), post(AGY, NAMES_IT, 45), status="OPEN", head=post(HUMAN, "Fix it.", 100)), True),
        (comment("OTHER", post(AGY, NAMES_IT), post(HUMAN, "Hm.", 45), status="OPEN", head=post(HUMAN, "Fix it.", 100)), True),
        (gone("OTHER", post(CLAUDE, NAMES_IT)), True),
        (suggestion("suggest.other", post(HUMAN, NAMES_IT), status="OPEN"), True),
        (suggestion("suggest.other", status="OPEN", head=post(CLAUDE, NAMES_IT, 100)), True),
        (comment("OTHER", post(CLAUDE, NAMES_IT), head=post(HUMAN, "Fix it.", 100)), False),
        (suggestion("suggest.other", post(CLAUDE, NAMES_IT), ACCEPT, head=post(HUMAN, None, 100)), False),
    ],
)
@pytest.mark.parametrize("status", ["ACCEPTED", "REJECTED"])
def test_a_suggestion_is_kept_while_an_open_thread_names_it(world: World, other: dict[str, Any], kept: bool, status: str) -> None:
    world.add("DOC", suggestion("suggest.x", ACCEPT if status == "ACCEPTED" else REJECT, status=status), other)
    _, output = world.run()
    assert ("suggest.x" in ids(output["kept"]), "suggest.x" in ids(output["dead"])) == (kept, not kept)


@pytest.mark.parametrize("words", ["suggest.x", "suggest.x--or not", "_suggest.x_", "**suggest.x**", "(suggest.x)", "Isn't suggest.x's text too long?"])
def test_the_name_keeps_the_suggestion_wherever_it_stands_in_the_text(world: World, words: str) -> None:
    world.add("DOC", suggestion("suggest.x", ACCEPT), comment("OTHER", status="OPEN", head=post(HUMAN, words, 100)))
    assert ids(world.run()[1]["kept"]) == ["suggest.x"]


def test_a_name_in_another_doc_does_not_keep_a_suggestion(world: World) -> None:
    world.add("DOC_1", suggestion("suggest.x", ACCEPT))
    world.add("DOC_2", comment("OTHER", status="OPEN", head=post(HUMAN, NAMES_IT, 100)))
    assert ids(world.run()[1]["dead"]) == ["suggest.x"]


@pytest.mark.parametrize(
    "arguments, written, edited, dead",
    [
        ([], 0, 0, True),
        (["--min-age-hours", "0"], 0, 0, True),
        (["--min-age-hours", "24"], 23.9, 23.9, False),
        (["--min-age-hours", "24"], 24.1, 24.1, True),
        (["--min-age-hours", "24"], 90, 23.9, False),
        (["--min-age-hours", "0.5"], 0.4, 0.4, False),
        (["--min-age-hours", "0.5"], 0.6, 0.6, True),
    ],
)
def test_the_newest_time_of_any_post_must_be_old_enough(world: World, arguments: list[str], written: float, edited: float, dead: bool) -> None:
    now = datetime.now(UTC)
    newest = post(CLAUDE, "Done.", createTime=ago(written, now), updateTime=ago(edited, now))
    edited_head = comment("HEAD", DONE, head={**post(CLAUDE, "Question?", 100), "updateTime": ago(edited, now)})
    world.add("DOC", comment("REPLY", newest), edited_head, suggestion("suggest.x", {**newest, "suggestionAction": "ACCEPT"}))
    _, output = world.run(*arguments)
    assert sorted(ids(output["dead" if dead else "kept"])) == ["HEAD", "REPLY", "suggest.x"]


# What --apply changes (10.2)


def two_docs(world: World) -> None:
    """Two threads to delete in the first doc, among others that stay, and one in the second."""
    stay = [comment("USERS_OPEN", status="OPEN", head=post(HUMAN, "Fix it.", 90)), comment("USERS_CLOSED", RESOLVE, head=post(HUMAN, "Fix it.", 90))]
    pending = [suggestion("suggest.pending", status="OPEN"), suggestion("suggest.users", ACCEPT, head=post(HUMAN, None, 90))]
    world.add("DOC_1", comment("A1", DONE), suggestion("suggest.a2", ACCEPT), *stay, *pending)
    world.add("DOC_2", comment("B1", DONE))


@pytest.mark.parametrize("arguments", [(), ("--dry-run",)])
def test_without_apply_it_only_lists(world: World, arguments: tuple[str, ...]) -> None:
    two_docs(world)
    code, output = world.run(*arguments)
    assert (code, output["dry_run"], output["changed"], output["stopped"]) == (0, True, True, False)
    assert (ids(output["dead"]), output["deleted"], output["copies"]) == (["A1", "suggest.a2", "B1"], [], [])
    assert (world.deletions(), world.copied()) == ([], [])


def test_a_dry_run_without_a_dead_thread_would_change_nothing(world: World) -> None:
    world.add("DOC", *KEPT.values())
    code, output = world.run()
    assert (code, output["changed"], output["dead"]) == (0, False, [])


def test_apply_deletes_one_thread_in_each_call_and_calls_nothing_else(world: World) -> None:
    two_docs(world)
    code, output = world.run("--apply")
    assert (code, output["dry_run"], output["changed"], output["stopped"], output["errors"]) == (0, False, True, False, [])
    assert ids(output["deleted"]) == ["A1", "suggest.a2", "B1"]
    assert [call[:4] for call in world.calls()] == [
        ["list-folder", "FOLDER"],
        ["read", "DOC_1", "--include-closed", "--link-addresses"],
        ["delete-dead-threads", "DOC_1", "--comment-id", "A1"],
        ["delete-dead-threads", "DOC_1", "--suggestion-id", "suggest.a2"],
        ["read", "DOC_1", "--include-closed", "--link-addresses"],
        ["read", "DOC_2", "--include-closed", "--link-addresses"],
        ["delete-dead-threads", "DOC_2", "--comment-id", "B1"],
        ["read", "DOC_2", "--include-closed", "--link-addresses"],
    ]
    assert world.left("DOC_1") == {"USERS_OPEN", "USERS_CLOSED", "suggest.pending", "suggest.users"}


def test_a_second_run_finds_nothing_left_to_delete(world: World) -> None:
    two_docs(world)
    world.run("--apply")
    deletions, copies = world.deletions(), world.copied()
    code, output = world.run_on_what_is_left("--apply")
    assert (code, output["changed"], output["dead"], output["deleted"], output["errors"]) == (0, False, [], [], [])
    assert deletions and (world.deletions(), world.copied()) == (deletions, copies)


def test_each_deletion_names_the_newest_time_in_that_threads_copy(world: World) -> None:
    edited = comment("EDITED", post(CLAUDE, "Done.", 50, updateTime=ago(30)), head=post(CLAUDE, "Question?", 100))
    head_edited = comment("HEAD_EDITED", DONE, head=post(CLAUDE, "Question?", 90, updateTime=ago(20)))
    world.add("DOC", edited, head_edited, comment("PLAIN", DONE, head=post(CLAUDE, "Question?", 80)), suggestion("suggest.x", ACCEPT))
    world.run("--apply")
    calls = [call for call in world.calls() if call[0] == "delete-dead-threads"]
    newest = {call[3]: datetime.fromisoformat(call[5]) for call in calls}
    expected = {"EDITED": 30, "HEAD_EDITED": 20, "PLAIN": 50, "suggest.x": 40}
    assert all(call[4] == "--not-newer-than" for call in calls)
    assert newest == {thread_id: datetime.fromisoformat(ago(hours)) for thread_id, hours in expected.items()}


@pytest.mark.parametrize("meanwhile", [{"replies": [post(HUMAN, "Wait!", 1)]}, {"replies": [post(CLAUDE, "Done too.", 1)]}, {"head": {"updateTime": ago(1)}}])
def test_a_reply_or_an_edit_after_the_copy_was_saved_keeps_the_thread(world: World, meanwhile: dict[str, Any]) -> None:
    world.add("DOC", comment("A1", DONE), comment("NEWER", post(CLAUDE, "Done.", 0.5)))
    world.plans = {"A1": meanwhile}
    code, output = world.run("--apply")
    assert (code, output["output_state"], ids(output["not_deleted"]), ids(output["deleted"])) == (1, "refused", ["A1"], ["NEWER"])
    assert world.left("DOC") == {"A1"}


def test_the_order_is_title_then_comments_then_suggestions_each_by_start(world: World) -> None:
    def started(hours: float) -> dict[str, Any]:
        return post(CLAUDE, "Question?", hours)

    late_doc = [suggestion("suggest.s2", ACCEPT, head=started(200)), suggestion("suggest.s1", ACCEPT, head=started(300))]
    world.add("DOC_1", *late_doc, comment("C2", DONE, head=started(80)), comment("C1", DONE, head=started(90)), title="B")
    world.add("DOC_2", comment("FIRST", DONE), title="A")
    order = ["FIRST", "C1", "C2", "suggest.s1", "suggest.s2"]
    code, output = world.run("--max-delete", "3")
    assert (code, ids(output["dead"]), ids(output["capped"]), output["max_delete"]) == (0, order[:3], order[3:], 3)
    code, output = world.run("--apply", "--max-delete", "3")
    assert (code, world.deletions(), ids(output["deleted"]), ids(output["capped"])) == (0, order[:3], order[:3], order[3:])
    copied = [thread["id"] for path in world.copied() for thread in json.loads(path.read_text())["threads"]]
    assert sorted(copied) == sorted(order[:3])


def test_one_run_deletes_20_threads_by_default(world: World) -> None:
    world.add("DOC", *(comment(f"T{number}", DONE, head=post(CLAUDE, "Question?", 200 - number)) for number in range(21)))
    _, output = world.run()
    assert (len(output["dead"]), ids(output["capped"]), output["max_delete"], output["min_age_hours"]) == (20, ["T20"], 20, 0)


# The copies


def test_a_copy_of_each_thread_is_saved_before_it_is_deleted(world: World) -> None:
    two_docs(world)
    before = json.loads(json.dumps(world.docs))
    _, output = world.run("--apply")
    assert sorted(output["copies"]) == [str(path) for path in world.copied()] and len(output["copies"]) == 2
    for path, doc_id, threads in zip(world.copied(), ("DOC_1", "DOC_2"), (("A1", "suggest.a2"), ("B1",)), strict=True):
        assert (path.parent, path.suffix, path.stat().st_mode & 0o077) == (world.copies / doc_id, ".json", 0)
        copy = json.loads(path.read_text())
        assert (copy["doc_id"], copy["doc_title"]) == (doc_id, before[doc_id]["title"])
        assert abs(datetime.fromisoformat(copy["saved_at_utc"]) - datetime.now(UTC)) < timedelta(minutes=5)
        originals = {
            thread.get("commentId") or thread["suggestionId"]: thread for name in ("comments", "suggestion_threads") for thread in before[doc_id][name]
        }
        kinds = {name: "suggestion" if name.startswith("suggest.") else "comment" for name in threads}
        assert copy["threads"] == [{"kind": kinds[name], "id": name, "thread": originals[name]} for name in threads]
    for line in (world.programs / "saved.jsonl").read_text().splitlines():
        thread_id, saved = json.loads(line)
        assert any(thread_id == thread["id"] for copy in saved for thread in json.loads(copy)["threads"])


def test_an_empty_copies_dir_is_an_error_and_nothing_is_saved_or_deleted(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    here = world.programs.parent / "here"
    here.mkdir()
    monkeypatch.chdir(here)
    two_docs(world)
    code, output = world.run("--apply", "--copies-dir=")
    assert (code, bool(output["reasons"]), world.deletions(), list(here.iterdir())) == (2, True, [], [])


def test_a_later_run_leaves_the_earlier_copies_alone(world: World) -> None:
    contents: dict[Path, bytes] = {}
    for number in range(3):
        world.add("DOC", comment(f"T{number}", DONE))
        assert world.run("--apply")[0] == 0
        assert all(path.read_bytes() == content for path, content in contents.items())
        contents = {path: path.read_bytes() for path in world.copied()}
        assert len(contents) == number + 1


CHECK_THE_DISK = ["Check the disk and --copies-dir"]
TELL_FIRST = ["Tell prose_info_manager before you run it with --apply again"]


def run_again(doc_id: str) -> list[str]:
    return ["with the same options", f"--dry-run --doc {doc_id}", f"--apply --doc {doc_id}"]


def assert_the_errors_say(output: dict[str, Any], words: list[str], doc_id: str = "DOC_1") -> None:
    """One error has all the words that say what to do next, and no error has those of another case."""
    errors = [entry["error"] for entry in output["errors"]]
    assert any(all(word in error for word in words) for error in errors), errors
    others = [CHECK_THE_DISK, TELL_FIRST, run_again(doc_id)[1:]]
    assert not any(word in error for case in others if not set(case) <= set(words) for word in case for error in errors), errors


def test_when_a_copy_cannot_be_saved_nothing_more_is_deleted_or_read(world: World) -> None:
    for name in ("1", "2", "3"):
        world.add(f"DOC_{name}", comment(f"T{name}", DONE))
    world.copies.mkdir()
    (world.copies / "DOC_2").write_text("a file where the folder should be")
    code, output = world.run("--apply")
    assert (code, output["stopped"], output["changed"], ids(output["deleted"]), world.deletions()) == (2, True, True, ["T1"], ["T1"])
    assert [entry["doc_id"] for entry in output["errors"]] == ["DOC_2"] and "reasons" not in output
    assert_the_errors_say(output, CHECK_THE_DISK, "DOC_2")
    assert not any("DOC_3" in call for call in world.calls())
    assert (world.copies / "DOC_2").read_text() == "a file where the folder should be"


def test_a_copies_folder_that_cannot_be_made_stops_the_run(world: World) -> None:
    two_docs(world)
    world.copies.write_text("a file")
    code, output = world.run("--apply")
    assert (code, output["stopped"], output["changed"], output["deleted"], world.deletions()) == (2, True, False, [], [])
    assert_the_errors_say(output, CHECK_THE_DISK)


# When the run goes on, and when it stops


@pytest.mark.parametrize(
    "plan, code, state",
    [({"status": "refused"}, 1, "refused"), ({"status": "not_found", "gone": True}, 0, "swept"), ({"status": "not_found"}, 0, "swept")],
    ids=str,
)
def test_a_thread_that_is_refused_or_not_found_is_listed_and_the_run_goes_on(world: World, plan: dict[str, Any], code: int, state: str) -> None:
    two_docs(world)
    world.plans = {"A1": plan}
    result, output = world.run("--apply")
    assert (result, output["output_state"], output["stopped"], output["errors"], "reasons" in output) == (code, state, False, [], False)
    assert (ids(output["not_deleted"]), ids(output["deleted"]), output["changed"]) == (["A1"], ["suggest.a2", "B1"], True)
    assert output["not_deleted"][0]["why"] and output["not_deleted"][0]["status"] == plan["status"]


def test_stderr_names_a_refused_thread(world: World) -> None:
    two_docs(world)
    world.plans = {"A1": {"status": "refused"}}
    assert world.run("--apply")[0] == 1
    assert "A1" in world.stderr


def test_an_error_counts_more_than_a_refused_thread(world: World) -> None:
    two_docs(world)
    world.plans = {"A1": {"status": "refused"}, "B1": {"status": "failed"}}
    code, output = world.run("--apply")
    assert (code, output["output_state"], ids(output["not_deleted"]), ids(output["deleted"])) == (2, "error", ["A1"], ["suggest.a2"])


def test_new_threads_and_replies_do_not_stop_the_run(world: World) -> None:
    two_docs(world)
    answered = comment("USERS_OPEN", post(HUMAN, "More.", 0), status="OPEN", head=post(HUMAN, "Fix it.", 90))
    new = {"comments": [answered, comment("NEW", status="OPEN", head=post(HUMAN, "New.", 0))], "suggestion_threads": [suggestion("suggest.new", status="OPEN")]}
    world.plans = {"A1": {"others_gone": ["USERS_OPEN"], "new": new}}
    code, output = world.run("--apply")
    assert (code, output["stopped"], ids(output["deleted"])) == (0, False, ["A1", "suggest.a2", "B1"])


def assert_stopped_after_doc_1(world: World, code: int, output: dict[str, Any], next_step: list[str] | None = None) -> None:
    """next_step is what the error must tell the caller to do: by default, to run it again on this doc."""
    assert (code, output["stopped"], bool(output["errors"]), "reasons" in output) == (2, True, True, False)
    assert output["errors"][0]["doc_id"] == "DOC_1" and output["errors"][0]["error"]
    assert not any("DOC_2" in call for call in world.calls())
    assert world.calls()[-1][:2] == ["read", "DOC_1"] and len([call for call in world.calls() if call[0] == "read"]) == 2
    assert_the_errors_say(output, next_step or run_again("DOC_1"))


@pytest.mark.parametrize(
    "change",
    [
        {"doc": {"text": "The text of DOC_1"}},
        {"doc": {"text": ""}},
        *({"others_gone": [name]} for name in ("USERS_OPEN", "USERS_CLOSED", "suggest.pending", "suggest.users")),
    ],
    ids=str,
)
def test_the_run_stops_when_anything_else_in_the_doc_has_changed(world: World, change: dict[str, Any]) -> None:
    two_docs(world)
    world.plans = {"suggest.a2": change}
    code, output = world.run("--apply")
    assert_stopped_after_doc_1(world, code, output, TELL_FIRST if "others_gone" in change else None)
    assert (output["changed"], ids(output["deleted"])) == (True, ["A1", "suggest.a2"])


@pytest.mark.parametrize("status", ["refused", "failed"])
def test_the_run_stops_when_a_thread_that_was_refused_or_failed_is_gone(world: World, status: str) -> None:
    two_docs(world)
    world.plans = {"A1": {"status": status, "gone": True}}
    code, output = world.run("--apply")
    assert_stopped_after_doc_1(world, code, output, TELL_FIRST)
    assert "A1" not in ids(output["deleted"])


UNCLEAR = [
    {"status": "unknown"},
    {"prints": "not JSON", "exit": 0},
    {"prints": "", "exit": 0},
    {"prints": '{"threads": []}', "exit": 0},
    {"prints": '{"reasons": ["no access"]}', "exit": 2},
]


@pytest.mark.parametrize("plan", [{"status": "failed"}, *UNCLEAR], ids=str)
def test_the_run_stops_at_a_deletion_that_failed_or_is_unclear(world: World, plan: dict[str, Any]) -> None:
    two_docs(world)
    world.plans = {"A1": {**plan, "gone": False}}
    code, output = world.run("--apply")
    assert_stopped_after_doc_1(world, code, output)
    assert (world.deletions(), output["changed"], output["deleted"], output["not_deleted"]) == (["A1"], False, [], [])
    assert "A1" in [entry.get("id") for entry in output["errors"]]


@pytest.mark.parametrize("plan", UNCLEAR, ids=str)
def test_a_thread_with_an_unclear_result_counts_as_deleted_if_it_is_gone(world: World, plan: dict[str, Any]) -> None:
    two_docs(world)
    world.plans = {"A1": {**plan, "gone": True}}
    code, output = world.run("--apply")
    assert_stopped_after_doc_1(world, code, output)
    assert (world.deletions(), output["changed"], ids(output["deleted"])) == (["A1"], True, ["A1"])


def test_the_run_stops_when_a_thread_is_still_there_although_nn_gdocs_said_deleted(world: World) -> None:
    two_docs(world)
    world.plans = {"A1": {"status": "deleted", "gone": False}}
    code, output = world.run("--apply")
    assert_stopped_after_doc_1(world, code, output)
    assert (output["changed"], ids(output["deleted"]), output["not_deleted"]) == (True, ["suggest.a2"], [])
    assert "A1" in [entry.get("id") for entry in output["errors"]]


def test_the_run_stops_when_the_doc_cannot_be_read_after_the_deletions(world: World) -> None:
    two_docs(world)
    world.plans = {"suggest.a2": {"doc": {"fails": True}}}
    code, output = world.run("--apply")
    assert_stopped_after_doc_1(world, code, output)
    assert (output["changed"], ids(output["deleted"])) == (True, ["A1", "suggest.a2"])


@pytest.mark.parametrize("change", [{"others_gone": ["USERS_OPEN"]}, {"doc": {"text": "Other text."}}, {"doc": {"fails": True}}], ids=str)
def test_an_unclear_deletion_has_an_error_of_its_own_when_the_doc_changed_or_is_unreadable_too(world: World, change: dict[str, Any]) -> None:
    two_docs(world)
    world.plans = {"A1": {"status": "unknown", "gone": False, **change}}
    code, output = world.run("--apply")
    assert_stopped_after_doc_1(world, code, output, TELL_FIRST if "others_gone" in change else None)
    assert output["deleted"] == [] and "A1" in [entry.get("id") for entry in output["errors"]]


@pytest.mark.parametrize("unclear, deleted, changed", [("A1", [], None), ("suggest.a2", ["A1"], True)])
def test_changed_is_null_when_nobody_knows_whether_anything_was_deleted(world: World, unclear: str, deleted: list[str], changed: bool | None) -> None:
    two_docs(world)
    world.plans = {unclear: {"status": "unknown", "gone": True, "doc": {"fails": True}}}
    code, output = world.run("--apply")
    assert_stopped_after_doc_1(world, code, output)
    assert (ids(output["deleted"]), output["changed"]) == (deleted, changed)


def test_a_doc_that_cannot_be_read_is_an_error_and_the_next_doc_is_done(world: World) -> None:
    two_docs(world)
    world.docs["DOC_1"]["fails"] = True
    code, output = world.run("--apply")
    assert (code, output["stopped"], ids(output["deleted"]), "reasons" in output) == (2, False, ["B1"], False)
    assert [(entry["doc_id"], entry["doc_title"]) for entry in output["errors"]] == [("DOC_1", "Page DOC_1")] and output["errors"][0]["error"]


# Which docs, the output, and bad values


@pytest.mark.parametrize("chosen", [[], ["MANIFESTO", "ABOUT", "SKIPPED_ID", "SKIPPED_TITLE", "DOC"]])
def test_some_docs_are_never_touched_even_when_they_are_named(world: World, chosen: list[str]) -> None:
    world.config.write_text(json.dumps({**CONFIG, "skip_doc_ids": ["SKIPPED_ID"], "skip_doc_titles": ["Private"]}))
    titles = {"MANIFESTO": "Renamed", "ABOUT": "What is NedsNodes (NN)", "SKIPPED_ID": "A page", "SKIPPED_TITLE": "Private", "DOC": "Z"}
    for doc_id, title in titles.items():
        world.add(doc_id, comment(f"IN_{doc_id}", DONE), title=title)
    world.add("SHEET", comment("IN_SHEET", DONE), mimeType="application/vnd.google-apps.spreadsheet")
    code, output = world.run("--apply", *(word for doc_id in chosen for word in ("--doc", doc_id)))
    assert (code, world.deletions()) == (0, ["IN_DOC"])
    assert {"MANIFESTO", "ABOUT", "SKIPPED_ID", "SKIPPED_TITLE"} <= {entry["doc_id"] for entry in output["skipped_docs"]}
    assert (output["counts"]["docs_scanned"], output["counts"]["docs_skipped"]) == (1, len(output["skipped_docs"]))


@pytest.mark.parametrize(
    "name", ["DOC_2", "https://docs.google.com/document/d/DOC_2/edit?tab=t.0#heading=h.1", "https://docs.google.com/document/u/0/d/DOC_2/edit"]
)
def test_doc_limits_the_run_to_the_docs_named_by_id_or_address(world: World, name: str) -> None:
    two_docs(world)
    code, output = world.run("--apply", "--doc", name)
    assert (code, ids(output["deleted"])) == (0, ["B1"])
    assert not any("DOC_1" in call for call in world.calls())


@pytest.mark.parametrize("other", ["ELSEWHERE", "SHEET"])
def test_a_doc_outside_the_folder_stops_the_command_before_it_does_anything(world: World, other: str) -> None:
    two_docs(world)
    world.add("SHEET", mimeType="application/vnd.google-apps.spreadsheet")
    code, output = world.run("--apply", "--doc", "DOC_1", "--doc", other)
    assert (code, world.deletions(), world.copied()) == (1, [], [])
    assert other in " ".join(output["reasons"])


def test_the_account_is_passed_on_only_when_it_is_given(world: World) -> None:
    two_docs(world)
    world.run("--apply", "--account", "claude")
    assert world.deletions() and all(call[:2] == ["--account", "claude"] for call in world.calls())
    world.run("--apply")
    assert world.deletions() and not any("--account" in call for call in world.calls())


def test_the_output_describes_every_thread_and_counts_each_list(world: World) -> None:
    two_docs(world)
    world.docs["DOC_1"]["comments"].append(KEPT["text gone, no reply"])
    world.plans = {"A1": {"status": "refused"}}
    _, output = world.run("--apply", "--max-delete", "2", "--min-age-hours", "1.5")
    lists = {name: output[name] for name in ("dead", "capped", "deleted", "not_deleted", "kept", "errors")}
    assert {name: len(entries) for name, entries in lists.items()} == {"dead": 2, "capped": 1, "deleted": 1, "not_deleted": 1, "kept": 1, "errors": 0}
    assert output["counts"] == {"docs_scanned": 2, "docs_skipped": 0, **{name: len(entries) for name, entries in lists.items()}}
    for entry in (entry for entries in lists.values() for entry in entries):
        assert entry["doc_title"] == f"Page {entry['doc_id']}" and isinstance(entry["preview"], str)
        assert entry["kind"] == ("suggestion" if entry["id"].startswith("suggest.") else "comment")
    assert (output["max_delete"], output["min_age_hours"]) == (2, 1.5)
    assert abs(datetime.fromisoformat(output["run_at_utc"]) - datetime.now(UTC)) < timedelta(minutes=5)


def test_the_preview_is_the_start_of_the_first_post_or_of_the_suggestion(world: World) -> None:
    long = "".join(f"word{number} " for number in range(100))
    first = [comment("SHORT", DONE), comment("LONG", DONE, head=post(CLAUDE, long, 90))]
    world.add("DOC", *first, suggestion("suggest.short", ACCEPT), {**suggestion("suggest.long", ACCEPT), "summaryText": long})
    previews = {entry["id"]: entry["preview"] for entry in world.run()[1]["dead"]}
    assert (previews["SHORT"], previews["suggest.short"]) == ("Question: keep this?", "Add: words")
    for preview in (previews["LONG"], previews["suggest.long"]):
        assert len(preview) <= 120 and preview.startswith("word0 word1 ")


@pytest.mark.parametrize(
    "arguments",
    [
        *(("--max-delete", value) for value in ("0", "-1", "1.5", "x", "")),
        *(("--min-age-hours", value) for value in ("-1", "-0.1", "nan", "inf", "x", "")),
        ("--folder", "EMPTY"),
        ("--nn-gdocs-bin", "/nowhere/nn-gdocs"),
    ],
)
def test_a_bad_value_or_no_list_of_docs_is_an_error_and_nothing_is_done(world: World, arguments: tuple[str, str]) -> None:
    two_docs(world)
    code, output = world.run("--apply", "=".join(arguments))
    assert (code, bool(output["reasons"]), world.deletions(), world.copied()) == (2, True, [], [])


@pytest.mark.parametrize(
    "change", [{"manifesto_doc_id": None}, {"human_user_ids": None}, {"agent_user_ids": None}, {"agent_user_ids": {HUMAN: "agy"}}, {"agent_user_ids": [CLAUDE]}]
)
def test_a_bad_config_is_an_error_and_nothing_is_done(world: World, change: dict[str, Any]) -> None:
    two_docs(world)
    world.config.write_text(json.dumps({name: value for name, value in {**CONFIG, **change}.items() if value is not None}))
    code, output = world.run("--apply")
    assert (code, world.deletions(), world.copied()) == (2, [], [])
    assert any(name in " ".join(output["reasons"]) for name in change)


@pytest.mark.parametrize("content", [None, b"{", b"[]", b"\xff\xfe\x00"])
def test_a_config_that_cannot_be_read_is_an_error(world: World, content: bytes | None) -> None:
    two_docs(world)
    world.config.write_bytes(content) if content else world.config.unlink()
    code, output = world.run("--apply")
    assert (code, world.deletions()) == (2, []) and "config.json" in " ".join(output["reasons"])


def test_the_folder_option_wins_over_the_config(world: World) -> None:
    two_docs(world)
    world.config.write_text(json.dumps({**CONFIG, "folder_id": "ANOTHER"}))
    assert world.run()[0] == 2
    assert world.run("--folder", "FOLDER")[0] == 0


@pytest.mark.parametrize("arguments, code", [(["--help"], 0), (["--dry-run", "--apply"], 2), (["--no-such-option"], 2), (["--ap"], 2), (["--max", "3"], 2)])
def test_help_and_a_bad_argument_print_no_json_and_do_nothing(world: World, arguments: list[str], code: int) -> None:
    two_docs(world)
    world.prepare()
    with pytest.raises(SystemExit) as stopped:
        run_dead_thread_sweep_cli([*world.options(), *arguments])
    assert stopped.value.code == code and "output_state" not in world.capsys.readouterr().out
    assert (world.calls(), world.copied()) == ([], [])


def test_the_command_runs_as_a_module(world: World) -> None:
    two_docs(world)
    world.prepare()
    command = [sys.executable, "-m", "nn.PIA.prose_info.dead_thread_sweep", *world.options(), "--apply"]
    done = subprocess.run(command, check=False, capture_output=True, text=True, timeout=60)
    assert (done.returncode, ids(json.loads(done.stdout)["deleted"])) == (0, ["A1", "suggest.a2", "B1"])
