"""tools__contract, sections 5 to 8: comment threads, settling suggestions, commands on whole docs, and commands that change nothing."""

from __future__ import annotations

import json
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

HEADER = "Owner: x · #edit\n"
SUGGEST_HEADER = "Owner: x · #suggest\n"
USER = "The user"
AGENT = "Agent"


def _watch_file() -> Path:
    return Path(os.environ["HOME"]) / ".config/nedsnodes/human-edits-watch.json"


@pytest.fixture
def doc(google):
    """A doc with a comment thread and a suggestion of the user's, and one of each of an agent's."""
    doc = google.add(
        google.text(HEADER + "Text"),
        google.text(" agent's", inserted_by="suggest.agent"),
        google.text(" user's", inserted_by="suggest.user"),
        google.text(".\n"),
    )
    for name, author in (("agent", AGENT), ("user", USER)):
        doc.add_thread("comment", f"comment.{name}", author)
        doc.add_thread("suggestion", f"suggest.{name}", author)
    return doc


def _thread(doc, thread_id):
    return next(t for t in (*doc.comments, *doc.suggestions) if thread_id in (t.get("commentId"), t.get("suggestionId")))


# Section 5: comments and replies.


@pytest.mark.parametrize("thread", ["comment.user", "suggest.user"])
def test_a_reply_goes_to_its_thread_and_closes_nothing(google, run_command, doc, thread) -> None:
    option = "--comment-id" if thread.startswith("comment") else "--suggestion-id"
    result = run_command("reply", google.doc_id, option, thread, "--text", "Done")
    assert (result.state, result.out["write_mode"]) == ("ok", "COMMENT"), result
    assert [r["content"] for r in _thread(doc, thread)["replies"]] == ["Done"] and _thread(doc, thread)["status"] == "OPEN"


def test_a_reply_to_a_thread_that_is_not_there_is_not_found(google, run_command, doc) -> None:
    before = doc.snapshot()
    result = run_command("reply", google.doc_id, "--comment-id", "comment.gone", "--text", "Done")
    assert (result.state, result.exit_code) == ("not_found", 1) and doc.snapshot() == before, result


def test_only_a_thread_that_an_agent_started_can_be_closed(google, run_command, run_mcp_tool, doc) -> None:
    before = doc.snapshot()
    for thread in ("comment.user", "comment.gone"):
        result = run_command("reply", google.doc_id, "--comment-id", thread, "--text", "Done", "--resolve")
        assert (result.state, result.exit_code) == ("refused", 1), result
        out = run_mcp_tool("gdocs_reply", doc_id_or_url=google.doc_id, comment_id=thread, text="Done", resolve=True)
        assert out.get("output_state") == "refused", out
    assert doc.snapshot() == before
    # An agent started this one, so it may be closed even though the user answered last.
    author = {"displayName": USER, "me": False}
    _thread(doc, "comment.agent")["replies"].append({"author": author, "content": "OK", "createTime": "2026-01-01T00:00:00Z", "postId": "p"})
    assert run_command("reply", google.doc_id, "--comment-id", "comment.agent", "--text", "Done", "--resolve").state == "ok"
    assert _thread(doc, "comment.agent")["status"] == "RESOLVED"


def test_a_thread_without_an_author_can_not_be_closed(google, run_command, doc) -> None:
    del _thread(doc, "comment.agent")["headPost"]["author"]
    before = doc.snapshot()
    result = run_command("reply", google.doc_id, "--comment-id", "comment.agent", "--text", "Done", "--resolve")
    assert (result.state, result.exit_code) == ("refused", 1) and doc.snapshot() == before, result


def test_reopen_works_on_the_users_thread(google, run_command, doc) -> None:
    _thread(doc, "comment.user")["status"] = "RESOLVED"
    assert run_command("reply", google.doc_id, "--comment-id", "comment.user", "--text", "Again", "--reopen").state == "ok"
    assert _thread(doc, "comment.user")["status"] == "OPEN"


@pytest.mark.parametrize("option", [["--resolve"], ["--reopen"], ["--assignee", "agent@example.com"]], ids=lambda o: o[0])
def test_a_suggestions_thread_can_not_be_closed_reopened_or_assigned(google, run_command, doc, option) -> None:
    before = doc.snapshot()
    result = run_command("reply", google.doc_id, "--suggestion-id", "suggest.agent", "--text", "Done", *option)
    assert (result.state, result.exit_code) == ("error", 2) and doc.snapshot() == before, result


@pytest.mark.parametrize("content", ["not JSON", "[]"], ids=["not_json", "not_an_object"])
def test_without_a_usable_list_of_agents_nothing_is_settled_but_read_works(google, run_command, doc, content) -> None:
    _watch_file().write_text(content)
    before = doc.snapshot()
    refused = [
        ["reply", google.doc_id, "--comment-id", "comment.agent", "--text", "Done", "--resolve"],
        ["reject-suggestion", google.doc_id, "--suggestion-id", "suggest.agent"],
    ]
    for argv in refused:
        result = run_command(*argv)
        assert (result.state, result.exit_code) == ("refused", 1), result
    result = run_command("accept-suggestion", google.doc_id, "--suggestion-id", "suggest.agent")
    assert (result.state, result.exit_code) == ("error", 2) and doc.snapshot() == before, result
    result = run_command("read", google.doc_id)
    assert result.state == "ok" and "warn" in json.dumps(result.out).lower(), result


def test_with_an_empty_list_of_agents_nobody_counts_as_an_agent(google, run_command, doc) -> None:
    _watch_file().write_text("{}")
    before = doc.snapshot()
    for argv in (["reply", "--comment-id", "comment.agent", "--text", "Done", "--resolve"], ["reject-suggestion", "--suggestion-id", "suggest.agent"]):
        result = run_command(argv[0], google.doc_id, *argv[1:])
        assert (result.state, result.exit_code) == ("refused", 1) and doc.snapshot() == before, result


@pytest.fixture
def no_agent_list(google, monkeypatch):
    """No human-edits-watch.json, and token files for two accounts: the caller's and Codex's."""
    _watch_file().unlink()
    tokens = Path(os.environ["NN_GDOCS_CONFIG_DIR"], "tokens")
    codex = json.loads((tokens / "claude.json").read_text()) | {"token": "made-up-codex-token"}
    (tokens / "codex.json").write_text(json.dumps(codex))
    google.users = {
        "made-up-token": {"displayName": AGENT, "emailAddress": "agent@example.com", "permissionId": "1"},
        "made-up-codex-token": {"displayName": "Codex", "emailAddress": "codex@example.com", "permissionId": "2"},
    }
    monkeypatch.setattr("nn_gdocs.google_docs_client.GoogleDocsClient", sys.modules["nn_gdocs.nn_gdocs__cli"].GoogleDocsClient)


@pytest.mark.parametrize("form", ["command", "mcp"])
def test_without_a_list_of_agents_every_account_with_a_token_file_is_one(google, run_command, run_mcp_tool, doc, no_agent_list, form) -> None:
    doc.add_thread("comment", "comment.codex", "Codex")
    for thread, state in (("comment.user", "refused"), ("comment.agent", "ok"), ("comment.codex", "ok")):
        if form == "command":
            out = run_command("reply", google.doc_id, "--comment-id", thread, "--text", "Done", "--resolve").out
        else:
            out = run_mcp_tool("gdocs_reply", doc_id_or_url=google.doc_id, comment_id=thread, text="Done", resolve=True)
        assert out.get("output_state") == state, out
        assert _thread(doc, thread)["status"] == ("RESOLVED" if state == "ok" else "OPEN")
        assert len(_thread(doc, thread)["replies"]) == (state == "ok")


def test_without_a_list_of_agents_only_their_suggestions_are_settled(google, run_command, doc, no_agent_list) -> None:
    for command in ("reject-suggestion", "accept-suggestion"):
        assert run_command(command, google.doc_id, "--suggestion-id", "suggest.user").state == "refused"
    assert run_command("reject-suggestion", google.doc_id, "--suggestion-id", "suggest.agent").state == "ok"


def test_when_the_agent_accounts_can_not_be_looked_up_no_thread_is_closed(google, run_command, doc, no_agent_list) -> None:
    google.users = {"another-token": {}}
    before = doc.snapshot()
    result = run_command("reply", google.doc_id, "--comment-id", "comment.agent", "--text", "Done", "--resolve")
    assert (result.state, result.exit_code) == ("refused", 1) and doc.snapshot() == before, result


# Section 5: the sweep.

SWEEP_TEXT = "Auto-resolved by comment-thread-sweep: settled."


def _sweep(google, run_sweep_resolve, text: str = SWEEP_TEXT):
    return run_sweep_resolve(google.doc_id, "--comment_id", "comment.user", "--last_reply_post_id", "post.last", "--text", text)


def _reply(author: str | None = AGENT, content: str = "Done: fixed.", hours_ago: float = 49, post_id: str = "post.last", **more):
    time = (datetime.now(UTC) - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    who = {"displayName": author, "me": author == AGENT} if author else {}
    return {"author": who, "content": content, "createTime": time, "postId": post_id, **more}


@pytest.mark.parametrize("content", ["Done: fixed.", "Suggested: suggest.a"])
def test_the_sweep_replies_and_closes_in_one_write(google, run_sweep_resolve, doc, content) -> None:
    _thread(doc, "comment.user")["replies"].append(_reply(content=content))
    result = _sweep(google, run_sweep_resolve)
    assert (result.state, result.exit_code) == ("ok", 0), result
    thread = _thread(doc, "comment.user")
    assert thread["status"] == "RESOLVED" and thread["replies"][-1]["content"] == SWEEP_TEXT and google.writes_received == 1


@pytest.mark.parametrize(
    "replies",
    [
        [],
        [{"author": USER}],
        [{"hours_ago": 47}],
        [{"content": "Question: which?"}],
        [{"content": "Donec"}],
        [{"post_id": "post.other"}],
        [{}, {"author": USER, "post_id": "post.newer"}],
        [{"commentAction": "REOPEN"}],
        [{"author": None}],
        [{"createTime": "soon"}],
    ],
    ids=["no_reply", "user_wrote_it", "too_young", "question", "other_word", "other_id", "user_answered", "reopened_the_thread", "no_author", "no_time"],
)
def test_the_sweep_is_refused_unless_the_thread_is_settled(google, run_sweep_resolve, doc, replies) -> None:
    _thread(doc, "comment.user")["replies"].extend(_reply(**reply) for reply in replies)
    before = doc.snapshot()
    result = _sweep(google, run_sweep_resolve)
    assert (result.state, result.exit_code) == ("refused", 1) and doc.snapshot() == before, result


def test_the_sweep_needs_an_open_thread_and_its_own_opening_words(google, run_sweep_resolve, doc) -> None:
    thread = _thread(doc, "comment.user")
    thread["replies"].append(_reply())
    with pytest.raises(SystemExit) as wrong_usage:
        _sweep(google, run_sweep_resolve, "Settled.")
    assert wrong_usage.value.code == 2 and thread["status"] == "OPEN"
    thread["status"] = "RESOLVED"
    assert _sweep(google, run_sweep_resolve).state == "refused" and len(thread["replies"]) == 1
    doc.comments.remove(thread)
    assert _sweep(google, run_sweep_resolve).state == "refused" and google.writes_received == 0


# Section 6: settling suggestions.


def test_only_an_agents_suggestions_are_accepted_all_or_none(google, run_command, run_mcp_tool, doc) -> None:
    before = doc.snapshot()
    for ids in (["suggest.user"], ["suggest.agent", "suggest.user"], ["suggest.agent", "suggest.gone"]):
        result = run_command("accept-suggestion", google.doc_id, *(part for i in ids for part in ("--suggestion-id", i)))
        assert (result.state, result.exit_code) == ("refused", 1), result
        assert run_mcp_tool("gdocs_accept_suggestion", doc_id_or_url=google.doc_id, suggestion_ids=ids).get("output_state") == "refused"
    result = run_command("accept-suggestion", google.doc_id, "--suggestion-id", "suggest.agent", "--dry-run")
    assert result.state == "ok" and result.out["dry_run"] is True and doc.snapshot() == before, result
    assert run_command("accept-suggestion", google.doc_id, "--suggestion-id", "suggest.agent").state == "ok"
    assert doc.view(accepted=False) == HEADER + "Text agent's.\n"


def test_on_a_suggest_doc_only_a_header_suggestion_is_accepted(google, run_command) -> None:
    doc = google.add(
        google.text("Owner: x"),
        google.text(" and y", inserted_by="suggest.header"),
        google.text(" · #suggest"),
        google.text(" · #edit", inserted_by="suggest.tag"),
        google.text("\nBody"),
        google.text(" more", inserted_by="suggest.body"),
        google.text(".\n"),
    )
    for name in ("header", "tag", "body"):
        doc.add_thread("suggestion", f"suggest.{name}", AGENT)
    before = doc.snapshot()
    for name in ("tag", "body"):
        result = run_command("accept-suggestion", google.doc_id, "--suggestion-id", f"suggest.{name}")
        assert (result.state, result.exit_code) == ("refused", 1), result
    assert doc.snapshot() == before
    assert run_command("accept-suggestion", google.doc_id, "--suggestion-id", "suggest.header").state == "ok"
    assert doc.view(accepted=False) == "Owner: x and y · #suggest\nBody.\n"


def test_reject_takes_an_agents_suggestion_and_refuses_the_users(google, run_command, doc) -> None:
    before = doc.snapshot()
    result = run_command("reject-suggestion", google.doc_id, "--suggestion-id", "suggest.user")
    assert (result.state, result.exit_code) == ("refused", 1) and doc.snapshot() == before, result
    assert run_command("reject-suggestion", google.doc_id, "--suggestion-id", "suggest.agent").state == "ok"
    assert doc.view() == HEADER + "Text user's.\n"


def test_on_a_suggest_doc_a_suggestion_in_both_header_and_text_is_refused(google, run_command) -> None:
    doc = google.add(
        google.text("Owner: x"),
        google.text(" and y", inserted_by="suggest.both"),
        google.text(" · #suggest\nBody"),
        google.text(" more", inserted_by="suggest.both"),
        google.text(".\n"),
    )
    doc.add_thread("suggestion", "suggest.both", AGENT)
    before = doc.snapshot()
    result = run_command("accept-suggestion", google.doc_id, "--suggestion-id", "suggest.both")
    assert (result.state, result.exit_code) == ("refused", 1) and doc.snapshot() == before, result


def test_delete_suggestion_withdraws_only_the_accounts_own(google, run_command, run_mcp_tool, doc) -> None:
    before = doc.snapshot()
    for suggestion in ("suggest.user", "suggest.gone"):
        result = run_command("delete-suggestion", google.doc_id, "--suggestion-id", suggestion)
        assert result.state in ("not_found", "error") and doc.snapshot() == before, result
        out = run_mcp_tool("gdocs_delete_suggestion", doc_id_or_url=google.doc_id, suggestion_id=suggestion)
        assert ("raised" in out or out["output_state"] == "not_found") and doc.snapshot() == before, out
    assert run_command("delete-suggestion", google.doc_id, "--suggestion-id", "suggest.agent").state == "ok"
    assert doc.view() == HEADER + "Text user's.\n"


# Section 7: rename and trash.


def test_rename_checks_first_and_changes_only_the_title(google, run_command, doc) -> None:
    before = doc.snapshot()
    result = run_command("rename", google.doc_id, "--title", "New", "--expect-title", "Another")
    assert (result.state, result.exit_code) == ("refused", 1), result
    assert run_command("rename", google.doc_id, "--title", "New", "--dry-run").state == "would_rename"
    for change in ({"trashed": True}, {"capabilities": {"canRename": False}}):
        doc.drive = change
        assert run_command("rename", google.doc_id, "--title", "New").state == "refused"
    doc.drive = {}
    assert doc.snapshot() == before
    result = run_command("rename", google.doc_id, "--title", "New", "--expect-title", "Test doc")
    assert (result.state, result.exit_code, result.out["changed"], doc.title) == ("renamed", 0, True, "New"), result
    for options in ([], ["--expect-title", "Another"], ["--dry-run"]):
        result = run_command("rename", google.doc_id, "--title", "New", *options)
        assert (result.state, result.out["changed"]) == ("renamed", False), result


@pytest.fixture
def own_doc(google, monkeypatch):
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    google.folders["deep"] = ["middle"]
    google.folders["middle"] = [google.nn_folder_id]
    return google.add(google.text(HEADER))


def test_trash_moves_the_accounts_own_doc_to_the_trash(google, run_command, own_doc) -> None:
    assert run_command("trash", google.doc_id, "--dry-run").state == "would_trash" and not own_doc.drive
    result = run_command("trash", google.doc_id)
    assert (result.state, result.exit_code, result.out["changed"]) == ("trashed", 0, True) and own_doc.drive["trashed"] is True, result
    result = run_command("trash", google.doc_id)
    assert (result.state, result.out["changed"]) == ("trashed", False), result


@pytest.mark.parametrize("title", ["NN Test — x", "[EXP COPY] x"])
def test_trash_takes_a_throwaway_doc_deep_in_the_nn_folder(google, run_command, own_doc, title) -> None:
    own_doc.drive, own_doc.title = {"parents": ["deep"]}, title
    assert run_command("trash", google.doc_id).state == "trashed"


TRASH_REFUSALS = {
    "not_a_google_doc": {"mimeType": "application/pdf"},
    "in_a_shared_drive": {"driveId": "shared"},
    "another_owner": {"ownedByMe": False, "owners": [{"emailAddress": "user@example.com"}]},
    "may_not_trash": {"capabilities": {"canTrash": False}},
    "a_real_doc_deep_in_the_nn_folder": {"parents": ["deep"]},
}


@pytest.mark.parametrize("drive", TRASH_REFUSALS.values(), ids=TRASH_REFUSALS)
def test_trash_is_refused_for_any_other_doc(google, run_command, own_doc, drive) -> None:
    own_doc.drive = dict(drive)
    for options in ([], ["--dry-run"]):
        result = run_command("trash", google.doc_id, *options)
        assert (result.state, result.exit_code) == ("refused", 1) and own_doc.drive == drive, result


def test_trash_is_refused_after_another_editor_or_without_the_folder_setting(google, run_command, own_doc, monkeypatch) -> None:
    own_doc.editors.append("user@example.com")
    assert run_command("trash", google.doc_id).state == "refused"
    own_doc.editors.pop()
    monkeypatch.delenv("NN_GDOCS_DEFAULT_FOLDER")
    assert run_command("trash", google.doc_id).state == "refused" and not own_doc.drive


APPROVED = ["--approved-by-user", "Yes, trash it", "--expect-title", "Test doc"]


def _log() -> Path:
    return Path(os.environ["HOME"]) / ".local/state/nn-gdocs/trash-approved-by-user.jsonl"


def test_an_approved_trash_is_logged_and_skips_the_title_and_editor_rules(google, run_command, own_doc) -> None:
    own_doc.drive = {"parents": ["deep"]}
    own_doc.editors.append("user@example.com")
    assert run_command("trash", google.doc_id, *APPROVED, "--dry-run").state == "would_trash" and not _log().exists()
    assert run_command("trash", google.doc_id, *APPROVED).state == "trashed" and own_doc.drive["trashed"] is True
    (line,) = _log().read_text().splitlines()
    assert all(words in line for words in ("Yes, trash it", "Test doc", google.doc_id, "claude")), line
    assert run_command("trash", google.doc_id, *APPROVED).out["changed"] is False and len(_log().read_text().splitlines()) == 1


def test_an_approved_trash_needs_the_exact_title_the_owner_and_the_log(google, run_command, own_doc) -> None:
    own_doc.title = "Changed since"
    assert run_command("trash", google.doc_id, *APPROVED).state == "refused"
    own_doc.title, own_doc.drive = "Test doc", {"ownedByMe": False, "owners": [{"emailAddress": "user@example.com"}]}
    assert run_command("trash", google.doc_id, *APPROVED).state == "refused" and not _log().exists()
    own_doc.drive = {}
    _log().mkdir(parents=True)  # a folder in the log's place, so it can't be written
    assert run_command("trash", google.doc_id, *APPROVED).exit_code != 0 and not own_doc.drive


@pytest.mark.parametrize("options", [APPROVED[:2], APPROVED[2:]], ids=["no_title", "no_approval"])
def test_an_approval_without_a_title_or_the_reverse_is_wrong_usage(google, run_command, own_doc, capsys, options) -> None:
    with pytest.raises(SystemExit) as wrong_usage:
        run_command("trash", google.doc_id, *options)
    assert wrong_usage.value.code == 2 and capsys.readouterr().out == "" and not own_doc.drive


# Section 7: create and format-tables.


def test_create_puts_a_pageless_doc_in_the_folder(google, run_command, monkeypatch) -> None:
    result = run_command("create", "--title", "Fresh", "--folder", google.nn_folder_id)
    new = google.docs[result.out["document_id"]]
    assert result.out["title"] == new.title == "Fresh" and new.doc_id in result.out["url"]
    assert new.drive["parents"] == [google.nn_folder_id]
    assert new.tabs[0].document_style["documentFormat"]["documentMode"] == "PAGELESS"
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    again = google.docs[run_command("create", "--title", "Fresh").out["document_id"]]
    assert again is not new and again.drive["parents"] == [google.nn_folder_id]


def test_create_whose_layout_fails_gives_the_new_docs_id(google, run_command) -> None:
    google.after_write = lambda: setattr(google, "write_failure", 403)
    result = run_command("create", "--title", "Fresh")
    (new,) = google.docs
    assert (result.state, result.exit_code) == ("error", 2) and new in result.reasons, result


def test_format_tables_fits_the_tables_and_then_has_nothing_to_do(google, run_command) -> None:
    long = "Several words that need a lot of room in a column of this table. " * 4
    doc = google.add(google.text(HEADER), google.table(["Name", "Meaning"], ["one", long]), google.text("End.\n"))
    doc.tabs[0].document_style = {"documentFormat": {"documentMode": "PAGES"}}
    words = doc.view()
    before = doc.snapshot()
    assert run_command("format-tables", google.doc_id, "--dry-run").out["changed"] is True and doc.snapshot() == before
    stale = run_command("format-tables", google.doc_id, "--expected-revision-id", "rev-0")
    assert (stale.state, stale.exit_code) == ("conflict", 1) and doc.snapshot() == before, stale
    assert run_command("format-tables", google.doc_id).out["changed"] is True
    widths = [c["width"]["magnitude"] for t in doc.tokens if t["kind"] == "table" for c in t["columns"]]
    assert sum(widths) <= 468 and doc.view() == words
    assert doc.tabs[0].document_style["documentFormat"]["documentMode"] == "PAGELESS"
    assert run_command("format-tables", google.doc_id).out["changed"] is False


@pytest.mark.parametrize(("options", "limit"), [([], 648), (["--max-width", "300"], 300)], ids=["default", "max_width"])
def test_format_tables_keeps_a_table_of_long_words_within_the_limit(google, run_command, options, limit) -> None:
    words = ["Characteristics", "Responsibilities", "Internationally", "Administration", "Recommendations", "Representatives"]
    doc = google.add(google.text(HEADER), google.table(words, words), google.text("End.\n"))
    assert run_command("format-tables", google.doc_id, *options).out["changed"] is True
    widths = [c["width"]["magnitude"] for t in doc.tokens if t["kind"] == "table" for c in t["columns"]]
    assert len(widths) == 6 and sum(widths) <= limit, widths


# Section 8: commands that change nothing.


def test_reading_commands_never_write(google, run_command, doc, tmp_path) -> None:
    before = doc.snapshot()
    for argv in (["read", google.doc_id], ["export", google.doc_id], ["export", google.doc_id, "-o", str(tmp_path / "x.md")], ["probe-doc", google.doc_id]):
        assert run_command(*argv).state == "ok", argv
    assert google.writes_received == 0 and doc.snapshot() == before and "Text." in (tmp_path / "x.md").read_text()


def test_read_lists_the_threads_whose_last_message_is_the_users(google, run_command, doc) -> None:
    author = {"displayName": USER, "me": False}
    _thread(doc, "comment.agent")["replies"].append({"author": author, "content": "Hm", "createTime": "2026-01-01T00:00:00Z", "postId": "p"})
    _thread(doc, "comment.user")["replies"].append(_reply())
    _thread(doc, "suggest.user")["status"] = "RESOLVED"
    listed = json.dumps(run_command("read", google.doc_id).out["threads_awaiting_agent"])
    assert "comment.agent" in listed and all(other not in listed for other in ("comment.user", "suggest.user", "suggest.agent")), listed


def test_read_gives_a_section_an_outline_or_the_tail(google, run_command) -> None:
    google.add(google.text(HEADER), *(google.text(f"{n} Part\n", style="HEADING_1") + google.text(f"Text of {n}.\n") for n in ("One", "Two", "Three")))
    section = run_command("read", google.doc_id, "--section", "two part").out["text"]
    assert "Text of Two." in section and "Text of One." not in section and "Text of Three." not in section
    assert run_command("read", google.doc_id, "--section", "Four").state == "not_found"
    assert run_command("read", google.doc_id, "--tail-chars", "6").out["text"].strip().endswith("Three.")
    outline = json.dumps(run_command("read", google.doc_id, "--outline-only").out["outline"])
    assert all(f"{n} Part" in outline for n in ("One", "Two", "Three")) and "Text of" not in outline


def test_a_section_ends_at_the_next_heading_of_its_level(google, run_command) -> None:
    parts = [("Purpose", 1), ("Detail", 2), ("Format", 1)]
    google.add(google.text(HEADER), *(google.text(f"{name}\n", style=f"HEADING_{level}") + google.text(f"Text of {name}.\n") for name, level in parts))
    section = run_command("read", google.doc_id, "--section", "purpose").out["text"]
    assert "Text of Purpose." in section and "Text of Detail." in section and "Text of Format." not in section
    section = run_command("read", google.doc_id, "--section", "detail").out["text"]
    assert "Text of Detail." in section and "Text of Purpose." not in section and "Text of Format." not in section


def test_a_line_in_a_code_block_is_not_a_heading(google, run_command, run_mcp_tool) -> None:
    block = "```\n# install\nuv sync\n```\n"
    google.add(
        google.text(HEADER),
        google.text("Commands\n", style="HEADING_1"),
        google.text(f"Run:\n{block}Still here.\n"),
        google.text("Next\n", style="HEADING_1"),
        google.text("Done.\n"),
    )
    section = run_command("read", google.doc_id, "--section", "commands").out["text"]
    assert "# install" in section and "Still here." in section and "Done." not in section
    assert run_command("read", google.doc_id, "--section", "install").state == "not_found"
    assert run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id, section="install")["output_state"] == "not_found"
    outline = json.dumps(run_command("read", google.doc_id, "--outline-only").out["outline"])
    assert "Commands" in outline and "Next" in outline and "install" not in outline


@pytest.mark.parametrize("options", [["--section", "x", "--outline-only"], ["--outline-only", "--tail-chars", "5"], ["--section", "x", "--tail-chars", "5"]])
def test_only_one_way_to_narrow_a_read_can_be_used(google, run_command, doc, options, capsys) -> None:
    try:
        exit_code = run_command("read", google.doc_id, *options).exit_code
    except SystemExit as wrong_usage:
        exit_code = wrong_usage.code
    assert exit_code == 2


def test_a_narrowed_read_and_the_mcp_tool_count_what_they_leave_out(google, run_command, run_mcp_tool, doc) -> None:
    doc.add_thread("comment", "comment.closed", USER, status="RESOLVED")
    google.add_tab(doc, google.text("Other tab.\n"))
    waiting = run_command("read", google.doc_id).out["threads_awaiting_agent"]
    narrowed = [run_command("read", google.doc_id, "--tail-chars", "3").out, run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id)]
    for out in narrowed:
        assert out["counts"] == {"open_comments": 2, "open_suggestion_threads": 2, "inline_suggestion_ranges": 2}, out
        assert out["threads_awaiting_agent"] == waiting and "comment.closed" not in json.dumps(out) and len(waiting) == 2, out
    asked = json.dumps(run_command("read", google.doc_id, "--tail-chars", "3", "--include-comments").out["comments"])
    assert "comment.agent" in asked and "comment.user" in asked and "comment.closed" not in asked
    everything = json.dumps(run_command("read", google.doc_id).out)
    assert all(thread in everything for thread in ("comment.agent", "suggest.agent"))


def test_a_tab_under_another_can_be_read(google, run_command, doc) -> None:
    google.add_tab(doc, google.text("Below.\n"), tab_id="t.below", title="Below", parent="t.0")
    out = run_command("read", google.doc_id, "--tab", "Below").out
    assert "Below." in out["text"] and "t.below" in json.dumps(out["tabs"]), out


def test_an_mcp_export_writes_only_in_the_export_folder_and_overwrites_only_when_asked(google, run_command, run_mcp_tool, doc, tmp_path, monkeypatch) -> None:
    result = run_mcp_tool("gdocs_export_md", doc_id_or_url=google.doc_id, output_path=str(tmp_path / "x.md"))
    assert "raised" in result and not (tmp_path / "x.md").exists(), result
    folder = tmp_path / "exports"
    folder.mkdir()
    monkeypatch.setenv("NN_GDOCS_EXPORT_DIR", str(folder))
    (folder / "old.md").write_text("old")
    assert run_mcp_tool("gdocs_export_md", doc_id_or_url=google.doc_id, output_path=str(folder / "old.md")).get("output_state") != "ok"
    run_mcp_tool("gdocs_export_md", doc_id_or_url=google.doc_id, output_path=str(tmp_path / "outside.md"))
    assert (folder / "old.md").read_text() == "old" and not (tmp_path / "outside.md").exists()
    assert run_mcp_tool("gdocs_export_md", doc_id_or_url=google.doc_id, output_path=str(folder / "old.md"), overwrite=True)["output_state"] == "ok"
    assert "Text." in (folder / "old.md").read_text()


def test_export_to_a_file_leaves_pending_suggestions_out(google, run_command, tmp_path) -> None:
    google.add(google.text(HEADER + "Old"), google.text(" gone", deleted_by="suggest.a"), google.text(" new", inserted_by="suggest.a"), google.text(".\n"))
    page = tmp_path / "page.md"
    page.write_text("An older export.")
    assert run_command("export", google.doc_id, "-o", str(page)).state == "ok"
    assert "Old gone." in page.read_text() and "new" not in page.read_text() and "older" not in page.read_text()


def test_export_can_apply_the_pending_suggestions(google, run_command, doc) -> None:
    google.add(google.text(HEADER + "Old"), google.text(" gone", deleted_by="suggest.a"), google.text(" new", inserted_by="suggest.a"), google.text(".\n"))
    assert "Old gone." in run_command("export", google.doc_id).out["markdown"]
    assert "Old new." in run_command("export", google.doc_id, "--pending-suggestions", "apply").out["markdown"]


# Section 1: results and errors.


def test_a_doc_that_is_not_there_is_not_found_everywhere(google, run_command, run_mcp_tool) -> None:
    missing = "MissingDoc_abcdefghijklmnopqrstuvwxyz"
    for argv in (["read"], ["export"], ["probe-doc"], ["edit-append", "--text", "x"], ["comment", "--quote", "a", "--text", "b"], ["rename", "--title", "x"]):
        result = run_command(argv[0], missing, *argv[1:])
        assert (result.state, result.exit_code) == ("not_found", 1), (argv, result)
    assert run_mcp_tool("gdocs_read", doc_id_or_url=missing).get("output_state") == "not_found"


def test_no_sign_in_is_an_error_and_wrong_usage_prints_nothing_to_stdout(google, run_command, capsys, monkeypatch, tmp_path) -> None:
    google.add(google.text(HEADER))
    for argv in (["sing"], ["read"], ["read", google.doc_id, "--nothing"]):
        with pytest.raises(SystemExit) as wrong_usage:
            run_command(*argv)
        assert wrong_usage.value.code == 2 and capsys.readouterr().out == ""
    with pytest.raises(SystemExit) as help_wanted:
        run_command("read", "--help")
    assert not help_wanted.value.code and capsys.readouterr().out
    monkeypatch.setenv("NN_GDOCS_CONFIG_DIR", str(tmp_path / "nothing"))
    result = run_command("read", google.doc_id)
    assert (result.state, result.exit_code) == ("error", 2) and "auth login" in result.reasons, result


def test_no_message_holds_a_token(google, run_command) -> None:
    google.add(google.text(HEADER))
    google.write_failure = 403
    result = run_command("edit-append", google.doc_id, "--text", "x")
    assert "made-up-" not in json.dumps(result.out) + result.stderr
