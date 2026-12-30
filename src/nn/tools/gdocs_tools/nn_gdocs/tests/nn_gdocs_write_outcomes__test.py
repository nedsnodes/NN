"""tools__contract, sections 1, 2 and 4: what a caller is told when a write gets no clear answer, is refused, or meets someone else's change."""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest

HEADER = "Owner: x · #edit\n"
SUGGEST_HEADER = "Owner: x · #suggest\n"
URL = "https://example.com/"
MAY_HAVE_LANDED = re.compile(r"\b(may|might|could) have\b", re.IGNORECASE)


@dataclass(frozen=True)
class WritingCommand:
    name: str
    argv: list[str]  # after the doc
    tool: str | None  # its MCP tool, if it has one
    tool_arguments: dict[str, Any]


def _write(name: str, argv: list[str], tool: str | None = None, **tool_arguments: Any) -> WritingCommand:
    return WritingCommand(name, argv, tool, tool_arguments)


CHANGES = [{"op": "replace", "find": "beta", "text": "NEW"}]
FINDING_COMMANDS = [
    _write("edit-replace", ["--find", "beta", "--replace", "NEW"], "gdocs_edit_replace", find="beta", replace="NEW"),
    _write("edit-insert", ["--after", "beta", "--text", "NEW"]),
    _write("edit-link", ["--text", "beta", "--url", URL]),
    _write("suggest-replace", ["--find", "beta", "--replace", "NEW"]),
    _write("suggest-insert", ["--after", "beta", "--text", "NEW"], "gdocs_suggest_insert", after="beta", text="NEW"),
    _write("comment", ["--quote", "beta", "--text", "Why?"]),
]
WRITING_COMMANDS = [
    *FINDING_COMMANDS,
    _write("format-tables", []),
    _write("edit-append", ["--text", "NEW"], "gdocs_edit_append", text="NEW"),
    _write(
        "edit-replace-all", ["--text", "NEW", "--expected-revision-id", "rev-1"], "gdocs_overwrite_body_below_rule", text="NEW", expected_revision_id="rev-1"
    ),
    _write("reply", ["--comment-id", "comment.a", "--text", "Done"], "gdocs_reply", comment_id="comment.a", text="Done"),
    _write("accept-suggestion", ["--suggestion-id", "suggest.a"], "gdocs_accept_suggestion", suggestion_ids=["suggest.a"]),
    _write("reject-suggestion", ["--suggestion-id", "suggest.a"], "gdocs_reject_suggestion", suggestion_id="suggest.a"),
    _write("delete-suggestion", ["--suggestion-id", "suggest.a"], "gdocs_delete_suggestion", suggestion_id="suggest.a"),
    _write("rename", ["--title", "NN Test — new"]),
    _write("trash", []),
]
each_writing_command = pytest.mark.parametrize("command", WRITING_COMMANDS, ids=lambda c: c.name)
NO_CLEAR_ANSWER = [httpx.ReadTimeout, httpx.ReadError, httpx.RemoteProtocolError, 500, 503]


def _name(value: Any) -> str:
    return getattr(value, "__name__", str(value))


def _names_the_cause(reason: str, failure: Any) -> bool:
    """The reason gives the HTTP status, or the type of the exception when there was no answer at all."""
    return re.search(rf"\b{_name(failure)}\b", reason) is not None


@pytest.fixture
def doc(google, monkeypatch):
    """A doc that every writing command has something to change in."""
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    doc = google.add(
        google.text(HEADER),
        google.horizontal_line(),
        google.text("First words.\nA beta here"),
        google.text(" and more", inserted_by="suggest.a"),
        google.text(".\n"),
        google.table(["Name", "Meaning"], ["one", "A much longer explanation of what the first thing is for."]),
        google.text("End.\n"),
        title="NN Test — old",
    )
    doc.add_thread("suggestion", "suggest.a", "Agent")
    doc.add_thread("comment", "comment.a", "Agent")
    return doc


@each_writing_command
def test_each_command_here_does_write_when_google_answers(google, run_command, doc, command) -> None:
    before = doc.snapshot()
    result = run_command(command.name, google.doc_id, *command.argv)
    assert result.exit_code == 0 and result.out["changed"] is True, result
    assert doc.snapshot() != before


@each_writing_command
@pytest.mark.parametrize("failure", NO_CLEAR_ANSWER, ids=_name)
def test_a_write_with_no_clear_answer_says_that_it_may_have_landed(google, run_command, run_mcp_tool, doc, command, failure) -> None:
    google.write_failure = failure
    result = run_command(command.name, google.doc_id, *command.argv)
    assert (result.state, result.exit_code) == ("error", 2), result
    assert MAY_HAVE_LANDED.search(result.reasons) and re.search(r"\bread\b", result.reasons, re.IGNORECASE), result.reasons
    assert _names_the_cause(result.reasons, failure), result
    if command.tool:
        tool_result = run_mcp_tool(command.tool, doc_id_or_url=google.doc_id, **command.tool_arguments)
        assert MAY_HAVE_LANDED.search(tool_result.get("raised", "")), tool_result
        assert re.search(r"\bread\b", tool_result["raised"], re.IGNORECASE) and _names_the_cause(tool_result["raised"], failure), tool_result
    assert google.writes_received == (2 if command.tool else 1) and not google.waits  # one by the command, one by the tool


@each_writing_command
@pytest.mark.parametrize("failure", [httpx.ReadTimeout, 503], ids=_name)
def test_a_write_that_landed_without_an_answer_is_not_sent_again(google, run_command, doc, command, failure) -> None:
    google.write_failure, google.write_lands = failure, True
    before = doc.snapshot()
    result = run_command(command.name, google.doc_id, *command.argv)
    assert result.state == "error" and MAY_HAVE_LANDED.search(result.reasons), result
    assert doc.snapshot() != before and google.writes_received == 1


@each_writing_command
@pytest.mark.parametrize("status", [400, 403])
def test_a_write_that_google_clearly_refuses_does_not_say_that_it_may_have_landed(google, run_command, run_mcp_tool, doc, command, status) -> None:
    google.write_failure = status
    before = doc.snapshot()
    result = run_command(command.name, google.doc_id, *command.argv)
    assert result.exit_code != 0 and not MAY_HAVE_LANDED.search(result.reasons), result
    if command.tool:
        tool_result = run_mcp_tool(command.tool, doc_id_or_url=google.doc_id, **command.tool_arguments)
        assert "raised" in tool_result or tool_result["output_state"] != "ok", tool_result
        assert not MAY_HAVE_LANDED.search(json.dumps(tool_result)), tool_result
    assert doc.snapshot() == before


def _says_that_google_did_not_save_it(words: str) -> bool:
    named = "commentUpdateState" in words and "ALL_FAILED_UNKNOWN_REASON" in words
    return named and MAY_HAVE_LANDED.search(words) is not None and re.search(r"\bread\b", words, re.IGNORECASE) is not None


@pytest.mark.parametrize("name", ["comment", "suggest-replace", "doc_change_list_apply"])
def test_a_comment_or_suggestion_that_google_did_not_save_is_no_clear_answer(google, run_command, doc, tmp_path, name) -> None:
    """Google answers with HTTP 200, and only commentUpdateState says it."""
    google.write_failure = "NOT_SAVED"
    path = tmp_path / "changes.json"
    path.write_text(json.dumps(CHANGES))
    argv = {command.name: command.argv for command in FINDING_COMMANDS}.get(name) or ["--changes", str(path), "--mode", "suggest"]
    result = run_command(name, google.doc_id, *argv)
    assert (result.state, result.exit_code) == ("error", 2) and _says_that_google_did_not_save_it(result.reasons), result
    assert "changes" not in result.out and google.writes_received == 1, result


def test_suggestions_that_google_did_not_save_leave_the_other_doc_applied(google, run_mcp_tool) -> None:
    first = google.add(google.text(SUGGEST_HEADER + "A beta.\n"))
    second = google.add(google.text(SUGGEST_HEADER + "B beta.\n"), doc_id="SecondDoc_abcdefghijklmnopqrstuvwxyz")
    google.before_write = lambda: setattr(google, "write_failure", "NOT_SAVED" if google.writes_received == 1 else None)
    out = run_mcp_tool("gdocs_doc_change_list_apply", changes=[CHANGES[0] | {"doc": doc.doc_id} for doc in (first, second)])
    failed, applied = out["docs"]
    assert (failed["output_state"], failed["changed"]) == ("error", None) and _says_that_google_did_not_save_it(" ".join(failed["reasons"])), out
    assert (applied["output_state"], applied["changed"], out["output_state"]) == ("applied", True, "error"), out
    assert google.writes_received == 2 and "B NEW." in second.view(), out


def test_header_changes_are_unverified_when_google_says_that_it_did_not_save_their_write(google, run_mcp_tool) -> None:
    google.add(google.text(SUGGEST_HEADER + "A beta here.\n"))
    google.after_write = lambda: setattr(google, "write_failure", "NOT_SAVED")  # the suggestions are written first
    header_change = {"op": "replace", "find": "Owner: x", "text": "Owner: y"}
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[header_change, *CHANGES])
    assert out["output_state"] == "error" and [change["status"] for change in out["changes"]] == ["unverified", "applied"], out
    assert re.search(r"\bread\b", " ".join(out["reasons"]), re.IGNORECASE) and google.writes_received == 2, out


@pytest.mark.parametrize("failure", NO_CLEAR_ANSWER, ids=_name)
def test_a_doc_change_list_with_no_clear_answer_says_that_it_may_have_landed(google, run_mcp_tool, doc, failure) -> None:
    google.write_failure = failure
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=CHANGES)
    assert out.get("output_state", "error") == "error", out
    assert MAY_HAVE_LANDED.search(json.dumps(out)) and re.search(r"\bread\b", json.dumps(out), re.IGNORECASE), out
    assert _names_the_cause(json.dumps(out), failure) and google.writes_received == 1, out


@pytest.mark.parametrize("status", [400, 403])
def test_a_doc_change_list_that_google_clearly_refuses_does_not_say_that_it_may_have_landed(google, run_mcp_tool, doc, status) -> None:
    google.write_failure = status
    before = doc.snapshot()
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=CHANGES)
    assert out.get("output_state", "error") == "error" and not MAY_HAVE_LANDED.search(json.dumps(out)), out
    assert doc.snapshot() == before


@pytest.mark.parametrize("from_markdown", [False, True])
@pytest.mark.parametrize("failure", NO_CLEAR_ANSWER, ids=_name)
def test_create_with_no_clear_answer_says_to_look_for_the_title_in_the_folder(google, run_command, tmp_path, failure, from_markdown) -> None:
    google.write_failure = failure
    page = tmp_path / "page.md"
    page.write_text("# Page\n")
    result = run_command("create", "--title", "Fresh page", *(["--from-md", str(page)] if from_markdown else []))
    assert (result.state, result.exit_code) == ("error", 2), result
    words = result.reasons
    assert MAY_HAVE_LANDED.search(words) and "title" in words.lower() and "folder" in words.lower(), words
    assert _names_the_cause(words, failure) and google.writes_received == 1, words


@pytest.mark.parametrize("status", [400, 403])
def test_create_that_google_clearly_refuses_does_not_say_that_it_may_have_landed(google, run_command, status) -> None:
    google.write_failure = status
    result = run_command("create", "--title", "Fresh page")
    assert (result.state, result.exit_code) == ("error", 2) and not MAY_HAVE_LANDED.search(result.reasons), result


@pytest.mark.parametrize("failure", [httpx.ReadTimeout, 503], ids=_name)
def test_a_new_doc_whose_answer_was_lost_is_not_made_twice(google, run_command, failure) -> None:
    google.write_failure, google.write_lands = failure, True
    result = run_command("create", "--title", "Fresh page")
    assert result.state == "error" and MAY_HAVE_LANDED.search(result.reasons), result
    assert [doc.title for doc in google.docs.values()] == ["Fresh page"] and google.writes_received == 1


@pytest.mark.parametrize("failure", [httpx.ReadTimeout, 503], ids=_name)
def test_a_doc_change_list_whose_answer_was_lost_is_not_sent_twice(google, run_mcp_tool, failure) -> None:
    first = google.add(google.text(HEADER + "A beta.\n"))
    second = google.add(google.text(HEADER + "B beta.\n"), doc_id="SecondDoc_abcdefghijklmnopqrstuvwxyz")

    def lose_only_the_first_answer() -> None:
        google.write_failure = failure if google.writes_received == 1 else None

    google.before_write, google.write_lands = lose_only_the_first_answer, True
    out = run_mcp_tool("gdocs_doc_change_list_apply", changes=[CHANGES[0] | {"doc": doc.doc_id} for doc in (first, second)])
    assert google.writes_received == 2 and "A NEW." in first.view() and "B NEW." in second.view(), out
    states = {d["document_id"]: (d["output_state"], d["changed"]) for d in out["docs"]}
    assert states == {first.doc_id: ("error", None), second.doc_id: ("applied", True)} and out["output_state"] == "error", out


def _sweep(google, run_sweep_resolve):
    thread = ["--comment_id", "comment.a", "--last_reply_post_id", "post.a", "--text", "Auto-resolved by comment-thread-sweep: settled."]
    return run_sweep_resolve(google.doc_id, *thread)


@pytest.fixture
def settled_doc(google):
    doc = google.add(google.text(HEADER), google.text("Text.\n"))
    doc.add_thread("comment", "comment.a", "The user")
    author = {"displayName": "Agent", "me": True}
    doc.comments[0]["replies"].append({"author": author, "content": "Done: fixed.", "createTime": "2026-01-01T00:00:00Z", "postId": "post.a"})
    return doc


def test_the_sweep_closes_a_settled_thread_when_google_answers(google, run_sweep_resolve, settled_doc) -> None:
    result = _sweep(google, run_sweep_resolve)
    assert (result.state, result.exit_code) == ("ok", 0), result
    assert settled_doc.comments[0]["status"] == "RESOLVED"


@pytest.mark.parametrize("failure", NO_CLEAR_ANSWER, ids=_name)
def test_the_sweep_with_no_clear_answer_says_that_it_may_have_landed(google, run_sweep_resolve, settled_doc, failure) -> None:
    google.write_failure = failure
    result = _sweep(google, run_sweep_resolve)
    assert (result.state, result.exit_code) == ("error", 2) and MAY_HAVE_LANDED.search(result.reasons), result
    assert _names_the_cause(result.reasons, failure) and google.writes_received == 1, result.reasons


@pytest.mark.parametrize("failure", NO_CLEAR_ANSWER, ids=_name)
def test_the_sweep_that_can_not_read_claims_no_change(google, run_sweep_resolve, settled_doc, failure) -> None:
    google.read_failure = failure
    result = _sweep(google, run_sweep_resolve)
    assert (result.state, result.exit_code) == ("error", 2) and not MAY_HAVE_LANDED.search(result.reasons), result
    assert google.writes_received == 0 and settled_doc.comments[0]["status"] == "OPEN"


@pytest.mark.parametrize("status", [400, 403])
def test_the_sweep_that_google_clearly_refuses_does_not_say_that_it_may_have_landed(google, run_sweep_resolve, settled_doc, status) -> None:
    google.write_failure = status
    result = _sweep(google, run_sweep_resolve)
    assert (result.state, result.exit_code) == ("error", 2) and not MAY_HAVE_LANDED.search(result.reasons), result


@pytest.mark.parametrize("command", [c for c in WRITING_COMMANDS if c.name in ("format-tables", "edit-replace-all")], ids=lambda c: c.name)
def test_a_write_that_can_not_be_tied_to_a_version_is_an_error(google, run_command, doc, command) -> None:
    """Google hides the revision ID from an account that may not edit the doc."""
    doc.hides_revision = True
    result = run_command(command.name, google.doc_id, *command.argv)
    assert (result.state, result.exit_code, google.writes_received) == ("error", 2, 0), result


SOMEONE_ELSES_CHANGES = {
    "moves_the_text": lambda doc: doc.someone_inserts("First", "Another line.\n"),
    "adds_the_same_text_above": lambda doc: doc.someone_inserts("First", "A beta that came later.\n"),
    "changes_text_below": lambda doc: doc.someone_inserts("End", "Nearly the "),
    "deletes_the_text": lambda doc: doc.someone_deletes("beta"),
}


TIED_TO_A_VERSION = [*FINDING_COMMANDS, *(c for c in WRITING_COMMANDS if c.name in ("format-tables", "edit-replace-all"))]


@pytest.mark.parametrize(
    ("command", "through_mcp"),
    [*((c, False) for c in TIED_TO_A_VERSION), *((c, True) for c in TIED_TO_A_VERSION if c.tool)],
    ids=[*(c.name for c in TIED_TO_A_VERSION), *(c.tool for c in TIED_TO_A_VERSION if c.tool)],
)
@pytest.mark.parametrize("change", SOMEONE_ELSES_CHANGES.values(), ids=SOMEONE_ELSES_CHANGES)
def test_a_doc_that_changed_after_the_read_is_a_conflict_and_nothing_is_written(google, run_command, run_mcp_tool, doc, command, change, through_mcp) -> None:
    after_their_change = []

    def someone_changes_the_doc() -> None:
        if not after_their_change:
            change(doc)
            after_their_change.append(doc.snapshot())

    google.before_write = someone_changes_the_doc
    if through_mcp:
        out = run_mcp_tool(command.tool, doc_id_or_url=google.doc_id, **command.tool_arguments)
        assert out.get("output_state") == "conflict" and out["reasons"], out
    else:
        result = run_command(command.name, google.doc_id, *command.argv)
        assert (result.state, result.exit_code) == ("conflict", 1), result
    assert after_their_change == [doc.snapshot()]


@pytest.mark.parametrize(
    "change",
    [lambda doc: doc.someone_replies("comment.a", "Wait, not yet."), lambda doc: doc.someone_inserts("Text", "More ")],
    ids=["reply_in_the_thread", "other_text"],
)
def test_the_sweep_closes_nothing_when_the_doc_changed_after_its_read(google, run_sweep_resolve, settled_doc, change) -> None:
    after_their_change = []

    def someone_changes_the_doc() -> None:
        if not after_their_change:
            change(settled_doc)
            after_their_change.append(settled_doc.snapshot())

    google.before_write = someone_changes_the_doc
    result = _sweep(google, run_sweep_resolve)
    assert (result.state, result.exit_code) == ("conflict", 1) and result.reasons, result
    assert after_their_change == [settled_doc.snapshot()] and settled_doc.comments[0]["status"] == "OPEN"


BODY = "First words.\nA beta here.\nLast words.\n"
CHANGES_TO_CHECK = {
    "replace": ({"op": "replace", "find": "beta", "text": "NEW"}, "NEW"),
    "insert_after": ({"op": "insert_after", "find": "beta", "text": " NEW"}, "NEW"),
    "append": ({"op": "append", "text": "\nNEW"}, "NEW"),
}
MOVES = {
    "paragraph_added_above": lambda doc: doc.someone_inserts("First", "Someone's new paragraph.\n"),
    "words_added_above": lambda doc: doc.someone_inserts("words", "few 😀 "),
    "paragraph_deleted_above": lambda doc: doc.someone_deletes("First words.\n"),
}


@pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER], ids=["edit_doc", "suggest_doc"])
@pytest.mark.parametrize("move", MOVES.values(), ids=MOVES)
@pytest.mark.parametrize("op", CHANGES_TO_CHECK)
def test_a_change_that_only_moved_is_applied(google, run_mcp_tool, op, move, header) -> None:
    change, new_text = CHANGES_TO_CHECK[op]
    doc = google.add(google.text(header), google.text(BODY))
    google.after_write = lambda: move(doc)
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[change])
    assert out["output_state"] == "applied" and out["changes"][0]["status"] == "applied", out
    assert new_text in doc.view()


@pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER], ids=["edit_doc", "suggest_doc"])
@pytest.mark.parametrize("move", MOVES.values(), ids=MOVES)
def test_a_change_that_only_moved_is_applied_when_an_older_copy_exists(google, run_mcp_tool, move, header) -> None:
    doc = google.add(google.text(header), google.text(BODY + "An old NEW.\n"))
    google.after_write = lambda: move(doc)
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=CHANGES)
    assert out["output_state"] == "applied" and out["changes"][0]["status"] == "applied", out


@pytest.mark.parametrize("move", [None, *MOVES.values()], ids=["nothing_moved", *MOVES])
@pytest.mark.parametrize("copy_is", ["above", "below"])
@pytest.mark.parametrize("op", CHANGES_TO_CHECK)
def test_an_older_copy_of_the_text_does_not_count_as_the_change(google, run_command, tmp_path, op, copy_is, move) -> None:
    change, _ = CHANGES_TO_CHECK[op]
    old_copy = "Old copy: NEW.\n"
    body = BODY.replace("A beta", old_copy + "A beta") if copy_is == "above" else BODY.replace("Last", old_copy + "Last")
    doc = google.add(google.text(HEADER), google.text(body))

    def someone_removes_the_change() -> None:
        kept_text = doc.view()
        position = kept_text.rindex("NEW") if op == "append" or copy_is == "above" else kept_text.index("NEW")
        del doc.tokens[position + 1 : position + 4]
        doc.revision += 1
        if move:
            move(doc)

    google.after_write = someone_removes_the_change
    changes = tmp_path / "changes.json"
    changes.write_text(json.dumps([change]))
    result = run_command("doc_change_list_apply", google.doc_id, "--changes", str(changes))
    assert old_copy in doc.view() and doc.view().count("NEW") == 1, doc.view()
    assert (result.state, result.exit_code) == ("partly_applied", 1), result
    assert result.out["changes"][0]["status"] == "unverified", result


def test_a_change_is_unverified_when_the_doc_can_not_be_read_again(google, run_mcp_tool) -> None:
    doc = google.add(google.text(HEADER), google.text(BODY))
    google.read_failure_after_write = 503
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=CHANGES)
    assert out["output_state"] == "partly_applied" and out["changes"][0]["status"] == "unverified", out
    assert "A NEW here." in doc.view()


@pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER], ids=["edit_doc", "suggest_doc"])
@pytest.mark.parametrize("move", MOVES.values(), ids=MOVES)
def test_clearing_a_paragraph_that_then_moved_is_applied(google, run_mcp_tool, move, header) -> None:
    doc = google.add(google.text(header + "First words.\nOnly text.\nLast words.\n"))
    google.after_write = lambda: move(doc)
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[{"op": "replace", "find": "Only text.", "text": ""}])
    assert out["output_state"] == "applied" and out["changes"][0]["status"] == "applied", out
    assert "\n\nLast words." in doc.view()


@pytest.mark.parametrize("move", MOVES.values(), ids=MOVES)
def test_clearing_a_paragraph_whose_text_is_still_there_after_a_move_is_unverified(google, run_mcp_tool, move) -> None:
    doc = google.add(google.text(HEADER + "First words.\nOnly text.\nLast words.\n"))

    def someone_puts_the_text_back() -> None:
        doc.someone_inserts("\nLast", "Only text.")
        move(doc)

    google.after_write = someone_puts_the_text_back
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[{"op": "replace", "find": "Only text.", "text": ""}])
    assert "\nOnly text.\nLast words." in doc.view()
    assert out["output_state"] == "partly_applied" and out["changes"][0]["status"] == "unverified", out


def test_a_token_with_a_line_break_is_an_error_that_does_not_show_it(google, run_command, run_mcp_tool, doc) -> None:
    (token_file,) = Path(os.environ["NN_GDOCS_CONFIG_DIR"], "tokens").iterdir()
    token_file.write_text(json.dumps(json.loads(token_file.read_text()) | {"token": "firsthalf\nsecondhalf"}))
    commands = [
        ["read", google.doc_id],
        ["export", google.doc_id],
        ["edit-append", google.doc_id, "--text", "NEW"],
        ["create", "--title", "Fresh"],
    ]
    for argv in commands:
        result = run_command(*argv)
        assert (result.state, result.exit_code) == ("error", 2), result
        shown = json.dumps(result.out) + result.stderr
        assert "firsthalf" not in shown and "secondhalf" not in shown, shown
    for tool, arguments in (
        ("gdocs_read", {"doc_id_or_url": google.doc_id}),
        ("gdocs_export_md", {"doc_id_or_url": google.doc_id}),
        ("gdocs_edit_append", {"doc_id_or_url": google.doc_id, "text": "NEW"}),
    ):
        shown = run_mcp_tool(tool, **arguments)["raised"]
        assert "firsthalf" not in shown and "secondhalf" not in shown, shown
    assert google.writes_received == 0


# A new paragraph, someone else's change to the paragraph above it, and how the doc must then end.
CHANGES_ABOVE_A_NEW_PARAGRAPH = {
    "append_and_words_added": (
        {"op": "append", "text": "\nNEW"},
        lambda doc: doc.someone_inserts("Last", "The very "),
        "\nThe very Last words.\nNEW\n",
    ),
    "append_and_the_lines_end_deleted": (
        {"op": "append", "text": "\nNEW"},
        lambda doc: doc.someone_deletes("ast words."),
        "\nL\nNEW\n",
    ),
    "insert_and_words_added": (
        {"op": "insert_after", "find": "here.", "text": "\nNEW"},
        lambda doc: doc.someone_inserts("beta", "better "),
        "\nA better beta here.\nNEW\nLast words.\n",
    ),
    "insert_and_the_found_words_deleted": (
        {"op": "insert_after", "find": "here.", "text": "\nNEW"},
        lambda doc: doc.someone_deletes("here."),
        "\nA beta \nNEW\nLast words.\n",
    ),
}


@pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER], ids=["edit_doc", "suggest_doc"])
@pytest.mark.parametrize(("change", "someone_changes", "end"), CHANGES_ABOVE_A_NEW_PARAGRAPH.values(), ids=CHANGES_ABOVE_A_NEW_PARAGRAPH)
def test_a_new_paragraph_is_applied_when_the_one_above_it_changes(google, run_mcp_tool, change, someone_changes, end, header) -> None:
    doc = google.add(google.text(header + BODY))
    google.after_write = lambda: someone_changes(doc)
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[change])
    assert doc.view().endswith(end), doc.view()
    assert out["output_state"] == "applied" and out["changes"][0]["status"] == "applied", out


@pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER], ids=["edit_doc", "suggest_doc"])
@pytest.mark.parametrize("move", MOVES.values(), ids=MOVES)
def test_text_that_ends_a_paragraph_is_applied_when_it_moves_and_the_one_below_changes(google, run_mcp_tool, move, header) -> None:
    doc = google.add(google.text(header + BODY))

    def someone_changes_both() -> None:
        doc.someone_inserts("beta", "better ")
        move(doc)

    google.after_write = someone_changes_both
    change = {"op": "insert_after", "find": "A ", "text": "NEW\n"}
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[change])
    assert doc.view().endswith("\nA NEW\nbetter beta here.\nLast words.\n"), doc.view()
    assert out["output_state"] == "applied" and out["changes"][0]["status"] == "applied", out


NEW_PARAGRAPHS = [
    ({"op": "append", "text": "\nNEW"}, "Last"),
    ({"op": "insert_after", "find": "here.", "text": "\nNEW"}, "beta"),
    ({"op": "insert_after", "find": "A ", "text": "NEW\n"}, "beta"),
]


@pytest.mark.parametrize("what", ["gone", "emptied", "changed"])
@pytest.mark.parametrize("neighbor_changes", [False, True], ids=["alone", "with_the_neighbor"])
@pytest.mark.parametrize(("change", "neighbor"), NEW_PARAGRAPHS, ids=["append", "insert_after", "ends_with_a_line_break"])
def test_a_new_paragraph_that_is_gone_or_changed_is_unverified(google, run_mcp_tool, change, neighbor, neighbor_changes, what) -> None:
    doc = google.add(google.text(HEADER + BODY))

    def someone_changes_the_new_paragraph() -> None:
        if what == "changed":
            doc.someone_inserts("EW", "ot n")
        else:
            doc.someone_deletes(change["text"] if what == "gone" else "NEW")
        if neighbor_changes:
            doc.someone_inserts(neighbor, "very ")

    google.after_write = someone_changes_the_new_paragraph
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[change])
    assert "NEW" not in doc.view()
    assert out["output_state"] == "partly_applied" and out["changes"][0]["status"] == "unverified", out


COMMANDS_THAT_READ_FIRST = [command for command in WRITING_COMMANDS if command.name not in ("reply", "delete-suggestion")]


@pytest.mark.parametrize("command", [_write("read", [], "gdocs_read"), *COMMANDS_THAT_READ_FIRST], ids=lambda c: c.name)
@pytest.mark.parametrize("failure", NO_CLEAR_ANSWER, ids=_name)
def test_a_read_that_fails_is_an_error_that_claims_no_change(google, run_command, run_mcp_tool, doc, command, failure) -> None:
    google.read_failure = failure
    before = doc.snapshot()
    result = run_command(command.name, google.doc_id, *command.argv)
    assert (result.state, result.exit_code) == ("error", 2) and not MAY_HAVE_LANDED.search(result.reasons), result
    if command.tool:
        tool_result = run_mcp_tool(command.tool, doc_id_or_url=google.doc_id, **command.tool_arguments)
        assert "raised" in tool_result and not MAY_HAVE_LANDED.search(tool_result["raised"]), tool_result
    assert google.writes_received == 0 and doc.snapshot() == before


@pytest.mark.parametrize("failure", NO_CLEAR_ANSWER, ids=_name)
def test_a_doc_change_list_whose_read_fails_is_an_error_that_claims_no_change(google, run_command, run_mcp_tool, doc, tmp_path, failure) -> None:
    google.read_failure = failure
    changes = tmp_path / "changes.json"
    changes.write_text(json.dumps(CHANGES))
    result = run_command("doc_change_list_apply", google.doc_id, "--changes", str(changes))
    assert (result.state, result.exit_code) == ("error", 2) and not MAY_HAVE_LANDED.search(result.reasons), result
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=CHANGES)
    assert out.get("output_state", "error") == "error" and not MAY_HAVE_LANDED.search(json.dumps(out)), out
    assert google.writes_received == 0


@pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER], ids=["edit_doc", "suggest_doc"])
@pytest.mark.parametrize(
    ("text", "blank_line_goes", "line_above_changes", "status"),
    [
        ("\n", False, False, "applied"),
        ("\n", False, True, "applied"),
        ("\n\nNEW", False, False, "applied"),
        ("\n\nNEW", False, True, "applied"),
        ("\n\nNEW", True, False, "unverified"),
        ("\n\nNEW", True, True, "unverified"),
    ],
)
def test_an_added_blank_line_is_applied_only_while_it_is_there(google, run_mcp_tool, text, blank_line_goes, status, line_above_changes, header) -> None:
    doc = google.add(google.text(header + "First\nLast\n"))
    above = "Longer first" if line_above_changes else "First"

    def someone_changes_the_doc() -> None:
        if blank_line_goes:
            doc.someone_deletes("\n\n")
            doc.someone_inserts("NEW", "\n")
        if line_above_changes:
            doc.someone_inserts("First", "Longer first")
            doc.someone_deletes("First")

    google.after_write = someone_changes_the_doc
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[{"op": "insert_after", "find": "First", "text": text}])
    left = text.replace("\n\n", "\n") if blank_line_goes else text
    assert doc.view() == f"{header}{above}{left}\nLast\n", doc.view()
    assert out["changes"][0]["status"] == status, out
    assert out["output_state"] == ("applied" if status == "applied" else "partly_applied"), out


# Google's rate limit: HTTP 429, or 403 with a rate limit as its reason.


@pytest.fixture
def limit(google):
    """Answer reads or writes with 429 until the command has waited this many times, and then do what then says. Returns the list of its waits, in seconds."""

    def start(kind: str, ends_after: int, then: Callable[[], None] = lambda: None) -> list[float]:
        def after_wait() -> None:
            if len(google.waits) == ends_after:
                setattr(google, f"{kind}_failure", None)
                then()

        google.after_wait = after_wait
        setattr(google, f"{kind}_failure", 429)
        return google.waits

    return start


def _are_the_three_waits(waits: list[float]) -> bool:
    return len(waits) == 3 and all(least <= wait <= least + 2 for wait, least in zip(waits, (5, 15, 25), strict=True))


def test_a_read_at_the_rate_limit_is_sent_again(google, run_command, doc, limit) -> None:
    waits = limit("read", ends_after=1)
    result = run_command("read", google.doc_id)
    assert (result.state, result.exit_code) == ("ok", 0) and "First words." in result.out["text"], result
    assert len(waits) == 1 and 5 <= waits[0] <= 7


def test_a_read_that_stays_at_the_rate_limit_is_an_error_after_four_requests(google, run_command, doc, limit) -> None:
    waits = limit("read", ends_after=99)
    result = run_command("read", google.doc_id)
    assert (result.state, result.exit_code) == ("error", 2) and _names_the_cause(result.reasons, 429), result
    assert google.requests_received == 4 and _are_the_three_waits(waits), waits


def _create(run_command, tmp_path, from_markdown: bool):
    page = tmp_path / "page.md"
    page.write_text("Page words.\n")
    return run_command("create", "--title", "Fresh page", *(["--from-md", str(page)] if from_markdown else []))


def _is_one_first_wait(waits: list[float]) -> bool:
    return len(waits) == 1 and 5 <= waits[0] <= 7


# The fake makes no part of a write that it answers with 429, so with two writes received, the change was made once.
@each_writing_command
def test_a_write_at_the_rate_limit_is_sent_again(google, run_command, doc, command, limit) -> None:
    before = doc.snapshot()
    waits = limit("write", ends_after=1)
    result = run_command(command.name, google.doc_id, *command.argv)
    assert result.exit_code == 0 and result.out["changed"] is True, result
    assert doc.snapshot() != before and google.writes_received == 2 and _is_one_first_wait(waits), waits


def test_a_doc_change_list_at_the_rate_limit_is_sent_again(google, run_mcp_tool, doc, limit) -> None:
    waits = limit("write", ends_after=1)
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=CHANGES)
    assert out["output_state"] == "applied" and doc.view().count("NEW") == 1, out
    assert google.writes_received == 2 and _is_one_first_wait(waits), waits


@pytest.mark.parametrize("from_markdown", [False, True])
def test_create_at_the_rate_limit_is_sent_again(google, run_command, doc, limit, tmp_path, from_markdown) -> None:
    waits = limit("write", ends_after=1)
    result = _create(run_command, tmp_path, from_markdown)
    new_docs = [d for d in google.docs.values() if d.title == "Fresh page"]
    assert result.state == "ok" and len(new_docs) == 1 and ("Page words." in new_docs[0].view()) == from_markdown, result
    assert _is_one_first_wait(waits), waits


def test_the_sweep_at_the_rate_limit_is_sent_again(google, run_sweep_resolve, settled_doc, limit) -> None:
    waits = limit("write", ends_after=1)
    result = _sweep(google, run_sweep_resolve)
    assert result.state == "ok" and settled_doc.comments[0]["status"] == "RESOLVED" and len(settled_doc.comments[0]["replies"]) == 2, result
    assert google.writes_received == 2 and _is_one_first_wait(waits), waits


@pytest.mark.parametrize("through_mcp", [False, True], ids=["command", "mcp"])
@pytest.mark.parametrize("ends_after", [3, 99], ids=["succeeds_at_the_fourth_request", "never_succeeds"])
def test_a_write_is_sent_four_times_at_most(google, run_command, run_mcp_tool, doc, limit, ends_after, through_mcp) -> None:
    before = doc.snapshot()
    waits = limit("write", ends_after)
    if through_mcp:
        out = run_mcp_tool("gdocs_edit_replace", doc_id_or_url=google.doc_id, find="beta", replace="NEW")
        succeeded, reason = out.get("output_state") == "ok", out.get("raised", "")
    else:
        result = run_command("edit-replace", google.doc_id, "--find", "beta", "--replace", "NEW")
        assert result.exit_code == (0 if ends_after == 3 else 2), result
        succeeded, reason = result.state == "ok", "" if result.state == "ok" else result.reasons
    assert google.writes_received == 4 and _are_the_three_waits(waits), waits
    if ends_after == 3:
        assert succeeded and doc.view().count("NEW") == 1, reason
    else:
        assert not succeeded and _names_the_cause(reason, 429) and not MAY_HAVE_LANDED.search(reason) and doc.snapshot() == before, reason


@pytest.mark.parametrize("from_markdown", [False, True])
def test_create_that_stays_at_the_rate_limit_is_an_error_after_four_requests(google, run_command, doc, limit, tmp_path, from_markdown) -> None:
    waits = limit("write", ends_after=99)
    result = _create(run_command, tmp_path, from_markdown)
    assert (result.state, result.exit_code) == ("error", 2) and _names_the_cause(result.reasons, 429), result
    assert not MAY_HAVE_LANDED.search(result.reasons) and list(google.docs) == [google.doc_id], result
    assert google.writes_received == 4 and _are_the_three_waits(waits), waits


@pytest.mark.parametrize("failure", [httpx.ReadTimeout, 503], ids=_name)
def test_a_write_that_landed_without_an_answer_after_the_rate_limit_is_not_sent_again(google, run_command, doc, limit, failure) -> None:
    def land_without_an_answer() -> None:
        google.write_failure, google.write_lands = failure, True

    waits = limit("write", ends_after=1, then=land_without_an_answer)
    result = run_command("edit-replace", google.doc_id, "--find", "beta", "--replace", "NEW")
    assert result.state == "error" and MAY_HAVE_LANDED.search(result.reasons) and _names_the_cause(result.reasons, failure), result
    assert google.writes_received == 2 and len(waits) == 1 and doc.view().count("NEW") == 1, waits


def test_someone_elses_change_during_the_wait_is_a_conflict(google, run_command, doc, limit) -> None:
    waits = limit("write", ends_after=1, then=lambda: doc.someone_inserts("First", "Another line.\n"))
    result = run_command("edit-replace", google.doc_id, "--find", "beta", "--replace", "NEW")
    assert (result.state, result.exit_code) == ("conflict", 1) and len(waits) == 1, result
    assert "Another line.\n" in doc.view() and "beta" in doc.view() and "NEW" not in doc.view()


def test_the_second_write_of_a_doc_change_list_at_the_rate_limit_is_sent_again(google, run_mcp_tool, limit) -> None:
    doc = google.add(google.text(SUGGEST_HEADER), google.text("A beta here.\n"))
    waits = limit("write", ends_after=1)
    google.write_failure = None
    google.after_write = lambda: setattr(google, "write_failure", 429)  # the limit starts after the first write
    header_change = {"op": "replace", "find": "Owner: x", "text": "Owner: y"}
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[header_change, *CHANGES])
    assert (out["output_state"], out["write_mode"]) == ("applied", "MIXED") and [c["status"] for c in out["changes"]] == ["applied"] * 2, out
    assert "Owner: y" in doc.view(accepted=False) and "beta" in doc.view(accepted=False) and doc.view().count("NEW") == 1
    assert google.writes_received == 3 and _is_one_first_wait(waits), waits


def _forbidden(reason: str) -> bytes:
    """The body of an HTTP 403. Google gives a reason in capitals in details, and one in the older form in errors."""
    if reason.isupper():
        info = {"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": reason, "domain": "googleapis.com"}
        error = {"code": 403, "message": "Something about the request.", "status": "PERMISSION_DENIED", "details": [info]}
    else:
        words = "Something about the request."
        error = {"code": 403, "message": words, "errors": [{"domain": "usageLimits", "reason": reason, "message": words}]}
    return json.dumps({"error": error}).encode()


READ_DOC, LIST_FOLDER, REPLACE_BETA = ["read"], ["list-folder"], ["edit-replace", "--find", "beta", "--replace", "NEW"]


def _run_with_failures(google, run_command, argv: list[str], *failures: int | bytes):
    """Run a command whose first requests to Google, or first writes if it writes, are answered with these failures."""
    setattr(google, "next_write_failures" if argv is REPLACE_BETA else "next_read_failures", [*failures])
    return run_command(argv[0], *([] if argv is LIST_FOLDER else [google.doc_id]), *argv[1:])


def _requests(google, argv: list[str]) -> int:
    return google.writes_received if argv is REPLACE_BETA else google.requests_received


@pytest.mark.parametrize(
    ("argv", "reason"),
    [(READ_DOC, "rateLimitExceeded"), (REPLACE_BETA, "userRateLimitExceeded"), (REPLACE_BETA, "RATE_LIMIT_EXCEEDED"), (LIST_FOLDER, "RATE_LIMIT_EXCEEDED")],
    ids=["read", "write", "write_new_form", "drive_list_new_form"],
)
def test_a_403_whose_reason_is_a_rate_limit_is_sent_again(google, run_command, doc, argv, reason) -> None:
    result = _run_with_failures(google, run_command, argv, _forbidden(reason))
    assert result.state == "ok" and _is_one_first_wait(google.waits), (result, google.waits)
    assert argv is not REPLACE_BETA or doc.view().count("NEW") == 1


@pytest.mark.parametrize(
    ("argv", "failures", "last"),
    [
        (READ_DOC, [429, _forbidden("rateLimitExceeded")] * 2, 403),
        (REPLACE_BETA, [_forbidden("RATE_LIMIT_EXCEEDED"), 429] * 2, 429),
        (REPLACE_BETA, [_forbidden("userRateLimitExceeded")] * 4, 403),
    ],
    ids=["read_mixed", "write_mixed", "write_403_only"],
)
def test_rate_limits_of_both_kinds_have_one_count_of_three_more_tries(google, run_command, doc, argv, failures, last) -> None:
    before = doc.snapshot()
    result = _run_with_failures(google, run_command, argv, *failures)
    assert (result.state, result.exit_code) == ("error", 2) and _names_the_cause(result.reasons, last), result
    assert not MAY_HAVE_LANDED.search(result.reasons) and doc.snapshot() == before, result
    assert _requests(google, argv) == 4 and _are_the_three_waits(google.waits), google.waits


@pytest.mark.parametrize(
    ("argv", "body"),
    [
        (REPLACE_BETA, _forbidden("insufficientFilePermissions")),
        (REPLACE_BETA, _forbidden("IAM_PERMISSION_DENIED")),
        (LIST_FOLDER, _forbidden("dailyLimitExceeded")),
        (REPLACE_BETA, _forbidden("sharingRateLimitExceeded")),
        (REPLACE_BETA, b'{"error": {"code": 403, "message": "Rate limit exceeded."}}'),
        (LIST_FOLDER, b"<html>Forbidden: rateLimitExceeded</html>"),
        (REPLACE_BETA, b"[]"),
    ],
    ids=["no_permission", "no_permission_new_form", "daily_limit", "sharing_limit", "no_reason", "not_json", "not_an_object"],
)
def test_any_other_403_is_an_error_at_once(google, run_command, doc, argv, body) -> None:
    before = doc.snapshot()
    result = _run_with_failures(google, run_command, argv, body)
    assert (result.state, result.exit_code) == ("error", 2) and _names_the_cause(result.reasons, 403), result
    assert _requests(google, argv) == 1 and not google.waits and doc.snapshot() == before


@pytest.mark.parametrize(
    ("argv", "refused", "answer", "expected"),
    [
        (READ_DOC, "read", "NOT_SHARED", ("not_found", 1)),
        (REPLACE_BETA, "read", "NOT_SHARED", ("not_found", 1)),
        (READ_DOC, "read", _forbidden("ACCESS_TOKEN_SCOPE_INSUFFICIENT"), ("error", 2)),
        (REPLACE_BETA, "read", _forbidden("SERVICE_DISABLED"), ("error", 2)),
        (REPLACE_BETA, "write", "NOT_SHARED", ("error", 2)),
    ],
    ids=["read", "edit", "read_without_a_scope", "edit_with_the_api_switched_off", "edit_whose_write_is_refused"],
)
def test_only_a_doc_that_the_account_cannot_open_is_not_found(google, run_command, doc, argv, refused, answer, expected) -> None:
    before = doc.snapshot()
    if refused == "write":
        google.write_failure = answer
    else:
        google.doc_failures[google.doc_id] = answer
        google.properties_failure = 404 if answer == "NOT_SHARED" else None  # Drive's answer for such a doc
    result = run_command(argv[0], google.doc_id, *argv[1:])
    assert (result.state, result.exit_code) == expected and doc.snapshot() == before, result


# A broken connection to Google.

NOTHING_SENT = re.compile(r"\bnothing\b[^.]*\bsent\b", re.IGNORECASE)
CONNECTIONS_FAIL = [httpx.ConnectTimeout, httpx.ConnectTimeout, httpx.ConnectError]  # as often as a request is tried


def _says_only_that_nothing_was_sent(reason: str) -> bool:
    advice = re.search(r"\bread the doc|\blook for\b", reason, re.IGNORECASE)
    return NOTHING_SENT.search(reason) is not None and not MAY_HAVE_LANDED.search(reason) and not advice and _names_the_cause(reason, CONNECTIONS_FAIL[-1])


@pytest.mark.parametrize("failures", [[httpx.ConnectError], [httpx.ConnectTimeout, httpx.ConnectError]], ids=["once", "twice"])
def test_a_read_that_gets_no_connection_is_tried_again(google, run_command, doc, failures) -> None:
    google.next_read_failures = [*failures]
    result = run_command("read", google.doc_id)
    assert result.state == "ok" and "First words." in result.out["text"], result
    assert google.waits == [1, 3][: len(failures)]


def test_a_read_that_never_gets_a_connection_is_an_error_after_three_tries(google, run_command, doc) -> None:
    google.next_read_failures = [*CONNECTIONS_FAIL]
    result = run_command("read", google.doc_id)
    assert (result.state, result.exit_code) == ("error", 2) and not MAY_HAVE_LANDED.search(result.reasons), result
    assert google.requests_received == 3 and google.waits == [1, 3]


@each_writing_command
def test_a_write_that_gets_no_connection_is_tried_again_and_lands_once(google, run_command, doc, command) -> None:
    google.next_write_failures = CONNECTIONS_FAIL[:2]
    before = doc.snapshot()
    result = run_command(command.name, google.doc_id, *command.argv)
    assert result.exit_code == 0 and result.out["changed"] is True, result
    assert doc.snapshot() != before and google.writes_received == 1 and google.waits == [1, 3], google.waits


@each_writing_command
def test_a_write_that_never_gets_a_connection_says_that_nothing_was_sent(google, run_command, doc, command) -> None:
    google.next_write_failures = [*CONNECTIONS_FAIL]
    before = doc.snapshot()
    result = run_command(command.name, google.doc_id, *command.argv)
    assert (result.state, result.exit_code) == ("error", 2) and _says_only_that_nothing_was_sent(result.reasons), result
    assert doc.snapshot() == before and google.writes_received == 0 and google.waits == [1, 3], google.waits


@pytest.mark.parametrize("failures", [CONNECTIONS_FAIL[:1], CONNECTIONS_FAIL], ids=["once", "three_times"])
def test_a_write_by_an_mcp_tool_without_a_connection(google, run_mcp_tool, doc, failures) -> None:
    google.next_write_failures = [*failures]
    before = doc.snapshot()
    out = run_mcp_tool("gdocs_edit_replace", doc_id_or_url=google.doc_id, find="beta", replace="NEW")
    if len(failures) == 1:
        assert out.get("output_state") == "ok" and doc.view().count("NEW") == 1 and google.waits == [1], out
    else:
        assert _says_only_that_nothing_was_sent(out.get("raised", "")) and doc.snapshot() == before and google.waits == [1, 3], out


@pytest.mark.parametrize("from_markdown", [False, True])
@pytest.mark.parametrize("tries", [2, 3])
def test_create_without_a_connection(google, run_command, tmp_path, tries, from_markdown) -> None:
    google.next_write_failures = CONNECTIONS_FAIL[:tries]
    result = _create(run_command, tmp_path, from_markdown)
    titles = [doc.title for doc in google.docs.values()]
    if tries == 2:
        assert result.state == "ok" and titles == ["Fresh page"], result
    else:
        assert (result.state, result.exit_code) == ("error", 2) and _says_only_that_nothing_was_sent(result.reasons) and not titles, result
    assert google.waits == [1, 3]


@pytest.mark.parametrize("tries", [2, 3])
def test_a_doc_change_list_without_a_connection_for_one_of_its_docs(google, run_mcp_tool, tries) -> None:
    first = google.add(google.text(HEADER + "A beta.\n"))
    second = google.add(google.text(HEADER + "B beta.\n"), doc_id="SecondDoc_abcdefghijklmnopqrstuvwxyz")
    google.next_write_failures = CONNECTIONS_FAIL[:tries]
    out = run_mcp_tool("gdocs_doc_change_list_apply", changes=[CHANGES[0] | {"doc": doc.doc_id} for doc in (first, second)])
    states = [(d["output_state"], d["changed"]) for d in out["docs"]]
    assert states == [("applied", True) if tries == 2 else ("error", False), ("applied", True)], out
    assert ("A NEW." in first.view()) is (tries == 2) and "B NEW." in second.view() and google.waits == [1, 3], out
    if tries == 3:
        assert _says_only_that_nothing_was_sent(" ".join(out["docs"][0]["reasons"])), out


@pytest.mark.parametrize("command", [_write("read", []), FINDING_COMMANDS[0]], ids=lambda command: command.name)
@pytest.mark.parametrize("failure", [httpx.ReadTimeout, httpx.ReadError, httpx.RemoteProtocolError], ids=_name)
@pytest.mark.parametrize("times", [1, 2])
def test_a_read_without_an_answer_is_sent_once_more(google, run_command, doc, command, failure, times) -> None:
    google.next_read_failures = [failure] * times
    before = doc.snapshot()
    result = run_command(command.name, google.doc_id, *command.argv)
    if times == 1:
        assert result.state == "ok" and (command.name == "read" or doc.view().count("NEW") == 1), result
    else:
        assert (result.state, result.exit_code) == ("error", 2) and not MAY_HAVE_LANDED.search(result.reasons), result
        assert google.requests_received == 2 and doc.snapshot() == before
    assert google.waits == [1]


def test_a_doc_change_list_is_checked_although_the_first_read_after_it_gets_no_answer(google, run_mcp_tool, doc) -> None:
    google.after_write = lambda: google.next_read_failures.append(httpx.ReadTimeout)
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=CHANGES)
    assert out["output_state"] == "applied" and out["changes"][0]["status"] == "applied", out
    assert google.waits == [1] and google.writes_received == 1


@pytest.mark.parametrize("failure", [httpx.ReadTimeout, httpx.ReadError, httpx.RemoteProtocolError, httpx.WriteError, httpx.WriteTimeout], ids=_name)
def test_a_write_that_landed_without_an_answer_after_a_failed_connection_is_not_sent_again(google, run_command, doc, failure) -> None:
    google.next_write_failures, google.write_lands = [httpx.ConnectError, failure], True
    result = run_command("edit-replace", google.doc_id, "--find", "beta", "--replace", "NEW")
    assert result.state == "error" and MAY_HAVE_LANDED.search(result.reasons) and _names_the_cause(result.reasons, failure), result
    assert not NOTHING_SENT.search(result.reasons), result
    assert google.writes_received == 1 and google.waits == [1] and doc.view().count("NEW") == 1


@pytest.mark.parametrize("failure", [400, 403, 500, 503, httpx.UnsupportedProtocol, httpx.LocalProtocolError], ids=_name)
def test_a_read_that_google_refuses_or_that_is_malformed_is_not_sent_again(google, run_command, doc, failure) -> None:
    google.next_read_failures = [failure]
    result = run_command("read", google.doc_id)
    assert (result.state, result.exit_code) == ("error", 2) and google.requests_received == 1 and not google.waits, result


@pytest.mark.parametrize("failure", [httpx.UnsupportedProtocol, httpx.LocalProtocolError], ids=_name)
def test_a_malformed_write_is_not_sent_again(google, run_command, doc, failure) -> None:
    google.next_write_failures = [failure]
    result = run_command("edit-replace", google.doc_id, "--find", "beta", "--replace", "NEW")
    assert (result.state, result.exit_code) == ("error", 2) and "beta" in doc.view() and not google.waits, result
    assert not MAY_HAVE_LANDED.search(result.reasons), result


def test_the_tries_after_each_kind_of_failure_are_counted_apart(google, run_command, doc) -> None:
    failures = [httpx.ConnectError, 429, httpx.ConnectTimeout, 429, 429]
    google.next_read_failures, google.next_write_failures = [httpx.ReadTimeout, *failures], [*failures]
    result = run_command("edit-replace", google.doc_id, "--find", "beta", "--replace", "NEW")
    assert result.state == "ok" and doc.view().count("NEW") == 1, result
    least_waits = [1, 1, 5, 3, 15, 25, 1, 5, 3, 15, 25]
    assert len(google.waits) == len(least_waits), google.waits
    assert all(least <= wait <= least + (2 if least >= 5 else 0) for wait, least in zip(google.waits, least_waits, strict=True)), google.waits


def test_a_try_waits_ten_seconds_for_a_connection(google, run_command, doc, monkeypatch) -> None:
    """The limit is set in the HTTP client that the tool makes itself, so here only that client's way to the network is replaced."""
    from nn_gdocs.google_docs_client import GoogleDocsClient  # imported here, because the google fixture imports nn_gdocs afresh

    monkeypatch.setattr("nn_gdocs.nn_gdocs__cli.GoogleDocsClient", GoogleDocsClient)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda _transport, request: google.answer(request))
    result = run_command("edit-replace", google.doc_id, "--find", "beta", "--replace", "NEW")
    assert result.state == "ok" and google.writes_received == 1, result
    assert {timeout["connect"] for timeout in google.timeouts} == {10}, google.timeouts


# The mark of a write (section 2).

SECOND, THIRD, FOURTH = (f"{name}Doc_0123456789_abcdefghijklmnopqrstuvwxyz" for name in ("Second", "Third", "Fourth"))
AN_HOUR = 3600
LOST = {"edit-replace": httpx.ReadTimeout, "rename": 503, "trash": httpx.ReadError}  # the write landed, and its answer never came


def _marks() -> Path:
    return Path.home() / ".local/state/nn-gdocs/doc_writes"


def _put_old_mark(doc_id: str) -> None:
    _marks().mkdir(parents=True, exist_ok=True)
    (_marks() / doc_id).touch()
    os.utime(_marks() / doc_id, (time.time() - AN_HOUR,) * 2)


def _fresh_marks(start: float) -> set[str]:
    """The names of the marks that were set since then. A file's time can be some milliseconds behind the clock."""
    marks = list(_marks().iterdir()) if _marks().is_dir() else []
    assert all(mark.is_file() and mark.stat().st_size == 0 for mark in marks), marks
    return {mark.name for mark in marks if start - 0.1 <= mark.stat().st_mtime <= time.time() + 0.1}


# Every write but comment and reply -> how it runs, and how many docs it changes, if not one.
MARKED = [command for command in WRITING_COMMANDS if command.name not in ("comment", "reply")]
BY_NAME = {command.name: command for command in WRITING_COMMANDS}
MARKING_WRITES: dict[str, dict[str, Any]] = {
    **{command.name: {"command": command} for command in MARKED},
    **{str(command.tool): {"command": command, "through_mcp": True} for command in MARKED if command.tool},
    **{f"{name}_suggested": {"command": BY_NAME[name], "header": SUGGEST_HEADER} for name in ("edit-replace", "edit-append")},
    **{f"{name}_lost": {"command": BY_NAME[name], "lost": failure} for name, failure in LOST.items()},
    "no_folder_yet": {"command": BY_NAME["edit-replace"], "has_old_marks": False},
    "by_link": {"command": BY_NAME["edit-replace"], "form": "https://docs.google.com/document/d/{}/edit?tab=t.0"},
    "change_list_for_two_docs": {"among_others": "change_list", "docs": 2},
    "rename_with_two_links": {"among_others": "rename", "docs": 3},
    **{name: {"among_others": name} for name in ("doc_draft_apply", "link_doc_names", "create", "create_from_markdown")},
}


def _links(google, *, to: str, words: str) -> list[dict[str, Any]]:
    return [*google.text(HEADER + "See "), *google.text(words, link=f"https://docs.google.com/document/d/{to}/edit"), *google.text(".\n")]


def _write_among_others(google, run_command, folder: Path, name: str) -> list[str]:
    """Add the doc some__page, two docs with a link to it, and one without. Gives the arguments of a write."""
    google.add(google.text(HEADER + "A beta and fourth__page.\n"), title="some__page")
    google.add(_links(google, to=google.doc_id, words="some__page"), doc_id=SECOND, title="second__page")
    google.add(_links(google, to=google.doc_id, words="some__page"), doc_id=THIRD, title="third__page")
    google.add(google.text(HEADER + "A beta.\n"), doc_id=FOURTH, title="fourth__page")
    for doc in google.docs.values():
        doc.drive = {"parents": [google.nn_folder_id]}
    file = folder / "file"
    if name == "change_list":
        file.write_text(json.dumps([*CHANGES, {**CHANGES[0], "doc": FOURTH}]))
        return ["doc_change_list_apply", google.doc_id, "--changes", str(file)]
    if name == "doc_draft_apply":
        draft = Path(run_command("doc_draft_save", google.doc_id, "--dir", str(folder / "draft")).out["draft"])
        draft.write_text(draft.read_text().replace("beta", "NEW"))
        return [name, str(draft)]
    file.write_text("# Page\n")
    return {
        "rename": ["rename", google.doc_id, "--title", "new__page"],
        "link_doc_names": ["link_doc_names", google.doc_id],
        "create": ["create", "--title", "Fresh"],
        "create_from_markdown": ["create", "--title", "Fresh", "--from-md", str(file)],
    }[name]


@pytest.mark.parametrize("case", MARKING_WRITES.values(), ids=MARKING_WRITES)
def test_a_write_marks_each_doc_that_it_changed_and_no_other(google, run_command, run_mcp_tool, doc, tmp_path, case) -> None:
    """Without the mark, a program on this machine goes on with an old copy of the doc."""
    command, named = case.get("command"), case.get("form", "{}").format(google.doc_id)
    if "header" in case:
        google.add(google.text(case["header"] + "A beta here.\nEnd.\n"))
    if command:
        google.add(google.text(HEADER + "A beta.\n"), doc_id=SECOND, title="NN Test — other")
        argv = [command.name, named, *command.argv]
    else:
        argv = _write_among_others(google, run_command, tmp_path, case["among_others"])
    if not case.get("has_old_marks", True):
        shutil.rmtree(_marks().parent, ignore_errors=True)
    else:
        for doc_id in google.docs:
            _put_old_mark(doc_id)
    if "lost" in case:
        google.write_failure, google.write_lands = case["lost"], True
    before, start = {doc_id: found.snapshot() for doc_id, found in google.docs.items()}, time.time()
    if case.get("through_mcp"):
        out = run_mcp_tool(command.tool, doc_id_or_url=named, **command.tool_arguments)
        assert out.get("changed") is True, out
    else:
        result = run_command(*argv)
        assert result.exit_code == (2 if "lost" in case else 0), result
    changed = {doc_id for doc_id, found in google.docs.items() if found.snapshot() != before.get(doc_id)}
    assert len(changed) == case.get("docs", 1) and _fresh_marks(start) == changed


@pytest.mark.parametrize("second_write", ["lands", "is_refused"])
@pytest.mark.parametrize("name", ["doc_change_list_apply", "create"])
def test_the_mark_is_there_before_the_next_request_to_google(google, run_command, tmp_path, name, second_write) -> None:
    """Both take two writes: on a #suggest doc, a change of the text and one of the header, and for a new doc, making it and its layout."""
    if name == "create":
        argv = ["create", "--title", "Fresh"]
    else:
        google.add(google.text(SUGGEST_HEADER + "A beta here.\n"))
        _put_old_mark(google.doc_id)
        changes = tmp_path / "changes.json"
        changes.write_text(json.dumps([{"op": "replace", "find": "Owner: x", "text": "Owner: y"}, *CHANGES]))
        argv = [name, google.doc_id, "--changes", str(changes)]
    answer, start = google.answer, time.time()
    is_marked_after_a_write: list[bool] = []
    has_just_written = False

    def look_and_answer(request: httpx.Request) -> httpx.Response:
        nonlocal has_just_written
        if has_just_written:
            (doc_id,) = google.docs
            is_marked_after_a_write.append(_fresh_marks(start) == {doc_id})
            _put_old_mark(doc_id)
        if request.method == "POST" and is_marked_after_a_write and second_write == "is_refused":
            google.write_failure = 403
        response = answer(request)
        has_just_written = request.method == "POST" and response.status_code == 200
        return response

    google.answer = look_and_answer
    result = run_command(*argv)
    assert google.writes_received == 2 and is_marked_after_a_write and all(is_marked_after_a_write), (result, is_marked_after_a_write)
    if second_write == "is_refused":
        assert result.state == "error", result
    else:  # after the last write, there is a look if a request follows, and else the mark is still fresh
        (doc_id,) = google.docs
        assert result.exit_code == 0 and (len(is_marked_after_a_write) == 2 or _fresh_marks(start) == {doc_id}), (result, is_marked_after_a_write)


@pytest.mark.parametrize("what", ["edit-replace", "create", "gdocs_edit_replace", "edit-replace_lost"])
def test_a_mark_that_can_not_be_made_changes_no_result(google, run_command, run_mcp_tool, what) -> None:
    seen = []
    for is_blocked in (False, True):
        google.docs.clear()
        google.add(google.text(HEADER + "A beta here.\n"))
        shutil.rmtree(_marks(), ignore_errors=True)
        if is_blocked:
            _marks().write_text("a file in the folder's place")
        if what == "edit-replace_lost":
            google.write_failure, google.write_lands = httpx.ReadTimeout, True
        if what == "gdocs_edit_replace":
            out, exit_code = run_mcp_tool(what, doc_id_or_url=google.doc_id, find="beta", replace="NEW"), None
        elif what == "create":
            result = run_command("create", "--title", "NEW")
            out, exit_code = result.out, result.exit_code
        else:
            result = run_command("edit-replace", google.doc_id, "--find", "beta", "--replace", "NEW")
            out, exit_code = result.out, result.exit_code
        words = [f"{doc.title}: {doc.view()}" for doc in google.docs.values()]
        assert "NEW" in "".join(words), out
        seen.append(([out.get(name) for name in ("output_state", "reasons", "warnings", "changed")], exit_code, words))
    assert seen[0] == seen[1]


def test_reading_leaves_no_mark(google, run_command, doc) -> None:
    """A program that reads a doc at each new mark would otherwise go round for ever."""
    google.add(google.text(HEADER + "A beta.\n"), doc_id=SECOND, title="NN Test — other").drive = {"parents": [google.nn_folder_id]}
    _put_old_mark(google.doc_id)
    before = (_marks() / google.doc_id).stat().st_mtime
    for argv in (["read", google.doc_id], ["read", SECOND], ["export", google.doc_id], ["export", SECOND], ["list-folder"]):
        assert run_command(*argv).state == "ok"
    assert [mark.name for mark in _marks().iterdir()] == [google.doc_id] and (_marks() / google.doc_id).stat().st_mtime == before
