"""tools__contract, section 6: delete-dead-threads deletes only dead threads of the calling account's that an agent wrote in last."""

from __future__ import annotations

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
MAY_BE_GONE = re.compile(r"\b(may|might|could) (be|have)\b", re.IGNORECASE)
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
        [_post(AGENT, "Done"), {k: v for k, v in _post(USER, commentAction="RESOLVE").items() if k != "content"}],
        [_post(USER, commentAction="RESOLVE")],
    ],
    ids=["agent_answered_the_user", "user_resolved_without_words", "resolved_without_a_content_field", "only_the_first_post_has_text"],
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
    [[_post(AGENT, "Done")], [_post(USER, "Why?"), _post(AGENT, "Done: it was old.")], [_post(AGENT, "Done.", me=False)]],
    ids=["done", "after_the_users_question", "by_another_agent_account"],
)
def test_an_open_comment_whose_text_is_gone_and_that_ends_in_an_agents_done_is_dead(delete, doc, replies) -> None:
    _add_open_comment(doc, *replies)
    assert delete("comment.open").state == "deleted" and "comment.open" not in _left(doc)


@pytest.mark.parametrize("words", ["Suggested: suggest.a", "Question: which one?"])
def test_a_resolved_comment_needs_no_done(delete, doc, words) -> None:
    _thread(doc, COMMENT)["replies"] = [_post(AGENT, words, me=False)]
    assert delete(COMMENT).state == "deleted" and COMMENT not in _left(doc)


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
        *(
            [_post(AGENT, words)]
            for words in ("Question: which one", "Suggested: suggest.a", "Deferred: later", "Donec", "Not Done", "Done?", "Done. Is that all?")
        ),
        [_post(USER, "Done")],
        [_post(AGENT, "Done"), _post(USER, commentAction="REOPEN")],
        [_post(AGENT, "Done"), _post(AGENT, commentAction="REOPEN")],
        [_post(AGENT, "Done"), _post(AGENT, "One more thing")],
        [_post(AGENT, "Done"), _post(USER, "No, wait")],
        [_post(None, "Done")],
    ],
    ids=lambda replies: "+".join(f"{p.get('author', {}).get('displayName', 'nobody')} {p['content'] or p['commentAction']}" for p in replies).replace(" ", "_"),
)
def test_an_open_comment_that_does_not_end_in_an_agents_done_is_refused(google, delete, doc, replies) -> None:
    _add_open_comment(doc, *replies)
    _assert_refused(google, delete, doc, "comment.open")


def test_an_open_comment_without_an_answer_is_refused(google, delete, doc) -> None:
    _add_open_comment(doc)
    doc.comments[-1]["replies"] = []
    _assert_refused(google, delete, doc, "comment.open")


def test_an_open_suggestion_is_refused(google, delete, doc) -> None:
    _assert_refused(google, delete, doc, "suggest.open")


# Each makes a dead thread one that must stay.
REASONS_TO_STAY = {
    "the_user_started_it": lambda t: t["headPost"].update(author={"displayName": USER, "me": False}),
    "another_agent_account_started_it": lambda t: t["headPost"].update(author={"displayName": AGENT, "me": False}),
    "the_users_words_are_last": lambda t: t.update(replies=[_post(AGENT, "Done"), _post(USER, "No, wait")]),
    "the_user_closed_it_with_words": lambda t: t.update(replies=[_post(USER, "Not this one", commentAction="RESOLVE")]),
    "an_agents_action_follows_the_users_words": lambda t: t.update(replies=[_post(USER, "No, wait"), _post(AGENT, commentAction="RESOLVE")]),
    "no_status": lambda t: t.pop("status"),
    "a_status_that_is_not_known": lambda t: t.update(status="STATUS_UNSPECIFIED"),
    "no_first_author": lambda t: t["headPost"].pop("author"),
    "no_me_in_the_first_author": lambda t: t["headPost"].update(author={"displayName": AGENT}),
    "no_first_post": lambda t: t.pop("headPost"),
    "no_author_of_the_last_words": lambda t: t.update(replies=[_post(None, "Hm")]),
}


@pytest.mark.parametrize("thread_id", DEAD)
@pytest.mark.parametrize("change", REASONS_TO_STAY.values(), ids=REASONS_TO_STAY)
def test_a_thread_that_is_not_the_accounts_or_not_settled_is_refused(google, delete, doc, change, thread_id) -> None:
    change(_thread(doc, thread_id))
    _assert_refused(google, delete, doc, thread_id)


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


@pytest.mark.parametrize("thread_id", DEAD)
@pytest.mark.parametrize(
    "replies",
    [
        [_post(USER, "No, wait", updateTime=LATER), _post(AGENT, "Done")],
        [_post(USER, "No, wait", updateTime=LATER), _post(USER, "Thanks"), _post(AGENT, "Done")],
        [_post(USER, "No, wait", updateTime=LATER), _post(AGENT, "Done"), _post(USER, createTime="2026-01-03T00:00:00Z")],
    ],
    ids=["just_before_the_answer", "an_early_post", "before_a_later_post_without_words"],
)
def test_words_that_the_user_edited_after_the_last_words_are_refused(google, delete, doc, replies, thread_id) -> None:
    _set_posts(doc, thread_id, *replies)
    _assert_refused(google, delete, doc, thread_id)


def test_an_open_comment_whose_words_the_user_edited_after_the_agents_done_is_refused(google, delete, doc) -> None:
    _add_open_comment(doc, _post(USER, "Why?", updateTime=LATER), _post(AGENT, "Done"))
    _assert_refused(google, delete, doc, "comment.open")


@pytest.mark.parametrize(
    "replies",
    [
        [_post(USER, "Why?", updateTime=DONE_AT), _post(AGENT, "Done", createTime=LATER)],
        [_post(USER, "Why?", updateTime=DONE_AT), _post(AGENT, "Done")],
        [_post(AGENT, "One", updateTime=LATER), _post(AGENT, "Two", me=False, updateTime=LATER), _post(AGENT, "Done", updateTime=LATER)],
        [_post(AGENT, "Done"), _post(USER, updateTime=LATER)],
    ],
    ids=["before_the_answer", "at_the_same_time", "by_agents", "a_post_without_words"],
)
def test_other_edits_do_not_keep_a_thread(delete, doc, replies) -> None:
    _set_posts(doc, COMMENT, *replies)
    assert delete(COMMENT).state == "deleted" and COMMENT not in _left(doc)


@pytest.mark.parametrize(
    ("newest", "limit"),
    [
        (LATER, DONE_AT),
        ("2026-01-02T00:00:01Z", LATER),
        (DONE_AT, "2026-01-02T08:00:00+09:00"),
    ],
    ids=["by_half_a_second", "than_a_time_with_a_fraction", "than_a_time_in_another_zone"],
)
@pytest.mark.parametrize("field", ["createTime", "updateTime"])
@pytest.mark.parametrize("place", ["first_post", "agents_words", "post_without_words"])
def test_a_thread_with_a_post_written_or_edited_later_than_the_given_time_is_refused(google, delete, doc, place, field, newest, limit) -> None:
    early = "2026-01-01T00:00:00Z"
    _set_posts(doc, COMMENT, _post(AGENT, "Done", createTime=early), _post(USER, createTime=early))
    thread = _thread(doc, COMMENT)
    post = {"first_post": thread["headPost"], "agents_words": thread["replies"][0], "post_without_words": thread["replies"][1]}[place]
    post[field] = newest
    _assert_refused(google, delete, doc, COMMENT, options=("--not-newer-than", limit))


@pytest.mark.parametrize(
    ("newest", "limit"),
    [(DONE_AT, DONE_AT), (LATER, LATER), (DONE_AT, LATER), (DONE_AT, "2026-01-02T00:00:00.000Z"), (DONE_AT, "2026-01-01T16:00:00-08:00")],
    ids=["same", "same_with_a_fraction", "half_a_second_older", "same_but_written_with_a_fraction", "same_in_another_zone"],
)
@pytest.mark.parametrize("thread_id", DEAD)
def test_a_thread_with_nothing_later_than_the_given_time_is_deleted(delete, doc, thread_id, newest, limit) -> None:
    _set_posts(doc, thread_id, _post(AGENT, "Done", createTime=newest, updateTime=newest))
    assert delete(thread_id, options=("--not-newer-than", limit)).state == "deleted" and thread_id not in _left(doc)


def test_a_post_without_words_that_comes_during_the_run_is_later_than_the_given_time(google, delete, doc) -> None:
    def the_user_accepts_it() -> None:
        google.after_write = None
        _set_posts(doc, ACCEPTED, _post(USER, suggestionAction="ACCEPT", createTime=LATER))

    google.after_write = the_user_accepts_it
    result = delete(*DEAD, options=("--not-newer-than", DONE_AT))
    assert _statuses(result) == [(COMMENT, "deleted"), (ACCEPTED, "refused"), (REJECTED, "deleted")] and ACCEPTED in _left(doc), result


@pytest.mark.parametrize("options", [(), ("--not-newer-than", "2026-02-01T00:00:00Z")], ids=["no_limit", "limit"])
@pytest.mark.parametrize("change", [{"createTime": None}, {"createTime": "soon"}, {"updateTime": "soon"}], ids=["no_createTime", "createTime", "updateTime"])
@pytest.mark.parametrize("place", ["first_post", "users_words", "agents_words", "post_without_words"])
def test_a_thread_with_a_missing_or_unreadable_time_is_refused(google, delete, doc, place, change, options) -> None:
    _set_posts(doc, COMMENT, _post(USER, "Why?"), _post(AGENT, "Done"), _post(USER))
    thread = _thread(doc, COMMENT)
    post = dict(zip(("first_post", "users_words", "agents_words", "post_without_words"), (thread["headPost"], *thread["replies"]), strict=True))[place]
    for name, value in change.items():
        if value is None:
            del post[name]
        else:
            post[name] = value
    _assert_refused(google, delete, doc, COMMENT, options=options)


# A thread that changes during the run.

DURING_THE_RUN = {
    "reopened": (lambda doc: _thread(doc, "comment.second").update(status="OPEN"), "refused"),
    "answered_by_the_user": (lambda doc: _thread(doc, "comment.second")["replies"].append(_post(USER, "No, wait")), "refused"),
    "answer_edited_by_the_user": (
        lambda doc: _thread(doc, "comment.second").update(replies=[_post(USER, "No, wait", updateTime=LATER), _post(AGENT, "Done")]),
        "refused",
    ),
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


def test_an_open_comment_whose_words_come_back_before_its_turn_is_refused(google, delete, doc) -> None:
    _add_open_comment(doc)

    def someone_types_the_words() -> None:
        google.after_write = None
        doc.someone_inserts("Text", "words that are gone ")

    google.after_write = someone_types_the_words
    assert _statuses(delete(COMMENT, "comment.open")) == [(COMMENT, "deleted"), ("comment.open", "refused")] and "comment.open" in _left(doc)


# Each changes the doc, but leaves every dead thread one that may be deleted.
JUST_BEFORE_A_DELETION = {
    "a_reply_in_that_thread": lambda doc, thread_id: _thread(doc, thread_id)["replies"].append(_post(AGENT, "Done")),
    "a_reply_in_another_thread": lambda doc, _: _thread(doc, "suggest.open")["replies"].append(_post(USER, "Why?")),
    "another_thread_reopened": lambda doc, _: _thread(doc, "comment.bystander").update(status="OPEN"),
    "an_edit_of_the_text": lambda doc, _: doc.someone_inserts("Text", "New "),
}


def _just_before_deletion(google, number: int, change) -> None:
    """Make the change when Google gets that deletion, counted from 1, and before it carries it out."""
    google.before_write = lambda: change() if google.writes_received == number else None


@pytest.mark.parametrize("thread_id", DEAD)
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


def test_the_users_words_that_come_just_before_the_deletion_keep_the_thread(google, delete, doc) -> None:
    def the_user_answers() -> None:
        _thread(doc, COMMENT)["replies"].append(_post(USER, "No, wait"))
        doc.revision += 1

    _just_before_deletion(google, 1, the_user_answers)
    result = delete(COMMENT)
    assert (result.state, result.exit_code, result.out["changed"]) == ("refused", 1, False) and _statuses(result) == [(COMMENT, "refused")], result
    assert _thread(doc, COMMENT)["replies"][-1]["content"] == "No, wait"


def test_when_google_no_longer_finds_the_first_thread_the_result_still_has_all_threads(google, delete, doc) -> None:
    # The doc's version stays, so Google answers with 404, not with a refusal of the version.
    _just_before_deletion(google, 1, lambda: doc.comments.remove(_thread(doc, COMMENT)))
    result = delete(*DEAD)
    assert result.exit_code != 0 and [i for i, _ in _statuses(result)] == DEAD, result
    assert _statuses(result)[0][1] in ("not_found", "failed"), result


# When Google fails.


def _fail_from_the_second_deletion(google, failure) -> None:
    google.after_write = lambda: setattr(google, "write_failure", failure)


@pytest.mark.parametrize("lands", [False, True], ids=["not_landed", "landed"])
@pytest.mark.parametrize("failure", [httpx.ReadTimeout, httpx.ReadError, httpx.RemoteProtocolError, 500, 503], ids=lambda f: getattr(f, "__name__", str(f)))
def test_after_no_clear_answer_it_stops_and_says_that_the_thread_may_be_gone(google, delete, doc, failure, lands) -> None:
    google.write_failure, google.write_lands = failure, lands
    result = delete(*DEAD)
    assert (result.state, result.exit_code) == ("error", 2) and result.out["changed"] is None, result
    assert _statuses(result) == [(COMMENT, "unknown"), (ACCEPTED, "not_tried"), (REJECTED, "not_tried")] and google.writes_received == 1
    assert (COMMENT in _left(doc)) is not lands and {ACCEPTED, REJECTED} <= _left(doc)
    assert MAY_BE_GONE.search(result.reasons) and re.search(rf"\b{getattr(failure, '__name__', failure)}\b", result.reasons), result.reasons


@pytest.mark.parametrize("lands", [False, True], ids=["not_landed", "landed"])
def test_after_no_clear_answer_it_says_to_run_it_again_which_shows_what_happened(google, delete, doc, lands) -> None:
    google.write_failure, google.write_lands = httpx.ReadTimeout, lands
    reason = delete(*DEAD).out["threads"][0]["reason"]
    assert RUN_AGAIN.search(reason), reason
    google.write_failure = None
    assert _statuses(delete(*DEAD)) == [(COMMENT, "not_found" if lands else "deleted"), (ACCEPTED, "deleted"), (REJECTED, "deleted")]
    assert not set(DEAD) & _left(doc)


@pytest.mark.parametrize("status", [400, 403])
def test_after_an_error_from_google_it_stops_and_the_thread_is_still_there(google, delete, doc, status) -> None:
    google.write_failure = status
    result = delete(*DEAD)
    assert (result.state, result.exit_code, result.out["changed"]) == ("error", 2, False), result
    assert _statuses(result) == [(COMMENT, "failed"), (ACCEPTED, "not_tried"), (REJECTED, "not_tried")] and google.writes_received == 1
    assert set(DEAD) <= _left(doc) and not MAY_BE_GONE.search(result.reasons), result


@pytest.mark.parametrize(("failure", "status"), [(503, "unknown"), (403, "failed")])
def test_a_failure_after_a_deletion_still_says_what_was_deleted(google, delete, doc, failure, status) -> None:
    _fail_from_the_second_deletion(google, failure)
    result = delete(*DEAD)
    assert (result.state, result.exit_code, result.out["changed"]) == ("error", 2, True), result
    assert _statuses(result) == [(COMMENT, "deleted"), (ACCEPTED, status), (REJECTED, "not_tried")] and google.writes_received == 2


def test_a_thread_that_can_not_be_read_again_is_not_deleted(google, delete, doc) -> None:
    google.read_failure_after_write = 503
    result = delete(*DEAD)
    assert (result.state, result.exit_code, result.out["changed"]) == ("error", 2, True), result
    assert _statuses(result) == [(COMMENT, "deleted"), (ACCEPTED, "failed"), (REJECTED, "not_tried")] and google.writes_received == 1


def test_a_doc_that_can_not_be_read_is_an_error_and_a_missing_one_not_found(google, run_command, delete, doc) -> None:
    google.read_failure = 503
    result = delete(COMMENT)
    assert (result.state, result.exit_code) == ("error", 2) and google.writes_received == 0, result
    google.read_failure = None
    result = run_command("delete-dead-threads", "MissingDoc_abcdefghijklmnopqrstuvwxyz", "--comment-id", COMMENT)
    assert (result.state, result.exit_code) == ("not_found", 1) and google.writes_received == 0, result


@pytest.mark.parametrize("content", ["not JSON", "[]"], ids=["not_json", "not_an_object"])
def test_without_a_usable_list_of_agents_nothing_is_deleted(google, delete, doc, content) -> None:
    _agents_file().write_text(content)
    before = doc.snapshot()
    result = delete(*DEAD)
    assert (result.state, result.exit_code) == ("error", 2) and google.writes_received == 0 and doc.snapshot() == before, result


def test_words_of_another_account_that_the_list_does_not_name_are_not_an_agents(delete, doc) -> None:
    _agents_file().write_text('{"ignore_display_names": ["Another agent"]}')
    _thread(doc, COMMENT)["replies"] = [_post(AGENT, "Done", me=False)]
    assert _statuses(delete(COMMENT, ACCEPTED)) == [(COMMENT, "refused"), (ACCEPTED, "deleted")] and COMMENT in _left(doc)


def test_the_calling_account_is_an_agent_even_if_the_list_does_not_name_it(delete, doc) -> None:
    _agents_file().write_text('{"ignore_display_names": ["Another agent"]}')
    assert delete(COMMENT).state == "deleted" and COMMENT not in _left(doc)


# How it can be called.


@pytest.mark.parametrize("options", [[], ["--dry-run"], ["--all"], ["--not-newer-than", "2026-01-02T00:00:00Z"]], ids=["no_thread", "dry_run", "all", "time"])
def test_threads_must_be_named(google, run_command, doc, capsys, options) -> None:
    with pytest.raises(SystemExit) as wrong_usage:
        run_command("delete-dead-threads", google.doc_id, *options)
    assert wrong_usage.value.code == 2 and capsys.readouterr().out == "" and google.writes_received == 0


@pytest.mark.parametrize("time", ["yesterday", "2026-01-02", "2026-01-02T00:00:00"], ids=["words", "date", "no_zone"])
def test_a_time_that_is_not_iso_8601_with_a_zone_is_wrong_usage(google, run_command, doc, capsys, time) -> None:
    with pytest.raises(SystemExit) as wrong_usage:
        run_command("delete-dead-threads", google.doc_id, "--comment-id", COMMENT, "--not-newer-than", time)
    assert wrong_usage.value.code == 2 and capsys.readouterr().out == "" and google.writes_received == 0


def test_it_has_no_mcp_tool(google, run_mcp_tool, doc) -> None:
    out = run_mcp_tool("gdocs_delete_dead_threads", doc_id_or_url=google.doc_id, comment_ids=[COMMENT])
    assert "raised" in out and google.writes_received == 0, out
