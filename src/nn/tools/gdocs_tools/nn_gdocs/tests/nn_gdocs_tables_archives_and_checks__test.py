"""tools__contract, sections 4, 7 and 8: table changes in a doc_change_list, and the commands that look things up."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

HEADER = "Owner: x · #edit\n"
SUGGEST_HEADER = "Owner: x · #suggest\n"


def _apply(run_mcp_tool, google, *changes):
    return run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=list(changes))


def _rows(doc, accepted: bool = True) -> list[list[str]]:
    """The words in each cell of the first tab's tables."""
    rows, dropped = [], "deleted_by" if accepted else "inserted_by"
    for token in doc.tokens:
        if token.get(dropped) and token["kind"] in ("row", "cell"):
            continue
        if token["kind"] == "row":
            rows.append([])
        elif token["kind"] == "cell":
            rows[-1].append("")
        elif token["kind"] == "table_end":
            break
        elif rows and token["kind"] == "char" and not token[dropped]:
            rows[-1][-1] += token["unit"]
    return [[cell.removesuffix("\n") for cell in row] for row in rows]


@pytest.fixture
def table_doc(google):
    return google.add(google.text(HEADER), google.table(["Name", "State"], ["one", "old"], ["two", ""], ["same", "a"], ["same", "b"]), google.text("End.\n"))


# Table changes in a doc_change_list (section 4).


@pytest.mark.parametrize(("find", "position"), [("Name", 1), ("two", 3)])
def test_a_row_is_added_below_the_row_that_holds_the_text(google, run_mcp_tool, table_doc, find, position) -> None:
    out = _apply(run_mcp_tool, google, {"op": "table_row_insert", "find": find, "cells": ["new", "- fresh"]})
    assert out["output_state"] == "applied", out
    rows = _rows(table_doc)
    assert rows.pop(position) == ["new", "- fresh"]
    assert rows == [["Name", "State"], ["one", "old"], ["two", ""], ["same", "a"], ["same", "b"]]


@pytest.mark.parametrize(("row", "old"), [("one", "old"), ("two", "")])
def test_a_cell_is_set_by_its_rows_first_cell_and_its_columns_heading(google, run_mcp_tool, table_doc, row, old) -> None:
    out = _apply(run_mcp_tool, google, {"op": "table_cell_set", "row_key": row, "column": "sTATE", "text": "new", "expect": old})
    assert out["output_state"] == "applied", out
    assert dict(_rows(table_doc)[1:3]) == {"one": "old", "two": ""} | {row: "new"}


@pytest.mark.parametrize(
    ("change", "status"),
    [
        ({"op": "table_row_insert", "find": "one", "cells": ["only one"]}, "invalid"),
        ({"op": "table_row_insert", "find": "absent", "cells": ["a", "b"]}, "not_found"),
        ({"op": "table_cell_set", "row_key": "absent", "column": "State", "text": "x"}, "not_found"),
        ({"op": "table_cell_set", "row_key": "one", "column": "Absent", "text": "x"}, "not_found"),
        ({"op": "table_cell_set", "row_key": "same", "column": "State", "text": "x"}, "ambiguous"),
        ({"op": "table_cell_set", "row_key": "one", "column": "State", "text": "x", "expect": "other"}, "expect_mismatch"),
    ],
    ids=["cells_missing", "no_row", "no_key", "no_column", "two_rows", "expect"],
)
def test_a_table_change_that_has_no_safe_place_is_refused(google, run_mcp_tool, table_doc, change, status) -> None:
    before = table_doc.snapshot()
    out = _apply(run_mcp_tool, google, change)
    assert out["output_state"] == "refused" and out["changes"][0]["status"] == status, out
    assert status != "expect_mismatch" or out["changes"][0]["current"] == "old"
    assert table_doc.snapshot() == before


def test_a_table_change_on_a_suggest_doc_is_a_suggestion(google, run_mcp_tool) -> None:
    doc = google.add(google.text(SUGGEST_HEADER), google.table(["Name", "State"], ["one", "old"]), google.text("End.\n"))
    out = _apply(run_mcp_tool, google, {"op": "table_cell_set", "row_key": "one", "column": "State", "text": "new"})
    assert (out["output_state"], out["write_mode"]) == ("applied", "SUGGEST"), out
    assert _rows(doc, accepted=False)[1] == ["one", "old"] and _rows(doc)[1] == ["one", "new"]


def test_a_suggested_row_is_gone_when_it_is_rejected(google, run_mcp_tool) -> None:
    doc = google.add(google.text(SUGGEST_HEADER), google.table(["Name", "State"], ["one", "old"]), google.text("End.\n"))
    out = _apply(run_mcp_tool, google, {"op": "table_row_insert", "find": "one", "cells": ["two", "new"]})
    assert (out["output_state"], out["write_mode"]) == ("applied", "SUGGEST") and _rows(doc)[2] == ["two", "new"], out
    assert len(_rows(doc, accepted=False)) == 2
    for suggestion in [thread["suggestionId"] for thread in doc.suggestions]:
        assert run_mcp_tool("gdocs_reject_suggestion", doc_id_or_url=google.doc_id, suggestion_id=suggestion)["output_state"] == "ok"
    assert _rows(doc) == [["Name", "State"], ["one", "old"]]


@pytest.mark.parametrize("last", ["two", "one"])
def test_a_row_can_be_added_below_the_last_row(google, run_mcp_tool, last) -> None:
    rows = [["Name", "State"], ["one", "old"], ["two", ""]][: 3 if last == "two" else 2]
    doc = google.add(google.text(HEADER), google.table(*rows), google.text("End.\n"))
    out = _apply(run_mcp_tool, google, {"op": "table_row_insert", "find": last, "cells": ["new", "fresh"]})
    assert out["output_state"] == "applied" and _rows(doc) == [*rows, ["new", "fresh"]], out


def test_a_cell_with_a_link_and_several_lines_is_replaced_whole(google, run_mcp_tool) -> None:
    doc = google.add(google.text(HEADER), google.table(["Name", "State"], ["one", "first\nsecond"]), google.text("End.\n"))
    for token in doc.tokens:
        if token.get("unit") == "f":
            token["text_style"] = {"link": {"url": "https://example.com/"}}
    out = _apply(run_mcp_tool, google, {"op": "table_cell_set", "row_key": "one", "column": "State", "text": "new"})
    assert out["output_state"] == "applied" and _rows(doc)[1] == ["one", "new"], out


# Commands that look things up (section 8).


@pytest.fixture
def folder(google, monkeypatch):
    """The NN folder, with a doc in it, one in a folder below it, and a trashed one."""
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    google.folders["Below"] = [google.nn_folder_id]
    for number, (title, parent) in enumerate({"Top doc": google.nn_folder_id, "Deep doc": "Below", "Gone doc": google.nn_folder_id}.items()):
        doc = google.add(google.text(HEADER + f"Text of {title}.\n"), doc_id=f"FolderDoc{number}_abcdefghijklmnopqrstuvwx", title=title)
        doc.drive = {"parents": [parent], "trashed": title == "Gone doc"}
    return google


def test_list_folder_gives_every_file_below_except_trashed_ones(folder, run_command) -> None:
    files = run_command("list-folder").out["files"]
    assert {"Top doc", "Deep doc"} <= {f["name"] for f in files} and "Gone doc" not in {f["name"] for f in files}
    assert all({"id", "name", "folder"} <= f.keys() for f in files)
    assert "Below" in next(f["folder"] for f in files if f["name"] == "Deep doc")


def test_read_takes_an_exact_title_and_never_guesses(folder, run_command, monkeypatch) -> None:
    assert "Text of Deep doc." in run_command("read", "Deep doc").out["text"]
    result = run_command("read", "Deep")
    assert (result.state, result.exit_code) == ("not_found", 1), result
    ids = [doc.doc_id for doc in folder.docs.values() if doc.title != "Gone doc"]
    for doc_id in ids:
        folder.docs[doc_id].title = "Same title"
    result = run_command("read", "Same title")
    assert (result.state, result.exit_code) == ("error", 2) and all(doc_id in result.reasons for doc_id in ids), result
    monkeypatch.delenv("NN_GDOCS_DEFAULT_FOLDER")
    assert run_command("read", "Same title").exit_code != 0


def _add_by_title(google, title: str, doc_id: str = "FolderDoc9_abcdefghijklmnopqrstuvwx") -> None:
    google.add(google.text(HEADER + "Found by title.\n"), doc_id=doc_id, title=title).drive = {"parents": [google.nn_folder_id]}


@pytest.mark.parametrize(
    ("title", "found"),
    [
        ("Plan2026-abcdefghijklmnopq", False),
        ("Plan2026-abcdefghijklmnop", False),
        ("Plan2026-abcdefghijklmno", True),
        ("plan2026-abcdefghijklmnopq", True),
        ("Plan-abcdefghijklmnopqrstuvw", True),
    ],
    ids=["26_characters", "25_characters", "24_characters", "no_capital", "no_digit"],
)
def test_read_takes_what_could_be_an_id_as_an_id_and_the_rest_as_a_title(folder, run_command, run_mcp_tool, title, found) -> None:
    _add_by_title(folder, title)
    result = run_command("read", title)
    assert result.state == ("ok" if found else "not_found"), result
    out = run_mcp_tool("gdocs_read", doc_id_or_url=title)
    assert out["output_state"] == result.state, out
    assert not found or "Found by title." in result.out["text"] and "Found by title." in out["text"]


@pytest.mark.parametrize(
    ("width", "options", "mode", "below", "state", "exit_code"),
    [
        (324.4, [], "PAGELESS", False, "ok", 0),
        (325, [], "PAGELESS", False, "wide_tables_found", 1),
        (325, [], "PAGELESS", True, "wide_tables_found", 1),
        (330, [], "PAGES", False, "ok", 0),
        (330, [], "PAGES", True, "ok", 0),
        (330, ["--max-width", "700"], "PAGELESS", False, "ok", 0),
        (150, ["--max-width", "200"], "PAGELESS", False, "wide_tables_found", 1),
    ],
    ids=["within_a_point", "too_wide", "in_a_tab_under_another", "with_pages", "with_pages_in_a_tab_under_another", "within_max_width", "over_max_width"],
)
def test_check_table_widths_finds_tables_that_are_too_wide(folder, run_command, width, options, mode, below, state, exit_code) -> None:
    doc = folder.docs["FolderDoc1_abcdefghijklmnopqrstuvwx"]
    if below:
        folder.add_tab(doc, folder.text("Text.\n"), parent="t.0")
    tab = doc.tabs[-1]
    tab.document_style = {"documentFormat": {"documentMode": mode}}
    tab.tokens[-1:-1] = folder.text("\n") + folder.table(["a", "b"])
    for token in tab.tokens:
        if token["kind"] == "table":
            token["columns"] = [{"widthType": "FIXED_WIDTH", "width": {"magnitude": width, "unit": "PT"}}] * 2
    result = run_command("check-table-widths", *options)
    assert (result.state, result.exit_code) == (state, exit_code), result
    assert (doc.doc_id in json.dumps(result.out)) == (state != "ok")


@pytest.mark.parametrize(("width", "state"), [(300, "ok"), (330, "wide_tables_found")])
def test_the_widths_of_removed_columns_do_not_count(folder, run_command, width, state) -> None:
    doc = folder.docs["FolderDoc1_abcdefghijklmnopqrstuvwx"]
    doc.tokens[-1:-1] = folder.text("\n") + folder.table(["a", "b"])
    columns = [{"widthType": "FIXED_WIDTH", "width": {"magnitude": width, "unit": "PT"}}] * 3  # the table has two columns now
    next(token for token in doc.tokens if token["kind"] == "table")["columns"] = columns
    assert run_command("check-table-widths").state == state


def _add_table(folder, doc, *widths: float) -> None:
    """Add a table with columns of these widths. Without widths it has two columns as Google makes them, evenly distributed and with no width."""
    table = folder.table(["a"] * (len(widths) or 2))
    if widths:
        table[0]["columns"] = [{"widthType": "FIXED_WIDTH", "width": {"magnitude": width, "unit": "PT"}} for width in widths]
    doc.tokens[-1:-1] = folder.text("\n") + table


@pytest.mark.parametrize(
    ("tables", "state"),
    [([()], "ok"), ([(100, 100), (100, 500)], "ok"), ([(100, 100), (100, 600)], "wide_tables_found"), ([(100, 600), ()], "wide_tables_found")],
    ids=["no_widths", "all_narrow", "second_too_wide", "first_too_wide"],
)
def test_check_table_widths_looks_at_every_table_and_adds_up_its_columns(folder, run_command, tables, state) -> None:
    for widths in tables:
        _add_table(folder, folder.docs["FolderDoc1_abcdefghijklmnopqrstuvwx"], *widths)
    assert run_command("check-table-widths").state == state


@pytest.mark.parametrize(("failure", "state", "exit_code"), [(503, "error", 2), (404, "not_found", 1)])
def test_check_table_widths_stops_at_a_doc_that_can_not_be_read(folder, run_command, failure, state, exit_code) -> None:
    doc_id = "FolderDoc0_abcdefghijklmnopqrstuvwx"  # the first of the two
    folder.doc_failures[doc_id] = failure
    result = run_command("check-table-widths")
    assert (result.state, result.exit_code) == (state, exit_code) and set(folder.docs_read) == {doc_id}, result


def test_check_table_widths_passes_over_files_that_are_not_docs(folder, run_command) -> None:
    sheet = folder.add(folder.text("Cells.\n"), doc_id="FolderSheet_abcdefghijklmnopqrstuvwx", title="A sheet")
    sheet.drive = {"parents": [folder.nn_folder_id], "mimeType": "application/vnd.google-apps.spreadsheet"}
    result = run_command("check-table-widths")
    assert (result.state, result.exit_code) == ("ok", 0), result


def test_check_table_widths_looks_only_in_the_folder_it_is_given(folder, run_command) -> None:
    _add_table(folder, folder.docs["FolderDoc0_abcdefghijklmnopqrstuvwx"], 330, 330)  # in the NN folder itself, not in the one below
    folder.folders["Other_abcdefghijklmnopqrstuvwxyz"] = [folder.nn_folder_id]
    other = folder.add(folder.text("Text.\n"), doc_id="OtherDoc_0123456789-abcdefghijklmn")
    other.drive = {"parents": ["Other_abcdefghijklmnopqrstuvwxyz"]}
    assert run_command("check-table-widths").state == "wide_tables_found"
    assert run_command("check-table-widths", "Other_abcdefghijklmnopqrstuvwxyz").state == "ok"
    _add_table(folder, other, 330, 330)
    assert run_command("check-table-widths", "Other_abcdefghijklmnopqrstuvwxyz").state == "wide_tables_found"
    both = json.dumps(run_command("check-table-widths").out)
    assert "FolderDoc0_" in both and other.doc_id in both and "FolderDoc1_" not in both, both


OLD_TEXT = "Some words that were read before. " * 5
MORE = "And here is another sentence that nobody has read yet. " * 4


@pytest.mark.parametrize(
    ("header", "title", "saved", "state", "exit_code"),
    [
        (HEADER, "Page", True, "current", 0),
        (HEADER, "Page", False, "never", 1),
        (HEADER, "Page__candidate", False, "exempt", 0),
        ("Owner: x · #placeholder\n", "Page", False, "exempt", 0),
        ("Owner: x · #dynamic\n", "Page", False, "exempt", 0),
        ("Owner: x · #self_readable\n", "Page", False, "exempt", 0),
        ("Owner: x · #self-readable\n", "Page", False, "exempt", 0),
        (HEADER, "Page__cold_read", False, "exempt", 0),
        (HEADER, "Page__candidate__AA", False, "never", 1),
        (HEADER + "The #dynamic tag in the text.\n", "Page", False, "never", 1),
    ],
    ids=[
        *("current", "never", "candidate", "placeholder", "dynamic", "self_readable", "self-readable"),
        *("cold_read", "candidate_inside_the_title", "tag_in_the_text"),
    ],
)
def test_check_cold_read_gives_the_docs_state(folder, run_command, header, title, saved, state, exit_code) -> None:
    doc = folder.add(folder.text(header + OLD_TEXT + "\n"), title=title)
    doc.drive = {"parents": [folder.nn_folder_id]}
    _save_cold_read(folder.doc_id if saved else "Another", OLD_TEXT)
    result = run_command("check_cold_read", folder.doc_id)
    assert (result.state, result.exit_code) == (state, exit_code), result


@pytest.mark.parametrize(
    ("above_the_line", "below_it", "state"),
    [("#placeholder", "", "exempt"), ("", "#placeholder", "never")],
    ids=["above_the_horizontal_line", "below_it"],
)
def test_a_tag_under_a_builds_line_counts_only_above_an_early_horizontal_line(folder, run_command, above_the_line, below_it, state) -> None:
    header = folder.text(f"{HEADER}Builds: some_tool\nStatus of the tool: new. {above_the_line}\n")
    folder.add(header, folder.horizontal_line(), folder.text(f"Text. {below_it}\n")).drive = {"parents": [folder.nn_folder_id]}
    _save_cold_read("Another", "")
    assert run_command("check_cold_read", folder.doc_id).state == state


@pytest.mark.parametrize("above", [False, True], ids=["after", "above"])
def test_a_pending_line_beside_the_header_does_not_hide_its_placeholder_tag(folder, run_command, above) -> None:
    header, pending = folder.text("Owner: x · #placeholder\n"), folder.text("Related: a\n", inserted_by="suggest.a")
    doc = folder.add(pending + header if above else header + pending, folder.text("Text.\n"))
    doc.add_thread("suggestion", "suggest.a", "The user")
    doc.drive = {"parents": [folder.nn_folder_id]}
    _save_cold_read("Another", "")
    assert run_command("check_cold_read", folder.doc_id).state == "exempt"


def _save_cold_read(doc_id: str, words: str) -> None:
    records = Path(os.environ["HOME"]) / ".local/state/nn-agents/cold_reads"
    records.mkdir(parents=True, exist_ok=True)
    (records / f"{doc_id}.json").write_text(json.dumps({"read_at": "2026-01-01T00:00:00Z", "text": words}))


def test_check_cold_read_counts_the_words_changed_since(folder, run_command) -> None:
    doc = folder.add(folder.text(HEADER + OLD_TEXT + "\n"), title="Page")
    doc.drive = {"parents": [folder.nn_folder_id]}
    result = run_command("check_cold_read", folder.doc_id)
    assert (result.state, result.exit_code) == ("unknown", 2), result  # no folder of records yet
    _save_cold_read(folder.doc_id, OLD_TEXT)
    doc.someone_inserts("Some words", "Few new words. ")
    assert run_command("check_cold_read", folder.doc_id).state == "current"
    doc.tokens[-1:-1] = folder.text(MORE, inserted_by="suggest.a")
    result = run_command("check_cold_read", folder.doc_id)
    assert (result.state, result.exit_code) == ("changed", 1), result


@pytest.mark.parametrize(
    ("how", "changed", "state"),
    [
        ("added", 31, "changed"),
        ("removed", 31, "changed"),
        ("replaced", 30, "current"),  # a replaced word counts once, not as one removed and one added
        ("replaced", 31, "changed"),
        ("scattered", 30, "current"),
        ("scattered", 31, "changed"),
    ],
)
def test_a_doc_needs_a_new_cold_read_after_more_than_30_changed_words(folder, run_command, how, changed, state) -> None:
    words = [f"w{i}" for i in range(100)]
    now = {
        "added": [*words, *(f"x{i}" for i in range(changed))],
        "removed": words[changed:],
        "replaced": [*(f"x{i}" for i in range(changed)), *words[changed:]],
        "scattered": [f"x{i}" if i % 3 == 0 and i < 3 * changed else word for i, word in enumerate(words)],
    }
    between = "\n" if how == "scattered" else " "  # a line break instead of a space changes no word
    doc = folder.add(folder.text("Owner: a changed header · #edit\nRelated: a new line of the header\n" + between.join(now[how]) + "\n"), title="Page")
    doc.drive = {"parents": [folder.nn_folder_id]}
    _save_cold_read(folder.doc_id, " ".join(words) + "\n")
    assert run_command("check_cold_read", folder.doc_id).state == state


@pytest.mark.parametrize("record", ["not JSON", "[]", '{"text": "a"}', '{"read_at": "x", "text": 5}'])
def test_a_cold_read_record_that_can_not_be_used_is_unknown(folder, run_command, record) -> None:
    folder.add(folder.text(HEADER + "Text.\n")).drive = {"parents": [folder.nn_folder_id]}
    _save_cold_read(folder.doc_id, "Text.\n")
    (Path(os.environ["HOME"]) / f".local/state/nn-agents/cold_reads/{folder.doc_id}.json").write_text(record)
    result = run_command("check_cold_read", folder.doc_id)
    assert (result.state, result.exit_code) == ("unknown", 2), result


def test_without_the_nn_folder_a_doc_that_needs_a_cold_read_is_unknown(google, run_command) -> None:
    google.add(google.text(HEADER + "Text.\n"))
    _save_cold_read("Another", "")
    result = run_command("check_cold_read", google.doc_id)
    assert (result.state, result.exit_code) == ("unknown", 2), result


def test_the_scratchpad_needs_no_cold_read(folder, run_command) -> None:
    folder.add(folder.text(HEADER + "Text.\n")).drive = {"parents": [folder.nn_folder_id]}
    _save_cold_read("Another", "")
    config = Path(os.environ["HOME"]) / ".config/nn-agents/nn-agents.json"
    config.parent.mkdir(parents=True)
    for scratchpad, state in (("AnotherDoc", "never"), (folder.doc_id, "exempt")):
        config.write_text(json.dumps({"scratchpad_id": scratchpad}))
        assert run_command("check_cold_read", folder.doc_id).state == state


def test_check_cold_read_takes_a_suggested_deletion_as_accepted(folder, run_command) -> None:
    doc = folder.add(folder.text(HEADER + "Kept. "), folder.text(MORE, deleted_by="suggest.a"), folder.text("\n"), title="Page")
    doc.drive = {"parents": [folder.nn_folder_id]}
    _save_cold_read(folder.doc_id, "Kept.\n")
    assert run_command("check_cold_read", folder.doc_id).state == "current"
    _save_cold_read(folder.doc_id, "Kept. " + MORE + "\n")
    assert run_command("check_cold_read", folder.doc_id).state == "changed"


@pytest.mark.parametrize("parent", [None, "t.0"], ids=["top_tab", "tab_under_another"])
def test_check_cold_read_counts_the_words_of_every_tab(folder, run_command, parent) -> None:
    first = OLD_TEXT * 2  # each tab has more than 30 words
    doc = folder.add(folder.text(HEADER + first + "\n"), title="Page")
    doc.drive = {"parents": [folder.nn_folder_id]}
    _save_cold_read(folder.doc_id, first)
    folder.add_tab(doc, folder.text(MORE + "\n"), parent=parent)
    assert run_command("check_cold_read", folder.doc_id).state == "changed"
    _save_cold_read(folder.doc_id, f"{first}\n{MORE}")
    assert run_command("check_cold_read", folder.doc_id).state == "current"


# The cold_read line of read and the commands that change text (section 8, first paragraph).

COLD_READ_COMMANDS = {
    "read": [],
    "edit-replace": ["--find", "beta", "--replace", "NEW"],
    "edit-insert": ["--after", "beta", "--text", "NEW"],
    "edit-append": ["--text", "NEW"],
    "suggest-replace": ["--find", "beta", "--replace", "NEW"],
    "suggest-insert": ["--after", "beta", "--text", "NEW"],
}
COLD_READ_TOOLS = {
    "gdocs_read": {},
    "gdocs_edit_replace": {"find": "beta", "replace": "NEW"},
    "gdocs_suggest_replace": {"find": "beta", "replace": "NEW"},
    "gdocs_doc_change_list_apply": {"changes": [{"op": "replace", "find": "beta", "text": "NEW"}]},
}


@pytest.fixture
def cold_read_line(google, run_command, run_mcp_tool):
    """Run a command or MCP tool on the doc, and give its cold_read line."""

    def run(name: str = "read") -> str | None:
        if name in COLD_READ_COMMANDS:
            out = run_command(name, google.doc_id, *COLD_READ_COMMANDS[name]).out
        else:
            out = run_mcp_tool(name, doc_id_or_url=google.doc_id, **COLD_READ_TOOLS[name])
        assert out.get("output_state") in ("ok", "applied"), out
        return out.get("cold_read")

    return run


@pytest.mark.parametrize("name", [*COLD_READ_COMMANDS, *COLD_READ_TOOLS])
def test_every_result_says_that_a_cold_read_is_due(google, cold_read_line, name) -> None:
    google.add(google.text(HEADER + "Some beta.\n"))
    _save_cold_read("Another", "")
    line = cold_read_line(name)
    assert isinstance(line, str) and line, line


@pytest.mark.parametrize(
    ("header", "saved", "due"),
    [
        (HEADER, None, True),
        (HEADER, "Quite other words. " * 20, True),
        (HEADER, "Some beta.\n", False),
        ("Owner: x · #edit · #dynamic\n", None, False),
        ("", None, False),
    ],
    ids=["never", "changed", "current", "exempt", "no_header"],
)
def test_a_read_says_when_a_cold_read_is_due(google, cold_read_line, header, saved, due) -> None:
    google.add(google.text(header + "Some beta.\n"))
    _save_cold_read(google.doc_id if saved else "Another", saved or "")
    line = cold_read_line()
    assert isinstance(line, str) and line if due else line is None, line


BUILDS = "Builds: some_tool\n"


@pytest.mark.parametrize(
    ("above", "has_line", "below", "saved", "state", "due"),
    [
        (f"{HEADER}{BUILDS}{MORE}\n", True, OLD_TEXT, OLD_TEXT, "current", False),
        (f"{HEADER}{BUILDS}A line.\n", True, OLD_TEXT + MORE, OLD_TEXT, "changed", True),
        (f"{HEADER}{BUILDS}{MORE}\n", False, OLD_TEXT, BUILDS + OLD_TEXT, "changed", True),
        (f"A title\n{MORE}\n", True, OLD_TEXT, "A title\n" + OLD_TEXT, "changed", False),
    ],
    ids=["changed_above_the_line", "changed_below_it", "no_horizontal_line", "no_header_line"],
)
def test_all_above_an_early_horizontal_line_is_header(folder, run_command, cold_read_line, above, has_line, below, saved, state, due) -> None:
    doc = folder.add(folder.text(above), folder.horizontal_line() if has_line else [], folder.text(below + "\n"))
    doc.drive = {"parents": [folder.nn_folder_id]}
    _save_cold_read(folder.doc_id, saved)
    assert run_command("check_cold_read", folder.doc_id).state == state
    assert bool(cold_read_line()) is due  # a doc without a header line never gets the line


@pytest.mark.parametrize(
    ("record", "name"),
    [(None, "read"), ("not JSON", "edit-replace"), ("not JSON", "gdocs_doc_change_list_apply")],
    ids=["no_folder_of_records", "unusable_record", "unusable_record_and_a_change_list"],
)
def test_a_cold_read_that_can_not_be_checked_fails_no_command(google, cold_read_line, record, name) -> None:
    google.add(google.text(HEADER + "Some beta.\n"))
    if record:
        _save_cold_read(google.doc_id, "")
        (Path(os.environ["HOME"]) / f".local/state/nn-agents/cold_reads/{google.doc_id}.json").write_text(record)
    assert cold_read_line(name) is None


# auth status (section 8).


@pytest.mark.parametrize(("works", "state", "exit_code"), [(True, "ok", 0), (False, "unhealthy", 1)])
def test_auth_status_tests_the_sign_in_with_google_only(google, run_command, monkeypatch, works, state, exit_code) -> None:
    (token_file,) = Path(os.environ["NN_GDOCS_CONFIG_DIR"], "tokens").iterdir()
    token_file.write_text(json.dumps(json.loads(token_file.read_text()) | {"token_uri": "https://example.com/token"}))
    answer = {"access_token": "made-up-new", "expires_in": 3600, "token_type": "Bearer"} if works else {"error": "invalid_grant"}
    asked = []

    def send(url, method="GET", body=None, headers=None, **_more):
        asked.append(url)
        return SimpleNamespace(status=200 if works else 400, headers={}, data=json.dumps(answer).encode())

    monkeypatch.setattr("nn_gdocs.agent_oauth_tokens.Request", lambda: send)
    monkeypatch.setattr("nn_gdocs.nn_gdocs__cli.refresh_token_expires_in", lambda _account: None)
    result = run_command("auth", "status")
    assert (result.state, result.exit_code) == (state, exit_code), result
    # The refresh goes to Google, whatever address the token file names. The later check of when the sign-in expires is replaced here.
    assert asked and all(httpx.URL(url).host.endswith(".googleapis.com") for url in asked), asked
    assert "made-up-" not in json.dumps(result.out) + result.stderr


def test_auth_status_tests_every_account_or_only_the_one_that_is_named(google, run_command, monkeypatch) -> None:
    (first,) = Path(os.environ["NN_GDOCS_CONFIG_DIR"], "tokens").iterdir()
    made_up = json.loads(first.read_text())
    for name in ("codex", "agy"):
        first.with_name(f"{name}.json").write_text(json.dumps(made_up | {"refresh_token": f"made-up-{name}"}))

    def send(url, method="GET", body=None, headers=None, **_more):
        is_bad = "made-up-codex" in str(body)
        answer = {"error": "invalid_grant"} if is_bad else {"access_token": "made-up-new", "expires_in": 3600, "token_type": "Bearer"}
        return SimpleNamespace(status=400 if is_bad else 200, headers={}, data=json.dumps(answer).encode())

    monkeypatch.setattr("nn_gdocs.agent_oauth_tokens.Request", lambda: send)
    monkeypatch.setattr("nn_gdocs.nn_gdocs__cli.refresh_token_expires_in", lambda _account: None)
    # NN_GDOCS_ACCOUNT, which the fixtures set to a good account, doesn't count.
    for account, state, exit_code in ((None, "unhealthy", 1), ("codex", "unhealthy", 1), ("agy", "ok", 0)):
        result = run_command("auth", "status", account=account)
        assert (result.state, result.exit_code) == (state, exit_code), (account, result)
    for path in first.parent.iterdir():
        path.unlink()
    result = run_command("auth", "status", account=None)
    assert (result.state, result.exit_code) == ("unhealthy", 1), result


def test_the_mcp_server_gives_short_instructions_and_only_the_promised_tools(google) -> None:
    server = sys.modules["nn_gdocs.nn_gdocs_mcp_server"].mcp
    assert 0 < len(server.instructions.split()) <= 300
    tools = {tool.name for tool in asyncio.run(server.list_tools())}
    without_one = {"delete_dead_threads", "doc_draft_save", "doc_draft_apply", "link_doc_names", "list_changes"}
    without_one |= {"check_table_widths", "check_cold_read", "notified_agents_change", "auth_status"}
    assert all(name.startswith("gdocs_") for name in tools) and not tools & {f"gdocs_{name}" for name in without_one}, tools


def test_whoami_gives_the_account_and_its_email(google, run_command, run_mcp_tool) -> None:
    out = run_command("auth", "whoami").out
    assert (out["account"], out["email"]) == ("claude", "agent@example.com") == tuple(run_mcp_tool("gdocs_whoami")[k] for k in ("account", "email"))
