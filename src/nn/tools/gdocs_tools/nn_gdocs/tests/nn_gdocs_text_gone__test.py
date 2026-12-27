"""tools__contract, sections 5 and 8: when the text that a comment quotes is gone from the doc, and what that lets the comment sweep do."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

HEADER = "Owner: x · #edit\n"
QUOTE = "the quoted words"
USER = "The user"
AGENT = "Agent"


def _comment(doc, quote: str | None = QUOTE, anchor: str | None = "kix.lost", thread_id: str = "comment.a", status: str = "OPEN") -> None:
    """A comment of the user's whose anchor is no longer in the doc, unless the test puts it there."""
    doc.add_thread("comment", thread_id, USER, status=status)
    doc.comments[-1] |= {key: value for key, value in (("plainTextQuote", quote), ("anchorId", anchor)) if value is not None}


def _text_gone(google, run_command, *options: str) -> bool:
    (comment,) = run_command("read", google.doc_id, *options).out["comments"]
    assert isinstance(comment["text_gone"], bool), comment
    return comment["text_gone"]


# Section 8: text_gone.


def test_text_gone_is_true_when_the_place_and_the_words_are_gone(google, run_command, run_mcp_tool) -> None:
    doc = google.add(google.text(f"{HEADER}Some text and {QUOTE}.\nThe end.\n"))
    doc.comment_on(QUOTE, "comment.a", USER)
    assert _text_gone(google, run_command) is False
    doc.someone_deletes(QUOTE)
    assert _text_gone(google, run_command) is True
    (comment,) = run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id, include_comments=True)["comments"]
    assert comment["text_gone"] is True


def test_every_comment_has_its_own_text_gone(google, run_command) -> None:
    doc = google.add(google.text(f"{HEADER}Some words stay.\n"))
    _comment(doc, "Some words", thread_id="comment.stays")
    _comment(doc, "Other words", thread_id="comment.gone")
    _comment(doc, "Other words", thread_id="comment.closed", status="RESOLVED")
    comments = run_command("read", google.doc_id, "--include-closed").out["comments"]
    assert [comment["text_gone"] for comment in comments] == [False, True, True], comments


def test_words_that_are_only_partly_there_are_gone(google, run_command) -> None:
    _comment(google.add(google.text(f"{HEADER}Here are the quoted things and other words.\n")))
    assert _text_gone(google, run_command) is True


def test_a_place_that_holds_no_text_does_not_count(google, run_command) -> None:
    doc = google.add(google.text(f"{HEADER}Text.\n"))
    _comment(doc)
    doc.tabs[0].other_anchors = {"kix.lost": {"startIndex": 1, "endIndex": 1}}
    assert _text_gone(google, run_command) is True


def test_a_comment_whose_words_were_edited_still_has_its_place(google, run_command) -> None:
    doc = google.add(google.text(f"{HEADER}Some text and {QUOTE}.\n"))
    doc.comment_on(QUOTE, "comment.a", USER)
    doc.someone_deletes("quoted ")
    assert QUOTE not in doc.view() and _text_gone(google, run_command) is False


def test_a_place_in_another_tab_counts(google, run_command) -> None:
    doc = google.add(google.text(f"{HEADER}Text.\n"))
    google.add_tab(doc, google.text("New words.\n"))
    _comment(doc)
    for token in doc.tabs[1].tokens[1:4]:
        token["anchors"] = ["kix.lost"]
    assert _text_gone(google, run_command) is False


@pytest.mark.parametrize(
    ("quote", "anchor"),
    [(None, "kix.lost"), ("", "kix.lost"), (" \n", "kix.lost"), (QUOTE, None), (None, None)],
    ids=["no_quote", "empty_quote", "blank_quote", "no_anchor", "neither"],
)
def test_without_a_quote_or_an_anchor_text_gone_is_false(google, run_command, quote, anchor) -> None:
    _comment(google.add(google.text(f"{HEADER}Text.\n")), quote, anchor)
    assert _text_gone(google, run_command) is False


# Docs without the comment's place, but with its words: what stands below the header, and the quote.
def _still_there(google) -> dict:
    text = google.text
    return {
        "elsewhere": ([text(f"Text with {QUOTE}.\n")], QUOTE),
        "in_a_table": ([google.table(["a", f"cell with {QUOTE}"]), text("End.\n")], QUOTE),
        "across_table_cells": ([google.table(["the quoted", "words"]), text("End.\n")], QUOTE),
        "partly_a_link": ([text("The quote: the "), text("quoted", link="https://example.com/"), text(" words.\n")], QUOTE),
        "a_pending_insertion": ([text("Text "), text(QUOTE, inserted_by="suggest.a"), text(".\n")], QUOTE),
        "a_pending_deletion": ([text("Text "), text(QUOTE, deleted_by="suggest.a"), text(".\n")], QUOTE),
        "with_a_pending_insertion_inside": ([text("the quoted "), text("new ", inserted_by="suggest.a"), text("words.\n")], QUOTE),
        "with_a_pending_deletion_inside": ([text("the quoted "), text("old ", deleted_by="suggest.a"), text("words.\n")], QUOTE),
        "other_line_breaks": ([text("the quoted\n\nwords\n")], "the\nquoted words"),
        "other_spaces": ([text("the  quoted\u00a0words\n")], QUOTE),
        "a_line_break_in_a_paragraph": ([text("the quoted\vwords\n")], QUOTE),
        "an_ampersand": ([text('Q&A for <all> isn\'t "new"\n')], "Q&amp;A for &lt;all&gt; isn&#39;t &quot;new&quot;"),
        "a_typed_entity": ([text("Write &amp; here\n")], "Write &amp; here"),
        "part_of_a_typed_entity": ([text("Write &nbsp; here\n")], "nbsp"),
        "after_an_ampersand": ([text("x?a=1&copy=2\n")], "copy=2"),
        "around_an_ampersand": ([text("x?a=1&copy=2\n")], "a=1&copy=2"),
        "around_an_ampersand_as_an_entity": ([text("x?a=1&copy=2\n")], "a=1&amp;copy=2"),
        "an_emoji": ([text("👩‍👩‍👧 the 🎉 party\n")], "the 🎉 party"),
        "a_person_chip": ([text("Ask "), google.chip("person", "Ann Lee"), text(" today.\n")], "Ask Ann Lee today"),
        "an_email_chip": ([text("Ask "), google.chip("email", "ann@example.com"), text(" today.\n")], "Ask ann@example.com today"),
        "a_file_chip": ([text("See "), google.chip("richLink", "The plan"), text(" first.\n")], "See The plan first"),
        "a_date_chip": ([text("Due "), google.chip("dateElement", "Jan 5, 2026"), text(" at noon.\n")], "Due Jan 5, 2026 at noon"),
    }


STILL_THERE = [
    *("elsewhere", "in_a_table", "across_table_cells", "partly_a_link", "a_pending_insertion", "a_pending_deletion"),
    *("with_a_pending_insertion_inside", "with_a_pending_deletion_inside", "other_line_breaks", "other_spaces", "a_line_break_in_a_paragraph"),
    *("part_of_a_typed_entity", "after_an_ampersand", "around_an_ampersand", "around_an_ampersand_as_an_entity"),
    *("an_ampersand", "a_typed_entity", "an_emoji", "a_person_chip", "an_email_chip", "a_file_chip", "a_date_chip"),
]


@pytest.mark.parametrize("where", STILL_THERE)
def test_words_that_are_still_in_the_doc_are_not_gone(google, run_command, where) -> None:
    parts, quote = _still_there(google)[where]
    doc = google.add(google.text(HEADER), *parts)
    _comment(doc, quote)
    assert _text_gone(google, run_command) is False
    doc.comments[0]["plainTextQuote"] = f"{quote} and more"
    assert _text_gone(google, run_command) is True


@pytest.mark.parametrize("pending", ["deleted_by", "inserted_by"])
@pytest.mark.parametrize("part", ["row", "cell", "table"])
def test_words_around_a_pending_part_of_a_table_are_not_gone(google, run_command, part, pending) -> None:
    """Only the row, cell or table itself is marked as pending, not the text in it."""
    parts = {
        "row": [google.table(["A"], ["B"], ["C"])],
        "cell": [google.table(["A", "B", "C"])],
        "table": [google.text("A\n"), google.table(["B"]), google.text("C\n")],
    }[part]
    doc = google.add(google.text(HEADER), *parts, google.text("End.\n"))
    _comment(doc, "AC")
    assert _text_gone(google, run_command) is True
    marked = [token for token in doc.tokens if token["kind"] == part][0 if part == "table" else 1]
    marked[pending] = ["suggest.a"]
    for quote, gone in {"AC": False, "ABC": False, "B": False, "CA": True}.items():
        doc.comments[0]["plainTextQuote"] = quote
        assert _text_gone(google, run_command) is gone, quote


def test_words_in_another_tab_are_not_gone(google, run_command) -> None:
    doc = google.add(google.text(f"{HEADER}Text.\n"))
    google.add_tab(doc, google.text("Middle.\n"))
    google.add_tab(doc, google.text(f"Below: {QUOTE}.\n"), tab_id="t.below", title="Below", parent="t.second")
    _comment(doc)
    for options in ([], ["--tab", "t.second"]):
        assert _text_gone(google, run_command, *options) is False


@pytest.mark.parametrize("segment", ["headers", "footers", "footnotes"])
def test_words_in_a_header_footer_or_footnote_are_not_gone(google, run_command, segment) -> None:
    doc = google.add(google.text(f"{HEADER}Text.\n"))
    google.add_tab(doc, google.text("Other tab.\n"))
    _comment(doc)
    assert _text_gone(google, run_command) is True
    doc.tabs[1].segments = {segment: f"Here are {QUOTE}.\n"}
    assert _text_gone(google, run_command) is False


def test_a_read_of_part_of_the_doc_still_looks_in_all_of_it(google, run_command) -> None:
    doc = google.add(google.text(f"{HEADER}First {QUOTE}.\nThe end.\n"))
    _comment(doc)
    assert _text_gone(google, run_command, "--tail-chars", "4", "--include-comments") is False
    doc.someone_deletes(QUOTE)
    assert _text_gone(google, run_command, "--tail-chars", "4", "--include-comments") is True


# Section 5: the sweep may close more threads, and sooner, when the text is gone.


def _reply(content: str = "Done: fixed.", hours_ago: float = 1, author: str = AGENT, post_id: str = "post.last", **more) -> dict:
    time = (datetime.now(UTC) - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"author": {"displayName": author, "me": author == AGENT}, "content": content, "createTime": time, "postId": post_id, **more}


@pytest.fixture
def gone_doc(google):
    """A doc with one comment, whose place and words are gone."""
    doc = google.add(google.text(f"{HEADER}Text.\n"))
    _comment(doc)
    return doc


def _sweep(google, run_sweep_resolve, *more: str):
    options = ["--comment_id", "comment.a", "--last_reply_post_id", "post.last", "--text", "Auto-resolved by comment-thread-sweep: settled."]
    return run_sweep_resolve(google.doc_id, *options, *more)


def _assert_refused(google, run_sweep_resolve, doc) -> None:
    before = doc.snapshot()
    result = _sweep(google, run_sweep_resolve)
    assert (result.state, result.exit_code) == ("refused", 1) and doc.snapshot() == before and google.writes_received == 0, result


@pytest.mark.parametrize("starter", [USER, AGENT])
@pytest.mark.parametrize("content", ["Done: fixed.", "Suggested: suggest.a", "I moved this to the other doc."])
def test_the_sweep_takes_a_young_reply_when_the_text_is_gone(google, run_sweep_resolve, gone_doc, content, starter) -> None:
    (thread,) = gone_doc.comments
    thread["headPost"]["author"] = {"displayName": starter, "me": starter == AGENT}
    thread["replies"].append(_reply(content))
    result = _sweep(google, run_sweep_resolve)
    assert (result.state, result.exit_code) == ("ok", 0), result
    assert thread["status"] == "RESOLVED" and len(thread["replies"]) == 2 and google.writes_received == 1


@pytest.mark.parametrize("why", ["words_in_another_tab", "words_in_a_footnote", "place_still_there", "no_quote", "no_anchor"])
def test_the_sweep_refuses_a_young_reply_when_the_text_is_not_gone(google, run_sweep_resolve, gone_doc, why) -> None:
    (thread,) = gone_doc.comments
    thread["replies"].append(_reply())
    if why == "words_in_another_tab":
        google.add_tab(gone_doc, google.text(f"Here are {QUOTE}.\n"))
    elif why == "words_in_a_footnote":
        gone_doc.tabs[0].segments = {"footnotes": f"Here are {QUOTE}.\n"}
    elif why == "place_still_there":
        gone_doc.tokens[-3]["anchors"] = ["kix.lost"]
    else:
        del thread["plainTextQuote" if why == "no_quote" else "anchorId"]
    _assert_refused(google, run_sweep_resolve, gone_doc)


@pytest.mark.parametrize("content", ["Done. Is this what you meant?", "Done (all of it?): fixed.", "Suggested? See suggest.a"])
def test_a_question_mark_makes_a_reply_wait_48_hours(google, run_sweep_resolve, gone_doc, content) -> None:
    (thread,) = gone_doc.comments
    thread["replies"].append(_reply(content))
    _assert_refused(google, run_sweep_resolve, gone_doc)
    thread["replies"][-1] = _reply(content, hours_ago=49)
    assert _sweep(google, run_sweep_resolve).state == "ok"


@pytest.mark.parametrize(
    "replies",
    [
        [],
        [{"author": USER}],
        [{"content": "Question: which"}],
        [{"content": "Is this still needed?", "hours_ago": 49}],
        [{"post_id": "post.other"}],
        [{}, {"author": USER, "post_id": "post.newer"}],
        [{"commentAction": "REOPEN"}],
    ],
    ids=["no_reply", "user_wrote_it", "question", "old_question_without_done", "other_id", "user_answered", "reopened_the_thread"],
)
def test_the_sweeps_other_refusals_stay_when_the_text_is_gone(google, run_sweep_resolve, gone_doc, replies) -> None:
    gone_doc.comments[0]["replies"].extend(_reply(**reply) for reply in replies)
    _assert_refused(google, run_sweep_resolve, gone_doc)


def test_the_sweep_refuses_a_closed_thread_when_the_text_is_gone(google, run_sweep_resolve, gone_doc) -> None:
    gone_doc.comments[0]["replies"].append(_reply())
    gone_doc.comments[0]["status"] = "RESOLVED"
    _assert_refused(google, run_sweep_resolve, gone_doc)


def _sweep_without_a_reply_id(google, run_sweep_resolve):
    return run_sweep_resolve(google.doc_id, "--comment_id", "comment.a", "--text", "Auto-resolved by comment-thread-sweep: settled.")


def test_without_replies_an_agents_first_post_counts_as_the_last(google, run_sweep_resolve, gone_doc) -> None:
    (thread,) = gone_doc.comments
    thread["headPost"] |= _reply("This repeats the line above.", post_id="comment.a.0")
    result = _sweep_without_a_reply_id(google, run_sweep_resolve)
    assert (result.state, result.exit_code) == ("ok", 0), result
    assert thread["status"] == "RESOLVED" and len(thread["replies"]) == 1 and google.writes_received == 1


@pytest.mark.parametrize(
    ("first_post", "replies"),
    [
        ({"author": USER}, []),
        ({"content": "Is this right?"}, []),
        ({"content": "Question: which"}, []),
        ({}, [{}]),
    ],
    ids=["user_wrote_it", "question_mark", "question", "someone_replied_since"],
)
def test_without_a_reply_id_the_sweep_refuses(google, run_sweep_resolve, gone_doc, first_post, replies) -> None:
    (thread,) = gone_doc.comments
    thread["headPost"] |= _reply(**{"content": "This repeats the line above.", "post_id": "comment.a.0"} | first_post)
    thread["replies"].extend(_reply(**reply) for reply in replies)
    before = gone_doc.snapshot()
    result = _sweep_without_a_reply_id(google, run_sweep_resolve)
    assert (result.state, result.exit_code) == ("refused", 1) and gone_doc.snapshot() == before and google.writes_received == 0, result


def test_without_replies_the_sweep_refuses_an_old_done_when_the_text_is_still_there(google, run_sweep_resolve) -> None:
    doc = google.add(google.text(f"{HEADER}Some text and {QUOTE}.\n"))
    doc.comment_on(QUOTE, "comment.a", AGENT)
    (thread,) = doc.comments
    thread["headPost"] |= _reply(hours_ago=49, post_id="comment.a.0")
    before = doc.snapshot()
    result = _sweep_without_a_reply_id(google, run_sweep_resolve)
    assert (result.state, result.exit_code) == ("refused", 1) and doc.snapshot() == before and google.writes_received == 0, result


@pytest.mark.parametrize("option", [["--text_gone"], ["--text-gone"], ["--text_gone", "true"]], ids=" ".join)
def test_a_caller_can_not_say_that_the_text_is_gone(google, run_sweep_resolve, gone_doc, option) -> None:
    gone_doc.comments[0]["replies"].append(_reply())
    with pytest.raises(SystemExit) as wrong_usage:
        _sweep(google, run_sweep_resolve, *option)
    assert wrong_usage.value.code == 2 and google.writes_received == 0
