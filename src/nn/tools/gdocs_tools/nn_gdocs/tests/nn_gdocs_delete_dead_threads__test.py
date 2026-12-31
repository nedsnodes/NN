"""tools__contract, section 6: delete-dead-threads deletes only dead threads of the calling account's that an agent wrote in last."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

import httpx
import pytest

HEADER = "Owner: x · #suggest · #last_edit: 2026-01-01T00:00Z\n"
USER = "The user"
AGENT = "Agent"
RUN_AGAIN = re.compile(r"\b(run|try)\b.*\bagain\b", re.IGNORECASE)
COMMENT, ACCEPTED, REJECTED = "comment.resolved", "suggest.accepted", "suggest.rejected"
DEAD = [COMMENT, ACCEPTED, REJECTED]


def _post(author: str | None, content: str = "", *, me: bool | None = None, **more: Any) -> dict[str, Any]:
    """A reply. With me=False, an agent's is by another account than the calling one."""
    by = {"author": {"displayName": author, "me": author == AGENT if me is None else me}} if author else {}
    return by | {"content": content, "createTime": "2026-01-02T00:00:00Z", "postId": "post.x"} | more


@pytest.fixture
def doc(google):
    """A #suggest doc with a dead thread of each kind, all deletable, and open threads that no test names."""
    doc = google.add(google.text(HEADER + "Text accepted.\n"), google.text("Pending.", inserted_by="suggest.open"), google.text("\n"))
    doc.add_thread("comment", COMMENT, AGENT, status="RESOLVED")
    doc.add_thread("comment", "comment.bystander", AGENT, status="RESOLVED")
    doc.add_thread("suggestion", ACCEPTED, AGENT, words="", status="ACCEPTED")
    doc.add_thread("suggestion", REJECTED, AGENT, words="", status="REJECTED")
    doc.add_thread("suggestion", "suggest.open", AGENT, words="")
    return doc


def _agents_file() -> Path:
    return Path(os.environ["HOME"]) / ".config/nedsnodes/human-edits-watch.json"


def _thread(doc, thread_id: str) -> dict[str, Any]:
    return next(t for t in (*doc.comments, *doc.suggestions) if thread_id in (t.get("commentId"), t.get("suggestionId")))


def _left(doc) -> set[str]:
    return {t.get("commentId") or t.get("suggestionId") for t in (*doc.comments, *doc.suggestions)}


@pytest.fixture
def delete(google, run_command):
    """Run delete-dead-threads on the threads, and check that each non-deleted one has a reason."""

    def run(*thread_ids: str, options: tuple[str, ...] = ()):
        named = [part for i in thread_ids for part in ("--comment-id" if i.startswith("comment") else "--suggestion-id", i)]
        result = run_command("delete-dead-threads", google.doc_id, *named, *options)
        for thread in result.out.get("threads", []):
            assert thread["status"] in ("deleted", "would_delete") or thread["reason"], thread
        return result

    return run


def _statuses(result) -> list[tuple[str, str]]:
    return [(thread["id"], thread["status"]) for thread in result.out["threads"]]


# What it deletes.


def test_dead_threads_are_deleted_comments_first_and_nothing_else_changes(google, delete, doc) -> None:
    others, words = _left(doc) - set(DEAD), doc.text()
    result = delete(REJECTED, COMMENT, ACCEPTED)
    assert (result.state, result.exit_code, result.out["changed"]) == ("deleted", 0, True), result
    assert [(t["id"], t["kind"], t["status"]) for t in result.out["threads"]] == [
        (COMMENT, "comment", "deleted"),
        (REJECTED, "suggestion", "deleted"),
        (ACCEPTED, "suggestion", "deleted"),
    ]
    assert _left(doc) == others and doc.text() == words and google.writes_received == 3


def test_a_dry_run_deletes_nothing_and_foretells_the_real_run(google, delete, doc) -> None:
    before = doc.snapshot()
    result = delete(*DEAD, options=("--dry-run",))
    assert (result.state, result.exit_code) == ("would_delete", 0) and _statuses(result) == [(i, "would_delete") for i in DEAD], result
    _thread(doc, ACCEPTED)["status"] = "OPEN"
    changed = doc.snapshot()
    dry = delete(*DEAD, "comment.gone", options=("--dry-run",))
    assert dict(_statuses(dry)) == {COMMENT: "would_delete", "comment.gone": "not_found", ACCEPTED: "refused", REJECTED: "would_delete"}
    assert google.writes_received == 0 and doc.snapshot() == changed != before
    real = delete(*DEAD, "comment.gone")
    assert (dry.state, dry.exit_code) == (real.state, real.exit_code) == ("partly_applied", 1), (dry, real)
    assert _statuses(real) == [(i, status.replace("would_delete", "deleted")) for i, status in _statuses(dry)]


@pytest.mark.parametrize(
    "replies",
    [
        [_post(USER, "Why?"), _post(AGENT, "Done")],
        [_post(AGENT, "Done"), _post(USER, commentAction="RESOLVE")],
    ],
    ids=["agent_answered_the_user", "user_resolved_without_words"],
)
def test_a_comment_goes_with_all_its_replies_when_the_last_words_are_an_agents(delete, doc, replies) -> None:
    _thread(doc, COMMENT)["replies"] = replies
    assert delete(COMMENT).state == "deleted" and COMMENT not in _left(doc)


@pytest.mark.parametrize(("thread_id", "action"), [(ACCEPTED, "ACCEPT"), (REJECTED, "REJECT")])
def test_the_users_accept_or_reject_without_words_does_not_count(delete, doc, thread_id, action) -> None:
    _thread(doc, thread_id)["replies"] = [_post(USER, suggestionAction=action)]
    assert delete(thread_id).state == "deleted" and thread_id not in _left(doc)


def _add_open_comment(doc, *replies: dict[str, Any], quote: str | None = "words that are gone", anchor: str | None = "kix.lost") -> None:
    """An open comment whose text is gone and which ends in an agent's Done, unless the test says otherwise."""
    doc.add_thread("comment", "comment.open", AGENT)
    doc.comments[-1] |= {key: value for key, value in (("plainTextQuote", quote), ("anchorId", anchor)) if value is not None}
    doc.comments[-1]["replies"] = list(replies) or [_post(AGENT, "Done: fixed.")]


@pytest.mark.parametrize(
    "replies",
    [[_post(USER, "Why?"), _post(AGENT, "Done: it was old.")], [_post(AGENT, "Done.", me=False)]],
    ids=["after_the_users_question", "by_another_agent_account"],
)
def test_an_open_comment_whose_text_is_gone_and_that_ends_in_an_agents_done_is_dead(delete, doc, replies) -> None:
    _add_open_comment(doc, *replies)
    assert delete("comment.open").state == "deleted" and "comment.open" not in _left(doc)


# What it refuses.


def _assert_refused(google, delete, doc, thread_id: str, options: tuple[str, ...] = ()) -> None:
    before = doc.snapshot()
    for more in ((), ("--dry-run",)):
        result = delete(thread_id, options=(*options, *more))
        assert (result.state, result.exit_code) == ("refused", 1) and _statuses(result) == [(thread_id, "refused")], result
    assert result.out["changed"] is False and google.writes_received == 0 and doc.snapshot() == before


@pytest.mark.parametrize(
    ("quote", "anchor"), [("Text accepted", "kix.lost"), (None, "kix.lost"), ("words that are gone", None)], ids=["words_there", "no_quote", "no_anchor"]
)
def test_an_open_comment_whose_text_is_not_gone_is_refused(google, delete, doc, quote, anchor) -> None:
    _add_open_comment(doc, quote=quote, anchor=anchor)
    _assert_refused(google, delete, doc, "comment.open")


@pytest.mark.parametrize(
    "replies",
    [
        [_post(AGENT, "Question: which one")],
        [_post(USER, "Done")],
        [_post(AGENT, "Done"), _post(USER, commentAction="REOPEN")],
        [_post(AGENT, "Done"), _post(USER, "No, wait")],
    ],
    ids=lambda replies: "+".join(f"{p.get('author', {}).get('displayName', 'nobody')} {p['content'] or p['commentAction']}" for p in replies).replace(" ", "_"),
)
def test_an_open_comment_that_does_not_end_in_an_agents_done_is_refused(google, delete, doc, replies) -> None:
    _add_open_comment(doc, *replies)
    _assert_refused(google, delete, doc, "comment.open")


def test_an_open_suggestion_is_refused(google, delete, doc) -> None:
    _assert_refused(google, delete, doc, "suggest.open")


# Each makes a dead thread one that must stay.
REASONS_TO_STAY = {
    "the_user_started_it": lambda t: t["headPost"].update(author={"displayName": USER, "me": False}),
    "another_agent_account_started_it": lambda t: t["headPost"].update(author={"displayName": AGENT, "me": False}),
    "the_users_words_are_last": lambda t: t.update(replies=[_post(AGENT, "Done"), _post(USER, "No, wait")]),
    "the_user_closed_it_with_words": lambda t: t.update(replies=[_post(USER, "Not this one", commentAction="RESOLVE")]),
}


@pytest.mark.parametrize("thread_id", DEAD)
@pytest.mark.parametrize("change", REASONS_TO_STAY.values(), ids=REASONS_TO_STAY)
def test_a_thread_that_is_not_the_accounts_or_not_settled_is_refused(google, delete, doc, change, thread_id) -> None:
    change(_thread(doc, thread_id))
    _assert_refused(google, delete, doc, thread_id)


def test_an_accepted_suggestion_stays_while_the_comment_that_it_answers_is_open(google, run_command, delete, doc, tmp_path) -> None:
    """comment_thread_sweep closes that comment by the time of the acceptance, which goes with the thread."""
    doc.add_thread("comment", "comment.answered", USER)
    note = {"op": "note_answer", "comment_id": "comment.answered", "last_message_time": "2026-01-01T00:00:00Z", "suggestion_ids": [ACCEPTED]}
    (tmp_path / "changes.json").write_text(json.dumps([note]))
    assert run_command("doc_change_list_apply", google.doc_id, "--changes", str(tmp_path / "changes.json")).state == "applied"
    google.writes_received = 0
    _assert_refused(google, delete, doc, ACCEPTED)
    _thread(doc, "comment.answered")["status"] = "RESOLVED"
    google.properties_failure, google.drive_failures = 503, {(google.doc_id, "file"): 503}
    _assert_refused(google, delete, doc, ACCEPTED)
    assert RUN_AGAIN.search(delete(ACCEPTED).out["threads"][0]["reason"])
    google.properties_failure, google.drive_failures = None, {}
    assert delete(ACCEPTED).state == "deleted" and ACCEPTED not in _left(doc)


def test_one_refusal_does_not_stop_the_others(delete, doc) -> None:
    _thread(doc, COMMENT)["replies"] = [_post(USER, "No, wait")]
    result = delete(COMMENT, "comment.gone", ACCEPTED, REJECTED)
    assert (result.state, result.exit_code, result.out["changed"]) == ("partly_applied", 1, True), result
    assert _statuses(result) == [(COMMENT, "refused"), ("comment.gone", "not_found"), (ACCEPTED, "deleted"), (REJECTED, "deleted")]
    assert COMMENT in _left(doc) and not {ACCEPTED, REJECTED} & _left(doc)


def test_a_thread_that_is_not_there_is_not_found_also_when_it_was_deleted_before(google, run_command, delete, doc) -> None:
    assert delete(COMMENT).state == "deleted"
    result = delete(COMMENT)
    assert (result.state, result.exit_code, result.out["changed"]) == ("refused", 1, False) and _statuses(result) == [(COMMENT, "not_found")], result
    result = run_command("delete-dead-threads", google.doc_id, "--comment-id", ACCEPTED, "--suggestion-id", "comment.bystander")
    assert {status for _, status in _statuses(result)} == {"not_found"} and {ACCEPTED, "comment.bystander"} <= _left(doc), result
    assert google.writes_received == 1


# When its posts were written and edited. Half a second later sorts as earlier when times are compared as text.

DONE_AT, LATER = "2026-01-02T00:00:00Z", "2026-01-02T00:00:00.500Z"


def _set_posts(doc, thread_id: str, *replies: dict[str, Any]) -> None:
    """Give a thread these replies. As Google does, set the first post's updateTime to the last reply's createTime."""
    thread = _thread(doc, thread_id)
    thread["replies"] = list(replies)
    thread["headPost"]["updateTime"] = replies[-1]["createTime"]


def test_words_that_the_user_edited_after_the_last_words_are_refused(google, delete, doc) -> None:
    _set_posts(doc, COMMENT, _post(USER, "No, wait", updateTime=LATER), _post(AGENT, "Done"))
    _assert_refused(google, delete, doc, COMMENT)


@pytest.mark.parametrize("field", ["createTime", "updateTime"])
def test_a_thread_with_a_post_written_or_edited_later_than_the_given_time_is_refused(google, delete, doc, field) -> None:
    _set_posts(doc, COMMENT, _post(AGENT, "Done", createTime="2026-01-01T00:00:00Z"))
    _thread(doc, COMMENT)["replies"][0][field] = LATER
    _assert_refused(google, delete, doc, COMMENT, options=("--not-newer-than", DONE_AT))


@pytest.mark.parametrize(
    ("newest", "limit"),
    [(DONE_AT, LATER), (DONE_AT, "2026-01-01T16:00:00-08:00")],
    ids=["half_a_second_older", "same_in_another_zone"],
)
def test_a_thread_with_nothing_later_than_the_given_time_is_deleted(delete, doc, newest, limit) -> None:
    _set_posts(doc, COMMENT, _post(AGENT, "Done", createTime=newest, updateTime=newest))
    assert delete(COMMENT, options=("--not-newer-than", limit)).state == "deleted" and COMMENT not in _left(doc)


# A thread that changes during the run.

DURING_THE_RUN = {
    "answered_by_the_user": (lambda doc: _thread(doc, "comment.second")["replies"].append(_post(USER, "No, wait")), "refused"),
    "deleted": (lambda doc: doc.comments.remove(_thread(doc, "comment.second")), "not_found"),
}


@pytest.mark.parametrize(("change", "status"), DURING_THE_RUN.values(), ids=DURING_THE_RUN)
def test_a_thread_that_changes_before_its_own_turn_is_judged_as_it_is_then(google, delete, doc, change, status) -> None:
    doc.add_thread("comment", "comment.second", AGENT, status="RESOLVED")

    def someone_changes_the_second() -> None:
        google.after_write = None
        change(doc)

    google.after_write = someone_changes_the_second
    result = delete(COMMENT, "comment.second", ACCEPTED)
    assert _statuses(result) == [(COMMENT, "deleted"), ("comment.second", status), (ACCEPTED, "deleted")], result
    assert (result.state, result.exit_code) == ("partly_applied", 1) and google.writes_received == 2
    assert ("comment.second" in _left(doc)) is (status == "refused")


# Each changes the doc, but leaves every dead thread one that may be deleted.
JUST_BEFORE_A_DELETION = {
    "a_reply_in_that_thread": lambda doc, thread_id: _thread(doc, thread_id)["replies"].append(_post(AGENT, "Done")),
    "an_edit_of_the_text": lambda doc, _: doc.someone_inserts("Text", "New "),
}


def _just_before_deletion(google, number: int, change) -> None:
    """Make the change when Google gets that deletion, counted from 1, and before it carries it out."""
    google.before_write = lambda: change() if google.writes_received == number else None


@pytest.mark.parametrize("thread_id", [COMMENT, ACCEPTED])
@pytest.mark.parametrize("change", JUST_BEFORE_A_DELETION.values(), ids=JUST_BEFORE_A_DELETION)
def test_a_thread_stays_when_the_doc_changes_between_its_read_and_its_deletion(google, delete, doc, change, thread_id) -> None:
    def someone_changes_the_doc() -> None:
        change(doc, thread_id)
        doc.revision += 1

    _just_before_deletion(google, DEAD.index(thread_id) + 1, someone_changes_the_doc)
    result = delete(*DEAD)
    assert (result.state, result.exit_code, result.out["changed"]) == ("partly_applied", 1, True), result
    assert _statuses(result) == [(i, "refused" if i == thread_id else "deleted") for i in DEAD] and google.writes_received == 3
    assert set(DEAD) & _left(doc) == {thread_id}
    reason = next(t["reason"] for t in result.out["threads"] if t["id"] == thread_id)
    assert RUN_AGAIN.search(reason), reason
    assert delete(thread_id).state == "deleted" and thread_id not in _left(doc)


# When Google fails.


def _fail_from_the_second_deletion(google, failure) -> None:
    google.after_write = lambda: setattr(google, "write_failure", failure)


@pytest.mark.parametrize(
    ("failure", "status", "writes"),
    [(503, "unknown", 2), ("NOT_SAVED", "unknown", 2), (403, "failed", 2), (httpx.ConnectError, "failed", 1)],
    ids=["503", "not_saved", "403", "no_connection"],
)
def test_a_failure_after_a_deletion_still_says_what_was_deleted(google, delete, doc, failure, status, writes) -> None:
    _fail_from_the_second_deletion(google, failure)
    result = delete(*DEAD)
    assert (result.state, result.exit_code, result.out["changed"]) == ("error", 2, True), result
    assert _statuses(result) == [(COMMENT, "deleted"), (ACCEPTED, status), (REJECTED, "not_tried")] and google.writes_received == writes


@pytest.mark.parametrize(
    ("failure", "status", "changed"), [("NOT_SAVED", "unknown", None), (httpx.ConnectError, "failed", False)], ids=["not_saved", "no_connection"]
)
def test_when_the_first_deletion_fails_nothing_is_known_to_be_deleted(google, delete, doc, failure, status, changed) -> None:
    google.write_failure = failure
    result = delete(*DEAD)
    assert (result.state, result.exit_code, result.out["changed"]) == ("error", 2, changed), result
    assert _statuses(result) == [(COMMENT, status), (ACCEPTED, "not_tried"), (REJECTED, "not_tried")] and set(DEAD) <= _left(doc)
    assert status == "failed" or RUN_AGAIN.search(result.out["threads"][0]["reason"]), result


def test_a_doc_that_can_not_be_read_is_an_error_and_a_missing_one_not_found(google, run_command, delete, doc) -> None:
    google.read_failure = 503
    result = delete(COMMENT)
    assert (result.state, result.exit_code) == ("error", 2) and google.writes_received == 0, result
    google.read_failure = None
    result = run_command("delete-dead-threads", "MissingDoc_abcdefghijklmnopqrstuvwxyz", "--comment-id", COMMENT)
    assert (result.state, result.exit_code) == ("not_found", 1) and google.writes_received == 0, result


def test_without_a_usable_list_of_agents_nothing_is_deleted(google, delete, doc) -> None:
    _agents_file().write_text("not JSON")
    before = doc.snapshot()
    result = delete(*DEAD)
    assert (result.state, result.exit_code) == ("error", 2) and google.writes_received == 0 and doc.snapshot() == before, result


def test_words_of_another_account_that_the_list_does_not_name_are_not_an_agents(delete, doc) -> None:
    _agents_file().write_text('{"ignore_display_names": ["Another agent"]}')
    _thread(doc, COMMENT)["replies"] = [_post(AGENT, "Done", me=False)]
    assert _statuses(delete(COMMENT, ACCEPTED)) == [(COMMENT, "refused"), (ACCEPTED, "deleted")] and COMMENT in _left(doc)


# How it can be called.


@pytest.mark.parametrize("options", [[], ["--all"]], ids=["no_thread", "all"])
def test_threads_must_be_named(google, run_command, doc, capsys, options) -> None:
    with pytest.raises(SystemExit) as wrong_usage:
        run_command("delete-dead-threads", google.doc_id, *options)
    assert wrong_usage.value.code == 2 and capsys.readouterr().out == "" and google.writes_received == 0


def test_it_has_no_mcp_tool(google, run_mcp_tool, doc) -> None:
    out = run_mcp_tool("gdocs_delete_dead_threads", doc_id_or_url=google.doc_id, comment_ids=[COMMENT])
    assert "raised" in out and google.writes_received == 0, out
