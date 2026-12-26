"""tools__contract, section 8: read leaves out closed threads unless asked for them, and says how many it left out."""

from __future__ import annotations

import json

import pytest

HEADER = "Owner: x · #edit\n"
USER = "The user"
OPEN_COMMENTS, OPEN_SUGGESTIONS = {"comment.open"}, {"suggest.open"}
# These are the statuses that Google gives closed threads. There are more suggestions than comments, so that their counts differ.
CLOSED = {"comment.resolved": "RESOLVED", "suggest.accepted": "ACCEPTED", "suggest.rejected": "REJECTED"}
ALL_COMMENTS = OPEN_COMMENTS | {"comment.resolved"}
ALL_SUGGESTIONS = OPEN_SUGGESTIONS | {"suggest.accepted", "suggest.rejected"}
NONE: set[str] = set()


@pytest.fixture
def doc(google):
    """A doc with an open thread of each kind, one closed comment and two closed suggestions."""
    doc = google.add(
        google.text(HEADER), google.text("Part\n", style="HEADING_1"), google.text("Text"), google.text(" new", inserted_by="suggest.open"), google.text(".\n")
    )
    for thread_id, status in ({"comment.open": "OPEN", "suggest.open": "OPEN"} | CLOSED).items():
        doc.add_thread("comment" if thread_id.startswith("comment") else "suggestion", thread_id, USER, status=status)
    return doc


def _held(out) -> tuple[set[str], set[str]]:
    """The IDs of the comments and of the suggestion threads that a read gives."""
    return {c["commentId"] for c in out.get("comments", [])}, {s["suggestionId"] for s in out.get("suggestion_threads", [])}


@pytest.mark.parametrize(
    ("options", "comments", "suggestions", "left_out"),
    [
        ("", OPEN_COMMENTS, OPEN_SUGGESTIONS, 3),
        ("--include-closed", ALL_COMMENTS, ALL_SUGGESTIONS, 0),
        ("--include-comments", OPEN_COMMENTS, NONE, 3),
        ("--include-comments --include-closed", ALL_COMMENTS, NONE, 2),
        ("--include-suggestions", NONE, OPEN_SUGGESTIONS, 3),
        ("--include-suggestions --include-closed", NONE, ALL_SUGGESTIONS, 1),
        ("--include-comments --include-suggestions", OPEN_COMMENTS, OPEN_SUGGESTIONS, 3),
        ("--include-comments --include-suggestions --include-closed", ALL_COMMENTS, ALL_SUGGESTIONS, 0),
        ("--include-links", NONE, NONE, 3),
        ("--include-links --include-closed", NONE, NONE, 3),
        ("--section Part", NONE, NONE, 3),
        ("--section Part --include-closed", NONE, NONE, 3),
        ("--outline-only --include-closed", NONE, NONE, 3),
        ("--tail-chars 4 --include-closed", NONE, NONE, 3),
        ("--tail-chars 4 --include-comments --include-closed", ALL_COMMENTS, NONE, 2),
    ],
)
def test_read_gives_closed_threads_only_when_asked_and_counts_the_rest(google, run_command, doc, options, comments, suggestions, left_out) -> None:
    result = run_command("read", google.doc_id, *options.split())
    assert result.state == "ok" and _held(result.out) == (comments, suggestions), result
    assert result.out["closed_threads_left_out"] == left_out
    assert all(thread_id in comments | suggestions or thread_id not in json.dumps(result.out) for thread_id in CLOSED), result


@pytest.mark.parametrize("kinds", [[], ["comments"], ["suggestions"], ["comments", "suggestions"], ["links"]], ids=lambda kinds: "+".join(kinds) or "none")
def test_the_mcp_tool_leaves_out_every_closed_thread_and_counts_them(google, run_mcp_tool, doc, kinds) -> None:
    out = run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id, **{f"include_{kind}": True for kind in kinds})
    assert _held(out) == (OPEN_COMMENTS if "comments" in kinds else NONE, OPEN_SUGGESTIONS if "suggestions" in kinds else NONE), out
    assert out["closed_threads_left_out"] == 3 and not any(thread_id in json.dumps(out) for thread_id in CLOSED), out


def test_the_mcp_tool_can_not_be_asked_for_closed_threads(google, run_mcp_tool, doc) -> None:
    out = run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id, include_comments=True, include_suggestions=True, include_closed=True)
    assert not any(thread_id in json.dumps(out) for thread_id in CLOSED), out


@pytest.mark.parametrize("options", [[], ["--include-closed"], ["--include-comments"], ["--include-links"], ["--outline-only"]], ids=" ".join)
def test_a_doc_without_closed_threads_has_none_left_out(google, run_command, run_mcp_tool, options) -> None:
    doc = google.add(google.text(HEADER + "Text.\n"))
    assert run_command("read", google.doc_id, *options).out["closed_threads_left_out"] == 0
    doc.add_thread("comment", "comment.open", USER)
    doc.add_thread("suggestion", "suggest.open", USER)
    assert run_command("read", google.doc_id, *options).out["closed_threads_left_out"] == 0
    assert run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id)["closed_threads_left_out"] == 0


@pytest.mark.parametrize(
    "options", [[], ["--include-comments"], ["--include-comments", "--include-suggestions"]], ids=lambda options: " ".join(options) or "alone"
)
def test_asking_for_closed_threads_does_not_make_them_count_as_open(google, run_command, doc, options) -> None:
    out = run_command("read", google.doc_id, *options, "--include-closed").out
    assert out["closed_threads_left_out"] == (0 if len(options) != 1 else 2)
    waiting = json.dumps(out["threads_awaiting_agent"])
    assert all(thread_id in waiting for thread_id in OPEN_COMMENTS | OPEN_SUGGESTIONS) and not any(thread_id in waiting for thread_id in CLOSED), waiting
    if options:
        assert (out["counts"]["open_comments"], out["counts"]["open_suggestion_threads"]) == (1, 1), out["counts"]
