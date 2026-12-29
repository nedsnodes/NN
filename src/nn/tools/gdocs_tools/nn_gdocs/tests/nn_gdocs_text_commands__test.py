"""tools__contract, sections 2 and 4: what the commands that change text leave in the doc, and what their results say."""

from __future__ import annotations

import copy
import io
import json
import re
import sys
import time
from datetime import UTC, datetime, timedelta

import httpx
import pytest

HEADER = "Owner: x · #edit\n"
SUGGEST_HEADER = "Owner: x · #suggest\n"
URL = "https://example.com/"
RESULT_FIELDS = {"output_state", "changed", "dry_run", "document_id", "url", "write_mode", "revision_id"}


def _apply(run_mcp_tool, google, *changes, **more):
    return run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=list(changes), **more)


def _replace(run_command, google, find: str, new: str, *more: str):
    return run_command("edit-replace", google.doc_id, "--find", find, "--replace", new, *more)


def _bullets(doc) -> list[str]:
    """The text of each bulleted paragraph in the first tab."""
    paragraphs = [e["paragraph"] for e in doc.tabs[0].content() if "paragraph" in e]
    return ["".join(e["textRun"]["content"] for e in p["elements"]).rstrip("\n") for p in paragraphs if "bullet" in p]


COMMANDS = {
    "edit-replace": ["--find", "beta", "--replace", "NEW"],
    "edit-insert": ["--after", "beta", "--text", "NEW"],
    "edit-link": ["--text", "beta", "--url", URL],
    "edit-append": ["--text", "NEW"],
    "suggest-replace": ["--find", "beta", "--replace", "NEW"],
    "suggest-insert": ["--after", "beta", "--text", "NEW"],
    "entry-post": ["--to", "agy", "NEW"],
}


@pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER], ids=["edit_doc", "suggest_doc"])
@pytest.mark.parametrize("name", COMMANDS)
def test_a_dry_run_writes_nothing_and_foretells_the_real_run(google, run_command, name, header) -> None:
    doc = google.add(google.text(header + "Some beta.\n"))
    before = doc.snapshot()
    dry = run_command(name, google.doc_id, *COMMANDS[name], "--dry-run")
    assert doc.snapshot() == before and google.writes_received == 0
    real = run_command(name, google.doc_id, *COMMANDS[name])
    assert dry.out["dry_run"] is True and real.out["dry_run"] is False
    assert dry.out["revision_id"] == "rev-1", dry
    assert real.out["revision_id"] == doc.revision_id
    for field in ("output_state", "changed", "write_mode"):
        assert dry.out[field] == real.out[field], (field, dry, real)
    assert RESULT_FIELDS <= dry.out.keys() and RESULT_FIELDS <= real.out.keys(), real
    assert real.out["document_id"] == google.doc_id and google.doc_id in real.out["url"]


@pytest.mark.parametrize(
    "argv",
    [
        ["reject-suggestion", "DOC", "--suggestion-id", "suggest.a", "--suggestion-id", "suggest.b"],
        ["reject-suggestion", "DOC", "suggest.a", "suggest.b"],
        ["delete-suggestion", "DOC", "suggest.a", "--id", "suggest.b"],
        ["edit-replace", "DOC", "--find", "beta", "--replace", "NEW", "--replace", "OTHER"],
        ["--account", "claude", "reject-suggestion", "DOC", "--suggestion-id", "suggest.a"],
    ],
    ids=["suggestion_id", "two_plain_ids", "a_plain_id_and_an_option", "replace", "account"],
)
def test_an_option_for_one_value_that_is_given_twice_is_wrong_usage(google, run_command, capsys, argv) -> None:
    pending = [google.text(f" {name}", inserted_by=f"suggest.{name}") for name in "ab"]
    doc = google.add(google.text(HEADER + "One beta"), pending[0], google.text(" and"), pending[1], google.text(".\n"))
    for name in "ab":
        doc.add_thread("suggestion", f"suggest.{name}", "Agent")
    before = doc.snapshot()
    with pytest.raises(SystemExit) as wrong_usage:  # run_command puts --account claude in front
        run_command(*(google.doc_id if part == "DOC" else part for part in argv))
    assert wrong_usage.value.code == 2 and capsys.readouterr().out == "" and doc.snapshot() == before


def test_a_change_list_and_a_new_docs_title_need_no_option_but_come_once(google, run_command, capsys, tmp_path) -> None:
    doc = google.add(google.text(HEADER + "One beta.\n"))
    changes = tmp_path / "changes.json"
    changes.write_text(json.dumps([{"op": "replace", "find": "beta", "text": "NEW"}]))
    for argv in (
        ["doc_change_list_apply", google.doc_id, str(changes), "--changes", str(changes)],
        ["create"],
        ["create", "Fresh", "--title", "Fresh"],
    ):
        with pytest.raises(SystemExit) as wrong_usage:
            run_command(*argv)
        assert wrong_usage.value.code == 2 and capsys.readouterr().out == "" and google.writes_received == 0, argv
    before = doc.snapshot()
    alone = run_command("doc_change_list_apply", google.doc_id)  # a single argument is the file with the changes
    assert (alone.state, alone.exit_code) == ("error", 2) and doc.snapshot() == before, alone
    assert run_command("doc_change_list_apply", google.doc_id, str(changes)).state == "applied" and doc.view() == HEADER + "One NEW.\n"
    created = run_command("create", "Fresh page")
    assert created.state == "ok" and google.docs[created.out["document_id"]].title == "Fresh page", created


def test_a_change_list_that_names_its_docs_needs_no_doc_and_its_option_has_other_names(google, run_command, monkeypatch, tmp_path) -> None:
    """Section 1, Guessed arguments."""
    ids = [google.doc_id, "SecondDoc_abcdefghijklmnopqrstuvwxyz"]
    change = {"op": "replace", "find": "beta", "text": "NEW"}
    files = {"named": [{**change, "doc": doc_id} for doc_id in ids], "half_named": [{**change, "doc": ids[0]}, change], "unnamed": [change]}
    for name, changes in files.items():
        (tmp_path / name).write_text(json.dumps(changes))

    def run(*argv: str):
        docs = [google.add(google.text(HEADER + "A beta.\n"), doc_id=doc_id) for doc_id in ids]
        before = [doc.snapshot() for doc in docs]
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO((tmp_path / "named").read_bytes())))
        result = run_command("doc_change_list_apply", *argv)
        return result, [doc.view() == HEADER + "A NEW.\n" for doc in docs], [doc.snapshot() for doc in docs] == before

    for argument in (str(tmp_path / "named"), "-"):
        dry, _, is_unchanged = run(argument, "--dry-run")
        assert (dry.state, dry.exit_code) == ("applied", 0) and is_unchanged and google.writes_received == 0, dry
        real, are_new, _ = run(argument)
        assert (real.state, real.exit_code, are_new) == ("applied", 0, [True, True]), real
        google.writes_received = 0
    result, _, is_unchanged = run(str(tmp_path / "half_named"))
    assert (result.state, result.exit_code) == ("error", 2) and is_unchanged, result
    for option in ("--file", "--changes_file", "--changes-file"):
        result, are_new, _ = run(google.doc_id, option, str(tmp_path / "unnamed"))
        assert (result.state, are_new) == ("applied", [True, False]), (option, result)


GUESSED_TABLE_OPS = {
    "table-row-delete": ("table_row_delete", {"row_key"}),
    "Table-Row-Delete": ("table_row_delete", {"row_key"}),
    "delete-table-row": ("table_row_delete", {"row_key"}),
    "table_row_delete": ("table_row_delete", {"row_key"}),
    "table-row-insert": ("table_row_insert", {"find", "cells"}),
    "table-insert-row": ("table_row_insert", {"find", "cells"}),
    "table-row-add": ("table_row_insert", {"find", "cells"}),
    "table-cell-set": ("table_cell_set", {"row_key", "column", "text"}),
}
GUESSED_COMMANDS = {
    "replace-all": ["edit-replace"],  # edit-replace-all has it too, and either will do
    "suggest-append": ["edit-append"],
    "insert-after": ["edit-insert"],
    "list-comments": ["read", "--include-comments"],
    "find": ["read", "--lines_with", "docs_text_find"],
    "search": ["read", "--lines_with", "docs_text_find"],
}


@pytest.mark.parametrize("name", [*GUESSED_TABLE_OPS, *GUESSED_COMMANDS])
def test_a_guessed_command_name_gets_the_command_that_does_the_job(google, run_command, capsys, name) -> None:
    doc = google.add(google.text(HEADER + "One beta.\n"))
    before = doc.snapshot()
    with pytest.raises(SystemExit) as wrong_usage:
        run_command(name, google.doc_id)
    out, err = capsys.readouterr()
    assert wrong_usage.value.code == 2 and out == "" and doc.snapshot() == before, (out, err)
    first_line = err.splitlines()[0]
    if name in GUESSED_COMMANDS:
        assert all(re.search(rf"(?<![\w-]){word}\b", first_line) for word in GUESSED_COMMANDS[name]), first_line
        assert "doc_change_list_apply" not in first_line
        return
    change_list = re.search(r"\[\s*\{.*", first_line)
    assert "doc_change_list_apply" in first_line and change_list, first_line
    changes, _ = json.JSONDecoder().raw_decode(change_list.group())
    op, fields = GUESSED_TABLE_OPS[name]
    assert [(change["op"], change.keys() - {"op"}) for change in changes] == [(op, fields)], first_line


def test_a_command_runs_with_other_capitals_and_with_underscores_for_hyphens(google, run_command, tmp_path) -> None:
    doc = google.add(google.text(HEADER + "One beta.\n"))
    assert run_command("edit_replace", google.doc_id, "--find", "beta", "--replace", "gamma").state == "ok"
    assert "One gamma." in doc.view()
    changes = tmp_path / "changes.json"
    changes.write_text(json.dumps([{"op": "replace", "find": "gamma", "text": "delta"}]))
    assert run_command("Doc-Change-List-Apply", google.doc_id, "--changes", str(changes)).state == "applied"
    assert "One delta." in doc.view()


# Finding text (section 2).


def test_text_is_matched_with_its_letter_case_and_without_markdown(google, run_command) -> None:
    doc = google.add(google.text(HEADER), google.text("Heading\n", style="HEADING_1"), google.text("beta\n"))
    assert _replace(run_command, google, "Beta", "NEW").state == "not_found"
    result = _replace(run_command, google, "# Heading", "NEW")
    assert result.state == "not_found", result
    for advice in ("same letter case", "without the marks that read adds", "suggested for deletion is never found", "edit-link doesn't find", "settled first"):
        assert advice in result.reasons, result
    assert _replace(run_command, google, "Heading", "Title").state == "ok"
    assert doc.view() == HEADER + "Title\nbeta\n"


def test_a_line_with_a_hyphen_matches_a_real_bullet(google, run_command) -> None:
    doc = google.add(google.text(HEADER + "Say one thing.\n"), google.text("one thing\ntwo\n", bullet=True), google.text("End.\n"))
    result = _replace(run_command, google, "- one thing", "- another")
    assert result.state == "ok" and doc.view() == HEADER + "Say one thing.\nanother\ntwo\nEnd.\n", (result, doc.view())
    assert _bullets(doc) == ["another", "two"]


@pytest.mark.parametrize(("item", "shown"), [("number", "1. one thing"), ("nested bullet", "one thing")])
def test_a_line_with_a_hyphen_matches_no_item_that_read_shows_without_one(google, run_command, item, shown) -> None:
    doc = google.add(google.text(HEADER), google.text("top\n", bullet=True), google.text("one thing\n", bullet=item), google.text("End.\n"))
    before = doc.snapshot()
    assert f"- top\n{shown}\n" in run_command("read", google.doc_id).out["text"]
    assert _replace(run_command, google, "- one thing", "- another").state == "not_found" and doc.snapshot() == before


@pytest.mark.parametrize("through_mcp", [False, True], ids=["command", "mcp_tool"])
def test_two_lines_with_hyphens_match_two_real_bullets(google, run_command, run_mcp_tool, through_mcp) -> None:
    doc = google.add(google.text(HEADER), google.text("one\ntwo\nthree\n", bullet=True), google.text("End.\n"))
    if through_mcp:
        result = run_mcp_tool("gdocs_edit_replace", doc_id_or_url=google.doc_id, find="- one\n- two", replace="- 1\n- 2")
    else:
        result = _replace(run_command, google, "- one\n- two", "- 1\n- 2").out
    assert result.get("output_state") == "ok" and doc.text() == HEADER + "1\n2\nthree\nEnd.\n" and _bullets(doc) == ["1", "2", "three"], (result, doc.view())


def test_a_typed_hyphen_and_a_real_bullet_both_count(google, run_command) -> None:
    doc = google.add(google.text(HEADER + "- foo\nBetween.\n"), google.text("foo\n", bullet=True), google.text("End.\n"))
    result = _replace(run_command, google, "- foo", "- NEW")
    assert result.state == "refused" and re.search(r"\b2\b", result.reasons), result
    assert _replace(run_command, google, "- foo", "- NEW", "--occurrence", "2").state == "ok"
    assert doc.text() == HEADER + "- foo\nBetween.\nNEW\nEnd.\n" and _bullets(doc) == ["NEW"]


LIST_ITEM = {"listId": "kix.list"}
HYPHENS_THAT_READ_DOES_NOT_SHOW = {
    "heading": (lambda google: google.text("one\n", bullet=True, style="HEADING_2"), "- one"),
    "table_cell": (lambda google: [t | {"bullet": LIST_ITEM} if t.get("unit") == "\n" else t for t in google.table(["one", "two"])], "- one"),
    "second_line": (lambda google: google.text("one\n", bullet=True) + google.text("two\n"), "- one\n- two"),
}


@pytest.mark.parametrize(("make", "find"), HYPHENS_THAT_READ_DOES_NOT_SHOW.values(), ids=HYPHENS_THAT_READ_DOES_NOT_SHOW)
def test_a_hyphen_matches_only_where_read_shows_one(google, run_command, make, find) -> None:
    doc = google.add(google.text(HEADER), make(google), google.text("End.\n"))
    before = doc.snapshot()
    assert find not in run_command("read", google.doc_id).out["text"]
    assert _replace(run_command, google, find, "- another").state == "not_found" and doc.snapshot() == before


def test_a_direct_edit_passes_over_a_row_that_is_only_suggested(google, run_command) -> None:
    """Only the row is marked as suggested, and not its text."""
    table = google.table(["beta", "x"], ["beta", "y"])
    next(token for token in table if token["kind"] == "row")["inserted_by"] = ["suggest.a"]
    doc = google.add(google.text(HEADER), table, google.text("End.\n"))
    doc.add_thread("suggestion", "suggest.a", "The user")
    assert _replace(run_command, google, "beta", "NEW").state == "ok"
    assert doc.text() == HEADER + "beta\nx\nNEW\ny\nEnd.\n"


def test_text_suggested_in_a_row_that_is_pending_deletion_is_not_found(google, run_command) -> None:
    table = google.table(["1", "2"], ["beta", "3"])
    [token for token in table if token["kind"] == "row"][1]["deleted_by"] = ["suggest.a"]
    for token in table:
        if token.get("unit", " ") in "beta":
            token["inserted_by"] = ["suggest.b"]
    doc = google.add(google.text(HEADER), table, google.text("Live beta.\n"))
    for name in ("a", "b"):
        doc.add_thread("suggestion", f"suggest.{name}", "The user")
    out = run_command("read", google.doc_id).out
    found = json.dumps(out["suggestions"])
    assert "suggest.a" in found and "suggest.b" in found, found
    assert "[-SUGGESTED_DEL:beta]" in out["text"] and "[+SUGGESTED_INS:beta" not in out["text"], out["text"]
    assert run_command("comment", google.doc_id, "--quote", "beta", "--text", "Why?").state == "ok"
    assert doc.comments[0]["quoted_from"] == len(doc.tokens) - len("beta.\n"), doc.comments


def test_a_match_across_a_pending_deletion_keeps_its_number(google, run_command) -> None:
    doc = google.add(google.text(HEADER + "A"), google.text("gone", deleted_by="suggest.a"), google.text("B and AB.\n"))
    doc.add_thread("suggestion", "suggest.a", "The user")
    before = doc.snapshot()
    result = _replace(run_command, google, "AB", "NEW", "--occurrence", "1")
    assert (result.state, result.exit_code) == ("error", 2) and doc.snapshot() == before, result
    assert _replace(run_command, google, "AB", "NEW", "--occurrence", "2").state == "ok" and doc.text() == HEADER + "AgoneB and NEW.\n"


@pytest.mark.parametrize("in_a_new_row", [False, True], ids=["words", "table_row"])
def test_a_direct_edit_never_changes_text_that_is_only_suggested(google, run_command, in_a_new_row) -> None:
    if in_a_new_row:
        doc = google.add(google.text(HEADER), google.table(["beta", "x"], inserted_by="suggest.a"), google.text("End.\n"))
    else:
        doc = google.add(google.text(HEADER + "Some "), google.text("beta", inserted_by="suggest.a"), google.text(".\n"))
    doc.add_thread("suggestion", "suggest.a", "The user")
    before = doc.snapshot()
    assert _replace(run_command, google, "beta", "NEW").state == "not_found"
    assert doc.snapshot() == before


@pytest.mark.parametrize("middle", ["pending_deletion", "cell_edge", "picture"])
def test_a_match_across_a_pending_deletion_a_cell_edge_or_a_picture_is_an_error(google, run_command, run_mcp_tool, middle) -> None:
    if middle == "cell_edge":
        doc, find = google.add(google.text(HEADER), google.table(["one", "two"]), google.text("End.\n")), "one\ntwo"
    elif middle == "picture":
        doc, find = google.add(google.text(HEADER + "one "), google.picture(), google.text("two\nEnd.\n")), "one two"
    else:
        doc = google.add(google.text(HEADER + "one "), google.text("gone ", deleted_by="suggest.a"), google.text("two\nEnd.\n"))
        find = "one two"
    before = doc.snapshot()
    result = _replace(run_command, google, find, "NEW")
    assert (result.state, result.exit_code) == ("error", 2), result
    out = _apply(run_mcp_tool, google, {"op": "replace", "find": find, "text": "NEW"}, {"op": "replace", "find": "End", "text": "Fin"}, dry_run=True)
    assert [c["status"] for c in out["changes"]] == ["invalid", "would_apply"], out
    assert doc.snapshot() == before


CODE_BLOCK = "Intro\n\ue907uv sync\nls\n\ue907\nAfter.\n"  # Google puts a hidden character at each edge


@pytest.mark.parametrize(
    ("command", "tool", "find"),
    [
        ("edit-replace", "gdocs_edit_replace", "Intro\nuv"),
        ("suggest-replace", "gdocs_suggest_replace", "ls\n\nAfter"),
        ("comment", "gdocs_comment", "Intro\nuv"),
        ("edit-replace", "gdocs_edit_replace", "ls\n\nAfter"),
    ],
    ids=["edit_first_edge", "suggestion_last_edge", "comment_first_edge", "edit_last_edge"],
)
def test_a_match_across_the_edge_of_a_code_block_is_an_error(google, run_command, run_mcp_tool, command, tool, find) -> None:
    doc = google.add(google.text(HEADER + CODE_BLOCK))
    before = doc.snapshot()
    options = ["--quote", find, "--text", "Why?"] if command == "comment" else ["--find", find, "--replace", "NEW"]
    result = run_command(command, google.doc_id, *options)
    assert (result.state, result.exit_code) == ("error", 2) and re.search(r"\bone side\b", result.reasons), result
    arguments = {"quote": find, "text": "Why?"} if command == "comment" else {"find": find, "replace": "NEW"}
    out = run_mcp_tool(tool, doc_id_or_url=google.doc_id, **arguments)
    assert re.search(r"\bone side\b", out.get("raised", "")) and doc.snapshot() == before, out
    change = {"op": "comment" if command == "comment" else "replace", "find": find, "text": "NEW"}
    mode = {"mode": "suggest"} if command == "suggest-replace" else {}
    out = _apply(run_mcp_tool, google, change, {"op": "replace", "find": "sync", "text": "run"}, dry_run=True, **mode)
    assert [c["status"] for c in out["changes"]] == ["invalid", "would_apply"], out
    assert doc.snapshot() == before


@pytest.mark.parametrize("find", ["Intro", "uv sync\nls", "After"])
def test_text_from_one_side_of_a_code_blocks_edge_is_changed(google, run_command, find) -> None:
    doc = google.add(google.text(HEADER + CODE_BLOCK))
    assert _replace(run_command, google, find, "NEW").state == "ok" and doc.text() == HEADER + CODE_BLOCK.replace(find, "NEW"), doc.text()


def test_emoji_before_the_text_and_in_the_new_text_do_not_shift_the_change(google, run_command) -> None:
    doc = google.add(google.text(HEADER + "👩‍👩‍👧 🎉 a beta b 🎉\n"))
    _replace(run_command, google, "beta", f"🙂 [one 🎈]({URL}) two")
    assert doc.view() == f"{HEADER}👩‍👩‍👧 🎉 a 🙂 [one 🎈]({URL}) two b 🎉\n"


# Tabs (section 2).


@pytest.fixture
def two_tabs(google):
    doc = google.add(google.text(HEADER + "First beta.\n"))
    google.add_tab(doc, google.text("Second beta.\n"), tab_id="t.b", title="Notes")
    return doc


@pytest.mark.parametrize("selector", ["t.b", "Notes"])
def test_a_tab_is_named_by_id_or_title(google, run_command, two_tabs, selector) -> None:
    assert _replace(run_command, google, "beta", "NEW", "--tab", selector).state == "ok"
    assert two_tabs.text(1) == "Second NEW.\n" and "beta" in two_tabs.text(0)


def test_a_link_names_a_tab_by_id_only(google, run_command, two_tabs) -> None:
    link = f"https://docs.google.com/document/d/{google.doc_id}/edit?tab="
    argv = ["--find", "beta", "--replace", "NEW"]
    before = two_tabs.snapshot()
    for tab in ("Notes", "t.deleted"):
        result = run_command("edit-replace", link + tab, *argv)
        assert (result.state, result.exit_code) == ("not_found", 1), result
    assert _replace(run_command, google, "beta", "NEW", "--tab", "Missing").state == "not_found"
    assert two_tabs.snapshot() == before
    assert run_command("edit-replace", link + "t.b", *argv).state == "ok"
    assert two_tabs.text(1) == "Second NEW.\n"


def test_a_title_that_two_tabs_share_is_an_error(google, run_command, two_tabs) -> None:
    google.add_tab(two_tabs, google.text("Third beta.\n"), tab_id="t.c", title="Notes")
    before = two_tabs.snapshot()
    result = _replace(run_command, google, "beta", "NEW", "--tab", "Notes")
    assert (result.state, result.exit_code) == ("error", 2) and two_tabs.snapshot() == before, result


@pytest.mark.parametrize(("name", "field"), [("read", "text"), ("export", "markdown")])
def test_a_reading_command_gives_the_tab_that_is_named(google, run_command, two_tabs, name, field) -> None:
    link = f"https://docs.google.com/document/d/{google.doc_id}/edit?tab="
    assert "First beta." in run_command(name, google.doc_id).out[field]
    for argv in ([google.doc_id, "--tab", "t.b"], [google.doc_id, "--tab", "Notes"], [link + "t.b"]):
        shown = run_command(name, *argv).out[field]
        assert "Second beta." in shown and "First" not in shown, argv
    google.add_tab(two_tabs, google.text("Third beta.\n"), tab_id="t.c", title="Notes")
    for argv, state in (([link + "Notes"], "not_found"), ([google.doc_id, "--tab", "Missing"], "not_found"), ([google.doc_id, "--tab", "Notes"], "error")):
        assert run_command(name, *argv).state == state, argv


@pytest.mark.parametrize("id_first", [True, False])
def test_a_tabs_id_wins_over_another_tabs_title(google, run_command, run_mcp_tool, id_first) -> None:
    doc = google.add(google.text(HEADER + "First.\n"))
    tabs = [("t.b", "Notes", "By ID: beta beta2.\n"), ("t.c", "t.b", "By title: beta beta2.\n")]
    for tab_id, title, words in tabs if id_first else reversed(tabs):
        google.add_tab(doc, google.text(words), tab_id=tab_id, title=title)
    assert "By ID" in run_command("read", google.doc_id, "--tab", "t.b").out["text"]
    assert "By ID" in run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id, tab_id="t.b")["text"]
    assert _replace(run_command, google, "beta ", "NEW ", "--tab", "t.b").state == "ok"
    out = run_mcp_tool("gdocs_edit_replace", doc_id_or_url=google.doc_id, find="beta2", replace="NEW2", tab_id="t.b")
    assert out.get("output_state") == "ok", out
    assert sorted(doc.text(tab) for tab in (1, 2)) == ["By ID: NEW NEW2.\n", "By title: beta beta2.\n"]


# New text (section 2).


@pytest.mark.parametrize(
    ("new", "expected"),
    [
        (f"see [one]({URL}a) and [two]({URL}b)", f"see [one]({URL}a) and [two]({URL}b)"),
        (f"[wiki]({URL}A_(b))", f"[wiki]({URL}A_(b))"),
        ("[x] (y) # z **b** 1. c", "[x] (y) # z **b** 1. c"),
        ("[mail](mailto:a@example.com)", "[mail](mailto:a@example.com)"),
        ("[run](javascript:alert(1))", "[run](javascript:alert(1))"),
    ],
    ids=["two_links", "brackets_in_the_address", "as_typed", "not_a_web_address", "a_script"],
)
def test_links_in_new_text_become_real_and_the_rest_stays_as_typed(google, run_command, new, expected) -> None:
    doc = google.add(google.text(HEADER + "A beta.\n"))
    result = _replace(run_command, google, "beta", new)
    assert result.state == "ok" and doc.view() == f"{HEADER}A {expected}.\n", doc.view()
    assert URL in new or new in doc.text()  # without a web address, nothing becomes a link


@pytest.mark.parametrize("command", ["edit-insert", "edit-append"])
def test_new_lines_with_a_hyphen_become_bullets(google, run_command, command) -> None:
    doc = google.add(google.text(HEADER + "Text.\n"))
    option = ["--after", "Text."] if command == "edit-insert" else []
    result = run_command(command, google.doc_id, *option, "--text", "\n- one\n- two")
    assert result.state == "ok" and _bullets(doc) == ["one", "two"], (result, doc.view())
    assert doc.view() == HEADER + "Text.\none\ntwo\n"


def test_plain_lines_after_a_bullet_are_not_bullets(google, run_command) -> None:
    doc = google.add(google.text(HEADER), google.text("last\n", bullet=True))
    assert run_command("edit-append", google.doc_id, "--text", "\nPlain.\n- more").state == "ok"
    assert _bullets(doc) == ["last", "more"] and doc.view() == HEADER + "last\nPlain.\nmore\n"


def test_replacing_linked_words_keeps_drops_or_changes_the_link(google, run_command) -> None:
    doc = google.add(google.text(HEADER + "A "), google.text("beta", link=URL), google.text(" b.\n"))
    _replace(run_command, google, "beta", "two")
    assert doc.view() == f"{HEADER}A [two]({URL}) b.\n"
    _replace(run_command, google, "two", f"x [y]({URL}other)")
    assert doc.view() == f"{HEADER}A x [y]({URL}other) b.\n"
    _replace(run_command, google, "y", "z", "--no-preserve-link")
    assert doc.view() == f"{HEADER}A x z b.\n"


@pytest.mark.parametrize(
    ("command", "find", "new", "expected"),
    [
        ("edit-replace", "old", "NEW", f"See [NEW words here]({URL}a) or [more text]({URL}b)[ of this]({URL}c)."),
        ("suggest-replace", "words", "NEW", f"See [old NEW here]({URL}a) or [more text]({URL}b)[ of this]({URL}c)."),
        ("edit-replace", "here", "NEW", f"See [old words NEW]({URL}a) or [more text]({URL}b)[ of this]({URL}c)."),
        ("suggest-replace", "See old", "NEW", f"NEW[ words here]({URL}a) or [more text]({URL}b)[ of this]({URL}c)."),
        ("edit-replace", "here or", "NEW", f"See [old words ]({URL}a)NEW [more text]({URL}b)[ of this]({URL}c)."),
        ("suggest-replace", "here or more", "NEW", f"See [old words ]({URL}a)NEW[ text]({URL}b)[ of this]({URL}c)."),
        ("edit-replace", "here or more", f"a [NEW]({URL}d) one", f"See [old words ]({URL}a)a [NEW]({URL}d) one[ text]({URL}b)[ of this]({URL}c)."),
        ("edit-replace", "text of", "NEW", f"See [old words here]({URL}a) or [more ]({URL}b)NEW[ this]({URL}c)."),
        ("suggest-replace", "text of", "NEW", f"See [old words here]({URL}a) or [more ]({URL}b)NEW[ this]({URL}c)."),
    ],
    ids=[
        *("first_word", "middle_word", "last_word", "text_before_too", "text_after_too", "two_links", "two_links_and_a_new_one"),
        *("adjacent_links", "adjacent_links_suggested"),
    ],
)
def test_only_words_of_one_link_pass_it_on_and_the_words_around_keep_theirs(google, run_command, command, find, new, expected) -> None:
    links = [google.text(words, link=URL + name) for words, name in (("old words here", "a"), ("more text", "b"), (" of this", "c"))]
    doc = google.add(google.text(HEADER + "See "), links[0], google.text(" or "), links[1], links[2], google.text(".\n"))
    before = doc.view()
    assert run_command(command, google.doc_id, "--find", find, "--replace", new).state == "ok"
    assert doc.view() == f"{HEADER}{expected}\n", doc.view()
    if command == "suggest-replace":
        assert doc.view(accepted=False) == before
        _assert_only_pending(doc, find, new)


def _assert_only_pending(doc, old: str, new: str) -> None:
    """Of the first tab's words, only old is pending deletion and only new is pending insertion, and nothing else has a suggested link or format."""
    words = [token for token in doc.tokens if token["kind"] == "char"]
    assert "".join(token["unit"] for token in words if token["deleted_by"]) == old, doc.tokens
    assert "".join(token["unit"] for token in words if token["inserted_by"]) == new, doc.tokens
    others = [token for token in words if not token["deleted_by"] and not token["inserted_by"]]
    assert not [token for token in others if token["style_changes"] or token["paragraph_changes"]], doc.tokens


PAGE = URL + "page"


def _add_linked(google, header: str):
    return google.add(google.text(header + "See "), google.text("zebra_crossing page", link=PAGE), google.text(" now.\n"))


@pytest.mark.parametrize(
    ("change", "old", "new", "expected"),
    [
        (["suggest-replace", "--find", "zebra_crossing", "--replace", "NEW"], "zebra_crossing", "NEW", f"See [NEW page]({PAGE}) now."),
        ({"text": "NEW", "find": "page"}, "page", "NEW", f"See [zebra_crossing NEW]({PAGE}) now."),
        ({"text": "NEW", "find": "crossing pa"}, "crossing pa", "NEW", f"See [zebra_NEWge]({PAGE}) now."),
        ({"text": "", "find": "zebra_crossing"}, "zebra_crossing", "", f"See [ page]({PAGE}) now."),
        ({"text": f"[NEW]({URL}other)", "find": "zebra_crossing"}, "zebra_crossing", "NEW", f"See [NEW]({URL}other)[ page]({PAGE}) now."),
        (
            ["edit-replace", "--find", "zebra_crossing", "--replace", "NEW", "--no-preserve-link"],
            *("zebra_crossing", "NEW", f"See NEW[ page]({PAGE}) now."),
        ),
        (["suggest-insert", "--after", "zebra_crossing", "--text", " NEW"], "", " NEW", f"See [zebra_crossing]({PAGE}) NEW[ page]({PAGE}) now."),
        ({"text": "NEW", "find": "See zebra_crossing"}, "See zebra_crossing", "NEW", f"NEW[ page]({PAGE}) now."),
    ],
    ids=["first_word", "last_word", "letters_inside", "deletion", "a_link_of_its_own", "link_dropped", "insertion", "only_partly_a_link"],
)
def test_a_suggested_change_to_part_of_a_link_leaves_the_rest_as_it_is(google, run_command, run_mcp_tool, change, old, new, expected) -> None:
    doc = _add_linked(google, SUGGEST_HEADER)
    before = doc.view()
    if isinstance(change, list):
        assert run_command(change[0], google.doc_id, *change[1:]).state == "ok"
    else:
        out = _apply(run_mcp_tool, google, {"op": "replace"} | change)
        assert out["output_state"] == "applied" and out["changes"][0]["suggestion_ids"] == [s["suggestionId"] for s in doc.suggestions], out
    assert doc.view() == f"{SUGGEST_HEADER}{expected}\n" and doc.view(accepted=False) == before, doc.view()
    _assert_only_pending(doc, old, new)
    assert len(run_command("read", google.doc_id).out["suggestion_threads"]) == 1, doc.suggestions


def test_a_link_to_a_place_in_the_doc_is_kept_or_dropped_like_any_other(google, run_command) -> None:
    bookmark = {"link": {"bookmark": {"id": "kix.a", "tabId": "t.0"}}}
    for options, style in (([], bookmark), (["--no-preserve-link"], {})):
        doc = google.add(google.text(HEADER + "A beta b.\n"))
        doc.tokens[slice(*doc.find("beta"))] = [token | {"text_style": bookmark} for token in google.text("beta")]
        assert _replace(run_command, google, "beta", "two", *options).state == "ok"
        assert [token["text_style"] for token in doc.tokens[slice(*doc.find("two"))]] == [style] * 3, doc.tokens


def test_inserted_text_does_not_pick_up_the_link_before_it(google, run_command) -> None:
    doc = google.add(google.text(HEADER + "A "), google.text("beta", link=URL), google.text(" b.\n"))
    run_command("edit-insert", google.doc_id, "--after", "beta", "--text", " new")
    assert doc.view() == f"{HEADER}A [beta]({URL}) new b.\n"


@pytest.mark.parametrize(
    ("find", "more", "in_one_write", "expected"),
    [
        ("page", " more", True, f"See [zebra_crossing NEW]({PAGE}) more now."),
        ("page", " more", False, f"See [zebra_crossing NEW]({PAGE}) more now."),
        ("page", f"[ more]({URL}other)", True, f"See [zebra_crossing NEW]({PAGE})[ more]({URL}other) now."),
        ("zebra_crossing", " more", True, f"See [NEW]({PAGE}) more[ page]({PAGE}) now."),
        ("zebra_crossing", " more", False, f"See [NEW]({PAGE}) more[ page]({PAGE}) now."),
        ("crossing", " more", True, f"See [zebra_NEW]({PAGE}) more[ page]({PAGE}) now."),
    ],
    ids=["last_word", "last_word_text_pending_before", "last_word_another_link", "first_word", "first_word_text_pending_before", "letters_inside"],
)
def test_a_replacement_in_a_link_beside_suggested_text_leaves_the_rest_as_it_is(google, run_command, run_mcp_tool, find, more, in_one_write, expected) -> None:
    doc = _add_linked(google, SUGGEST_HEADER)
    before = doc.view()
    if in_one_write:
        out = _apply(run_mcp_tool, google, {"op": "replace", "find": find, "text": "NEW"}, {"op": "insert_after", "find": find, "text": more})
        assert out["output_state"] == "applied", out
        assert [change["suggestion_ids"] for change in out["changes"]] == [[s["suggestionId"] for s in doc.suggestions]] * 2, (out, doc.suggestions)
    else:
        assert run_command("suggest-insert", google.doc_id, "--after", find, "--text", more).state == "ok"
        assert run_command("suggest-replace", google.doc_id, "--find", find, "--replace", "NEW").state == "ok"
    assert doc.view() == f"{SUGGEST_HEADER}{expected}\n" and doc.view(accepted=False) == before, doc.view()
    _assert_only_pending(doc, find, "NEW more")
    assert len(doc.suggestions) <= (1 if in_one_write else 2), doc.suggestions  # Google may make one of two that touch


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["edit-replace", "--find", "zebra_crossing", "--replace", f"[NEW]({URL}other)"], f"[NEW]({URL}other)[ page]({PAGE})"),
        (["edit-replace", "--find", "crossing pa", "--replace", f"[NEW]({URL}other)"], f"[zebra_]({PAGE})[NEW]({URL}other)[ge]({PAGE})"),
        (["edit-insert", "--after", "zebra", "--text", f"[NEW]({URL}other)"], f"[zebra]({PAGE})[NEW]({URL}other)[_crossing page]({PAGE})"),
    ],
    ids=["first_word", "letters_inside", "insertion"],
)
def test_a_new_link_put_into_a_link_leaves_its_other_words_their_address(google, run_command, argv, expected) -> None:
    doc = _add_linked(google, HEADER)
    assert run_command(argv[0], google.doc_id, *argv[1:]).state == "ok"
    assert doc.view() == f"{HEADER}See {expected} now.\n", doc.view()


@pytest.mark.parametrize(
    ("header", "find", "expected"),
    [
        (HEADER, "zebra_crossing", f"See [zebra_crossing]({URL}other)[ page]({PAGE}) now."),
        (HEADER, "crossing", f"See [zebra_]({PAGE})[crossing]({URL}other)[ page]({PAGE}) now."),
        (HEADER, "page", f"See [zebra_crossing ]({PAGE})[page]({URL}other) now."),
        (HEADER, "See zebra", f"[See zebra]({URL}other)[_crossing page]({PAGE}) now."),
        (SUGGEST_HEADER, "zebra_crossing", f"See [zebra_crossing]({URL}other)[ page]({PAGE}) now."),
        (SUGGEST_HEADER, "crossing", f"See [zebra_]({PAGE})[crossing]({URL}other)[ page]({PAGE}) now."),
        (SUGGEST_HEADER, "page now", f"See [zebra_crossing ]({PAGE})[page now]({URL}other)."),
    ],
    ids=["first_word", "letters_inside", "last_word", "text_before_too", "suggested_first_word", "suggested_letters_inside", "suggested_text_after_too"],
)
def test_edit_link_gives_the_address_to_its_text_alone(google, run_command, header, find, expected) -> None:
    doc = _add_linked(google, header)
    before = doc.view()
    result = run_command("edit-link", google.doc_id, "--text", find, "--url", URL + "other")
    assert result.state == "ok" and result.out["changed"] is True, result
    assert doc.view() == f"{header}{expected}\n", doc.view()
    if header == SUGGEST_HEADER:
        assert doc.view(accepted=False) == before and len(run_command("read", google.doc_id).out["suggestion_threads"]) == 1
        assert [i for i, token in enumerate(doc.tokens) if token.get("style_changes")] == list(range(*doc.find(find))), doc.tokens


@pytest.mark.parametrize(
    ("header", "find"),
    [(HEADER, "zebra_crossing page"), (HEADER, "crossing"), (SUGGEST_HEADER, "zebra_crossing page"), (SUGGEST_HEADER, "zebra")],
    ids=["whole_link", "some_letters", "suggested_whole_link", "suggested_some_letters"],
)
def test_edit_link_writes_nothing_when_all_its_text_has_the_address_already(google, run_command, header, find) -> None:
    doc = _add_linked(google, header)
    before = doc.snapshot()
    for options in (["--dry-run"], []):
        result = run_command("edit-link", google.doc_id, "--text", find, "--url", PAGE, *options)
        assert result.state == "ok" and result.out["changed"] is False, result
    assert google.writes_received == 0 and doc.snapshot() == before


def test_edit_link_writes_nothing_when_the_lines_of_its_text_all_have_the_address(google, run_command) -> None:
    linked = [google.text("One line", link=PAGE), google.text("\n"), google.text("two lines", link=PAGE)]  # a line break can't have a link
    doc = google.add(google.text(HEADER), *linked, google.text("\n"))
    before = doc.snapshot()
    result = run_command("edit-link", google.doc_id, "--text", "One line\ntwo", "--url", PAGE)
    assert result.state == "ok" and result.out["changed"] is False, result
    assert google.writes_received == 0 and doc.snapshot() == before


@pytest.mark.parametrize(("header", "find"), [(HEADER, "zebra"), (HEADER, "page"), (SUGGEST_HEADER, "page")], ids=["before", "after", "suggested_after"])
def test_edit_link_leaves_pending_text_in_the_same_link_as_it_is(google, run_command, header, find) -> None:
    pending = [google.text(" new", link=PAGE, inserted_by="suggest.a"), google.text(" gone", link=PAGE, deleted_by="suggest.b")]
    doc = google.add(google.text(header + "See "), google.text("zebra", link=PAGE), *pending, google.text(" page", link=PAGE), google.text(" now.\n"))
    for name in ("a", "b"):
        doc.add_thread("suggestion", f"suggest.{name}", "The user")
    place, before = slice(*doc.find(find)), copy.deepcopy(doc.tokens)
    assert run_command("edit-link", google.doc_id, "--text", find, "--url", URL + "other").state == "ok"
    linked = [next(iter(token["style_changes"].values()), token["text_style"]) for token in doc.tokens[place]]
    assert linked == [{"link": {"url": URL + "other"}}] * len(find), doc.tokens
    del doc.tokens[place], before[place]
    assert doc.tokens == before


def test_edit_link_writes_when_only_a_part_of_its_text_has_the_address(google, run_command) -> None:
    doc = _add_linked(google, HEADER)
    assert run_command("edit-link", google.doc_id, "--text", "See zebra_crossing", "--url", PAGE).out["changed"] is True
    assert doc.view() == f"{HEADER}[See zebra_crossing page]({PAGE}) now.\n"


def test_edit_link_writes_when_the_address_is_only_suggested(google, run_command) -> None:
    doc = google.add(google.text(HEADER + "See this now.\n"))
    for token in doc.tokens[slice(*doc.find("this"))]:
        token["style_changes"] = {"suggest.a": {"link": {"url": PAGE}}}
    doc.add_thread("suggestion", "suggest.a", "The user")
    assert run_command("edit-link", google.doc_id, "--text", "this", "--url", PAGE).out["changed"] is True
    assert doc.view(accepted=False) == f"{HEADER}See [this]({PAGE}) now.\n"


def test_an_empty_replacement_deletes_and_other_empty_text_is_an_error(google, run_command) -> None:
    doc = google.add(google.text(HEADER + "A beta b.\n"))
    assert _replace(run_command, google, " beta", "").state == "ok"
    assert doc.view() == HEADER + "A b.\n"
    before = doc.snapshot()
    empty = [
        ["edit-insert", "--after", "A", "--text", ""],
        ["edit-append", "--text", ""],
        ["comment", "--quote", "A", "--text", ""],
        ["entry-post", "--to", "agy", ""],
        ["edit-replace-all", "--text", "", "--expected-revision-id", doc.revision_id],
    ]
    for name, *options in empty:
        result = run_command(name, google.doc_id, *options)
        assert (result.state, result.exit_code) == ("error", 2), (name, result)
    assert doc.snapshot() == before


@pytest.mark.parametrize("name", COMMANDS)
def test_a_dry_run_on_a_doc_that_is_not_there_is_not_found(google, run_command, name) -> None:
    result = run_command(name, google.doc_id, *COMMANDS[name], "--dry-run")
    assert (result.state, result.exit_code) == ("not_found", 1), result


# edit-append and entry-post.


@pytest.mark.parametrize(
    ("name", "text", "ends_in_an_item"),
    [("edit-append", "NEW", False), ("entry-post", f"[NEW]({URL})", False), ("entry-post", "NEW", True)],
    ids=["edit_append", "entry_with_a_link", "entry_below_a_list_item"],
)
@pytest.mark.parametrize("others", [1, 2, 3])
def test_an_append_tries_three_times_at_the_new_end(google, run_command, name, text, ends_in_an_item, others) -> None:
    doc = google.add(google.text(HEADER), google.text("Start.\n", bullet=ends_in_an_item))

    def another_agent_appends() -> None:
        if google.writes_received <= others:
            end = len(doc.tokens) - 1
            doc.tokens[end:end] = google.text(f" Other{google.writes_received}.")
            doc.revision += 1

    google.before_write = another_agent_appends
    result = run_command(name, google.doc_id, *COMMANDS[name][:-1], text)
    if others < 3:
        assert result.state == "ok" and doc.text().endswith("NEW\n") and doc.text().count("NEW") == 1, (result, doc.view())
        assert f"Other{others}." in doc.text() and (text == "NEW" or f"[NEW]({URL})\n" in doc.view()), doc.view()
    else:
        assert (result.state, result.exit_code) == ("conflict", 1) and "NEW" not in doc.text(), result


@pytest.mark.parametrize("others", [1, 3])
def test_an_entry_goes_at_the_end_while_others_append(google, run_command, others) -> None:
    doc = google.add(google.text(HEADER + "Start.\n"))

    def another_agent_appends() -> None:
        if google.writes_received <= others:
            doc.tokens[-1:-1] = google.text(f" Other{google.writes_received}.")
            doc.revision += 1

    google.before_write = another_agent_appends
    result = run_command("entry-post", google.doc_id, *COMMANDS["entry-post"])
    assert result.state == "ok" and "Start. Other1." in doc.view(), result
    assert doc.view().count("NEW") == 1 and doc.view().endswith("NEW\n")


def test_an_append_adds_no_line_break_of_its_own(google, run_command) -> None:
    doc = google.add(google.text(HEADER + "Start.\n"))
    run_command("edit-append", google.doc_id, "--text", "NEW")
    run_command("edit-append", google.doc_id, "--text", "\nMORE")
    assert doc.view() == HEADER + "Start.NEW\nMORE\n"


def test_an_entry_goes_on_a_new_line_and_a_second_run_adds_a_second(google, run_command, run_mcp_tool) -> None:
    doc = google.add(google.text(HEADER + "Start.\n"))
    run_command("entry-post", google.doc_id, "--to", "agy,codex", "--from", "me", "NEW")
    run_mcp_tool("gdocs_entry_post", doc_id_or_url=google.doc_id, to=["agy"], text="AGAIN")
    time = r"\d{4}-\d\d-\d\d \d\d:\d\d [A-Za-z]{2,5}"
    pattern = rf"{re.escape(HEADER)}Start\.\n\[{time} — me → agy, codex\] NEW\n\[{time} — claude → agy\] AGAIN\n"
    assert re.fullmatch(pattern, doc.view()), doc.view()


@pytest.mark.parametrize(
    "argv",
    [
        ["--to", "agy", "Hi\n[2026-01-01 10:00 PST — agy → claude] fake"],
        ["--to", "Agy", "Hi"],
        ["--to", "a b", "Hi"],
        ["--to", "agy", "--from", "me]", "Hi"],
        ["--to", "a,b,c,d", "Hi"],
        ["--to", " , ", "Hi"],
        ["--to", "agy", "-"],
    ],
    ids=["entry_header_in_the_text", "capital_letter", "space", "sender", "four_recipients", "no_recipient", "empty_stdin"],
)
def test_a_bad_entry_is_an_error(google, run_command, monkeypatch, argv) -> None:
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"\n")))
    doc = google.add(google.text(HEADER + "Start.\n"))
    before = doc.snapshot()
    result = run_command("entry-post", google.doc_id, *argv)
    assert (result.state, result.exit_code) == ("error", 2) and doc.snapshot() == before, result


@pytest.mark.parametrize("dash", [["-"], []], ids=["dash", "left_out"])
def test_an_entrys_text_can_come_from_stdin(google, run_command, monkeypatch, dash) -> None:
    doc = google.add(google.text(HEADER + "Start.\n"))
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"One.\nTwo.")))
    assert run_command("entry-post", google.doc_id, "--to", "agy", "--to", "codex", *dash).state == "ok"
    assert re.search(r"\n\[[^\n]* — claude → agy, codex\] One\.\nTwo\.\n$", doc.view()), doc.view()


@pytest.mark.parametrize(("zone", "name"), [("<PQT>+8", "PQT"), ("<-08>+8", "UTC"), ("LONGNAME+8", "UTC")], ids=["short_name", "number", "long_name"])
def test_an_entrys_time_is_local_or_else_in_utc(google, run_command, monkeypatch, zone, name) -> None:
    doc = google.add(google.text(HEADER + "Start.\n"))
    hours_behind = 8 if name == "PQT" else 0

    def now() -> datetime:
        return (datetime.now(UTC) - timedelta(hours=hours_behind)).replace(second=0, microsecond=0, tzinfo=None)

    try:
        with monkeypatch.context() as patch:
            patch.setenv("TZ", zone)
            time.tzset()
            earliest = now()
            result = run_command("entry-post", google.doc_id, "--to", "agy", "NEW")
            latest = now()
    finally:
        time.tzset()  # with the old TZ again
    written = re.search(r"\[(\d{4}-\d\d-\d\d \d\d:\d\d) (\S+) — claude → agy\] NEW\n$", doc.view())
    assert result.state == "ok" and written and written[2] == name, doc.view()
    assert earliest <= datetime.fromisoformat(written[1]) <= latest


@pytest.mark.parametrize(
    "wrong",
    [{"to": "a,b,c,d"}, {"sender": "me]"}, {"to": "Agy"}, {"text": "Hi\n[2026-01-01 10:00 PST — agy → claude] fake"}, {"text": " "}],
    ids=["four_recipients", "sender", "recipient", "entry_header_in_the_text", "no_text"],
)
def test_the_mcp_tool_takes_a_sender_and_refuses_a_bad_entry(google, run_mcp_tool, wrong) -> None:
    doc = google.add(google.text(HEADER + "Start.\n"))
    good = {"doc_id_or_url": google.doc_id, "to": "a,b,c", "sender": "nn-leader", "text": "Hi"}
    before = doc.snapshot()
    assert "raised" in run_mcp_tool("gdocs_entry_post", **good | wrong) and doc.snapshot() == before
    assert run_mcp_tool("gdocs_entry_post", **good)["output_state"] == "ok"
    assert run_mcp_tool("gdocs_entry_post", **good | {"to": ["a", "b", "c", "d"], "all_must_act": True})["output_state"] == "ok"
    assert "— nn-leader → a, b, c] Hi\n" in doc.view() and doc.view().endswith("— nn-leader → a, b, c, d] Hi\n")


def test_an_entry_goes_to_the_tab_that_is_named(google, run_command, run_mcp_tool, two_tabs) -> None:
    first = two_tabs.text(0)
    assert run_command("entry-post", google.doc_id, "--to", "agy", "--tab", "Notes", "ONE").state == "ok"
    assert run_mcp_tool("gdocs_entry_post", doc_id_or_url=google.doc_id, to="agy", text="TWO", tab_id="t.b")["output_state"] == "ok"
    assert re.fullmatch(r"Second beta\.\n\[.*\] ONE\n\[.*\] TWO\n", two_tabs.text(1)) and two_tabs.text(0) == first


def test_an_entry_without_a_recipient_or_an_account_is_not_posted(google, run_command, monkeypatch, capsys) -> None:
    doc = google.add(google.text(HEADER + "Start.\n"))
    before = doc.snapshot()
    with pytest.raises(SystemExit) as wrong_usage:
        run_command("entry-post", google.doc_id, "Hi")
    assert wrong_usage.value.code == 2 and capsys.readouterr().out == ""
    monkeypatch.delenv("NN_GDOCS_ACCOUNT")
    result = run_command("entry-post", google.doc_id, "--to", "agy", "Hi", account=None)
    assert (result.state, result.exit_code) == ("error", 2) and doc.snapshot() == before, result


def test_watch_finds_a_posted_entry_for_its_recipients_only(google, run_command) -> None:
    from nn_gdocs.coordination_doc_entries_watch import dated_entries  # the fixtures import nn_gdocs anew for each test

    google.add(google.text(HEADER + "Start.\n"))
    quote = "Per [2026-01-01 10:00 PST — nn-leader → claude], this is done.\n\nMore."  # a header inside a line is no entry
    assert run_command("entry-post", google.doc_id, "--to", "agy,codex", "--from", "nn-leader", quote).state == "ok"
    text = run_command("read", google.doc_id).out["text"]
    for recipient, count in (("agy", 1), ("codex", 1), ("nn-leader", 0), ("claude", 0)):
        entries = dated_entries(text, recipient=recipient)
        assert len(entries) == count and all(entry.endswith(quote) for _, entry in entries), (recipient, entries)


def test_four_recipients_are_allowed_when_all_must_act(google, run_command) -> None:
    doc = google.add(google.text(HEADER + "Start.\n"))
    assert run_command("entry-post", google.doc_id, "--to", "a,b,c,d", "--all-must-act", "Hi").state == "ok"
    assert "→ a, b, c, d] Hi" in doc.view()


# edit-replace-all, whose MCP tool is gdocs_overwrite_body_below_rule.


@pytest.fixture(params=["command", "mcp"])
def overwrite(request, google, run_command, run_mcp_tool):
    """Run edit-replace-all as the command or as the MCP tool, and give its result."""

    def run(text: str, revision_id: str, **more) -> dict:
        if request.param == "mcp":
            return run_mcp_tool("gdocs_overwrite_body_below_rule", doc_id_or_url=google.doc_id, text=text, expected_revision_id=revision_id, **more)
        names = {"tab_id": "--tab", "mode": "--mode", "dry_run": "--dry-run"}
        options = [part for key, value in more.items() for part in ([names[key]] if value is True else [names[key], value])]
        return run_command("edit-replace-all", google.doc_id, "--text", text, "--expected-revision-id", revision_id, *options).out

    return run


def test_overwriting_keeps_what_is_above_the_line(google, overwrite) -> None:
    doc = google.add(google.text(HEADER), google.horizontal_line(), google.text("Old text.\n"))
    out = overwrite(f"# Title\n- one\nSee [x]({URL}).", "rev-1")
    assert out.get("output_state") == "ok" and doc.view().startswith(HEADER) and "Old" not in doc.view(), (out, doc.view())
    assert doc.view().split() == [*HEADER.split(), "Title", "one", "See", f"[x]({URL})."]
    assert _bullets(doc) == ["one"] and any(t["kind"] == "line" for t in doc.tokens)
    headings = [e["paragraph"]["paragraphStyle"]["namedStyleType"] for e in doc.tabs[0].content() if "paragraph" in e]
    assert "HEADING_1" in headings


LOW_TAG_HEADER = "Parent: x\nStatus: #not_user_approved\n"  # only its second line has a #tag
LATE_HEADER = "One\nTwo\nThree\nFour\nFive\nOwner: y · #not_user_approved\nNEW"


@pytest.mark.parametrize(
    ("header", "text", "options"),
    [
        (HEADER, "NEW", {}),
        (HEADER, "Status: done\nNEW", {"dry_run": True}),
        (HEADER, "Owner: y\nNEW", {"mode": "edit"}),
        (HEADER, LATE_HEADER, {"tab_id": "t.second"}),
        (SUGGEST_HEADER, "NEW", {"mode": "edit"}),
        (LOW_TAG_HEADER, "NEW", {}),
        (HEADER, "Owner: y\nSome text with a #tag.", {}),
        ("Parent: x\n", "NEW", {}),
        ("#live · #suggest\n", "NEW", {"mode": "edit"}),
        ("#live · #suggest\n", "Parent: x\nNEW", {"mode": "edit"}),
        ("Parent: x\nTitle\n#suggest\n", "Parent: y\nNEW", {"mode": "edit"}),
        ("#nonsuch · #suggest\n", "NEW", {"mode": "edit"}),
        ("#nonsuch · #suggest\n", "#nonsuch\nNEW", {"mode": "edit"}),
        (SUGGEST_HEADER, "Owner: y · #not_user_approved\nNEW", {"mode": "edit"}),
    ],
    ids=[
        "ordinary_text",
        "a_field_that_starts_no_header",
        "a_header_line_without_a_tag",
        "a_header_line_below_five_others",
        "suggest_doc",
        "the_old_tag_is_on_the_second_line",
        "a_tag_in_the_text_below_a_header_line",
        "the_old_header_has_no_tag",
        "the_old_header_is_only_tags",
        "a_new_header_without_the_old_tags",
        "the_old_tag_is_below_a_title",
        "the_old_tag_is_beside_an_unknown_one",
        "only_the_unknown_tag_stays",
        "another_tag_in_place_of_suggest",
    ],
)
def test_overwriting_a_header_without_a_line_below_it_is_refused(google, overwrite, header, text, options) -> None:
    old = google.text(f"{header}Old text.\n")
    if "tab_id" in options:
        doc = google.add(google.text("First.\n"))
        google.add_tab(doc, old)
    else:
        doc = google.add(old)
    before = doc.snapshot()
    out = overwrite(text, "rev-1", **options)
    assert out.get("output_state") == "refused" and doc.snapshot() == before and google.writes_received == 0, out
    reasons = "\n".join(out["reasons"])
    assert "horizontal line" in reasons and "doc_change_list_apply" in reasons, out
    assert re.search(r"\bstart\w*\b[^.]*\bheader lines\b", reasons), out  # the other way to go on: a new text that starts with them


@pytest.mark.parametrize(
    ("header", "text"),
    [
        (HEADER, "Owner: y · #not_user_approved\nNEW"),
        (HEADER, LATE_HEADER.removeprefix("One\n")),
        (HEADER, f"{LOW_TAG_HEADER}NEW"),
        ("Parent: x\n", "Parent: y\nNEW"),
        (HEADER, "#not_user_approved\nNEW"),
        ("Words. ", "NEW"),
    ],
    ids=["a_new_header", "a_new_header_below_four_lines", "the_new_tag_is_on_the_second_line", "neither_has_a_tag", "only_tags", "no_old_header"],
)
def test_overwriting_a_whole_tab_needs_a_new_header_only_for_an_old_one(google, overwrite, header, text) -> None:
    doc = google.add(google.text(f"{header}Old text.\n"))
    out = overwrite(text, "rev-1")
    assert out.get("output_state") == "ok" and doc.view() == f"{text}\n", (out, doc.view())


def test_overwriting_from_a_file_needs_the_new_header_too(google, run_command, tmp_path) -> None:
    doc = google.add(google.text(HEADER + "Old text.\n"))
    page = tmp_path / "page.md"
    for text, state in (("NEW\n", "refused"), ("# Title\nOwner: y · #not_user_approved\nNEW\n", "ok")):
        page.write_text(text)
        result = run_command("edit-replace-all", google.doc_id, "--from-md", str(page), "--expected-revision-id", "rev-1")
        assert result.state == state and ("Old" in doc.view()) == (state == "refused"), result
    assert doc.view() == "Title\nOwner: y · #not_user_approved\nNEW\n"


def test_overwriting_needs_the_live_version_and_no_other_editor(google, overwrite) -> None:
    doc = google.add(google.text(HEADER), google.horizontal_line(), google.text("Old text.\n"))
    doc.revision = 5
    before = doc.snapshot()
    out = overwrite("NEW", "rev-4")
    assert out.get("output_state") == "conflict", out
    (account,) = doc.editors
    for editors in ([account, "user@example.com"], ["user@example.com", account]):  # oldest edit first
        doc.editors = editors
        out = overwrite("NEW", "rev-5")
        assert out.get("output_state") == "refused" and doc.snapshot() == before, out


def test_overwriting_needs_the_version_that_was_read(google, run_command, run_mcp_tool) -> None:
    doc = google.add(google.text(HEADER + "Old text.\n"))
    before = doc.snapshot()
    with pytest.raises(SystemExit) as wrong_usage:
        run_command("edit-replace-all", google.doc_id, "--text", "NEW")
    assert wrong_usage.value.code == 2
    for version in ({}, {"expected_revision_id": " "}):
        assert "raised" in run_mcp_tool("gdocs_overwrite_body_below_rule", doc_id_or_url=google.doc_id, text="NEW", **version), version
    assert doc.snapshot() == before and google.writes_received == 0


def test_overwriting_takes_a_tab_a_mode_and_a_dry_run(google, overwrite) -> None:
    doc = google.add(google.text(SUGGEST_HEADER + "First.\n"))
    google.add_tab(doc, google.text("Old text.\n"))
    before = doc.snapshot()
    assert overwrite("NEW", "rev-1", tab_id="t.second").get("output_state") == "refused"
    out = overwrite("NEW", "rev-1", tab_id="t.second", mode="edit", dry_run=True)
    assert (out.get("output_state"), out["dry_run"]) == ("ok", True) and doc.snapshot() == before, out
    out = overwrite("NEW", "rev-1", tab_id="t.second", mode="edit")
    assert out.get("output_state") == "ok" and "NEW" in doc.text(1) and "Old" not in doc.text(1), out
    assert doc.text(0) == SUGGEST_HEADER + "First.\n"


@pytest.mark.parametrize("tab", ["t.second", "Second"], ids=["by_id", "by_title"])
def test_overwriting_a_tab_that_was_deleted_since_the_read_is_a_conflict(google, overwrite, tab) -> None:
    doc = google.add(google.text(HEADER + "First.\n"))
    google.add_tab(doc, google.text("Old text.\n"))
    read = doc.revision_id
    del doc.tabs[1]
    doc.revision += 1
    _assert_overwriting_writes_nothing(google, overwrite, doc, tab, read, "conflict")


def test_overwriting_a_tab_that_was_renamed_since_the_read_is_a_conflict(google, overwrite) -> None:
    doc = google.add(google.text(HEADER + "First.\n"))
    google.add_tab(doc, google.text("Old text.\n"))
    read = doc.revision_id
    doc.tabs[1].title = "Renamed"
    doc.revision += 1
    _assert_overwriting_writes_nothing(google, overwrite, doc, "Second", read, "conflict")


@pytest.mark.parametrize("tab", ["t.missing", "Missing"], ids=["by_id", "by_title"])
def test_overwriting_a_tab_that_never_was_there_is_a_conflict_only_with_an_older_version(google, overwrite, tab) -> None:
    doc = google.add(google.text(HEADER + "First.\n"))
    read = doc.revision_id
    _assert_overwriting_writes_nothing(google, overwrite, doc, tab, read, "not_found")
    doc.someone_inserts("First", "Their words. ")
    _assert_overwriting_writes_nothing(google, overwrite, doc, tab, read, "conflict")


def _assert_overwriting_writes_nothing(google, overwrite, doc, tab: str, revision_id: str, state: str) -> None:
    before = doc.snapshot()
    out = overwrite("NEW", revision_id, tab_id=tab)
    assert out.get("output_state") == state and out["reasons"], out
    assert google.writes_received == 0 and doc.snapshot() == before


OLD_ARGUMENTS = {"text": "NEW", "expected_revision_id": "rev-1", "tab_id": "t.0", "mode": "edit", "dry_run": True}


@pytest.mark.parametrize(
    "arguments",
    [{}, *({name: value} for name, value in OLD_ARGUMENTS.items()), {"text": "NEW", "expected_revision_id": "rev-1"}, OLD_ARGUMENTS],
    ids=["only_the_doc", *OLD_ARGUMENTS, "the_usual_ones", "all"],
)
def test_the_old_name_of_the_overwriting_tool_only_names_the_new_ones(google, run_mcp_tool, arguments) -> None:
    doc = google.add(google.text(HEADER + "Old text.\n"))
    before = doc.snapshot()
    out = run_mcp_tool("gdocs_replace_all", doc_id_or_url=google.doc_id, **arguments)
    assert out.get("output_state") == "refused", out
    assert all(name in "\n".join(out["reasons"]) for name in ("gdocs_overwrite_body_below_rule", "gdocs_edit_replace")), out
    assert google.requests_received == 0 and doc.snapshot() == before


# doc_change_list_apply.


def test_a_doc_change_list_finds_everything_in_one_read_whatever_the_order(google, run_mcp_tool) -> None:
    changes = [
        {"op": "replace", "find": "one", "text": "a much longer one"},
        {"op": "replace", "find": "two", "text": ""},
        {"op": "insert_after", "find": "three", "text": " one"},
        {"op": "append", "text": "\nfirst"},
        {"op": "append", "text": "\nsecond"},
    ]
    results = []
    for order in ([0, 1, 2, 3, 4], [3, 2, 1, 0, 4]):
        google.writes_received = 0
        doc = google.add(google.text(HEADER + "one two three four\n"))
        out = _apply(run_mcp_tool, google, *[changes[i] for i in order])
        assert out["output_state"] == "applied" and google.writes_received == 1, out
        results.append(doc.view())
    assert results == [HEADER + "a much longer one  three one four\nfirst\nsecond\n"] * 2


def test_a_refused_change_does_not_stop_the_others(google, run_command, tmp_path) -> None:
    doc = google.add(google.text(HEADER + "one two three four five "), google.text("six", inserted_by="suggest.a"), google.text("\n"))
    doc.add_thread("suggestion", "suggest.a", "The user")
    bad = [
        ({"op": "replace", "find": "absent", "text": "x"}, "not_found"),
        ({"op": "replace", "find": "two three", "text": "x"}, "overlaps_other_change"),
        ({"op": "replace", "find": "one"}, "invalid"),
        ({"op": "sing"}, "invalid"),
    ]
    changes = [{"op": "replace", "find": "two", "text": "2"}, *(change for change, _ in bad), {"op": "replace", "find": "five", "text": "5"}]
    path = tmp_path / "changes.json"
    path.write_text(json.dumps(changes))
    result = run_command("doc_change_list_apply", google.doc_id, "--changes", str(path))
    assert (result.state, result.exit_code) == ("partly_applied", 1), result
    statuses = [c["status"] for c in result.out["changes"]]
    assert statuses[2] == "overlaps_other_change" or statuses[0] == "overlaps_other_change", result
    assert [statuses[1], *statuses[3:]] == ["not_found", "invalid", "invalid", "applied"], result
    assert [(c["index"], c["op"]) for c in result.out["changes"]][:4] == [(i, "replace") for i in range(4)]
    assert "four 5 six" in doc.view()


@pytest.mark.parametrize(("elsewhere", "view"), [("one", "ONE TWO four five"), ("five", "one TWO four FIVE")], ids=["above", "below"])
def test_a_change_that_overlaps_one_before_the_last_is_refused(google, run_mcp_tool, elsewhere, view) -> None:
    doc = google.add(google.text(HEADER + "one two three four five\n"))
    changes = [("two three", "TWO"), (elsewhere, elsewhere.upper()), ("three four", "FOUR")]
    out = _apply(run_mcp_tool, google, *({"op": "replace", "find": find, "text": text} for find, text in changes))
    assert [c["status"] for c in out["changes"]] == ["applied", "applied", "overlaps_other_change"] and out["output_state"] == "partly_applied", out
    assert doc.view() == f"{HEADER}{view}\n"


AFTER_ONE = {"op": "insert_after", "find": "one"}
BEFORE_TWO = {"op": "insert_before", "find": " two"}


@pytest.mark.parametrize(
    ("first", "second"), [(AFTER_ONE, AFTER_ONE), (AFTER_ONE, BEFORE_TWO), (BEFORE_TWO, AFTER_ONE)], ids=["same_op", "before_last", "before_first"]
)
def test_of_two_inserts_at_the_same_place_only_the_first_in_the_list_lands(google, run_mcp_tool, first, second) -> None:
    doc = google.add(google.text(HEADER + "one two\n"))
    out = _apply(run_mcp_tool, google, first | {"text": " FIRST"}, second | {"text": " SECOND"})
    assert (out["output_state"], [c["status"] for c in out["changes"]]) == ("partly_applied", ["applied", "overlaps_other_change"]), out
    assert doc.view() == HEADER + "one FIRST two\n"


@pytest.mark.parametrize(
    ("header", "replace_first", "inserts"),
    [
        (HEADER, True, ["before"]),
        (HEADER, False, ["before", "after"]),
        (SUGGEST_HEADER, True, ["before", "after"]),
        (SUGGEST_HEADER, False, ["after"]),
    ],
    ids=["edit_doc_before", "edit_doc_both_and_replace_last", "suggest_doc_both", "suggest_doc_after_and_replace_last"],
)
def test_an_insert_where_a_replaced_text_begins_or_ends_lands_beside_the_new_text(google, run_mcp_tool, header, replace_first, inserts) -> None:
    doc = google.add(google.text(header + "Some one two.\n"))
    replace = {"op": "replace", "find": "one", "text": "NEW"}
    others = [{"op": f"insert_{place}", "find": "one", "text": f"({place})"} for place in inserts]
    out = _apply(run_mcp_tool, google, *([replace, *others] if replace_first else [*others, replace]))
    assert out["output_state"] == "applied" and {c["status"] for c in out["changes"]} == {"applied"}, out
    expected = "".join(("(before)" if "before" in inserts else "", "NEW", "(after)" if "after" in inserts else ""))
    assert doc.view() == f"{header}Some {expected} two.\n", doc.view()
    if header == SUGGEST_HEADER:
        assert doc.view(accepted=False) == header + "Some one two.\n"


def test_a_list_with_nothing_written_is_refused_and_an_empty_one_is_an_error(google, run_command, tmp_path) -> None:
    doc = google.add(google.text(HEADER + "one\n"))
    before = doc.snapshot()
    path = tmp_path / "changes.json"
    path.write_text(json.dumps([{"op": "replace", "find": "absent", "text": "x"}]))
    for options in ([], ["--dry-run"]):
        result = run_command("doc_change_list_apply", google.doc_id, "--changes", str(path), *options)
        assert (result.state, result.exit_code, result.out["changed"]) == ("refused", 1, False), result
    for wrong in ("[]", "[not JSON", '{"op": "append", "text": "x"}'):
        path.write_text(wrong)
        result = run_command("doc_change_list_apply", google.doc_id, "--changes", str(path))
        assert (result.state, result.exit_code) == ("error", 2) and doc.snapshot() == before, result
    path.write_text('[{"op": "append", "text": "x"}]')
    result = run_command("doc_change_list_apply", "--changes", str(path))  # no doc, neither for the list nor for the change
    assert (result.state, result.exit_code) == ("error", 2) and doc.snapshot() == before, result


@pytest.mark.parametrize(("others", "state"), [(1, "applied"), (2, "conflict")])
def test_a_doc_change_list_plans_once_more_when_the_doc_changes(google, run_mcp_tool, others, state) -> None:
    doc = google.add(google.text(HEADER + "First.\nA beta.\n"))
    google.before_write = lambda: doc.someone_inserts("First", "More. ") if google.writes_received <= others else None
    out = _apply(run_mcp_tool, google, {"op": "replace", "find": "beta", "text": "NEW"})
    assert out["output_state"] == state and ("NEW" in doc.view()) == (state == "applied"), out
    assert doc.view().count("More. ") == others


@pytest.mark.parametrize("in_mcp", [True, False], ids=["mcp", "command"])
def test_each_doc_in_the_result_is_named_by_its_bare_id(google, run_command, run_mcp_tool, tmp_path, monkeypatch, in_mcp) -> None:
    """Whether its changes name it by a link, an ID or its title. A title that no doc or several docs have fails only the changes that name it."""
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    ids = [google.doc_id, *(f"{name}Doc_0123456789_abcdefghijklmnopqrs" for name in ("Second", "TwinOne", "TwinTwo", "Missing"))]
    titles = ["NN Test — first", "NN Test — second", "NN Test — twin", "NN Test — twin"]
    first, second, *twins = docs = [
        google.add(google.text(HEADER + "A beta, a gamma.\n"), doc_id=doc_id, title=title) for doc_id, title in zip(ids, titles, strict=False)
    ]
    for doc in docs:
        doc.drive = {"parents": [google.nn_folder_id]}
    before = [twin.snapshot() for twin in twins]
    link = f"https://docs.google.com/document/d/{ids[0]}/edit"
    named = [(link, "beta"), (titles[1], "beta"), (ids[1], "gamma"), (ids[4], "beta"), ("NN Test — none", "beta"), (titles[2], "beta")]
    changes = [{"op": "replace", "doc": doc, "find": find, "text": "NEW"} for doc, find in named]
    if in_mcp:
        out = run_mcp_tool("gdocs_doc_change_list_apply", changes=changes)
    else:
        (tmp_path / "changes.json").write_text(json.dumps(changes))
        out = run_command("doc_change_list_apply", "--changes", str(tmp_path / "changes.json")).out
    entries = [(entry["document_id"], entry["output_state"], entry.get("resolved_from_title")) for entry in out["docs"]]
    assert entries[:3] == [(ids[0], "applied", None), (ids[1], "applied", titles[1]), (ids[4], "not_found", None)], out
    assert [entry[:2] for entry in entries[3:]] == [(None, "not_found"), (None, "error")] and out["output_state"] == "error", out
    none, several = ("\n".join(entry["reasons"]) for entry in out["docs"][3:])
    assert "NN Test — none" in none and all(words in several for words in (titles[2], ids[2], ids[3])), out
    assert first.view() == HEADER + "A NEW, a gamma.\n" and second.view() == HEADER + "A NEW, a NEW.\n", out
    assert [twin.snapshot() for twin in twins] == before and google.writes_received == 2  # one for each doc, however its changes name it


def test_one_docs_failure_does_not_stop_the_others(google, run_mcp_tool) -> None:
    first = google.add(google.text(HEADER + "A beta.\n"))
    second = google.add(google.text(HEADER + "B beta.\n"), doc_id="SecondDoc_abcdefghijklmnopqrstuvwxyz")
    change = {"op": "replace", "find": "beta", "text": "NEW"}
    link = f"https://docs.google.com/document/d/{google.doc_id}/edit"
    missing = {**change, "doc": "MissingDoc_abcdefghijklmnopqrstuvwxyz"}
    others = [missing, {**change, "doc": second.doc_id}, {**change, "doc": link, "find": "A"}]
    out = _apply(run_mcp_tool, google, change, *others)
    assert "NEW NEW." in first.view() and "B NEW." in second.view(), out
    assert len(out["docs"]) == 3 and [d["output_state"] for d in out["docs"]].count("applied") == 2, out
    assert sorted(d["output_state"] for d in out["docs"]) == ["applied", "applied", "not_found"], out
    assert {d["document_id"]: [c["index"] for c in d["changes"]] for d in out["docs"] if d["output_state"] == "applied"} == {
        google.doc_id: [0, 3],
        second.doc_id: [2],
    }, out
    assert out["output_state"] == "partly_applied", out
    assert "cold_read" not in out and all("cold_read" in d for d in out["docs"] if d["output_state"] == "applied"), out
    out = _apply(run_mcp_tool, google, {**change, "find": "absent"}, missing)
    assert out["output_state"] == "refused", out


@pytest.mark.parametrize(
    ("what", "states", "changed", "whole", "whole_changed"),
    [
        ("no_answer", ["error", "refused"], [None, False], "error", None),
        ("nothing_to_write", ["applied", "refused"], [False, False], "partly_applied", False),
        ("conflict", ["conflict", "applied"], [False, True], "partly_applied", True),
    ],
)
def test_the_whole_result_for_two_docs(google, run_mcp_tool, what, states, changed, whole, whole_changed) -> None:
    first = google.add(google.text(HEADER), google.table(["Key", "Value"], ["one", "beta"]), google.text("End.\n"))
    second = google.add(google.text(HEADER + "B gamma.\n"), doc_id="SecondDoc_abcdefghijklmnopqrstuvwxyz")
    text = "beta" if what == "nothing_to_write" else "NEW"
    changes = [{"op": "table_cell_set", "row_key": "one", "column": "Value", "text": text}]
    changes.append({"op": "replace", "doc": second.doc_id, "find": "gamma" if what == "conflict" else "absent", "text": "NEW"})
    if what == "no_answer":
        google.write_failure = httpx.ReadTimeout
    if what == "conflict":
        google.before_write = lambda: setattr(first, "revision", first.revision + 1)
    out = _apply(run_mcp_tool, google, *changes)
    assert [d["output_state"] for d in out["docs"]] == states, out
    assert [d.get("changed", False) for d in out["docs"]] == changed and (out["output_state"], out["changed"]) == (whole, whole_changed), out


@pytest.mark.parametrize(("occurrence", "status"), [(0, "invalid"), (3, "not_found")])
def test_an_occurrence_that_is_not_there_refuses_only_its_change(google, run_mcp_tool, occurrence, status) -> None:
    doc = google.add(google.text(HEADER + "beta beta gamma\n"))
    changes = [{"op": "replace", "find": "beta", "text": "NEW", "occurrence": occurrence}, {"op": "replace", "find": "gamma", "text": "G"}]
    out = _apply(run_mcp_tool, google, *changes)
    assert [c["status"] for c in out["changes"]] == [status, "applied"] and doc.view() == HEADER + "beta beta G\n", out
    assert out["changes"][1]["paragraph"].startswith("beta beta G") and out["revision_id"] == doc.revision_id, out


def test_an_error_of_one_doc_makes_the_whole_result_an_error(google, run_command, tmp_path) -> None:
    first = google.add(google.text(HEADER + "A beta.\n"))
    second = google.add(google.text(HEADER + "B beta.\n"), doc_id="SecondDoc_abcdefghijklmnopqrstuvwxyz")
    before = second.snapshot()
    change = {"op": "replace", "find": "beta", "text": "NEW"}
    path = tmp_path / "changes.json"
    path.write_text(json.dumps([change, {**change, "doc": second.doc_id}]))
    google.after_write = lambda: setattr(google, "write_failure", 403)  # after the first doc's write
    result = run_command("doc_change_list_apply", google.doc_id, "--changes", str(path))
    assert (result.state, result.exit_code, result.out["changed"]) == ("error", 2, True), result
    assert [d["output_state"] for d in result.out["docs"]] == ["applied", "error"], result
    assert "A NEW." in first.view() and second.snapshot() == before


def test_a_link_can_be_put_directly_after_another(google, run_command) -> None:
    doc = google.add(google.text(HEADER + "A "), google.text("beta", link=URL), google.text(" b.\n"))
    assert run_command("edit-insert", google.doc_id, "--after", "beta", "--text", f"[new]({URL}new)").state == "ok"
    assert doc.view() == f"{HEADER}A [beta]({URL})[new]({URL}new) b.\n"


def test_changes_side_by_side_in_one_paragraph_all_land(google, run_mcp_tool) -> None:
    doc = google.add(google.text(HEADER + "one two three\n"))
    changes = [
        {"op": "replace", "find": " three", "text": " 3"},
        {"op": "replace", "find": "one", "text": "a longer one"},
        {"op": "replace", "find": " two", "text": ""},
    ]
    out = _apply(run_mcp_tool, google, *changes)
    assert out["output_state"] == "applied" and doc.view() == HEADER + "a longer one 3\n", (out, doc.view())


def test_a_dry_run_of_a_partly_refused_list_foretells_the_real_run(google, run_command, tmp_path) -> None:
    doc = google.add(google.text(HEADER + "Some beta.\n"))
    before = doc.snapshot()
    path = tmp_path / "changes.json"
    path.write_text(json.dumps([{"op": "replace", "find": "beta", "text": "NEW"}, {"op": "replace", "find": "absent", "text": "x"}]))
    argv = ["doc_change_list_apply", google.doc_id, "--changes", str(path)]
    dry = run_command(*argv, "--dry-run")
    assert doc.snapshot() == before and [c["status"] for c in dry.out["changes"]] == ["would_apply", "not_found"], dry
    real = run_command(*argv)
    assert [c["status"] for c in real.out["changes"]] == ["applied", "not_found"] and "NEW" in doc.view(), real
    assert (dry.state, dry.exit_code) == (real.state, real.exit_code) == ("partly_applied", 1), (dry, real)
    assert [dry.out[f] for f in ("changed", "write_mode")] == [real.out[f] for f in ("changed", "write_mode")], (dry, real)


@pytest.mark.parametrize("failure", [503, httpx.ReadTimeout], ids=["503", "timeout"])
def test_the_result_for_two_docs_says_which_write_may_have_landed(google, run_command, tmp_path, failure) -> None:
    google.add(google.text(HEADER + "A beta.\n"))
    second = google.add(google.text(HEADER + "B beta.\n"), doc_id="SecondDoc_abcdefghijklmnopqrstuvwxyz")
    change = {"op": "replace", "find": "beta", "text": "NEW"}
    path = tmp_path / "changes.json"
    path.write_text(json.dumps([change, {**change, "doc": second.doc_id}]))
    google.after_write = lambda: setattr(google, "write_failure", failure)  # after the first doc's write
    result = run_command("doc_change_list_apply", google.doc_id, "--changes", str(path))
    applied, unclear = result.out["docs"]
    assert (result.state, applied["output_state"], applied["changed"], unclear["output_state"]) == ("error", "applied", True, "error"), result
    assert (unclear["document_id"], unclear["changed"], result.out["changed"]) == (second.doc_id, None, True), result
    assert (failure.__name__ if failure != 503 else "503") in result.reasons, result
    assert re.search(r"\b(may|might|could) have\b", json.dumps(unclear)) and re.search(r"\bread\b", json.dumps(unclear), re.IGNORECASE), result
    assert second.doc_id in result.reasons, result
