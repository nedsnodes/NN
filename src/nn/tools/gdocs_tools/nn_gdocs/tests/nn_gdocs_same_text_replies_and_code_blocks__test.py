"""tools__contract, sections 4, 5, 8 and 9: replacements with the same text, empty replies, the message of a full scratchpad, the docs that need no
cold read, Google's own code blocks, and the check of when the sign-in expires.
"""

from __future__ import annotations

import json
import os
from itertools import permutations
from pathlib import Path

import httpx
import pytest

HEADER = "Owner: x · #edit · #last_edit: 2020-01-01\n"
SUGGEST_HEADER = "Owner: x · #suggest · #last_edit: 2020-01-01\n"
URL = "https://example.com/"


def _apply(run_mcp_tool, google, *changes):
    return run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=list(changes))


# Section 4: a replacement that is the same as the text it replaces.


@pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER], ids=["edit_doc", "suggest_doc"])
@pytest.mark.parametrize(
    "words",
    ["beta", "Owner: x", "- one", "linked", "More.\nA beta.", "A beta.\n- one"],
    ids=["text", "header", "bullet", "link", "two_lines", "a_line_and_a_bullet"],
)
@pytest.mark.parametrize("form", ["edit-replace", "suggest-replace", "dry_run", "mcp", "doc_change_list"])
def test_a_replacement_with_the_same_text_changes_nothing(google, run_command, run_mcp_tool, header, words, form) -> None:
    doc = google.add(google.text(header + "More.\nA beta.\n"), google.text("one\n", bullet=True), google.text("linked", link=URL), google.text(" end.\n"))
    before = doc.snapshot()
    if form == "mcp":
        out = run_mcp_tool("gdocs_edit_replace", doc_id_or_url=google.doc_id, find=words, replace=words)
    elif form == "doc_change_list":
        out = _apply(run_mcp_tool, google, {"op": "replace", "find": words, "text": words})
    else:
        options = ["--dry-run"] if form == "dry_run" else []
        out = run_command("edit-replace" if options else form, google.doc_id, "--find", words, "--replace", words, *options).out
    assert out.get("output_state") in ("ok", "applied") and out["changed"] is False, out
    assert google.writes_received == 0 and doc.snapshot() == before


@pytest.mark.parametrize(
    ("find", "new", "options", "expected"),
    [
        ("linked", "linked", ["--no-preserve-link"], "A beta. linked end.\n"),
        ("beta", f"[beta]({URL})", [], f"A [beta]({URL}). [linked]({URL}) end.\n"),
        ("beta", "Beta", [], f"A Beta. [linked]({URL}) end.\n"),
    ],
    ids=["drops_the_link", "adds_a_link", "letter_case"],
)
def test_a_replacement_that_changes_only_the_link_or_the_case_is_made(google, run_command, find, new, options, expected) -> None:
    doc = google.add(google.text("Owner: x · #edit\nA beta. "), google.text("linked", link=URL), google.text(" end.\n"))
    result = run_command("edit-replace", google.doc_id, "--find", find, "--replace", new, *options)
    assert result.state == "ok" and result.out["changed"] is True and doc.view() == "Owner: x · #edit\n" + expected, (result, doc.view())


def test_a_doc_change_list_still_makes_its_other_changes(google, run_mcp_tool) -> None:
    doc = google.add(google.text("Owner: x · #edit\nA beta.\nThe end.\n"))
    out = _apply(run_mcp_tool, google, {"op": "replace", "find": "beta", "text": "beta"}, {"op": "replace", "find": "end", "text": "start"})
    assert (out["output_state"], out["changed"]) == ("applied", True) and doc.view() == "Owner: x · #edit\nA beta.\nThe start.\n", out


# Section 4: a replacement with the same text is still checked like any other change in a list.

SAME = {"op": "replace", "find": "one two", "text": "one two"}


@pytest.mark.parametrize("same_first", [True, False], ids=["same_first", "same_last"])
@pytest.mark.parametrize("other", [{"text": "2 3"}, {"text": "two three"}], ids=["real_change", "also_the_same"])
def test_the_later_of_two_overlapping_changes_is_refused_when_one_has_the_same_text(google, run_mcp_tool, same_first, other) -> None:
    doc = google.add(google.text(HEADER + "one two three.\n"))
    before = doc.snapshot()
    changes = [SAME, {"op": "replace", "find": "two three"} | other]
    out = _apply(run_mcp_tool, google, *(changes if same_first else reversed(changes)))
    assert [c["status"] for c in out["changes"]] == ["applied", "overlaps_other_change"] and out["output_state"] == "partly_applied", out
    if same_first or other["text"] == "two three":
        assert out["changed"] is False and google.writes_received == 0 and doc.snapshot() == before, out
    else:
        assert out["changed"] is True and doc.view().endswith("\none 2 3.\n"), (out, doc.view())


@pytest.mark.parametrize("new", ["one more two", "NEW"], ids=["same", "real_change"])
@pytest.mark.parametrize("dry_run", [False, True])
def test_a_replacement_that_touches_a_pending_suggestion_is_refused(google, run_mcp_tool, new, dry_run) -> None:
    doc = google.add(google.text(SUGGEST_HEADER + "one "), google.text("more ", inserted_by="suggest.a"), google.text("two three.\n"))
    doc.add_thread("suggestion", "suggest.a", "The user")
    before = doc.snapshot()
    change = {"op": "replace", "find": "one more two", "text": new}
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[change], dry_run=dry_run)
    assert [c["status"] for c in out["changes"]] == ["overlaps_pending_suggestion"] and out["output_state"] == "refused", out
    assert google.writes_received == 0 and doc.snapshot() == before


@pytest.mark.parametrize(
    ("tag", "command", "find", "link", "options"),
    [
        ("#edit", "suggest-replace", "their words", None, []),
        ("#suggest", "edit-replace", "their", None, []),
        ("#suggest", "suggest-replace", "Keep their words and", None, []),
        ("#edit", "suggest-replace", "words", URL, []),
        ("#edit", "suggest-replace", "their words", None, ["--dry-run"]),
    ],
    ids=["all_of_it", "a_part", "with_words_around_it", "a_link_in_it", "dry_run"],
)
def test_a_single_replacement_of_text_that_holds_a_pending_suggestion_is_refused(google, run_command, tag, command, find, link, options) -> None:
    pending = [google.text("their ", inserted_by="suggest.a"), google.text("words", inserted_by="suggest.a", link=link)]
    doc = google.add(google.text(f"Owner: x · {tag}\nKeep "), *pending, google.text(" and more.\n"))
    doc.add_thread("suggestion", "suggest.a", "The user")
    before = doc.snapshot()
    result = run_command(command, google.doc_id, "--find", find, "--replace", "new", *options)
    assert result.state == "refused" and google.writes_received == 0 and doc.snapshot() == before, result
    assert all(way_on in result.reasons for way_on in ("delete-suggestion", "reply")), result


def test_a_word_between_two_pending_insertions_is_replaced_and_both_stay(google, run_command) -> None:
    before, behind = google.text("new ", inserted_by="suggest.a"), google.text(" too", inserted_by="suggest.b")
    doc = google.add(google.text(SUGGEST_HEADER + "Keep "), before, google.text("word"), behind, google.text(".\n"))
    for name in ("suggest.a", "suggest.b"):
        doc.add_thread("suggestion", name, "The user")
    result = run_command("suggest-replace", google.doc_id, "--find", "word", "--replace", "OTHER")
    assert result.state == "ok" and (doc.view(), doc.view(accepted=False)) == (f"{SUGGEST_HEADER}Keep new OTHER too.\n", f"{SUGGEST_HEADER}Keep word.\n"), (
        result
    )
    pending = ["".join(token["unit"] for token in doc.tokens if name in token.get("inserted_by", ())) for name in ("suggest.a", "suggest.b")]
    assert pending == ["new ", " too"] and all(suggestion["status"] == "OPEN" for suggestion in doc.suggestions), doc.tokens


def test_an_insertion_inside_a_pending_suggestion_is_refused(google, run_mcp_tool) -> None:
    doc = google.add(google.text(SUGGEST_HEADER + "one "), google.text("more words ", inserted_by="suggest.a"), google.text("two three.\n"))
    doc.add_thread("suggestion", "suggest.a", "The user")
    before = doc.snapshot()
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[{"op": "insert_after", "find": "more", "text": " new"}])
    assert [c["status"] for c in out["changes"]] == ["overlaps_pending_suggestion"] and doc.snapshot() == before, out


@pytest.mark.parametrize(
    ("header", "new"),
    [(HEADER, "NEW"), (SUGGEST_HEADER, "NEW"), (SUGGEST_HEADER, "one two")],
    ids=["real_change_on_an_edit_doc", "real_change_on_a_suggest_doc", "same_text"],
)
def test_a_suggested_link_does_not_stop_a_replacement(google, run_mcp_tool, header, new) -> None:
    linked = google.text("two", link=URL)
    for token in linked:  # the link is only suggested
        token["style_changes"], token["text_style"] = {"suggest.a": token["text_style"]}, {}
    doc = google.add(google.text(header + "one "), linked, google.text(" three.\n"))
    doc.add_thread("suggestion", "suggest.a", "The user")
    before = doc.snapshot()
    out = _apply(run_mcp_tool, google, {"op": "replace", "find": "one two", "text": new})
    assert (out["output_state"], out["changes"][0]["status"], out["changed"]) == ("applied", "applied", new == "NEW"), out
    assert doc.text(accepted=True).endswith(f"\n{new} three.\n"), doc.text(accepted=True)
    if new == "NEW":
        kept = "one two" if header == SUGGEST_HEADER else "NEW"
        assert out["write_mode"] == ("SUGGEST" if header == SUGGEST_HEADER else "EDIT") and doc.text(accepted=False).endswith(f"\n{kept} three.\n"), out
    assert new == "NEW" or (google.writes_received == 0 and doc.snapshot() == before)


@pytest.mark.parametrize("new", ["one two", "NEW"], ids=["same", "real_change"])
def test_a_direct_edit_across_a_pending_insertion_is_invalid(google, run_command, run_mcp_tool, new) -> None:
    doc = google.add(google.text(HEADER + "one "), google.text("more ", inserted_by="suggest.a"), google.text("two three.\n"))
    doc.add_thread("suggestion", "suggest.a", "The user")
    before = doc.snapshot()
    out = _apply(run_mcp_tool, google, {"op": "replace", "find": "one two", "text": new})
    assert (out["output_state"], out["changes"][0]["status"]) == ("refused", "invalid"), out
    assert run_command("edit-replace", google.doc_id, "--find", "one two", "--replace", new).state == "error"
    assert google.writes_received == 0 and doc.snapshot() == before


@pytest.mark.parametrize("other", [None, {"find": "Owner: x", "text": "Owner: y"}, {"find": "end", "text": "start"}], ids=["alone", "header_too", "text_too"])
def test_a_replacement_with_the_same_text_gives_its_paragraph(google, run_mcp_tool, other) -> None:
    """The time in the header, which older versions of nn-gdocs set at each direct edit, stays as well."""
    doc = google.add(google.text(HEADER + "one two three.\nThe end.\n"))
    wanted = doc.text().replace(other["find"], other["text"]) if other else doc.text()
    out = _apply(run_mcp_tool, google, SAME, *([{"op": "replace"} | other] if other else []))
    assert out["output_state"] == "applied" and {c["status"] for c in out["changes"]} == {"applied"}, out
    assert out["changes"][0]["paragraph"].startswith("one two"), out
    assert out["changed"] is bool(other) and doc.text() == wanted, (out, doc.text())


@pytest.mark.parametrize("in_a_list", [False, True], ids=["single", "doc_change_list"])
@pytest.mark.parametrize(("line", "is_written"), [("well - one", False), ("- one", True)], ids=["middle_of_a_line", "start_of_a_paragraph"])
def test_a_typed_hyphen_replaced_with_itself_becomes_a_bullet_only_at_the_start(google, run_command, run_mcp_tool, line, is_written, in_a_list) -> None:
    doc = google.add(google.text(f"{HEADER}Above.\n{line}\nBelow.\n"))
    before = doc.snapshot()
    if in_a_list:
        out = _apply(run_mcp_tool, google, {"op": "replace", "find": "- one", "text": "- one"})
    else:
        out = run_command("edit-replace", google.doc_id, "--find", "- one", "--replace", "- one").out
    assert out["output_state"] == ("applied" if in_a_list else "ok") and out["changed"] is is_written, out
    if is_written:
        bullets = [e["paragraph"]["elements"][0]["textRun"]["content"] for e in doc.tabs[0].content() if "bullet" in e.get("paragraph", {})]
        assert bullets == ["one\n"] and doc.view().endswith("\nAbove.\none\nBelow.\n"), doc.view()
    else:
        assert google.writes_received == 0 and doc.snapshot() == before


@pytest.mark.parametrize("words", ["Parent", "Text."], ids=["in_the_header", "in_the_body"])
def test_a_header_change_beside_a_replacement_with_the_same_text_is_direct(google, run_mcp_tool, words) -> None:
    doc = google.add(google.text("Parent: x · Owner: x · #suggest\nText.\n"))
    same = {"op": "replace", "find": words, "text": words}
    out = _apply(run_mcp_tool, google, same, {"op": "replace", "find": "x", "text": "y", "occurrence": 2})
    assert (out["output_state"], out["changed"]) == ("applied", True) and "EDIT" in (out["write_mode"], out["changes"][1].get("write_mode")), out
    assert doc.view(accepted=False) == "Parent: x · Owner: y · #suggest\nText.\n" and not doc.suggestions, doc.view()


def test_dropping_the_link_of_a_title_does_not_move_a_header_change_to_another_match(google, run_mcp_tool) -> None:
    doc = google.add(google.text("NN Tools", link=URL), google.text("\nParent: Tools · Owner: Tools · #suggest\nText.\n"))
    drop_link = {"op": "replace", "find": "NN Tools", "text": "NN Tools", "preserve_link": False}
    out = _apply(run_mcp_tool, google, drop_link, {"op": "replace", "find": "Tools", "text": "X", "occurrence": 2})
    assert out["output_state"] == "applied" and {c["status"] for c in out["changes"]} == {"applied"}, out
    assert doc.view(accepted=True) == "NN Tools\nParent: X · Owner: Tools · #suggest\nText.\n", (out, doc.view())
    assert "Owner: Tools ·" in doc.view(accepted=False), doc.view(accepted=False)


CHANGES_AT_A_TITLE_AND_A_HEADER = {
    "comment": {"op": "comment", "find": "NN", "text": "Why?"},
    "same": {"op": "replace", "find": "NN Tools", "text": "NN Tools"},
    "title": {"op": "replace", "find": "Tools", "text": "Other", "occurrence": 1},
    "header": {"op": "replace", "find": "Tools", "text": "X", "occurrence": 2},
}


@pytest.mark.parametrize("order", list(permutations(CHANGES_AT_A_TITLE_AND_A_HEADER)), ids="-".join)
def test_a_header_change_keeps_its_match_whatever_else_the_list_does_above_it(google, run_mcp_tool, order) -> None:
    doc = google.add(google.text("NN Tools\nParent: Tools · Owner: Tools · #suggest\nText.\n"))
    out = _apply(run_mcp_tool, google, *(CHANGES_AT_A_TITLE_AND_A_HEADER[name] for name in order))
    assert out["changes"][order.index("header")]["status"] == "applied", out
    title, rest = doc.text(accepted=True).split("\n", 1)
    assert title in ("NN Tools", "NN Other") and rest == "Parent: X · Owner: Tools · #suggest\nText.\n", (out, doc.text(accepted=True))
    assert "Owner: Tools ·" in doc.text(accepted=False), doc.text(accepted=False)


# Section 5: an empty reply.


@pytest.mark.parametrize("options", [[], ["--resolve"], ["--reopen"]], ids=["reply", "resolve", "reopen"])
def test_an_empty_reply_to_a_comment_is_an_error(google, run_command, run_mcp_tool, options) -> None:
    doc = google.add(google.text("Text.\n"))
    doc.add_thread("comment", "comment.a", "Agent")
    before = doc.snapshot()
    result = run_command("reply", google.doc_id, "--comment-id", "comment.a", "--text", "", *options)
    assert (result.state, result.exit_code) == ("error", 2), result
    assert "raised" in run_mcp_tool("gdocs_reply", doc_id_or_url=google.doc_id, comment_id="comment.a", text="")
    assert google.writes_received == 0 and doc.snapshot() == before


def test_an_empty_reply_to_a_suggestion_or_in_a_doc_change_list_is_not_sent(google, run_command, run_mcp_tool) -> None:
    doc = google.add(google.text("Text"), google.text(" more", inserted_by="suggest.a"), google.text(".\n"))
    doc.add_thread("suggestion", "suggest.a", "The user")
    result = run_command("reply", google.doc_id, "--suggestion-id", "suggest.a", "--text", "")
    assert (result.state, result.exit_code) == ("error", 2), result
    out = _apply(run_mcp_tool, google, {"op": "reply", "suggestion_id": "suggest.a", "text": ""})
    assert out["output_state"] == "refused" and out["changes"][0]["status"] == "invalid", out
    assert google.writes_received == 0


# Section 4: a full doc.


@pytest.mark.parametrize(("size", "full"), [(1_050_000, True), (900_000, False)])
def test_an_append_that_google_refuses_says_to_move_old_text_out_only_of_a_full_doc(google, run_command, run_mcp_tool, size, full) -> None:
    google.add(google.text("Owner: x · #edit\n"), google.text("x") * size, google.text("\n"))
    google.write_failure = "FULL"
    result = run_command("edit-append", google.doc_id, "--text", "NEW")
    assert (result.state, result.exit_code) == ("error", 2), result
    for reason in (result.reasons, run_mcp_tool("gdocs_edit_append", doc_id_or_url=google.doc_id, text="NEW")["raised"]):
        assert ("move old text to another doc" in reason) == full and "may have" not in reason, reason


# Section 8: the tag #writers_own_notes, and Google's own code blocks.


def test_a_doc_of_the_writers_own_notes_needs_no_cold_read(google, run_command, monkeypatch) -> None:
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    (Path(os.environ["HOME"]) / ".local/state/nn-agents/cold_reads").mkdir(parents=True)
    for header, state in (("Owner: x · #not_user_approved\n", "never"), ("Owner: x · #not_user_approved · #writers_own_notes\n", "exempt")):
        google.add(google.text(header + "Text.\n")).drive = {"parents": [google.nn_folder_id]}
        assert run_command("check_cold_read", google.doc_id).state == state
        assert bool(run_command("read", google.doc_id).out["cold_read"]) == (state == "never")


def test_a_line_in_googles_own_code_block_is_not_a_heading(google, run_command, run_mcp_tool) -> None:
    google.add(
        google.text("Commands\n", style="HEADING_1"),
        google.text("\ue907# install\nuv sync\n# run\n\ue907\nBetween.\n\ue907# again\n\ue907\nStill here.\n"),
        google.text("Next\n", style="HEADING_1"),
        google.text("Done.\n"),
    )
    section = run_command("read", google.doc_id, "--section", "commands").out["text"]
    assert all(words in section for words in ("# install", "# run", "Between.", "# again", "Still here.")) and "Done." not in section
    for words in ("install", "run", "again"):
        assert run_command("read", google.doc_id, "--section", words).state == "not_found"
        assert run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id, section=words)["output_state"] == "not_found"
    outline = json.dumps(run_command("read", google.doc_id, "--outline-only").out["outline"])
    assert "Commands" in outline and "Next" in outline and not any(words in outline for words in ("install", "run", "again")), outline


def test_a_heading_that_starts_with_a_code_blocks_closing_edge_is_one(google, run_command, run_mcp_tool) -> None:
    google.add(
        google.text("Commands\n", style="HEADING_1"),
        google.text("\ue907# install\nuv sync\n\ue907"),
        google.text("Next part\n", style="HEADING_2"),
        google.text("Done.\n"),
    )

    def read_both_ways(options: list[str], **arguments: object) -> list[dict]:
        return [run_command("read", google.doc_id, *options).out, run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id, **arguments)]

    for out in read_both_ways(["--outline-only"], outline_only=True):
        outline = json.dumps(out["outline"])
        assert "Commands" in outline and "Next part" in outline and "install" not in outline, outline
    for out in read_both_ways(["--section", "next"], section="next"):
        assert out["text"].strip("\n") == "## Next part\nDone.", out
    for out in read_both_ways(["--section", "install"], section="install"):
        assert out["output_state"] == "not_found", out


@pytest.fixture(params=["mcp", "plain", "--include-comments", "--include-suggestions", "--include-links"])
def read_all(request, google, run_command, run_mcp_tool):
    """Read the whole text, as the MCP tool or as the command with one of its options."""

    def run() -> dict:
        if request.param == "mcp":
            return run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id)
        return run_command("read", google.doc_id, *([] if request.param == "plain" else [request.param])).out

    return run


def test_a_read_says_where_googles_own_code_blocks_are(google, read_all) -> None:
    google.add(google.text("Hi 😀\n\ue907# install\nuv\n\ue907\nBye\n\ue907# z\n\ue907\n"))
    out = read_all()
    assert out["text"].rstrip("\n") == "Hi 😀\n# install\nuv\n\nBye\n# z" and out["code_blocks"] == [[5, 18], [23, 26]], out


def test_a_code_block_ends_before_the_paragraph_that_starts_with_its_closing_edge(google, read_all) -> None:
    google.add(
        google.text("Hi 😀\n\ue907uv\n\ue907"),
        google.text("Next part\n", style="HEADING_2"),
        google.text("\ue907ls\n\ue907Plain.\nEnd.\n"),
    )
    out = read_all()
    assert out["text"].rstrip("\n") == "Hi 😀\nuv\n## Next part\nls\nPlain.\nEnd.", out
    assert [out["text"][start:end] for start, end in out["code_blocks"]] == ["uv\n", "ls\n"], out


def test_the_places_of_code_blocks_allow_for_what_the_read_adds_above_them(google, read_all) -> None:
    doc = google.add(
        google.text("Commands\n", style="HEADING_1"),
        google.text("one\n", bullet=True),
        google.text("two\n", bullet="number"),
        google.table(["a", "b"]),
        google.text("See "),
        google.text("this", link=URL),
        google.text(" new", inserted_by="suggest.a"),
        google.text(" page.\n\ue907uv sync\n\ue907\nBetween.\n\ue907uv run\n\ue907\nThe end.\n"),
    )
    doc.add_thread("suggestion", "suggest.a", "The user")
    out = read_all()
    assert "- one\n1. two\n" in out["text"], out
    assert [out["text"][start:end] for start, end in out["code_blocks"]] == ["uv sync\n", "uv run\n"], out


@pytest.mark.parametrize(
    ("content", "words", "blocks"),
    [
        ("Hi\n\ue907\n\ue907\n", "Hi", []),
        ("\ue907\n\ue907\nHi\n", "Hi", []),
        ("Hi\n\ue907uv\n\ue907\nBye\n\ue907\n\ue907\n", "Hi\nuv\n\nBye", ["uv\n"]),
    ],
    ids=["at_the_end", "at_the_start", "after_a_block_with_text"],
)
def test_a_code_block_that_leaves_no_text_in_the_read_has_no_place(google, read_all, content, words, blocks) -> None:
    google.add(google.text(content))
    out = read_all()
    assert out["text"].strip("\n") == words, out
    assert [out["text"][start:end] for start, end in out.get("code_blocks") or []] == blocks, out


def test_a_read_without_the_whole_text_or_without_code_blocks_gives_no_places(google, run_command, run_mcp_tool) -> None:
    google.add(google.text("Commands\n", style="HEADING_1"), google.text("\ue907uv sync\n\ue907\nThe end.\n"))
    for name, value in (("section", "Commands"), ("outline_only", True), ("tail_chars", 12)):
        options = [f"--{name.replace('_', '-')}", *([] if value is True else [str(value)])]
        for out in (run_command("read", google.doc_id, *options).out, run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id, **{name: value})):
            assert out.get("output_state") == "ok" and "code_blocks" not in out, out
    google.add(google.text("Typed:\n```\nuv sync\n```\nThe end.\n"))
    for out in (run_command("read", google.doc_id).out, run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id)):
        assert out.get("output_state") == "ok" and not out.get("code_blocks"), out


# Section 9: the sign-in secrets go only to Google.


def test_the_check_of_when_the_sign_in_expires_goes_to_google_whatever_the_token_file_says(google) -> None:
    from nn_gdocs import agent_oauth_tokens  # imported here, because the google fixture imports nn_gdocs afresh

    (token_file,) = Path(os.environ["NN_GDOCS_CONFIG_DIR"], "tokens").iterdir()
    token_file.write_text(json.dumps(json.loads(token_file.read_text()) | {"token_uri": "https://example.com/token"}))
    asked = []

    def answer_check(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.host)
        return httpx.Response(200, json={"access_token": "made-up-new", "expires_in": 3600, "token_type": "Bearer"})

    agent_oauth_tokens.refresh_token_expires_in("claude", http_client=httpx.Client(transport=httpx.MockTransport(answer_check)))
    assert asked and all(host.endswith(".googleapis.com") for host in asked), asked
