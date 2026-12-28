"""tools__contract, sections 5 to 8: comment threads, settling suggestions, commands on whole docs, and commands that change nothing."""

from __future__ import annotations

import html
import json
import os
import re
import shlex
import sys
import time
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
    assert "A comment or suggestion that the command names isn't there" in result.reasons, result


@pytest.mark.parametrize("thread", ["comment.user", "suggest.user"])
@pytest.mark.parametrize(
    ("lacking", "complete", "advice"),
    [
        ("Suggested: a shorter sentence.", "Suggested: suggest.abc123, a shorter sentence.", ["suggestion_ids", "nn-gdocs read DOC", "start with Done"]),
        ("Deferred: next week.", "Deferred: next week, [[agent_tasks__list]].", ["agent_tasks__list", "GitHub issue", "create it first"]),
        ("Deferred until the tool has changed.", "Deferred until the tool has changed: NN issue #12.", ["GitHub issue"]),
    ],
)
def test_a_reply_to_the_user_names_its_suggestion_or_where_the_work_is_tracked(
    google, run_command, run_mcp_tool, doc, thread, lacking, complete, advice
) -> None:
    kind = "comment" if thread.startswith("comment") else "suggestion"
    result = run_command("reply", google.doc_id, f"--{kind}-id", thread, "--text", lacking)
    assert (result.state, result.exit_code) == ("refused", 1) and all(a in result.reasons for a in ["send the reply again", *advice]), result
    out = run_mcp_tool("gdocs_reply", doc_id_or_url=google.doc_id, text=lacking, **{f"{kind}_id": thread})
    assert out.get("output_state") == "refused" and "send the reply again" in str(out), out
    changes = [{"op": "reply", f"{kind}_id": thread, "text": lacking}, {"op": "reply", f"{kind}_id": thread, "text": "Done"}]
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=changes)
    assert [c["status"] for c in out["changes"]] == ["refused", "applied"], out
    assert run_command("reply", google.doc_id, f"--{kind}-id", thread, "--text", complete).state == "ok"
    assert [r["content"] for r in _thread(doc, thread)["replies"]] == ["Done", complete]


@pytest.mark.parametrize("is_caller", [True, False], ids=["the caller's thread", "another agent's thread"])
@pytest.mark.parametrize("text", ["Suggested: shorter.", "Deferred: next week."])
def test_a_reply_in_an_agents_thread_may_say_what_it_likes(google, run_command, run_mcp_tool, doc, text, is_caller) -> None:
    _thread(doc, "comment.agent")["headPost"]["author"]["me"] = is_caller
    result = run_command("reply", google.doc_id, "--comment-id", "comment.agent", "--text", text)
    assert result.state == "ok" and not result.out["warnings"], result
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[{"op": "reply", "comment_id": "comment.agent", "text": text}])
    assert out["output_state"] == "applied" and not out["warnings"], out


def test_a_reply_is_posted_when_who_started_the_thread_can_not_be_told(google, run_command, run_mcp_tool, doc) -> None:
    del _thread(doc, "comment.agent")["headPost"]["author"]
    assert run_command("reply", google.doc_id, "--comment-id", "comment.agent", "--text", "Deferred: next week.").state == "ok"
    _watch_file().parent.mkdir(parents=True, exist_ok=True)
    _watch_file().write_text("not JSON")
    result = run_command("reply", google.doc_id, "--comment-id", "comment.user", "--text", "Deferred: next week.")
    assert result.state == "ok" and all(a in str(result.out["warnings"]) for a in ("wasn't checked", "check the reply yourself")), result
    change = {"op": "reply", "comment_id": "comment.user", "text": "Suggested: shorter."}
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[change])
    assert out["output_state"] == "applied" and "wasn't checked" in str(out["warnings"]), out


def test_a_reply_refused_beside_its_suggestion_can_be_sent_again_with_the_id_from_the_result(google, run_mcp_tool) -> None:
    doc = google.add(google.text(SUGGEST_HEADER + "One two three.\n"))
    doc.add_thread("comment", "comment.user", USER)
    reply = {"op": "reply", "comment_id": "comment.user", "text": "Suggested: a figure."}
    changes = [{"op": "replace", "find": "two", "text": "2"}, reply]
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=changes)
    assert [c["status"] for c in out["changes"]] == ["applied", "refused"], out
    again = {**reply, "text": f"Suggested: {out['changes'][0]['suggestion_ids'][0]}, a figure."}
    assert run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[again])["output_state"] == "applied"


def test_a_doc_change_list_gives_the_id_of_each_suggestion_it_makes(google, run_mcp_tool) -> None:
    doc = google.add(google.text(SUGGEST_HEADER + "One two three.\nFour five six.\nSeven eight.\n"))
    changes = [
        {"op": "insert_after", "find": "Seven", "text": " and"},
        {"op": "replace", "find": " five", "text": ""},
        {"op": "replace", "find": "two", "text": "2"},
    ]
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=changes)
    ids = [c["suggestion_ids"] for c in out["changes"]]
    assert [len(found) for found in ids] == [1, 1, 1] and {i for (i,) in ids} == {s["suggestionId"] for s in doc.suggestions}, out

    def words(key: str, suggestion_id: str) -> str:
        return "".join(token["unit"] for token in doc.tokens if suggestion_id in token.get(key, []))

    assert [(words("deleted_by", i), words("inserted_by", i)) for (i,) in ids] == [("", " and"), (" five", ""), ("two", "2")], out


@pytest.mark.parametrize("joins", [True, False], ids=["joined_to_it", "apart_from_it"])
def test_a_change_beside_an_older_suggestion_gives_the_ids_of_all_that_hold_it(google, run_mcp_tool, joins) -> None:
    doc = google.add(google.text("Owner: x · #suggest\nOne"), google.text(" and", inserted_by="suggest.old"), google.text(" two.\n"))
    doc.add_thread("suggestion", "suggest.old", USER)

    def google_joins_the_deletion_to_the_older_one() -> None:
        for token in doc.tokens:
            if token.get("deleted_by"):
                token["deleted_by"] = ["suggest.old"]

    if joins:
        google.after_write = google_joins_the_deletion_to_the_older_one
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[{"op": "replace", "find": " two", "text": " 2"}])
    new_ids = {i for token in doc.tokens for i in token.get("inserted_by", [])} - {"suggest.old"}
    assert out["output_state"] == "applied" and len(new_ids) == 1, out
    assert set(out["changes"][0]["suggestion_ids"]) == new_ids | ({"suggest.old"} if joins else set()), out


@pytest.mark.parametrize(
    ("beside_an_older_one", "joins"), [(True, True), (True, False), (False, False)], ids=["joined_to_an_older_one", "beside_one", "right_before_a_chip"]
)
def test_a_deletion_gives_the_id_of_the_suggestion_that_holds_it(google, run_mcp_tool, beside_an_older_one, joins) -> None:
    beside = google.text(" and", inserted_by="suggest.old") if beside_an_older_one else []
    doc = google.add(google.text("Owner: x · #suggest\nAsk"), beside, google.text(" two"), google.chip("person", "Ann Lee"), google.text(" today.\n"))
    if beside_an_older_one:
        doc.add_thread("suggestion", "suggest.old", USER)
    if joins:

        def google_joins_them() -> None:
            for token in doc.tokens[slice(*doc.find(" two"))]:
                token["deleted_by"] = ["suggest.old"]

        google.after_write = google_joins_them
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[{"op": "replace", "find": " two", "text": ""}])
    ids = doc.tokens[doc.find(" two")[0]]["deleted_by"]
    assert out["output_state"] == "applied" and ids and out["changes"][0]["suggestion_ids"] == ids and (ids == ["suggest.old"]) is joins, out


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


@pytest.mark.parametrize("dry_run", [True, False], ids=["dry_run", "real_run"])
def test_a_doc_change_list_closes_only_an_agents_thread(google, run_mcp_tool, doc, dry_run) -> None:
    before = doc.snapshot()
    changes = [{"op": "reply", "comment_id": thread, "text": "Done", "resolve": True} for thread in ("comment.user", "comment.agent")]
    changes.append({"op": "reply", "comment_id": "comment.user", "text": "Done"})
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=changes, dry_run=dry_run)
    made = "would_apply" if dry_run else "applied"
    assert out["output_state"] == "partly_applied" and [c["status"] for c in out["changes"]] == ["refused", made, made], out
    if dry_run:
        assert doc.snapshot() == before
    else:
        assert {c["commentId"]: (c["status"], len(c["replies"])) for c in doc.comments} == {"comment.user": ("OPEN", 1), "comment.agent": ("RESOLVED", 1)}


def test_a_thread_without_an_author_can_not_be_closed(google, run_command, doc) -> None:
    del _thread(doc, "comment.agent")["headPost"]["author"]
    before = doc.snapshot()
    result = run_command("reply", google.doc_id, "--comment-id", "comment.agent", "--text", "Done", "--resolve")
    assert (result.state, result.exit_code) == ("refused", 1) and doc.snapshot() == before, result


def test_reopen_works_on_the_users_thread(google, run_command, doc) -> None:
    _thread(doc, "comment.user")["status"] = "RESOLVED"
    assert run_command("reply", google.doc_id, "--comment-id", "comment.user", "--text", "Again", "--reopen").state == "ok"
    assert _thread(doc, "comment.user")["status"] == "OPEN"


@pytest.mark.parametrize("option", ["--resolve", "--reopen"])
def test_a_suggestions_thread_can_not_be_closed_or_reopened(google, run_command, doc, option) -> None:
    before = doc.snapshot()
    result = run_command("reply", google.doc_id, "--suggestion-id", "suggest.agent", "--text", "Done", option)
    assert (result.state, result.exit_code) == ("error", 2) and doc.snapshot() == before, result


@pytest.mark.parametrize(
    "content",
    [
        "not JSON",
        "[]",
        '{"ignore_display_names": "Agent"}',
        '{"ignore_display_names": ["Agent"], "ignore_emails": ["agent@example.com", 5]}',
        '{"ignore_display_names": []}',
    ],
    ids=["not_json", "not_an_object", "not_a_list", "a_number_in_a_list", "names_no_account"],
)
def test_without_a_usable_list_of_agents_nothing_is_settled_but_read_works(google, run_command, run_sweep_resolve, doc, content) -> None:
    _watch_file().write_text(content)
    _thread(doc, "comment.user")["replies"].append(_reply())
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
    result = _sweep(google, run_sweep_resolve)
    assert (result.state, result.exit_code) == ("error", 2) and doc.snapshot() == before, result
    result = run_command("read", google.doc_id)
    assert result.state == "ok" and "warn" in json.dumps(result.out).lower(), result


@pytest.mark.parametrize(
    "argv",
    [
        ["reply", "--comment-id", "comment.agent", "--text", "Done", "--resolve"],
        ["reject-suggestion", "--suggestion-id", "suggest.agent"],
        ["accept-suggestion", "--suggestion-id", "suggest.agent"],
    ],
    ids=lambda argv: argv[0],
)
@pytest.mark.parametrize("calling", [True, False], ids=["calling_account", "another_account"])
def test_of_the_accounts_that_the_list_does_not_name_only_the_calling_one_is_an_agent(google, run_command, doc, argv, calling) -> None:
    _watch_file().write_text('{"ignore_display_names": ["Another agent"]}')
    for thread_id in ("comment.agent", "suggest.agent"):
        _thread(doc, thread_id)["headPost"]["author"]["me"] = calling
    before = doc.snapshot()
    result = run_command(argv[0], google.doc_id, *argv[1:])
    assert result.state == ("ok" if calling else "refused") and (doc.snapshot() != before) is calling, result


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


@pytest.mark.parametrize(("command", "author"), [("reject-suggestion", AGENT), ("reject-suggestion", "Codex"), ("accept-suggestion", "Codex")])
def test_without_a_list_of_agents_only_their_suggestions_are_settled(google, run_command, doc, no_agent_list, command, author) -> None:
    _thread(doc, "suggest.agent")["headPost"]["author"] = {"displayName": author, "me": author == AGENT}
    before = doc.snapshot()
    assert run_command(command, google.doc_id, "--suggestion-id", "suggest.user").state == "refused" and doc.snapshot() == before
    assert run_command(command, google.doc_id, "--suggestion-id", "suggest.agent").state == "ok"
    accepted = command == "accept-suggestion"
    assert doc.view(accepted=False) == HEADER + ("Text agent's.\n" if accepted else "Text.\n")
    assert doc.view() == HEADER + ("Text agent's user's.\n" if accepted else "Text user's.\n")
    assert _thread(doc, "suggest.user")["status"] == "OPEN"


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
        [{"hours_ago": 72, "post_id": "post.first"}, {"hours_ago": 1}],
        [{"content": "Question: which?"}],
        [{"content": "Donec"}],
        [{"post_id": "post.other"}],
        [{}, {"author": USER, "post_id": "post.newer"}],
        [{"commentAction": "REOPEN"}],
        [{"author": None}],
        [{"createTime": "soon"}],
        [{"deleted": True}],
        [{"post_id": "post.first"}, {"deleted": True}],
        [{}, {"deleted": True, "post_id": "post.newer"}],
    ],
    ids=[
        "no_reply",
        "user_wrote_it",
        "too_young",
        "too_young_after_an_old_done",
        "question",
        "other_word",
        "other_id",
        "user_answered",
        "reopened_the_thread",
        "no_author",
        "no_time",
        "deleted",
        "deleted_after_a_done",
        "deleted_after_the_named_one",
    ],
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


def test_only_an_agents_pending_suggestions_are_accepted_all_or_none(google, run_command, run_mcp_tool, doc) -> None:
    for status in ("ACCEPTED", "REJECTED"):
        doc.add_thread("suggestion", f"suggest.{status}", AGENT, status=status)
    before = doc.snapshot()
    for ids in (["suggest.user"], *(["suggest.agent", f"suggest.{other}"] for other in ("user", "gone", "ACCEPTED", "REJECTED"))):
        result = run_command("accept-suggestion", google.doc_id, *(part for i in ids for part in ("--suggestion-id", i)))
        assert (result.state, result.exit_code) == ("refused", 1), result
        assert run_mcp_tool("gdocs_accept_suggestion", doc_id_or_url=google.doc_id, suggestion_ids=ids).get("output_state") == "refused"
    result = run_command("accept-suggestion", google.doc_id, "--suggestion-id", "suggest.agent", "--dry-run")
    assert result.state == "ok" and result.out["dry_run"] is True and doc.snapshot() == before, result
    assert run_command("accept-suggestion", google.doc_id, "--suggestion-id", "suggest.agent").state == "ok"
    assert doc.view(accepted=False) == HEADER + "Text agent's.\n"


@pytest.mark.parametrize("through_mcp", [False, True], ids=["command", "mcp_tool"])
def test_on_a_suggest_doc_only_a_header_suggestion_is_accepted(google, run_command, run_mcp_tool, through_mcp) -> None:
    doc = google.add(
        google.text("Owner: x"),
        google.text(" old", deleted_by="suggest.header"),
        google.text(" and y", inserted_by="suggest.header", link="https://example.com/"),
        google.text(" · #suggest · #last_edit: 2020-01-01"),
        google.text(" · #edit", inserted_by="suggest.tag"),
        google.text("\nRead to use: a"),
        google.text(" and b", inserted_by="suggest.use"),
        google.text("\nRead to change: c"),
        google.text(" and d", inserted_by="suggest.change"),
        google.text("\nRelated: z", inserted_by="suggest.line"),
        google.text("\nBody"),
        google.text(" more", inserted_by="suggest.body"),
        google.text(".\n"),
    )
    for name in ("header", "tag", "use", "change", "line", "body"):
        doc.add_thread("suggestion", f"suggest.{name}", AGENT)

    def accept(*suggestions: str) -> str:
        if through_mcp:
            return run_mcp_tool("gdocs_accept_suggestion", doc_id_or_url=google.doc_id, suggestion_ids=list(suggestions))["output_state"]
        return run_command("accept-suggestion", google.doc_id, *(part for one in suggestions for part in ("--suggestion-id", one))).state

    before = doc.snapshot()
    assert [accept(f"suggest.{name}") for name in ("tag", "line", "body")] == ["refused"] * 3 and doc.snapshot() == before
    assert accept("suggest.header", "suggest.body") == accept("suggest.body", "suggest.header") == "refused" and doc.snapshot() == before
    assert [accept(f"suggest.{name}") for name in ("header", "use", "change")] == ["ok"] * 3
    header = "Owner: x[ and y](https://example.com/) · #suggest · #last_edit: 2020-01-01\nRead to use: a and b\nRead to change: c and d\n"
    assert doc.view(accepted=False) == header + "Body.\n"


def test_on_a_suggest_doc_with_only_tags_no_suggestion_that_changes_the_suggest_tag_or_the_text_is_accepted(google, run_command) -> None:
    doc = google.add(
        google.text("#live · "),
        google.text("#suggest", deleted_by="suggest.tag"),
        google.text("#edit", inserted_by="suggest.tag"),
        google.text("\nRead to use: a"),
        google.text(" and b", inserted_by="suggest.use"),
        google.text("\nBody"),
        google.text(" more", inserted_by="suggest.body"),
        google.text(".\n"),
    )
    for name in ("tag", "use", "body"):
        doc.add_thread("suggestion", f"suggest.{name}", AGENT)
    before = doc.snapshot()
    for name in ("tag", "body"):
        assert run_command("accept-suggestion", google.doc_id, "--suggestion-id", f"suggest.{name}").state == "refused"
    assert doc.snapshot() == before
    assert run_command("accept-suggestion", google.doc_id, "--suggestion-id", "suggest.use").state == "ok"
    assert doc.view(accepted=False) == "#live · #suggest\nRead to use: a and b\nBody.\n"


@pytest.mark.parametrize("what", ["line_break", "field_name", "link_in_the_text"])
def test_on_a_suggest_doc_a_suggestion_that_changes_the_header_lines_or_a_format_below_is_refused(google, run_command, what) -> None:
    doc = google.add(google.text("Parent: up · Owner: x · #suggest\nRelated: a\nBody.\n"))
    if what == "line_break":
        doc.tokens[doc.find("\nRelated")[0]]["deleted_by"] = ["suggest.a"]
    else:
        words = "Related" if what == "field_name" else "Related: a"
        start, end = doc.find(words)
        if what == "field_name":
            for token in doc.tokens[start:end]:
                token["deleted_by"] = ["suggest.a"]
        doc.tokens[end:end] = google.text("Notes" if what == "field_name" else " and b", inserted_by="suggest.a")
    if what == "link_in_the_text":
        for token in doc.tokens[slice(*doc.find("Body"))]:
            token["style_changes"] = {"suggest.a": {"link": {"url": "https://example.com/"}}}
    doc.add_thread("suggestion", "suggest.a", AGENT)
    before = doc.snapshot()
    result = run_command("accept-suggestion", google.doc_id, "--suggestion-id", "suggest.a")
    assert (result.state, result.exit_code) == ("refused", 1) and doc.snapshot() == before, result


def test_reject_takes_an_agents_suggestion_and_refuses_the_users(google, run_command, run_mcp_tool, doc) -> None:
    before = doc.snapshot()
    result = run_command("reject-suggestion", google.doc_id, "--suggestion-id", "suggest.user")
    assert (result.state, result.exit_code) == ("refused", 1), result
    out = run_mcp_tool("gdocs_reject_suggestion", doc_id_or_url=google.doc_id, suggestion_id="suggest.user")
    assert out.get("output_state") == "refused" and doc.snapshot() == before, out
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


@pytest.mark.parametrize(
    ("argv", "rejected", "accepted"),
    [
        (["accept-suggestion", "DOC", "suggest.a", "--id", "suggest.b"], "Text a b.\n", "Text a b c.\n"),
        (["reject-suggestion", "DOC", "suggest.a"], "Text.\n", "Text b c.\n"),
        (["delete-suggestion", "DOC", "--id", "suggest.a"], "Text.\n", "Text b c.\n"),
    ],
    ids=["accept", "reject", "delete"],
)
def test_a_suggestions_id_can_be_given_without_its_option(google, run_command, argv, rejected, accepted) -> None:
    """tools__contract, section 1, Guessed arguments. The others stay pending: the doc's text differs with them rejected and accepted."""
    doc = google.add(google.text(HEADER + "Text"), *(google.text(f" {name}", inserted_by=f"suggest.{name}") for name in "abc"), google.text(".\n"))
    for name in "abc":
        doc.add_thread("suggestion", f"suggest.{name}", AGENT)
    result = run_command(*(google.doc_id if part == "DOC" else part for part in argv))
    assert result.state == "ok" and (doc.view(accepted=False), doc.view()) == (HEADER + rejected, HEADER + accepted), (result, doc.view())


# Section 7: rename and trash.


def test_rename_checks_first_and_changes_only_the_title(google, run_command, run_mcp_tool, doc) -> None:
    before = doc.snapshot()
    result = run_command("rename", google.doc_id, "--title", "New", "--expect-title", "Another")
    assert (result.state, result.exit_code) == ("refused", 1), result
    assert run_mcp_tool("gdocs_rename", doc_id_or_url=google.doc_id, title="New", expect_title="Another")["output_state"] == "refused"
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


@pytest.mark.parametrize("title", ["NN Test — x", "[EXP COPY] x", "trial_x"])
def test_trash_takes_a_throwaway_doc_deep_in_the_nn_folder(google, run_command, own_doc, title) -> None:
    own_doc.drive, own_doc.title = {"parents": ["deep"]}, title
    assert run_command("trash", google.doc_id).state == "trashed"


@pytest.mark.parametrize("title", ["x trial_x", "x_trial_x", "[trial_x"])
def test_trash_refuses_a_doc_in_the_nn_folder_whose_title_only_holds_trial_later_on(google, run_command, own_doc, title) -> None:
    own_doc.drive, own_doc.title = {"parents": ["deep"]}, title
    assert run_command("trash", google.doc_id).state == "refused" and not own_doc.drive.get("trashed")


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


def test_the_refusal_of_a_real_nn_doc_names_the_options_for_junk_with_its_title(google, run_command, own_doc) -> None:
    own_doc.drive, own_doc.title = {"parents": ["deep"]}, """Ned's "old" plan for $HOME"""
    result = run_command("trash", google.doc_id)
    assert result.state == "refused" and "--junk" in result.reasons, result
    command = shlex.shlex(result.reasons.partition("--expect-title ")[2], posix=True)
    command.whitespace_split, command.commenters = True, ""
    assert next(command).rstrip("`.,;:)") == own_doc.title, result


def test_trash_is_refused_after_another_editor_or_without_the_folder_setting(google, run_command, own_doc, monkeypatch) -> None:
    own_doc.editors.append("user@example.com")
    assert run_command("trash", google.doc_id).state == "refused"
    own_doc.editors.pop()
    own_edit, unknown = own_doc.drive_revisions()[0], {"displayName": "Someone", "me": False}  # Drive can leave out an editor's address
    own_doc.revisions = [own_edit | {"lastModifyingUser": unknown}, own_edit | {"id": "1"}]
    assert run_command("trash", google.doc_id).state == "refused" and not own_doc.drive
    own_doc.revisions = None
    monkeypatch.delenv("NN_GDOCS_DEFAULT_FOLDER")
    assert run_command("trash", google.doc_id).state == "refused" and not own_doc.drive


APPROVED = ["--approved-by-user", "Yes, trash it", "--expect-title", "Test doc"]


def _log() -> Path:
    return Path(os.environ["HOME"]) / ".local/state/nn-gdocs/trash-approved-by-user.jsonl"


@pytest.mark.parametrize("agent", ["tools_tester", None])
def test_an_approved_trash_is_logged_and_skips_the_title_and_editor_rules(google, run_command, own_doc, monkeypatch, agent) -> None:
    monkeypatch.delenv("NN_AGENT_NAME", raising=False)
    if agent:
        monkeypatch.setenv("NN_AGENT_NAME", agent)
    own_doc.drive = {"parents": ["deep"]}
    own_doc.editors.append("user@example.com")
    own_doc.tokens[-1:-1] = google.text("Kept words. ") + google.text("Only suggested.", inserted_by="suggest.a")
    own_doc.add_thread("suggestion", "suggest.a", USER)
    google.add_tab(own_doc, google.text("Second tab.\n"))
    exported = run_command("export", google.doc_id).out
    text = exported["markdown"]
    assert "Kept words." in text and "Only suggested." not in text and "Second tab." not in text
    copies = Path(os.environ["HOME"]) / ".local/state/NN_logs/tools/gdocs_tools/trashed_docs"
    dry_run = run_command("trash", google.doc_id, *APPROVED, "--dry-run")
    assert dry_run.state == "would_trash" and "copy" not in dry_run.out and not _log().exists() and not copies.exists()
    result = run_command("trash", google.doc_id, *APPROVED)
    assert result.state == "trashed" and own_doc.drive["trashed"] is True
    (copy,) = copies.iterdir()
    assert result.out["copy"] == str(copy) and copy.name.startswith(f"Test_doc__{google.doc_id}__") and copy.read_text() == text
    assert result.out["warnings"] == exported["warnings"] != [], result  # the second tab was left out
    line = json.loads(_log().read_text())
    assert datetime.now(UTC) - timedelta(minutes=1) < datetime.fromisoformat(line.pop("time")) <= datetime.now(UTC)
    expected = {"account": "claude", "agent": agent, "owner": "agent@example.com", "document_id": google.doc_id, "name": "Test doc"}
    assert line == expected | {"approved_by_user": "Yes, trash it", "copy": str(copy)}
    again = run_command("trash", google.doc_id, *APPROVED).out
    assert again["changed"] is False and "copy" not in again and len(_log().read_text().splitlines()) == 1


def test_the_mcp_tool_trashes_a_doc_that_the_user_approved(google, run_mcp_tool, own_doc) -> None:
    own_doc.drive = {"parents": ["deep"]}
    trash = {"doc_id_or_url": google.doc_id, "approved_by_user": "Yes, trash it"}
    assert run_mcp_tool("gdocs_trash", **trash, expect_title="Another")["output_state"] == "refused" and not own_doc.drive.get("trashed")
    out = run_mcp_tool("gdocs_trash", **trash, expect_title="Test doc")
    line = json.loads(_log().read_text())
    assert out["output_state"] == "trashed" and own_doc.drive["trashed"] is True
    assert line["approved_by_user"] == "Yes, trash it" and line["copy"] == out["copy"] and Path(out["copy"]).read_text(), line


def test_a_doc_that_is_restored_and_trashed_again_gets_a_second_copy(google, run_command, own_doc) -> None:
    own_doc.tokens[-1:-1] = google.text("Old words.")
    first = Path(run_command("trash", google.doc_id, *APPROVED).out["copy"])
    own_doc.drive["trashed"] = False
    own_doc.tokens[-1:-1] = google.text(" New words.")
    time.sleep(1.1)  # the time in the file's name is in whole seconds
    second = Path(run_command("trash", google.doc_id, *APPROVED).out["copy"])
    assert first != second and "New words." not in first.read_text() and "Old words. New words." in second.read_text()


def test_an_approved_trash_stops_when_the_text_cannot_be_saved(google, run_command, own_doc) -> None:
    folder = Path(os.environ["HOME"]) / ".local/state/NN_logs/tools/gdocs_tools/trashed_docs"
    folder.parent.mkdir(parents=True)
    folder.write_text("a file in the folder's place")
    assert run_command("trash", google.doc_id, *APPROVED).state == "error" and not own_doc.drive and not _log().exists()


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


@pytest.mark.parametrize("through_mcp", [False, True], ids=["command", "mcp_tool"])
def test_without_pageless_a_doc_keeps_its_pages(google, run_command, run_mcp_tool, through_mcp) -> None:
    def run(name: str, *options: str, **arguments) -> dict:
        if through_mcp:
            return run_mcp_tool("gdocs_" + name.replace("-", "_"), pageless=False, **arguments)
        return run_command(name, *options, "--no-pageless").out

    new = google.docs[run("create", "--title", "Fresh", title="Fresh")["document_id"]]
    assert new.tabs[0].document_style["documentFormat"]["documentMode"] == "PAGES"
    doc = google.add(google.text(HEADER), google.table(*WIDE_TABLE), google.text("End.\n"))
    doc.tabs[0].document_style = {"documentFormat": {"documentMode": "PAGES"}}
    assert run("format-tables", google.doc_id, doc_id_or_url=google.doc_id)["changed"] is True
    assert 0 < sum(_widths(doc)) <= 468 and doc.tabs[0].document_style["documentFormat"]["documentMode"] == "PAGES"


# An n in Arial 11 is 0.556 times 11 points wide, and Google leaves 5 points free on each side of a cell. So this table needs more than 468 points.
WIDE_TABLE = [["n" * 16] * 5 + ["Notes"], ["x"] * 5 + ["word " * 60]]
MARGINS = {
    "pageSize": {"width": {"magnitude": 612, "unit": "PT"}, "height": {"magnitude": 792, "unit": "PT"}},
    "marginLeft": {"magnitude": 100, "unit": "PT"},
    "marginRight": {"magnitude": 150, "unit": "PT"},
}


def _widths(doc) -> list[float]:
    return [c["width"]["magnitude"] for t in doc.tokens if t["kind"] == "table" for c in t["columns"]]


@pytest.mark.parametrize(
    ("options", "limits"), [([], (0, 612 - 100 - 150)), (["--max-width", "600"], (468, 600))], ids=["the_pages_margins", "max_width_beyond_the_page"]
)
def test_without_pageless_a_table_fits_between_the_margins_or_in_max_width(google, run_command, options, limits) -> None:
    doc = google.add(google.text(HEADER), google.table(*WIDE_TABLE), google.text("End.\n"))
    doc.tabs[0].document_style = {"documentFormat": {"documentMode": "PAGES"}} | MARGINS
    assert run_command("format-tables", google.doc_id, "--no-pageless", *options).out["changed"] is True
    assert limits[0] < sum(_widths(doc)) <= limits[1] and doc.tabs[0].document_style["documentFormat"]["documentMode"] == "PAGES", _widths(doc)


def test_without_pageless_a_tab_that_is_pageless_already_is_fitted_as_by_default(google, run_command) -> None:
    widths = []
    for options in ([], ["--no-pageless"]):
        doc = google.add(google.text(HEADER), google.table(*WIDE_TABLE), google.text("End.\n"))
        doc.tabs[0].document_style |= MARGINS
        assert run_command("format-tables", google.doc_id, *options).out["changed"] is True
        assert doc.tabs[0].document_style["documentFormat"]["documentMode"] == "PAGELESS"
        widths.append(_widths(doc))
    assert widths[0] == widths[1] and 468 < sum(widths[0]) <= 648, widths


def test_create_without_pageless_leaves_the_tables_as_google_made_them(google, run_command, tmp_path) -> None:
    page = tmp_path / "page.md"
    names, words = WIDE_TABLE
    page.write_text(f"| {' | '.join(names)} |\n|{' --- |' * len(names)}\n| {' | '.join(words)} |\n")
    new = google.docs[run_command("create", "--title", "Fresh", "--from-md", str(page), "--no-pageless").out["document_id"]]
    (table,) = [token for token in new.tokens if token["kind"] == "table"]
    assert table["columns"] == [{"widthType": "EVENLY_DISTRIBUTED"}] * len(names)
    assert new.tabs[0].document_style["documentFormat"]["documentMode"] == "PAGES"


def test_create_whose_layout_fails_gives_the_new_docs_id(google, run_command) -> None:
    google.after_write = lambda: setattr(google, "write_failure", 403)
    result = run_command("create", "--title", "Fresh")
    (new,) = google.docs
    assert (result.state, result.exit_code) == ("error", 2) and new in result.reasons, result


def test_format_tables_fits_the_tables_and_then_has_nothing_to_do(google, run_command, run_mcp_tool) -> None:
    long = "Several words that need a lot of room in a column of this table. " * 4
    doc = google.add(google.text(HEADER), google.table(["Name", "Meaning"], ["one", long]), google.text("End.\n"))
    doc.tabs[0].document_style = {"documentFormat": {"documentMode": "PAGES"}}
    words = doc.view()
    before = doc.snapshot()
    assert run_command("format-tables", google.doc_id, "--dry-run").out["changed"] is True and doc.snapshot() == before
    stale = run_command("format-tables", google.doc_id, "--expected-revision-id", "rev-0")
    assert (stale.state, stale.exit_code) == ("conflict", 1), stale
    stale = run_mcp_tool("gdocs_format_tables", doc_id_or_url=google.doc_id, expected_revision_id="rev-0")
    assert stale["output_state"] == "conflict" and doc.snapshot() == before, stale
    assert run_command("format-tables", google.doc_id).out["changed"] is True
    widths = [c["width"]["magnitude"] for t in doc.tokens if t["kind"] == "table" for c in t["columns"]]
    assert sum(widths) <= 468 and doc.view() == words
    assert doc.tabs[0].document_style["documentFormat"]["documentMode"] == "PAGELESS"
    before, writes = doc.snapshot(), google.writes_received
    again = run_command("format-tables", google.doc_id).out
    assert again["changed"] is False and doc.snapshot() == before and google.writes_received == writes, again


@pytest.mark.parametrize(("options", "limit"), [([], 648), (["--max-width", "300"], 300)], ids=["default", "max_width"])
def test_format_tables_keeps_a_table_of_long_words_within_the_limit(google, run_command, options, limit) -> None:
    words = ["Characteristics", "Responsibilities", "Internationally", "Administration", "Recommendations", "Representatives"]
    doc = google.add(google.text(HEADER), google.table(words, words), google.text("End.\n"))
    assert run_command("format-tables", google.doc_id, *options).out["changed"] is True
    widths = [c["width"]["magnitude"] for t in doc.tokens if t["kind"] == "table" for c in t["columns"]]
    assert len(widths) == 6 and sum(widths) <= limit, widths


@pytest.mark.parametrize(
    ("words", "options", "limits"),
    [(["n" * 20] * 3, [], (0, 468)), (["n" * 16] * 5, [], (468, 648)), (["n" * 14] * 2, ["--max-width", "300"], (0, 300))],
    ids=["within_468", "wider_than_468", "max_width"],
)
def test_format_tables_splits_no_word_when_the_words_fit_side_by_side(google, run_command, words, options, limits) -> None:
    text = "Some short words that go on and on for a while here. " * 8
    doc = google.add(google.text(HEADER), google.table([*("Key" for _ in words), "Notes"], [*words, text]), google.text("End.\n"))
    assert run_command("format-tables", google.doc_id, *options).out["changed"] is True
    *widths, last = [c["width"]["magnitude"] for t in doc.tokens if t["kind"] == "table" for c in t["columns"]]
    assert limits[0] < sum(widths) + last <= limits[1], (widths, last)
    # An n in Arial 11 is 0.556 times 11 points wide, and Google leaves 5 points free on each side of a cell. Notes has no longer word than itself.
    assert min(widths) >= len(words[0]) * 0.556 * 11 + 10 and last >= 2.6 * 11 + 10, (widths, last)


# Section 8: commands that change nothing.


def test_reading_commands_never_write(google, run_command, doc, tmp_path) -> None:
    before = doc.snapshot()
    for argv in (
        ["read", google.doc_id],
        ["read", google.doc_id, "--include-closed"],
        ["export", google.doc_id],
        ["export", google.doc_id, "-o", str(tmp_path / "x.md")],
        ["probe-doc", google.doc_id],
    ):
        assert run_command(*argv).state == "ok", argv
    assert google.writes_received == 0 and doc.snapshot() == before and "Text." in (tmp_path / "x.md").read_text()


def test_read_lists_the_threads_whose_last_message_is_the_users(google, run_command, doc) -> None:
    author = {"displayName": USER, "me": False}
    for number, thread in enumerate(("comment.agent", "suggest.agent")):
        _thread(doc, thread)["replies"].append({"author": author, "content": "Hm", "createTime": "2026-01-01T00:00:00Z", "postId": f"p{number}"})
    _thread(doc, "comment.user")["replies"].append(_reply())
    _thread(doc, "suggest.user")["status"] = "ACCEPTED"
    doc.add_thread("suggestion", "suggest.unanswered", AGENT)
    for options in ([], ["--tail-chars", "3"]):
        listed = json.dumps(run_command("read", google.doc_id, *options).out["threads_awaiting_agent"])
        assert "comment.agent" in listed and "suggest.agent" in listed, listed
        assert all(other not in listed for other in ("comment.user", "suggest.user", "suggest.unanswered")), listed


def test_each_waiting_thread_has_the_fields_of_its_last_message(google, run_command, run_mcp_tool) -> None:
    long_text = "Words that go on. " * 100
    doc = google.add(google.text(f"{HEADER}Some words here"), google.text(" and more", inserted_by="suggest.a"), google.text(f".\n{long_text}\n"))
    doc.comment_on("words here", "comment.a", AGENT)
    for author, content, created in ((AGENT, "Question: which?", "2026-01-02T00:00:00Z"), (USER, "The second.", "2026-01-03T10:00:00Z")):
        _thread(doc, "comment.a")["replies"].append(_reply(author, content, post_id=content, createTime=created))
    doc.comment_on(long_text, "comment.long", USER)
    doc.add_thread("suggestion", "suggest.a", USER, "")
    _thread(doc, "suggest.a")["summaryText"] = "Add: “ and more”"
    expected = {
        "comment.a": {"kind": "comment", "on": "words here", "last_message": "The second.", "author": USER, "time": "2026-01-03T10:00:00Z"},
        "suggest.a": {"kind": "suggestion", "last_message": "", "author": USER, "time": "2026-01-01T00:00:00Z"},
    }
    for out in (run_command("read", google.doc_id).out, run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id)):
        entries = {entry["id"]: entry for entry in out["threads_awaiting_agent"]}
        assert entries.keys() == {"comment.a", "comment.long", "suggest.a"}, entries
        for thread_id, fields in expected.items():
            assert entries[thread_id].items() >= fields.items(), entries[thread_id]
        assert "and more" in entries["suggest.a"]["on"]
        cut = entries["comment.long"]["on"]
        assert cut.endswith("...") and long_text.startswith(cut.removesuffix("...")) and 3 < len(cut) < len(long_text), cut


def test_read_gives_a_section_an_outline_or_the_tail(google, run_command) -> None:
    google.add(google.text(HEADER), *(google.text(f"{n} Part\n", style="HEADING_1") + google.text(f"Text of {n}.\n") for n in ("One", "Two", "Three")))
    section = run_command("read", google.doc_id, "--section", "two part").out["text"]
    assert "Text of Two." in section and "Text of One." not in section and "Text of Three." not in section
    assert run_command("read", google.doc_id, "--section", "Four").state == "not_found"
    assert run_command("read", google.doc_id, "--tail-chars", "6").out["text"].strip().endswith("Three.")
    out = run_command("read", google.doc_id, "--outline-only").out
    assert all(f"{n} Part" in json.dumps(out["outline"]) for n in ("One", "Two", "Three")) and "Text of" not in json.dumps(out), out


def test_a_section_ends_at_the_next_heading_of_its_level(google, run_command) -> None:
    parts = [("1. Purpose", 1), ("Detail", 2), ("Format", 1)]
    google.add(google.text(HEADER), *(google.text(f"{name}\n", style=f"HEADING_{level}") + google.text(f"Text of {name}.\n") for name, level in parts))
    section = run_command("read", google.doc_id, "--section", "purpose").out["text"]
    assert "Text of 1. Purpose." in section and "Text of Detail." in section and "Text of Format." not in section
    assert "# 1. Purpose\n" in section and "## Detail\n" in section and "# Format" not in section
    section = run_command("read", google.doc_id, "--section", "detail").out["text"]
    assert "Text of Detail." in section and "Text of 1. Purpose." not in section and "Text of Format." not in section
    assert "## Detail\n" in section and "# Format" not in section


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


@pytest.mark.parametrize(
    ("options", "arguments"),
    [
        (["--section", "Text", "--outline-only"], {"section": "Text", "outline_only": True}),
        (["--outline-only", "--tail-chars", "5"], {"outline_only": True, "tail_chars": 5}),
        (["--section", "Text", "--tail-chars", "5"], {"section": "Text", "tail_chars": 5}),
    ],
    ids=["section_and_outline", "outline_and_tail", "section_and_tail"],
)
def test_only_one_way_to_narrow_a_read_can_be_used(google, run_command, run_mcp_tool, capsys, options, arguments) -> None:
    google.add(google.text("Text\n", style="HEADING_1"), google.text("Words.\n"))
    for name, value in arguments.items():  # each of them alone works
        assert run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id, **{name: value}).get("output_state") == "ok", name
    assert "raised" in run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id, **arguments)
    capsys.readouterr()
    with pytest.raises(SystemExit) as wrong_usage:
        run_command("read", google.doc_id, *options)
    assert wrong_usage.value.code == 2 and capsys.readouterr().out == ""


def test_a_narrowed_read_and_the_mcp_tool_count_what_they_leave_out(google, run_command, run_mcp_tool, doc) -> None:
    doc.add_thread("comment", "comment.closed", USER, status="RESOLVED")
    for kind, thread in (("comment", "comment.b"), ("comment", "comment.c"), ("suggestion", "suggest.b")):  # so that the three counts differ
        doc.add_thread(kind, thread, AGENT)
    doc.tokens[-1:-1] = google.text(" A link", link="https://example.com/")
    google.add_tab(doc, google.text("Other tab.\n"))
    waiting = run_command("read", google.doc_id).out["threads_awaiting_agent"]
    narrowed = [run_command("read", google.doc_id, "--tail-chars", "3").out, run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id)]
    for out in narrowed:
        assert out["counts"] == {"open_comments": 4, "open_suggestion_threads": 3, "inline_suggestion_ranges": 2}, out
        assert out["threads_awaiting_agent"] == waiting and "comment.closed" not in json.dumps(out) and len(waiting) == 2, out
        assert not any(out.get(name) for name in ("comments", "suggestion_threads", "suggestions", "links")), out
    asked = run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id, include_comments=True, include_suggestions=True, include_links=True)
    assert all(asked.get(name) for name in ("comments", "suggestion_threads", "links")), asked
    assert all(suggestion in json.dumps(asked["suggestions"]) for suggestion in ("suggest.agent", "suggest.user")), asked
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
    monkeypatch.setenv("NN_GDOCS_EXPORT_DIR", str(folder))
    result = run_mcp_tool("gdocs_export_md", doc_id_or_url=google.doc_id, output_path="new.md")
    assert "Omit output_path" in str(result) and not folder.exists(), result
    folder.mkdir()
    (folder / "old.md").write_text("old")
    assert run_mcp_tool("gdocs_export_md", doc_id_or_url=google.doc_id, output_path=str(folder / "old.md"))["output_state"] == "refused"
    run_mcp_tool("gdocs_export_md", doc_id_or_url=google.doc_id, output_path=str(tmp_path / "outside.md"))
    assert (folder / "old.md").read_text() == "old" and not (tmp_path / "outside.md").exists()
    assert run_mcp_tool("gdocs_export_md", doc_id_or_url=google.doc_id, output_path=str(folder / "old.md"), overwrite=True)["output_state"] == "ok"
    assert "Text." in (folder / "old.md").read_text()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    run_mcp_tool("gdocs_export_md", doc_id_or_url=google.doc_id, output_path="new.md")
    assert not list(elsewhere.iterdir())
    (folder / "new.md").unlink(missing_ok=True)
    monkeypatch.chdir(folder)
    assert run_mcp_tool("gdocs_export_md", doc_id_or_url=google.doc_id, output_path="new.md")["output_state"] == "ok"
    assert "Text." in (folder / "new.md").read_text()
    outside = tmp_path / "theirs.md"
    outside.write_text("theirs")
    (folder / "link.md").symlink_to(outside)
    for path in (str(folder / "link.md"), str(folder / ".." / "theirs.md"), "../theirs.md"):
        out = run_mcp_tool("gdocs_export_md", doc_id_or_url=google.doc_id, output_path=path, overwrite=True)
        assert ("raised" in out or out["output_state"] == "refused") and outside.read_text() == "theirs", (path, out)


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


@pytest.mark.parametrize("pending", [True, False], ids=["with_suggestions", "without"])
def test_export_names_the_suggestions_that_it_applied(google, run_command, run_mcp_tool, tmp_path, pending) -> None:
    doc = google.add(google.text(HEADER + "Old text.\nMore.\n"))
    if pending:
        doc.tokens[slice(*doc.find("Old"))] = [*google.text("Old", deleted_by="suggest.a"), *google.text("New", inserted_by="suggest.b")]
        doc.tokens[slice(*doc.find("More"))] = google.text("More", deleted_by="suggest.a")
        for token in doc.tokens[slice(*doc.find("text"))]:
            token["style_changes"] = {"suggest.link": {"link": {"url": "https://example.com/"}}}
        google.add_tab(doc, google.text("Another tab.\n", inserted_by="suggest.other_tab"))
        for name in ("a", "b", "link", "other_tab"):
            doc.add_thread("suggestion", f"suggest.{name}", USER)
    ids = ["suggest.a", "suggest.b", "suggest.link"] if pending else []
    apply = ["export", google.doc_id, "--pending-suggestions", "apply"]
    to_file = run_command(*apply, "-o", str(tmp_path / "page.md")).out
    assert to_file["output_path"] == str(tmp_path / "page.md"), to_file
    for out in (run_command(*apply).out, to_file, run_mcp_tool("gdocs_export_md", doc_id_or_url=google.doc_id, pending_suggestions="apply")):
        assert sorted(out["applied_suggestion_ids"]) == ids, out
        assert ("markdown" in out) != ("output_path" in out), out
        markdown = out["markdown"] if "markdown" in out else Path(out["output_path"]).read_text()
        assert ("New [text](https://example.com/)." if pending else "Old text.") in markdown and ("More" in markdown) is not pending, markdown


def test_read_marks_pending_text_in_the_form_that_other_programs_parse(google, run_command, run_mcp_tool) -> None:
    google.add(google.text(HEADER + "Old"), google.text(" gone", deleted_by="suggest.a"), google.text(" new", inserted_by="suggest.a"), google.text(".\n"))
    for out in (run_command("read", google.doc_id).out, run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id)):
        assert "Old[-SUGGESTED_DEL: gone][+SUGGESTED_INS: new]." in out["text"], out


def test_export_keeps_lists_tables_and_commands_usable(google, run_command, run_mcp_tool) -> None:
    """The exact Markdown isn't promised."""
    google.add(
        google.text(HEADER),
        google.text("A part\n", style="HEADING_2"),
        google.text("one\n", bullet=True),
        google.text("Between.\n"),
        google.text("two\n", bullet="number"),
        google.table(["Name", "State"], ["three", "done"]),
        google.text("\ue907uv sync\n\ue907\nEnd.\n"),
    )
    markdown = run_command("export", google.doc_id).out["markdown"]
    assert run_mcp_tool("gdocs_export_md", doc_id_or_url=google.doc_id)["markdown"] == markdown
    for line in (
        r"## +A part",
        r"[-*] +one",
        r"\d+\. +two",
        r"\| *Name *\| *State *\|",
        r"\|[ :-]*---[ :-]*\|[ :-]*---[ :-]*\|",
        r"\| *three *\| *done *\|",
        r" *uv sync",
    ):
        assert re.search(rf"^{line} *$", markdown, re.MULTILINE), (line, markdown)
    assert "\ue907" not in markdown


COMMAND = 'ls *_a_*.md <in_put_ && echo "$HOME" #1'


def _code(google, words: str) -> list[dict]:
    return [token | {"text_style": google.code_style} for token in google.text(words)]


def test_export_leaves_a_command_as_it_is_so_that_it_can_be_run(google, run_command, run_mcp_tool) -> None:
    google.add(
        google.text(HEADER + "Run "),
        _code(google, f"{COMMAND} -x"),
        google.text(" now.\nOr these:\n"),
        _code(google, f"\ue907{COMMAND} && one\ntwo {COMMAND}\n\ue907"),
        google.text("\nEnd.\n"),
        google.table(["Name", "x"], ["CELL", "c"]),
        google.text("End.\n"),
    )
    doc = google.docs[google.doc_id]
    doc.tokens[slice(*doc.find("CELL"))] = _code(google, f"{COMMAND} | wc")
    markdown = run_command("export", google.doc_id).out["markdown"]
    assert run_mcp_tool("gdocs_export_md", doc_id_or_url=google.doc_id)["markdown"] == markdown
    for words in (f"{COMMAND} -x", f"{COMMAND} && one", f"two {COMMAND}", f"{COMMAND} \\| wc"):
        assert words in markdown, (words, markdown)
    outside_code = re.sub(r"```.*?```|`[^`]*`", "", markdown, flags=re.DOTALL)
    assert "HOME" not in outside_code and re.search(r"Run +now\.", outside_code), markdown


def test_export_keeps_typed_marks_as_text(google, run_command, run_mcp_tool) -> None:
    """Words that look like Markdown or HTML stay words. How they are escaped isn't promised."""
    google.add(google.text(HEADER + "Give <name> here.\n# not a heading\n1. not an item\n"), google.table(["Name", "x"], ["a | b", "c"]), google.text("End.\n"))
    markdown = run_command("export", google.doc_id).out["markdown"]
    assert run_mcp_tool("gdocs_export_md", doc_id_or_url=google.doc_id)["markdown"] == markdown
    assert re.search(r"(\\<|&lt;)name", markdown) and "not a heading" in markdown and "not an item" in markdown, markdown
    assert not re.search(r"^ *(# |1\. )", markdown, re.MULTILINE), markdown
    (row,) = [line for line in markdown.splitlines() if re.search(r"\ba\b.*\bb\b.*\bc\b", line)]
    assert len(re.findall(r"(?<!\\)\|", row)) == 3, row
    as_words = html.unescape(re.sub(r"\\([^\w\s])", r"\1", markdown))
    assert all(words in as_words for words in ("Give <name> here.", "# not a heading", "1. not an item", "a | b")), markdown


@pytest.mark.parametrize(
    ("has_line", "below"),
    [(False, "Body.\n"), (True, ""), (True, "\nBody.\n"), (True, "Body.\n")],
    ids=["no_line", "line_at_the_end", "blank_line_below", "text"],
)
def test_read_gives_the_text_up_to_the_first_horizontal_line(google, run_command, has_line, below) -> None:
    blank = "\n" if below.startswith("\n") else ""
    google.add(google.text(blank + HEADER + "Above.\n"), google.horizontal_line() if has_line else [], google.text(below))
    out = run_command("read", google.doc_id).out
    header = out["header_before_first_hr"]
    if has_line:
        assert out["text"].startswith(header) and "Above." in header, out
        assert out["text"][len(header) :] == below.rstrip("\n"), out
    else:
        assert header == "", out


def test_export_counts_what_markdown_can_not_hold(google, run_command) -> None:
    footnote = {"kind": "chip", "element": {"footnoteReference": {"footnoteId": "kix.a", "footnoteNumber": "1", "textStyle": {}}}}
    doc = google.add(google.text(HEADER + "Text"), google.text(".\n"))
    assert not run_command("export", google.doc_id).out["dropped_elements"]
    doc.tokens[-2:-2] = [*google.picture(), footnote, *google.picture()]
    assert sorted(run_command("export", google.doc_id).out["dropped_elements"].values()) == [1, 2]


# Section 1: results and errors.


def test_a_doc_that_is_not_there_is_not_found_everywhere(google, run_command, run_mcp_tool) -> None:
    missing = "MissingDoc_abcdefghijklmnopqrstuvwxyz"
    for argv in (["read"], ["export"], ["probe-doc"], ["edit-append", "--text", "x"], ["comment", "--quote", "a", "--text", "b"], ["rename", "--title", "x"]):
        result = run_command(argv[0], missing, *argv[1:])
        assert (result.state, result.exit_code) == ("not_found", 1), (argv, result)
        assert "account" in result.reasons, result  # Google doesn't tell a missing doc from one that the account can't open
    assert run_mcp_tool("gdocs_read", doc_id_or_url=missing).get("output_state") == "not_found"
    google.list_failure = 404
    result = run_command("list-folder", missing)
    assert result.state == "not_found" and "didn't find the folder" in result.reasons, result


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
