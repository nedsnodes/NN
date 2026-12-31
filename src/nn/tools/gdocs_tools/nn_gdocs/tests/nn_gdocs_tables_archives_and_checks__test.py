"""tools__contract, sections 4, 7 and 8: table changes in a doc_change_list, and the commands that look things up."""

from __future__ import annotations

import asyncio
import copy
import json
import os
import sys
from pathlib import Path

import pytest

HEADER = "Owner: x · #edit\n"
SUGGEST_HEADER = "Owner: x · #suggest\n"
USER, AGENT = "The user", "Agent"


def _apply(run_mcp_tool, google, *changes):
    return run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=list(changes))


def _rows(doc, accepted: bool = True) -> list[list[str]]:
    """The words in each cell of the first tab's tables."""
    rows, dropped, is_inside = [], "deleted_by" if accepted else "inserted_by", False
    for token in doc.tokens:
        if token["kind"] in ("table", "table_end"):
            is_inside = token["kind"] == "table"
        if token.get(dropped) and token["kind"] in ("row", "cell"):
            continue
        if token["kind"] == "row":
            rows.append([])
        elif token["kind"] == "cell":
            rows[-1].append("")
        elif is_inside and token["kind"] == "char" and not token[dropped]:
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


def _looks(doc, *, accepted: bool) -> list[tuple[list[str], bool, bool, bool]]:
    """Each row's words, and whether it is a header row, has a background and has bold words."""
    doc = copy.deepcopy(doc)
    doc._settle_all(*(("deleted_by", "inserted_by") if accepted else ("inserted_by", "deleted_by")), accept=accepted)
    rows: list[list[dict]] = []
    for token in doc.tokens:
        if token["kind"] == "row":
            rows.append([])
        if rows and token["kind"] != "table_end":
            rows[-1].append(token)
        if token["kind"] == "table_end":
            break
    return [
        (
            words,
            bool(row[0]["style"].get("tableHeader")),
            any(token["style"].get("backgroundColor") for token in row if token["kind"] == "cell"),
            any(token["text_style"].get("bold") for token in row if token["kind"] == "char"),
        )
        for words, row in zip(_rows(doc), rows, strict=True)
    ]


@pytest.mark.parametrize(
    ("header", "header_rows", "ordinary_rows", "deletes_them", "new_rows"),
    [
        (HEADER, 1, [["one", "old"], ["two", ""]], False, [["new", "fresh"]]),
        (SUGGEST_HEADER, 1, [["one", "old"], ["two", ""]], False, [["new", "fresh"]]),
        (HEADER, 2, [["one", "old"], ["two", ""]], False, [["new", "fresh"]]),
        (HEADER, 1, [["one", "old"]], True, [["new", "fresh"], ["newer", "fresher"]]),
    ],
    ids=["direct_edit", "suggestion", "below_the_last_of_two_header_rows", "two_in_place_of_the_only_ordinary_row"],
)
def test_a_row_added_below_a_header_row_is_an_ordinary_row(google, run_mcp_tool, header, header_rows, ordinary_rows, deletes_them, new_rows) -> None:
    rows = [*[["Name", "State"], ["(who)", "(how)"]][:header_rows], *ordinary_rows]
    doc = google.add(google.text(header), google.table(*rows, header_rows=header_rows), google.text("End.\n"))
    before = _looks(doc, accepted=True)
    deletions = [_delete(row[0]) for row in ordinary_rows if deletes_them]
    out = _apply(run_mcp_tool, google, *deletions, *({"op": "table_row_insert", "find": "Name", "cells": cells} for cells in new_rows))
    assert out["output_state"] == "applied", out
    after = _looks(doc, accepted=True)
    added = [(cells, False, False, False) for cells in new_rows]
    assert after == [*before[:header_rows], *added, *([] if deletes_them else before[header_rows:])]
    assert _looks(doc, accepted=False) == (before if header == SUGGEST_HEADER else after)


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
        ({"op": "table_row_insert", "find": "End", "cells": ["a", "b"]}, "invalid"),
        ({"op": "table_cell_set", "row_key": "Name", "column": "State", "text": "x"}, "not_found"),
        ({"op": "table_cell_set", "row_key": "absent", "column": "State", "text": "x"}, "not_found"),
        ({"op": "table_cell_set", "row_key": "one", "column": "Absent", "text": "x"}, "not_found"),
        ({"op": "table_cell_set", "row_key": "same", "column": "State", "text": "x"}, "ambiguous"),
        ({"op": "table_cell_set", "row_key": "one", "column": "State", "text": "x", "expect": "other"}, "expect_mismatch"),
        ({"op": "table_cell_set", "row_key": "one", "column": "State", "text": "x", "expect": ""}, "expect_mismatch"),
        ({"op": "table_row_delete", "row_key": "absent"}, "not_found"),
        ({"op": "table_row_delete", "row_key": "old"}, "not_found"),
        ({"op": "table_row_delete", "row_key": "End."}, "not_found"),
        ({"op": "table_row_delete", "row_key": "same"}, "ambiguous"),
        ({"op": "table_row_delete"}, "invalid"),
        ({"op": "table_row_delete", "row_key": "Name"}, "refused"),
    ],
    ids=[
        *("cells_missing", "no_row", "outside_a_table", "first_row", "no_key", "no_column", "two_rows", "expect", "expect_empty"),
        *("delete_no_key", "delete_by_second_column", "delete_by_text_outside", "delete_two_rows", "delete_without_key", "delete_first_row"),
    ],
)
def test_a_table_change_that_has_no_safe_place_is_refused(google, run_mcp_tool, table_doc, change, status) -> None:
    before = table_doc.snapshot()
    out = _apply(run_mcp_tool, google, change)
    assert out["output_state"] == "refused" and out["changes"][0]["status"] == status, out
    assert status != "expect_mismatch" or out["changes"][0]["current"] == "old"
    assert table_doc.snapshot() == before


def test_a_cell_is_ambiguous_when_two_tables_have_its_row(google, run_mcp_tool) -> None:
    tables = [google.table(["Name", "State"], ["one", old]) for old in ("old", "other")]
    doc = google.add(google.text(HEADER), tables[0], google.text("Between.\n"), tables[1], google.text("End.\n"))
    before = doc.snapshot()
    out = _apply(run_mcp_tool, google, {"op": "table_cell_set", "row_key": "one", "column": "State", "text": "new"})
    assert (out["output_state"], out["changes"][0]["status"]) == ("refused", "ambiguous") and doc.snapshot() == before, out


@pytest.mark.parametrize("pending", ["inserted_by", "deleted_by"])
def test_a_cell_that_holds_a_pending_suggestion_is_not_set(google, run_mcp_tool, pending) -> None:
    doc = google.add(google.text(HEADER), google.table(["Name", "State"], ["one", "CELL"]), google.text("End.\n"))
    doc.tokens[slice(*doc.find("CELL"))] = [*google.text("some "), *google.text("more ", **{pending: "suggest.a"}), *google.text("words")]
    doc.add_thread("suggestion", "suggest.a", "The user")
    before = doc.snapshot()
    out = _apply(run_mcp_tool, google, {"op": "table_cell_set", "row_key": "one", "column": "State", "text": "new"})
    assert out["output_state"] == "refused" and out["changes"][0]["status"] in ("overlaps_pending_suggestion", "invalid"), out
    assert doc.snapshot() == before


def test_a_cell_of_a_first_row_with_the_same_key_stays(google, run_mcp_tool) -> None:
    doc = google.add(google.text(HEADER), google.table(["one", "State"], ["one", "old"]), google.text("End.\n"))
    out = _apply(run_mcp_tool, google, {"op": "table_cell_set", "row_key": "one", "column": "State", "text": "new"})
    assert out["output_state"] == "applied" and _rows(doc) == [["one", "State"], ["one", "new"]], out


@pytest.mark.parametrize(
    ("link", "new"),
    [("https://example.com/", "old"), ("https://example.com/", "[old](https://example.org/)"), (None, "[old](https://example.org/)")],
    ids=["removed", "replaced", "added"],
)
def test_a_cell_with_the_same_words_and_another_link_is_written(google, run_mcp_tool, link, new) -> None:
    doc = google.add(google.text(HEADER), google.table(["Name", "State"], ["one", "CELL"]), google.text("End.\n"))
    doc.tokens[slice(*doc.find("CELL"))] = google.text("old", link=link)
    out = _apply(run_mcp_tool, google, {"op": "table_cell_set", "row_key": "one", "column": "State", "text": new})
    assert (out["output_state"], out["changed"]) == ("applied", True) and f"one\n{new}\nEnd." in doc.view(), (out, doc.view())


def test_several_rows_below_the_same_row_stand_in_the_lists_order(google, run_mcp_tool, table_doc) -> None:
    out = _apply(run_mcp_tool, google, *({"op": "table_row_insert", "find": "one", "cells": [name, "new"]} for name in ("a", "b", "c")))
    assert out["output_state"] == "applied" and [row[0] for row in _rows(table_doc)] == ["Name", "one", "a", "b", "c", "two", "same", "same"], out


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


# table_row_delete.

FIRST_TABLE = [["Name", "State"], ["one", "old"], ["two", ""], ["three", "c"]]
SECOND_TABLE = [["Key", "Value"], ["four", "d"], ["five", ""], ["six", "f"]]
ALL_ROWS = [*FIRST_TABLE, *SECOND_TABLE]


def _two_tables(google, header: str = HEADER):
    return google.add(
        google.text(header + "Start.\n"), google.table(*FIRST_TABLE), google.text("Between.\n"), google.table(*SECOND_TABLE), google.text("End.\n")
    )


def _delete(row_key: str) -> dict:
    return {"op": "table_row_delete", "row_key": row_key}


def _all_but(*keys: str) -> list[list[str]]:
    return [row for row in ALL_ROWS if row[0] not in keys]


def _text_around_the_tables(doc) -> str:
    """What stands outside the tables, without the header."""
    words, is_inside = "", False
    for token in doc.tokens:
        if token["kind"] in ("table", "table_end"):
            is_inside = token["kind"] == "table"
        elif token["kind"] == "char" and not is_inside:
            words += token["unit"]
    return words.partition("\n")[2]


@pytest.mark.parametrize(
    ("row", "through_mcp"),
    [(["two", ""], False), (["three", "c"], True), (["four", "d"], True), (["six", "f"], False)],
    ids=["middle_row", "last_row_mcp", "second_table_mcp", "second_table_last_row"],
)
def test_a_row_is_deleted_by_its_first_cell(google, run_command, run_mcp_tool, tmp_path, row, through_mcp) -> None:
    doc = _two_tables(google, HEADER)
    before = doc.snapshot()
    path = tmp_path / "changes.json"
    path.write_text(json.dumps([_delete(row[0])]))

    def run(*, dry_run: bool) -> dict:
        if through_mcp:
            return run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[_delete(row[0])], dry_run=dry_run)
        return run_command("doc_change_list_apply", google.doc_id, "--changes", str(path), *(["--dry-run"] if dry_run else [])).out

    out = run(dry_run=True)
    assert (out["output_state"], out["changes"][0]["status"], out["changes"][0]["cells"]) == ("applied", "would_apply", row), out
    assert doc.snapshot() == before and google.writes_received == 0
    out = run(dry_run=False)
    assert (out["output_state"], out["changes"][0]["status"], out["changes"][0]["cells"]) == ("applied", "applied", row), out
    assert _rows(doc) == _all_but(row[0]) and _text_around_the_tables(doc) == "Start.\nBetween.\nEnd.\n"


def _with_cells(cells, **more) -> dict:
    return {"op": "table_row_delete", "cells": cells, **more}


ERROR_ROWS = [["error", "2", "slow"], ["error", "3", "slow"]]  # one in each table
TYPED_LAST_CELLS = {"typed_brackets_around_the_last_cell": "[[slow]]", "typed_chip_mark_around_the_last_cell": "<chip: slow>"}
BY_CELLS = {
    "one_cell_differs_from_the_other_tables_row": (_with_cells(ERROR_ROWS[1]), "applied"),
    "user_changed_the_last_cell_since_the_read": (_with_cells(ERROR_ROWS[0]), "not_found"),
    "typed_brackets_around_the_last_cell": (_with_cells(ERROR_ROWS[0]), "not_found"),
    "typed_chip_mark_around_the_last_cell": (_with_cells(ERROR_ROWS[0]), "not_found"),
    "both_tables_have_the_row": (_with_cells(ERROR_ROWS[0]), "ambiguous"),
    "too_few_cells": (_with_cells(["error", "2"]), "not_found"),
    "too_many_cells": (_with_cells([*ERROR_ROWS[0], ""]), "not_found"),
    "row_key_too": (_with_cells(ERROR_ROWS[0], row_key="error"), "invalid"),
    "text_in_place_of_a_list": (_with_cells("error"), "invalid"),
    "only_empty_cells": (_with_cells(["", "", ""]), "invalid"),
    "neither_cells_nor_row_key": ({"op": "table_row_delete"}, "invalid"),
    "users_open_comment": (_with_cells(ERROR_ROWS[0]), "refused"),
}


@pytest.mark.parametrize("through_mcp", [False, True], ids=["command", "mcp_tool"])
@pytest.mark.parametrize("case", BY_CELLS)
def test_a_row_is_deleted_by_all_its_cells_only_if_exactly_one_reads_so(google, run_command, run_mcp_tool, tmp_path, case, through_mcp) -> None:
    change, status = BY_CELLS[case]
    second = ERROR_ROWS[0] if case == "both_tables_have_the_row" else ERROR_ROWS[1]
    first = [*ERROR_ROWS[0][:2], TYPED_LAST_CELLS.get(case, "slow")]
    rows = [["Name", "State", "Note"], first, ["", "", ""], ["Key", "Value", "Note"], second, ["last", "", ""]]
    doc = google.add(google.text(HEADER), google.table(*rows[:3]), google.text("Between.\n"), google.table(*rows[3:]), google.text("End.\n"))
    if case == "user_changed_the_last_cell_since_the_read":
        doc.someone_inserts("slow", "very ")
    if case == "users_open_comment":
        doc.comment_on("slow", "comment.user", USER)
    before = _rows(doc)
    changes = [change, {"op": "replace", "find": "Between", "text": "Amid"}]
    (tmp_path / "changes.json").write_text(json.dumps(changes))
    if through_mcp:
        out = _apply(run_mcp_tool, google, *changes)
    else:
        out = run_command("doc_change_list_apply", google.doc_id, "--changes", str(tmp_path / "changes.json")).out
    assert [c["status"] for c in out["changes"]] == [status, "applied"], out
    assert _rows(doc) == ([row for row in before if row != change["cells"]] if status == "applied" else before) and "Amid." in doc.text()


def test_the_cells_that_a_read_shows_delete_a_row_and_put_it_back(google, run_command, run_mcp_tool) -> None:
    doc = google.add(google.text(HEADER), google.table(["Name", "State", "Note"], ["above", "", ""], ["error", "", "see SITE"]), google.text("End.\n"))
    doc.tokens[slice(*doc.find("SITE"))] = google.text("the site", link="https://example.com/")
    for token in doc.tokens[slice(*doc.find("error"))]:
        token["text_style"] = {"bold": True}
    before = doc.view()
    line = next(line for line in run_command("read", google.doc_id).out["text"].splitlines() if "error" in line)
    cells = [cell.strip() for cell in line.strip("|").split("|")]
    for _ in range(2):  # the second time, with the cells of the first result
        out = _apply(run_mcp_tool, google, _with_cells(cells))
        assert out["output_state"] == "applied" and "error" not in doc.text(), out
        cells = out["changes"][0]["cells"]
        out = _apply(run_mcp_tool, google, {"op": "table_row_insert", "find": "above", "cells": cells})
        assert out["output_state"] == "applied" and doc.view() == before, (out, doc.view())


PAGE_ID = "IdNamed_0123456789-abcdefghijklmnopqrstuvwx"


CHANGED_SINCE = ["link_with_another_address_since", "link_to_a_page_with_another_address_since"]


@pytest.mark.parametrize("case", ["file_chip", "link_to_a_page", "agents_pending_link", "partly_bold_link", *CHANGED_SINCE])
def test_a_row_goes_by_the_cells_that_any_command_shows_unless_a_link_has_changed_since(google, run_command, run_mcp_tool, monkeypatch, tmp_path, case) -> None:
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    google.add(google.text("Text.\n"), doc_id=PAGE_ID, title="named__page").drive = {"parents": [google.nn_folder_id]}
    header = SUGGEST_HEADER if case == "agents_pending_link" else HEADER
    doc = google.add(google.text(header), google.table(["Name", "Site"], ["error", "the new site"], ["last", "none"]), google.text("End.\n"))
    place = slice(*doc.find("the new site"))
    if case == "agents_pending_link":
        linked = run_command("edit-link", google.doc_id, "--text", "the new site", "--url", "https://example.com/")
        assert (linked.state, linked.out["write_mode"]) == ("ok", "SUGGEST"), linked
    elif case == "file_chip":
        doc.tokens[place] = google.chip("richLink", "Plan of the trip")
    elif case.startswith("link_to_a_page"):
        doc.tokens[place] = google.text("named__page", link=f"https://docs.google.com/document/d/{PAGE_ID}/edit")
    else:
        doc.tokens[place] = google.text("the new site", link="https://example.com/")
    if case == "partly_bold_link":
        for token in doc.tokens[slice(*doc.find("new"))]:
            token["text_style"] |= {"bold": True}
        shown = Path(run_command("doc_draft_save", google.doc_id, "--dir", str(tmp_path)).out["draft"]).read_text(encoding="utf-8")
    else:
        shown = run_command("read", google.doc_id, *(["--link_addresses"] if case == "link_to_a_page" else [])).out["text"]
    line = next(line for line in shown.splitlines() if line.startswith("| error"))
    is_changed = case in CHANGED_SINCE
    if is_changed:
        for token in doc.tokens[slice(*doc.find("named__page" if "page" in case else "the new site"))]:
            token["text_style"] = {"link": {"url": "https://example.org/other"}}
        doc.revision += 1
    out = _apply(run_mcp_tool, google, _with_cells([cell.strip() for cell in line.strip("|").split("|")]))
    assert out["changes"][0]["status"] == ("not_found" if is_changed else "applied"), (line, out)
    assert ("error" in doc.view()) is is_changed and "last" in doc.view()


def test_a_key_in_two_tables_and_a_tables_only_row_are_refused(google, run_mcp_tool) -> None:
    doc = google.add(google.text(HEADER))
    for rows in ([["Name"], ["one"]], [["Key"], ["one"]], [["alone"]]):
        doc.tokens.extend([*google.table(*rows), *google.text("Text.\n")])
    before = doc.snapshot()
    for key, status in (("one", "ambiguous"), ("alone", "refused")):
        out = _apply(run_mcp_tool, google, _delete(key))
        assert (out["output_state"], out["changes"][0]["status"]) == ("refused", status) and doc.snapshot() == before, out


@pytest.mark.parametrize(
    "tables", [[[["one", "x"], ["one", "y"]]], [[["one", "x"], ["two", "z"]], [["Key", "Value"], ["one", "y"]]]], ids=["same_table", "another_table"]
)
def test_a_first_row_with_the_same_key_stays(google, run_mcp_tool, tables) -> None:
    doc = google.add(google.text(HEADER))
    for rows in tables:
        doc.tokens.extend([*google.table(*rows), *google.text("Text.\n")])
    out = _apply(run_mcp_tool, google, _delete("one"))
    assert out["output_state"] == "applied" and out["changes"][0]["cells"] == ["one", "y"], out
    assert _rows(doc) == [row for rows in tables for row in rows if row != ["one", "y"]]


# What stands in or beside the row ["four", "d words"], by who made it. Each adds one thread, named here.


def _comment(words: str = "four", author: str = USER, **more):
    return lambda doc: doc.comment_on(words, "here", author, **more)


def _comment_without_a_place(doc) -> None:
    doc.add_thread("comment", "here", USER)
    doc.comments[-1] |= {"anchorId": "kix.gone", "plainTextQuote": "four"}


def _comment_at_the_row(**place):
    """A comment of the user's whose range starts in the row by its numbers, but is on none of the row's words."""

    def add(doc) -> None:
        _comment_without_a_place(doc)
        start = doc.find("four")[0]
        doc.tabs[0].other_anchors = {"kix.gone": {"startIndex": start, "endIndex": start, **{name: value(start) for name, value in place.items()}}}

    return add


def _suggestion(author: str, key: str, value=("here",)):
    """A suggestion on words of the row. An insertion is then in the text already, as a pending one."""

    def add(doc) -> None:
        for token in doc.tokens[slice(*doc.find("words"))]:
            token[key] = copy.deepcopy(value) if isinstance(value, dict) else list(value)
        doc.add_thread("suggestion", "here", author)

    return add


def _deletion_of_the_row(author: str):
    def add(doc) -> None:
        rows = [i for i, token in enumerate(doc.tokens) if token["kind"] == "row"]
        start = max(i for i in rows if i < doc.find("four")[0])
        for token in doc.tokens[start : min(i for i in rows if i > start)]:
            token["deleted_by"] = ["here"]
        doc.add_thread("suggestion", "here", author)

    return add


def _deletion_of_the_table(doc) -> None:
    kinds = [token["kind"] for token in doc.tokens]
    for token in doc.tokens[kinds.index("table") : kinds.index("table_end") + 1]:
        token["deleted_by"] = ["here"]
    doc.add_thread("suggestion", "here", USER)


def _then(add, *authors: str | None):
    """After ``add``, a reply by each of these. None is a reply without a known author."""

    def add_all(doc) -> None:
        add(doc)
        for number, author in enumerate(authors):
            who = {"author": {"displayName": author, "me": author == AGENT}} if author else {}
            (*doc.comments, *doc.suggestions)[0]["replies"].append({**who, "content": "Hm", "createTime": "2026-01-02T00:00:00Z", "postId": f"p{number}"})

    return add_all


def _without_a_thread(add):
    def add_and_drop(doc) -> None:
        add(doc)
        doc.suggestions.clear()

    return add_and_drop


def _without_author(add):
    def add_and_forget(doc) -> None:
        add(doc)
        del (*doc.comments, *doc.suggestions)[0]["headPost"]["author"]

    return add_and_forget


LINK, BOLD = {"here": {"link": {"url": "https://example.com/"}}}, {"here": {"bold": True}}
THREADS = {
    "comment_in_first_cell": (_comment("four"), "refused"),
    "comment_in_another_cell": (_comment("d words"), "refused"),
    "comment_from_the_row_above": (_comment("above", up_to="four"), "refused"),
    "insertion": (_suggestion(USER, "inserted_by"), "refused"),
    "deletion": (_suggestion(USER, "deleted_by"), "refused"),
    "link": (_suggestion(USER, "style_changes", LINK), "refused"),
    "format": (_suggestion(USER, "style_changes", BOLD), "refused"),
    "reply_to_an_agents_comment": (_then(_comment(author=AGENT), USER), "refused"),
    "reply_to_an_agents_comment_then_an_agents": (_then(_comment(author=AGENT), USER, AGENT), "refused"),
    "reply_to_an_agents_suggestion": (_then(_suggestion(AGENT, "style_changes", LINK), USER), "refused"),
    "reply_to_an_agents_suggestion_then_an_agents": (_then(_suggestion(AGENT, "style_changes", LINK), USER, AGENT), "refused"),
    "comment_without_author": (_without_author(_comment()), "refused"),
    "reply_without_author": (_then(_comment(author=AGENT), None), "refused"),
    "suggestion_without_author": (_without_author(_suggestion(AGENT, "style_changes", LINK)), "refused"),
    "suggestion_without_a_thread": (_without_a_thread(_suggestion(AGENT, "style_changes", LINK)), "refused"),
    "deletion_of_the_row": (_deletion_of_the_row(USER), "refused"),
    "deletion_of_the_table": (_deletion_of_the_table, "refused"),
    "comment_above": (_comment("above"), "applied"),
    "comment_below": (_comment("five"), "applied"),
    "resolved_comment": (_comment(status="RESOLVED"), "applied"),
    "comment_that_lost_its_place": (_comment_without_a_place, "applied"),
    "comment_with_an_empty_range_in_the_row": (_comment_at_the_row(), "applied"),
    "comment_in_the_footer": (_comment_at_the_row(endIndex=lambda start: start + 4, segmentId=lambda _: "kix.footers"), "applied"),
    "agents_comment": (_then(_comment(author=AGENT), AGENT), "applied"),
    "agents_insertion": (_suggestion(AGENT, "inserted_by"), "overlaps_pending_suggestion"),
    "agents_deletion": (_suggestion(AGENT, "deleted_by"), "overlaps_pending_suggestion"),
    "agents_deletion_of_the_row": (_deletion_of_the_row(AGENT), "overlaps_pending_suggestion"),
    "agents_link": (_suggestion(AGENT, "style_changes", LINK), "applied"),
    "agents_format": (_suggestion(AGENT, "style_changes", BOLD), "applied"),
}


@pytest.fixture
def row_doc(google):
    return google.add(google.text(HEADER), google.table(["Key", "Value"], ["above", "a"], ["four", "d words"], ["five", ""]), google.text("End.\n"))


@pytest.mark.parametrize(("add", "status"), THREADS.values(), ids=THREADS)
def test_an_open_thread_of_a_persons_keeps_its_row(google, run_mcp_tool, row_doc, add, status) -> None:
    add(row_doc)
    before = row_doc.snapshot()
    out = _apply(run_mcp_tool, google, _delete("four"))
    assert (out["output_state"], out["changes"][0]["status"]) == ("applied" if status == "applied" else "refused", status), out
    if status == "applied":
        assert _rows(row_doc) == [["Key", "Value"], ["above", "a"], ["five", ""]]
    else:
        assert row_doc.snapshot() == before and google.writes_received == 0


@pytest.mark.parametrize(
    ("chip", "kind"),
    [("richLink", "suggestedInsertionIds"), ("richLink", "suggestedDeletionIds"), ("dropdown", "suggestedInsertionIds")],
    ids=["file_inserted", "file_deleted", "dropdown_inserted"],
)
def test_an_agents_pending_change_of_only_a_chip_keeps_its_row(google, run_mcp_tool, row_doc, chip, kind) -> None:
    (token,) = google.chip(chip, "The plan")
    token["element"][chip][kind] = ["here"]
    end = row_doc.find("d words")[1]
    row_doc.tokens[end:end] = [token]
    row_doc.add_thread("suggestion", "here", AGENT)
    before = row_doc.snapshot()
    out = _apply(run_mcp_tool, google, _delete("four"))
    assert (out["output_state"], out["changes"][0]["status"]) == ("refused", "overlaps_pending_suggestion") and row_doc.snapshot() == before, out


@pytest.mark.parametrize("add", [_comment, lambda author: _suggestion(author, "style_changes", BOLD)], ids=["comment", "suggestion"])
def test_a_thread_between_two_agent_accounts_does_not_keep_its_row(google, run_mcp_tool, row_doc, add) -> None:
    (Path(os.environ["HOME"]) / ".config/nedsnodes/human-edits-watch.json").write_text(json.dumps({"ignore_display_names": [AGENT, "Codex"]}))
    _then(add(author="Codex"), AGENT, "Codex")(row_doc)
    out = _apply(run_mcp_tool, google, _delete("four"))
    assert out["output_state"] == "applied" and _rows(row_doc) == [["Key", "Value"], ["above", "a"], ["five", ""]], out


def test_a_row_is_deleted_in_the_tab_that_is_named(google, run_mcp_tool, row_doc) -> None:
    google.add_tab(row_doc, google.text(HEADER), google.table(["Key", "Value"], ["four", "other words"], ["five", ""]))
    _comment()(row_doc)  # on the row with the same key, in the first tab
    first_tab = copy.deepcopy(row_doc.tabs[0].tokens)
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[_delete("four")], tab_id="t.second")
    assert out["output_state"] == "applied" and out["changes"][0]["cells"] == ["four", "other words"], out
    assert row_doc.text(1) == HEADER + "Key\nValue\nfive\n\n" and row_doc.tabs[0].tokens == first_tab


def test_without_a_usable_list_of_agents_a_row_with_a_comment_stays(google, run_mcp_tool, row_doc) -> None:
    (Path(os.environ["HOME"]) / ".config/nedsnodes/human-edits-watch.json").write_text("not JSON")
    _comment(author="Another agent")(row_doc)
    before = row_doc.snapshot()
    out = _apply(run_mcp_tool, google, _delete("four"))
    assert (out["output_state"], out["changes"][0]["status"]) == ("refused", "refused") and row_doc.snapshot() == before, out


def test_a_row_that_the_user_comments_on_before_the_write_stays(google, run_mcp_tool) -> None:
    doc = _two_tables(google)

    def the_user_comments() -> None:
        if not doc.comments:
            doc.comment_on("old", "comment.a", USER)
            doc.revision += 1

    google.before_write = the_user_comments
    out = _apply(run_mcp_tool, google, _delete("one"))
    assert (out["output_state"], out["changes"][0]["status"], out["changed"]) == ("refused", "refused", False), out
    assert _rows(doc) == ALL_ROWS and [comment["status"] for comment in doc.comments] == ["OPEN"]


@pytest.mark.parametrize("mode", [None, "edit"])
def test_a_row_of_a_suggest_doc_is_deleted_as_a_suggestion(google, run_mcp_tool, mode) -> None:
    doc = _two_tables(google, SUGGEST_HEADER)
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[_delete("two")], **({"mode": mode} if mode else {}))
    assert (out["output_state"], out["write_mode"]) == ("applied", "EDIT" if mode else "SUGGEST"), out
    assert _rows(doc) == _all_but("two") and _rows(doc, accepted=False) == (_all_but("two") if mode else ALL_ROWS)
    assert set(out["changes"][0].get("suggestion_ids", [])) == {thread["suggestionId"] for thread in doc.suggestions}
    assert len(doc.suggestions) == (0 if mode else 1)


@pytest.mark.parametrize(
    ("header", "changes", "expected", "end"),
    [
        (HEADER, [_delete("one"), _delete("two")], _all_but("one", "two"), "End."),
        (HEADER, [_delete("two"), _delete("one")], _all_but("one", "two"), "End."),
        (SUGGEST_HEADER, [_delete("one"), _delete("two")], _all_but("one", "two"), "End."),
        (HEADER, [_delete("one"), _delete("three")], _all_but("one", "three"), "End."),
        (SUGGEST_HEADER, [_delete("three"), _delete("four"), _delete("one")], _all_but("one", "three", "four"), "End."),
        (
            HEADER,
            [_delete("one"), {"op": "table_cell_set", "row_key": "three", "column": "State", "text": "new"}, {"op": "replace", "find": "End", "text": "Last"}],
            [["Name", "State"], ["two", ""], ["three", "new"], *SECOND_TABLE],
            "Last.",
        ),
    ],
    ids=["one_below_the_other", "the_lower_one_first", "one_below_the_other_suggested", "with_a_row_between", "in_two_tables_suggested", "with_other_changes"],
)
def test_rows_are_deleted_together_with_other_changes(google, run_mcp_tool, header, changes, expected, end) -> None:
    doc = _two_tables(google, header)
    out = _apply(run_mcp_tool, google, *changes)
    assert out["output_state"] == "applied" and [change["status"] for change in out["changes"]] == ["applied"] * len(changes), out
    assert _rows(doc) == expected and doc.text(accepted=True).endswith(f"\n{end}\n"), _rows(doc)
    assert header == HEADER or _rows(doc, accepted=False) == ALL_ROWS


@pytest.mark.parametrize("text", ["new", ""], ids=["replaced", "deleted"])
def test_a_suggested_deletion_and_a_change_in_the_next_row_have_their_own_suggestions(google, run_mcp_tool, text) -> None:
    doc = _two_tables(google, SUGGEST_HEADER)
    out = _apply(run_mcp_tool, google, _delete("two"), {"op": "replace", "find": "three", "text": text})
    assert out["output_state"] == "applied", out
    ids = [change["suggestion_ids"] for change in out["changes"]]
    for change_ids, words in zip(ids, ("two", "three"), strict=True):
        assert set(change_ids) == set(doc.tokens[doc.find(words)[0]]["deleted_by"]), (words, ids)


def test_rejecting_the_ids_of_an_inserted_row_takes_all_of_it_and_leaves_another_change_pending(google, run_mcp_tool, run_command) -> None:
    doc = _two_tables(google, SUGGEST_HEADER)
    out = _apply(run_mcp_tool, google, {"op": "table_row_insert", "find": "one", "cells": ["new", "fresh"]}, {"op": "replace", "find": "End", "text": "Last"})
    row, other = (set(change["suggestion_ids"]) for change in out["changes"])
    assert row and other and not row & other and ["new", "fresh"] in _rows(doc), out
    for suggestion in row:
        assert run_command("reject-suggestion", google.doc_id, "--suggestion-id", suggestion).state == "ok"
    assert _rows(doc) == _rows(doc, accepted=False) == ALL_ROWS
    assert {thread["suggestionId"] for thread in doc.suggestions} == other and "\nLast.\n" in doc.text(accepted=True), doc.suggestions


IN_THE_ROW = {  # a change of the row, and the table's rows after it
    "table_cell_set": ({"op": "table_cell_set", "row_key": "one", "column": "State", "text": "new"}, [["one", "new"]]),
    "replace": ({"op": "replace", "find": "old", "text": "new"}, [["one", "new"]]),
    "table_cell_set_same_text": ({"op": "table_cell_set", "row_key": "one", "column": "State", "text": "old"}, [["one", "old"]]),
    "replace_same_text": ({"op": "replace", "find": "old", "text": "old"}, [["one", "old"]]),
    "comment": ({"op": "comment", "find": "old", "text": "Why?"}, [["one", "old"]]),
    "table_row_insert": ({"op": "table_row_insert", "find": "old", "cells": ["new", "x"]}, [["one", "old"], ["new", "x"]]),
}


# Every pair, because each kind of change must see the deletion before it, and the deletion must see each kind of change.
@pytest.mark.parametrize("deletion_first", [True, False], ids=["deletion_first", "deletion_last"])
@pytest.mark.parametrize("op", IN_THE_ROW)
def test_another_change_of_a_deleted_row_overlaps_it(google, run_mcp_tool, op, deletion_first) -> None:
    doc = _two_tables(google)
    change, changed_rows = IN_THE_ROW[op]
    changes = [_delete("one"), change] if deletion_first else [change, _delete("one")]
    out = _apply(run_mcp_tool, google, *changes)
    assert (out["output_state"], [c["status"] for c in out["changes"]]) == ("partly_applied", ["applied", "overlaps_other_change"]), out
    assert _rows(doc) == (_all_but("one") if deletion_first else [ALL_ROWS[0], *changed_rows, *ALL_ROWS[2:]])
    assert len(doc.comments) == (op == "comment" and not deletion_first)


@pytest.mark.parametrize("deletion_first", [True, False], ids=["deletion_first", "deletion_last"])
def test_a_row_can_be_added_in_the_place_of_a_deleted_one(google, run_mcp_tool, deletion_first) -> None:
    doc = _two_tables(google)
    changes = [_delete("two"), {"op": "table_row_insert", "find": "one", "cells": ["new", "x"]}]
    out = _apply(run_mcp_tool, google, *(changes if deletion_first else reversed(changes)))
    assert out["output_state"] == "applied" and _rows(doc) == [*ALL_ROWS[:2], ["new", "x"], *ALL_ROWS[3:]], out


NOTES = "First line.\n\nThe last one."


def test_the_cells_of_a_deleted_row_put_it_back_with_its_links(google, run_command, run_mcp_tool, monkeypatch) -> None:
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    page_id = "IdNamed_0123456789-abcdefghijklmnopqrstuvwx"
    google.add(google.text("Text.\n"), doc_id=page_id, title="named__page").drive = {"parents": [google.nn_folder_id]}
    doc = google.add(
        google.text(HEADER), google.table(["Page", "Site", "Notes"], ["above", "", ""], ["PAGE", "SITE", NOTES], ["five", "", ""]), google.text("End.\n")
    )
    for words, linked, url in (("SITE", "the site", "https://example.com/"), ("PAGE", "named__page", f"https://docs.google.com/document/d/{page_id}/edit")):
        doc.tokens[slice(*doc.find(words))] = google.text(linked, link=url)
    before, shown = doc.view(), run_command("read", google.doc_id).out["text"]
    out = _apply(run_mcp_tool, google, _delete("[[named__page]]"))  # the key as read shows it
    cells = out["changes"][0]["cells"]
    assert out["output_state"] == "applied" and cells == ["[[named__page]]", "[the site](https://example.com/)", NOTES], out
    assert all(cell in shown for cell in cells[:2]) and "named__page" not in doc.view()
    out = _apply(run_mcp_tool, google, {"op": "table_row_insert", "find": "above", "cells": cells})
    assert out["output_state"] == "applied" and doc.view() == before, (out, doc.view())


@pytest.mark.parametrize("old_url", [None, "https://example.org/old"], ids=["plain", "linked"])
def test_the_cells_of_a_deleted_row_leave_out_an_agents_pending_link(google, run_mcp_tool, row_doc, old_url) -> None:
    row_doc.tokens[slice(*row_doc.find("words"))] = google.text("words", link=old_url)
    _suggestion(AGENT, "style_changes", LINK)(row_doc)
    before = row_doc.view(accepted=False)
    cells = _apply(run_mcp_tool, google, _delete("four"))["changes"][0]["cells"]
    assert cells == ["four", f"d [words]({old_url})" if old_url else "d words"]
    out = _apply(run_mcp_tool, google, {"op": "table_row_insert", "find": "above", "cells": cells})
    assert out["output_state"] == "applied" and row_doc.view(accepted=False) == row_doc.view() == before, out


def _merge_down(words: str):
    """Merge the cell that starts with these words with the one below it, whose words Google moves up."""

    def add(doc) -> None:
        doc.tokens[doc.find(words)[0] - 1]["spans"] = {"rowSpan": 2, "columnSpan": 1}

    return add


def _put_in_the_second_cell(*tokens):
    def add(doc) -> None:
        position = doc.find("d words")[0]
        doc.tokens[position:position] = [token for part in tokens for token in part]

    return add


def _link_inside_google(link: dict):
    """A link to a heading, a bookmark or a tab. Google gives it without a url."""

    def add(doc) -> None:
        for token in doc.tokens[slice(*doc.find("words"))]:
            token["text_style"] = {"link": link}

    return add


def _hide_the_revision(doc) -> None:
    doc.hides_revision = True


@pytest.mark.parametrize(
    "what",
    [
        "merged_first_cell",
        "merged_other_cell",
        "merged_from_the_row_above",
        "picture",
        "table_in_a_cell",
        "footnote",
        "equation",
        "heading_link",
        "bookmark_link",
        "tab_link",
        "no_revision_id",
    ],
)
def test_a_row_that_can_not_be_put_back_or_safely_deleted_stays(google, run_mcp_tool, what) -> None:
    rows = [
        ["Key", "Value"],
        ["above", "a"],
        ["four", "" if what == "merged_from_the_row_above" else "d words"],
        ["" if what == "merged_first_cell" else "five", ""],
    ]
    doc = google.add(google.text(HEADER), google.table(*rows), google.text("End.\n"))
    {
        "merged_first_cell": _merge_down("four"),
        "merged_other_cell": _merge_down("d words"),
        "merged_from_the_row_above": _merge_down("a\n"),
        "picture": _put_in_the_second_cell(google.picture()),
        "table_in_a_cell": _put_in_the_second_cell(google.table(["inner", "x"], ["more", "y"])),
        "footnote": _put_in_the_second_cell(
            [{"kind": "chip", "element": {"footnoteReference": {"footnoteId": "kix.a", "footnoteNumber": "1", "textStyle": {}}}}]
        ),
        "equation": _put_in_the_second_cell([{"kind": "chip", "element": {"equation": {}}}]),
        "heading_link": _link_inside_google({"heading": {"id": "h.a", "tabId": "t.0"}}),
        "bookmark_link": _link_inside_google({"bookmark": {"id": "id.a", "tabId": "t.0"}}),
        "tab_link": _link_inside_google({"tabId": "t.0"}),
        "no_revision_id": _hide_the_revision,
    }[what](doc)
    before = doc.snapshot()
    out = _apply(run_mcp_tool, google, _delete("four"))
    assert (out["output_state"], out["changes"][0]["status"]) == ("refused", "refused") and doc.snapshot() == before, out


# Each chip's kind, the words that the doc shows for it, and what cells has for it.
CHIPS = {
    "date": ("dateElement", "Jan 5", "Jan 5"),
    "person": ("person", "Ann Lee", "Ann Lee"),
    "person_without_a_name": ("email", "ann@example.com", "ann@example.com"),
    "dropdown": ("dropdown", "Done", "Done"),
    "file": ("richLink", "The plan", "[The plan](https://example.com/file)"),
}


def _chip_doc(google, chip: str, *other_rows: list[str]):
    """A doc with a chip after a row's key and after its value, that row's key with the chip's words, and its cells."""
    doc = google.add(google.text(HEADER), google.table(["Key", "Value"], ["four ", "due "], ["five", "e"], *other_rows), google.text("End.\n"))
    kind, shown, in_cells = CHIPS[chip]
    for words in ("four ", "due "):
        end = doc.find(words)[1]
        doc.tokens[end:end] = google.chip(kind, shown)
    return doc, f"four {shown}", [f"four {in_cells}", f"due {in_cells}"]


@pytest.mark.parametrize(
    ("chip", "as_read_shows_it"),
    [*((chip, False) for chip in CHIPS), ("date", True), ("person_without_a_name", True), ("file", True)],
)
def test_a_row_with_a_chip_is_found_by_all_the_words_of_its_first_cell(google, run_command, run_mcp_tool, chip, as_read_shows_it) -> None:
    doc, key, cells = _chip_doc(google, chip)
    before = doc.snapshot()
    out = _apply(run_mcp_tool, google, _delete("four"))
    assert (out["output_state"], out["changes"][0]["status"]) == ("refused", "not_found") and doc.snapshot() == before, out
    assert key in str(out["changes"][0]), out  # the reason names the first cell with the chip's words
    if as_read_shows_it:
        key = f"four <chip: {CHIPS[chip][1]}>"
        assert f"| {key} | due <chip: {CHIPS[chip][1]}> |" in run_command("read", google.doc_id).out["text"]
    out = _apply(run_mcp_tool, google, _delete(key))
    assert out["output_state"] == "applied" and out["changes"][0]["cells"] == cells and _rows(doc) == [["Key", "Value"], ["five", "e"]], out


def test_a_chip_in_a_first_cell_keeps_its_row_apart_from_one_with_the_same_other_words(google, run_mcp_tool) -> None:
    doc, _, _ = _chip_doc(google, "date", ["four", "f"])
    out = _apply(run_mcp_tool, google, _delete("four"))
    assert out["output_state"] == "applied" and out["changes"][0]["cells"] == ["four", "f"], out
    assert _rows(doc) == [["Key", "Value"], ["four ", "due "], ["five", "e"]]


@pytest.mark.parametrize("op", ["table_row_delete", "table_cell_set"])
def test_a_dropdown_and_a_plain_word_that_show_the_same_are_ambiguous(google, run_mcp_tool, op) -> None:
    doc = google.add(google.text(HEADER), google.table(["Key", "Value"], ["Done", "a"], ["", "b"]), google.text("End.\n"))
    position = doc.find("b\n")[0] - 2  # the empty first cell's line break
    doc.tokens[position:position] = google.chip("dropdown", "Done")
    before = doc.snapshot()
    out = _apply(run_mcp_tool, google, {"op": op, "row_key": "Done"} | ({"column": "Value", "text": "new"} if op == "table_cell_set" else {}))
    assert (out["output_state"], out["changes"][0]["status"]) == ("refused", "ambiguous") and doc.snapshot() == before, out


@pytest.mark.parametrize("mark", ["Jan 5", "<chip: Jan 5>"], ids=["words", "as_read_shows_it"])
def test_a_cell_is_set_in_a_row_with_a_chip_by_all_the_words_of_its_first_cell(google, run_mcp_tool, mark) -> None:
    doc = google.add(google.text(HEADER), google.table(["Key", "Value"], ["four ", "old"], ["five", "e"]), google.text("End.\n"))
    end = doc.find("four ")[1]
    doc.tokens[end:end] = google.chip("dateElement", "Jan 5")
    before = doc.snapshot()
    change = {"op": "table_cell_set", "column": "Value", "text": "new"}
    out = _apply(run_mcp_tool, google, change | {"row_key": "four"})
    assert (out["output_state"], out["changes"][0]["status"]) == ("refused", "not_found") and doc.snapshot() == before, out
    assert "four Jan 5" in str(out["changes"][0]), out
    out = _apply(run_mcp_tool, google, change | {"row_key": f"four {mark}"})
    assert out["output_state"] == "applied" and _rows(doc) == [["Key", "Value"], ["four ", "new"], ["five", "e"]], out


@pytest.mark.parametrize("column", ["Due Jan 5", "due <chip: Jan 5>"], ids=["words", "as_read_shows_it"])
def test_a_cell_is_set_under_a_heading_with_a_chip_by_all_the_words_of_the_heading(google, run_mcp_tool, column) -> None:
    doc = google.add(google.text(HEADER), google.table(["Key", "Due "], ["one", "old"]), google.text("End.\n"))
    end = doc.find("Due ")[1]
    doc.tokens[end:end] = google.chip("dateElement", "Jan 5")
    before = doc.snapshot()
    change = {"op": "table_cell_set", "row_key": "one", "text": "new"}
    out = _apply(run_mcp_tool, google, change | {"column": "Due"})
    assert (out["output_state"], out["changes"][0]["status"]) == ("refused", "not_found") and doc.snapshot() == before, out
    out = _apply(run_mcp_tool, google, change | {"column": column})
    assert out["output_state"] == "applied" and doc.text_with_chips() == HEADER + "Key\nDue ⟨Jan 5⟩\none\nnew\nEnd.\n", out


@pytest.mark.parametrize(
    ("chip", "text", "dry_run"),
    [("date", "new", False), ("date", "due", False), ("date", "new", True), ("dropdown", "new", False)],
    ids=["new_text", "the_text_that_read_shows", "dry_run", "dropdown"],
)
def test_a_cell_that_holds_a_chip_is_not_set(google, run_mcp_tool, chip, text, dry_run) -> None:
    doc, key, _ = _chip_doc(google, chip)
    before = doc.snapshot()
    change = {"op": "table_cell_set", "row_key": key, "column": "Value", "text": text}
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[change], dry_run=dry_run)
    assert (out["output_state"], out["changes"][0]["status"]) == ("refused", "refused") and f"due {CHIPS[chip][1]}" in str(out["changes"][0]), out
    assert doc.snapshot() == before and google.writes_received == 0


def test_the_words_beside_a_chip_include_a_suggested_insertion_when_the_change_is_a_suggestion(google, run_mcp_tool) -> None:
    doc = google.add(google.text(SUGGEST_HEADER), google.table(["Key", "Value"], ["four", "d"]), google.text("End.\n"))
    end = doc.find("four")[1]
    doc.tokens[end:end] = [*google.text(" more ", inserted_by="here"), *google.chip("dateElement", "Jan 5")]
    doc.add_thread("suggestion", "here", AGENT)
    out = _apply(run_mcp_tool, google, _delete("four more"))
    assert out["changes"][0]["status"] == "not_found" and "four more Jan 5" in str(out["changes"][0]), out


def test_a_row_key_in_double_brackets_means_the_text_as_typed_first(google, run_mcp_tool) -> None:
    doc = google.add(google.text(HEADER), google.table(["Key", "Value"], ["two", "a"], ["[[two]]", "b"]), google.text("End.\n"))
    for left in ([["Key", "Value"], ["two", "a"]], [["Key", "Value"]]):
        out = _apply(run_mcp_tool, google, _delete("[[two]]"))
        assert out["output_state"] == "applied" and _rows(doc) == left, out


def test_a_cells_row_key_in_double_brackets_means_the_text_as_typed_first(google, run_mcp_tool) -> None:
    doc = google.add(google.text(HEADER), google.table(["Key", "State"], ["two", "a"], ["[[two]]", "b"]), google.text("End.\n"))
    change = {"op": "table_cell_set", "row_key": "[[two]]", "column": "State", "text": "new"}
    out = _apply(run_mcp_tool, google, change)
    assert out["output_state"] == "applied" and _rows(doc) == [["Key", "State"], ["two", "a"], ["[[two]]", "new"]], out
    doc = google.add(google.text(HEADER), google.table(["Key", "State"], ["two", "a"], ["one", "b"]), google.text("End.\n"))
    out = _apply(run_mcp_tool, google, change)
    assert out["output_state"] == "applied" and _rows(doc) == [["Key", "State"], ["two", "new"], ["one", "b"]], out


def test_a_column_in_double_brackets_means_the_heading_as_typed_first(google, run_mcp_tool) -> None:
    doc = google.add(google.text(HEADER), google.table(["Key", "State", "[[State]]"], ["one", "a", "b"]), google.text("End.\n"))
    out = _apply(run_mcp_tool, google, {"op": "table_cell_set", "row_key": "one", "column": "[[State]]", "text": "new"})
    assert out["output_state"] == "applied" and _rows(doc)[1] == ["one", "a", "new"], out


def test_the_same_suggested_cell_sent_again_is_applied_and_changes_nothing(google, run_mcp_tool) -> None:
    doc = _two_tables(google, SUGGEST_HEADER)
    change = {"op": "table_cell_set", "row_key": "one", "column": "State", "text": "new"}
    assert _apply(run_mcp_tool, google, change)["changed"] is True
    before = doc.snapshot()
    out = _apply(run_mcp_tool, google, change)
    assert (out["output_state"], out["changed"]) == ("applied", False) and doc.snapshot() == before, out


@pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER], ids=["edit_doc", "suggest_doc"])
def test_a_deleted_row_that_someone_puts_back_is_unverified(google, run_mcp_tool, header) -> None:
    doc = _two_tables(google, header)
    tokens = copy.deepcopy(doc.tokens)

    def someone_puts_it_back() -> None:
        doc.tokens[:] = copy.deepcopy(tokens)
        doc.suggestions.clear()
        doc.revision += 1

    google.after_write = someone_puts_it_back
    out = _apply(run_mcp_tool, google, _delete("two"))
    assert (out["output_state"], out["changes"][0]["status"]) == ("partly_applied", "unverified") and _rows(doc) == ALL_ROWS, out


@pytest.mark.parametrize("is_moved", [False, True], ids=["deleted", "moved_to_another_table"])
def test_a_deletion_is_applied_when_someone_adds_a_paragraph_above_the_table(google, run_mcp_tool, is_moved) -> None:
    doc = _two_tables(google)
    google.after_write = lambda: doc.someone_inserts("Start.", "Another line.\n")
    changes = [_delete("two"), {"op": "table_row_insert", "find": "six", "cells": ["two", ""]}]
    out = _apply(run_mcp_tool, google, *changes[: 2 if is_moved else 1])
    assert (out["output_state"], out["changes"][0]["status"]) == ("applied", "applied"), out
    assert _rows(doc) == [*_all_but("two"), *([["two", ""]] if is_moved else [])]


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


def test_list_folder_says_which_files_anyone_with_the_link_can_open(google, run_command) -> None:
    link, web, person = "anyoneWithLink", "anyone", "01234567890123456789"
    sharings = {"by_link": [person, link], "on_the_web": [web, person], "people_only": [person], "not_told": None}
    for mime_type in (None, "application/pdf"):
        for name, permissions in sharings.items():
            doc = google.add(google.text(HEADER), doc_id=f"{name}_{mime_type}", title=f"{name} {mime_type}")
            doc.drive = {"parents": [google.nn_folder_id], "permissionIds": permissions} | ({"mimeType": mime_type} if mime_type else {})
    wanted = {"by_link": True, "on_the_web": True, "people_only": False, "not_told": None}
    for more in ([], ["--drive_values"]):
        files = run_command("list-folder", google.nn_folder_id, "--open_to_anyone", *more).out["files"]
        assert {f["name"]: f["open_to_anyone"] for f in files} == {f"{name} {kind}": wanted[name] for name in wanted for kind in (None, "application/pdf")}
        assert all(("drive_values" in f) == bool(more) for f in files if f["name"].endswith("None")), files
    assert not any("open_to_anyone" in f for f in run_command("list-folder", google.nn_folder_id).out["files"])


def test_list_folder_looks_into_every_one_of_many_folders(folder, run_command) -> None:
    names = [f"Folder {number}" for number in range(45)]
    folder.folders |= {name: [folder.nn_folder_id] for name in names}
    for number, name in enumerate(names):
        folder.add(folder.text(HEADER), doc_id=f"ManyDocs{number:02}_abcdefghijklmnopqrstuvwx", title=f"Doc in {name}").drive = {"parents": [name]}
    listed = [f["name"] for f in run_command("list-folder").out["files"]]
    assert sorted(name for name in listed if name.startswith("Doc in")) == sorted(f"Doc in {name}" for name in names), listed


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
    ("width", "mode", "below", "state", "exit_code"),
    [
        (324.4, "PAGELESS", False, "ok", 0),
        (325, "PAGELESS", False, "wide_tables_found", 1),
        (325, "PAGELESS", True, "wide_tables_found", 1),
        (330, "PAGES", False, "ok", 0),
        (330, "PAGES", True, "ok", 0),
    ],
    ids=["within_a_point", "too_wide", "in_a_tab_under_another", "with_pages", "with_pages_in_a_tab_under_another"],
)
def test_check_table_widths_finds_tables_that_are_too_wide(folder, run_command, width, mode, below, state, exit_code) -> None:
    doc = folder.docs["FolderDoc1_abcdefghijklmnopqrstuvwx"]
    if below:
        folder.add_tab(doc, folder.text("Text.\n"), parent="t.0")
    tab = doc.tabs[-1]
    tab.document_style = {"documentFormat": {"documentMode": mode}}
    tab.tokens[-1:-1] = folder.text("\n") + folder.table(["a", "b"])
    for token in tab.tokens:
        if token["kind"] == "table":
            token["columns"] = [{"widthType": "FIXED_WIDTH", "width": {"magnitude": width, "unit": "PT"}}] * 2
    result = run_command("check-table-widths")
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
NEVER = "cold_read_frequency: never\n"
MORE = "And here is another sentence that nobody has read yet. " * 4


@pytest.mark.parametrize(
    ("header", "title", "saved", "state", "exit_code"),
    [
        (HEADER, "Page", True, "current", 0),
        (HEADER, "Page", False, "never", 1),
        (HEADER, "Page__candidate", False, "exempt", 0),
        ("Owner: x · #placeholder\n", "Page", False, "exempt", 0),
        (HEADER + NEVER, "Page", False, "exempt", 0),
        ("#live · #edit\n" + NEVER, "Page", False, "exempt", 0),
        ("Parent: some_page\n" + NEVER, "Page", False, "exempt", 0),
        (HEADER + "Ordinary text.\n" + NEVER, "Page", False, "never", 1),
        (HEADER + "cold_read_frequency: fast_only\n", "Page", False, "never", 1),
        (HEADER + "cold_read_frequency: never #live\n", "Page", False, "never", 1),
        ("Owner: x · #dynamic\n", "Page", False, "never", 1),
        (HEADER, "Page__cold_read", False, "exempt", 0),
        (HEADER, "Page__candidate__AA", False, "never", 1),
    ],
    ids=[
        *("current", "never", "candidate", "placeholder"),
        *("never_line", "never_line_below_only_tags", "never_line_below_no_tag"),
        *("never_line_in_the_text", "another_value", "more_than_never", "old_tag"),
        *("cold_read", "candidate_inside_the_title"),
    ],
)
def test_check_cold_read_gives_the_docs_state(folder, run_command, header, title, saved, state, exit_code) -> None:
    doc = folder.add(folder.text(header + OLD_TEXT + "\n"), title=title)
    doc.drive = {"parents": [folder.nn_folder_id]}
    _save_cold_read(folder.doc_id if saved else "Another", OLD_TEXT)
    result = run_command("check_cold_read", folder.doc_id)
    assert (result.state, result.exit_code) == (state, exit_code), result
    if state == "never":
        assert (result.out["words_changed"], result.out["words_unread"]) == (None, None), result
    for value in ("fast_only", "never #live"):
        if f": {value}\n" in header:
            assert any(value in reason and "never" in reason.replace(value, "") for reason in result.out["reasons"]), result


def test_a_line_against_cold_reads_that_is_only_suggested_exempts_no_doc(folder, run_command) -> None:
    doc = folder.add(folder.text(HEADER), folder.text(NEVER, inserted_by="suggest.a"), folder.text("Text.\n"))
    doc.add_thread("suggestion", "suggest.a", "The user")
    doc.drive = {"parents": [folder.nn_folder_id]}
    _save_cold_read("Another", "")
    assert run_command("check_cold_read", folder.doc_id).state == "never"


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


@pytest.mark.parametrize(("in_first_tab", "state"), [(True, "exempt"), (False, "never")], ids=["first_tab", "another_tab"])
def test_a_line_against_cold_reads_counts_only_in_the_first_tab_above_its_early_horizontal_line(folder, run_command, in_first_tab, state) -> None:
    header = f"{HEADER}Builds: some_tool\nStatus of the tool: new.\n"
    first, second = (header + NEVER, header) if in_first_tab else (header, header + NEVER)
    doc = folder.add(folder.text(first), folder.horizontal_line(), folder.text("Text.\n"))
    folder.add_tab(doc, folder.text(second), folder.horizontal_line(), folder.text("Text.\n"))
    doc.drive = {"parents": [folder.nn_folder_id]}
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


def _save_cold_read(doc_id: str, words: str, **more: str) -> None:
    records = Path(os.environ["HOME"]) / ".local/state/nn-agents/cold_reads"
    records.mkdir(parents=True, exist_ok=True)
    (records / f"{doc_id}.json").write_text(json.dumps({"read_at": "2026-01-01T00:00:00Z", "text": words, **more}))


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
    assert (result.state, result.exit_code) == ("changed_a_little", 1), result


def _replaced(words: list[str], number: int, mark: str, start: int = 0) -> list[str]:
    """The words, with other ones in place of so many of them."""
    return [f"{mark}{i}" if start <= i < start + number else word for i, word in enumerate(words)]


WORDS = [f"w{i}" for i in range(400)]


@pytest.mark.parametrize(
    ("how", "changed", "state", "numbers"),
    [
        ("replaced", 10, "current", (10, 10)),  # a replaced word counts once, not as one removed and one added
        ("replaced", 11, "changed_a_little", (11, 11)),
        ("replaced", 100, "changed_a_little", (100, 11)),
        ("replaced", 101, "changed", (101, 11)),
        ("added", 130, "changed", (101, 11)),  # the counting stops there
        ("removed", 11, "changed_a_little", (11, 11)),
        ("scattered", 10, "current", (10, 10)),
        ("scattered", 11, "changed_a_little", (11, 11)),
    ],
)
def test_a_doc_needs_a_quick_or_a_full_cold_read_after_so_many_changed_words(folder, run_command, how, changed, state, numbers) -> None:
    now = {
        "added": [*WORDS, *(f"x{i}" for i in range(changed))],
        "removed": WORDS[changed:],
        "replaced": _replaced(WORDS, changed, "x"),
        "scattered": [f"x{i}" if i % 3 == 0 and i < 3 * changed else word for i, word in enumerate(WORDS)],
    }
    between = "\n" if how == "scattered" else " "  # a line break instead of a space changes no word
    doc = folder.add(folder.text("Owner: a changed header · #edit\nRelated: a new line of the header\n" + between.join(now[how]) + "\n"), title="Page")
    doc.drive = {"parents": [folder.nn_folder_id]}
    _save_cold_read(folder.doc_id, " ".join(WORDS) + "\n")
    result = run_command("check_cold_read", folder.doc_id)
    assert (result.state, result.exit_code) == (state, 0 if state == "current" else 1), result
    assert (result.out["words_changed"], result.out["words_unread"]) == numbers, result


@pytest.mark.parametrize(("changed", "state"), [(11, "changed_a_little"), (101, "changed")])
def test_a_changed_contract_gets_the_same_answer_as_any_other_doc(folder, run_command, changed, state) -> None:
    """The jobs that read changed contracts go by this answer. Only line, the reminder for agents, may differ."""
    doc = folder.add(folder.text(HEADER + " ".join(_replaced(WORDS, changed, "x")) + "\n"), title="Page")
    doc.drive = {"parents": [folder.nn_folder_id]}
    _save_cold_read(folder.doc_id, " ".join(WORDS) + "\n")
    answers = []
    for title in ("Page", "tools__contract"):
        doc.title = title
        result = run_command("check_cold_read", folder.doc_id)
        assert (result.state, result.exit_code, result.out["title"]) == (state, 1, title), result
        answers.append({name: value for name, value in result.out.items() if name not in ("title", "line")})
    assert answers[0] == answers[1]


@pytest.mark.parametrize(
    ("in_quick_read", "in_doc", "later", "state", "numbers"),
    [
        (50, 50, 0, "current", (50, 0)),
        (50, 50, 10, "current", (60, 10)),
        (50, 50, 11, "changed_a_little", (61, 11)),
        (50, 0, 0, "current", (0, 0)),
        (101, 101, 0, "changed", (101, 0)),
    ],
    ids=["quickly_read", "10_words_later", "11_words_later", "taken_back", "too_many_for_quick_reads"],
)
def test_words_that_a_quick_read_covered_are_not_unread(folder, run_command, in_quick_read, in_doc, later, state, numbers) -> None:
    """The first two numbers say how many words of the saved text are replaced in text_at_changed_paragraphs_cold_read and in the doc, and later how many more in the doc."""
    now = _replaced(_replaced(WORDS, in_doc, "x"), later, "y", start=200)
    doc = folder.add(folder.text(HEADER + " ".join(now) + "\n"), title="Page")
    doc.drive = {"parents": [folder.nn_folder_id]}
    _save_cold_read(folder.doc_id, " ".join(WORDS) + "\n", text_at_changed_paragraphs_cold_read=" ".join(_replaced(WORDS, in_quick_read, "x")) + "\n")
    result = run_command("check_cold_read", folder.doc_id)
    assert (result.state, result.exit_code) == (state, 0 if state == "current" else 1), result
    assert (result.out["words_changed"], result.out["words_unread"]) == numbers, result


@pytest.mark.parametrize(
    ("header", "line"),
    [
        (HEADER, "Read to use:"),
        (HEADER, "Read to change:"),
        ("Parent: some_page\n", "Read to use:"),
        ("#live · #suggest\n", "Read to use:"),
        ("Parent: some_page · #live · #suggest\n", "Read to use:"),
    ],
)
def test_words_changed_in_a_header_line_on_what_to_read_need_no_new_cold_read(folder, run_command, cold_read_line, header, line) -> None:
    pages = " ".join(f"page{i}" for i in range(40))
    doc = folder.add(folder.text(f"{header}{line} {pages}\nRelated: a\n{OLD_TEXT}\n"), title="Page")
    doc.drive = {"parents": [folder.nn_folder_id]}
    _save_cold_read(folder.doc_id, OLD_TEXT)
    assert run_command("check_cold_read", folder.doc_id).state == "current" and not cold_read_line()
    doc.someone_inserts("Some words", MORE)
    assert run_command("check_cold_read", folder.doc_id).state == "changed_a_little" and cold_read_line()


def test_a_pending_line_break_in_the_header_does_not_hide_that_a_cold_read_is_due(folder, run_command, cold_read_line) -> None:
    folder.add(
        folder.text("Parent: x · #not_user_approved"), folder.text("\n", inserted_by="suggest.a"), folder.text(f" Related: a\n{OLD_TEXT}\n"), title="Page"
    ).drive = {"parents": [folder.nn_folder_id]}
    _save_cold_read("Another", "")
    assert run_command("check_cold_read", folder.doc_id).state == "never" and cold_read_line()


@pytest.mark.parametrize(
    "record", ["not JSON", "[]", '{"text": "a"}', '{"read_at": "x", "text": 5}', '{"read_at": "x", "text": "a", "text_at_changed_paragraphs_cold_read": 5}']
)
def test_a_cold_read_record_that_can_not_be_used_is_unknown(folder, run_command, record) -> None:
    folder.add(folder.text(HEADER + "Text.\n")).drive = {"parents": [folder.nn_folder_id]}
    _save_cold_read(folder.doc_id, "Text.\n")
    (Path(os.environ["HOME"]) / f".local/state/nn-agents/cold_reads/{folder.doc_id}.json").write_text(record)
    result = run_command("check_cold_read", folder.doc_id)
    assert (result.state, result.exit_code) == ("unknown", 2) and "no reason to run one" in result.reasons, result


def test_without_the_nn_folder_a_doc_that_needs_a_cold_read_is_unknown(google, run_command) -> None:
    google.add(google.text(HEADER + "Text.\n"))
    _save_cold_read("Another", "")
    result = run_command("check_cold_read", google.doc_id)
    assert (result.state, result.exit_code) == ("unknown", 2), result


def test_check_cold_read_takes_a_suggested_deletion_as_accepted(folder, run_command) -> None:
    doc = folder.add(folder.text(HEADER + "Kept. "), folder.text(MORE, deleted_by="suggest.a"), folder.text("\n"), title="Page")
    doc.drive = {"parents": [folder.nn_folder_id]}
    _save_cold_read(folder.doc_id, "Kept.\n")
    assert run_command("check_cold_read", folder.doc_id).state == "current"
    _save_cold_read(folder.doc_id, "Kept. " + MORE + "\n")
    assert run_command("check_cold_read", folder.doc_id).state == "changed_a_little"


@pytest.mark.parametrize("parent", [None, "t.0"], ids=["top_tab", "tab_under_another"])
def test_check_cold_read_counts_the_words_of_every_tab(folder, run_command, parent) -> None:
    first = OLD_TEXT * 2  # each tab has more than 10 words
    doc = folder.add(folder.text(HEADER + first + "\n"), title="Page")
    doc.drive = {"parents": [folder.nn_folder_id]}
    _save_cold_read(folder.doc_id, first)
    folder.add_tab(doc, folder.text(MORE + "\n"), parent=parent)
    assert run_command("check_cold_read", folder.doc_id).state == "changed_a_little"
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
    "edit-link": ["--text", "beta", "--url", "https://example.com/"],
    "accept-suggestion": ["--suggestion-id", "suggest.a"],
}
COLD_READ_TOOLS = {
    "gdocs_read": {},
    "gdocs_edit_replace": {"find": "beta", "replace": "NEW"},
    "gdocs_suggest_insert": {"after": "beta", "text": "NEW"},
    "gdocs_doc_change_list_apply": {"changes": [{"op": "replace", "find": "beta", "text": "NEW"}]},
}


@pytest.fixture
def cold_read_line(google, run_command, run_mcp_tool):
    """Run a command or MCP tool on the doc, and give its cold_read line, which is never missing: without one it is null."""

    def run(name: str = "read") -> str | None:
        if name in COLD_READ_COMMANDS:
            out = run_command(name, google.doc_id, *COLD_READ_COMMANDS[name]).out
        else:
            out = run_mcp_tool(name, doc_id_or_url=google.doc_id, **COLD_READ_TOOLS[name])
        assert out.get("output_state") in ("ok", "applied"), out
        return out["cold_read"]

    return run


@pytest.mark.parametrize("name", [*COLD_READ_COMMANDS, *COLD_READ_TOOLS])
def test_every_result_says_that_a_cold_read_is_due(google, cold_read_line, name) -> None:
    doc = google.add(google.text(HEADER + "Some beta."), google.text(" More.", inserted_by="suggest.a"), google.text("\n"))
    doc.add_thread("suggestion", "suggest.a", "Agent")
    _save_cold_read("Another", "")
    line = cold_read_line(name)
    assert isinstance(line, str) and line, line


@pytest.mark.parametrize(
    ("header", "saved", "due"),
    [
        (HEADER, None, "full"),
        (HEADER, "Quite other words. " * 40, "full"),
        (HEADER, "Quite other words. " * 10, "quick"),
        (HEADER, "Some beta.\n", None),
        (HEADER + NEVER, None, None),
        ("", None, None),
    ],
    ids=["never", "changed", "changed_a_little", "current", "exempt", "no_header"],
)
def test_a_read_says_when_a_cold_read_is_due(google, cold_read_line, header, saved, due) -> None:
    google.add(google.text(header + "Some beta.\n"))
    _save_cold_read(google.doc_id if saved else "Another", saved or "")
    line = cold_read_line()
    assert isinstance(line, str) and line if due else line is None, line
    quick_read = f"uv run --project ~/NN python -m nn.pinfo.prose_review.changed_paragraphs_cold_read --doc {google.doc_id}"
    assert (quick_read in (line or "")) is (due == "quick"), line


def test_a_change_list_that_makes_a_cold_read_due_says_so(google, run_mcp_tool) -> None:
    google.add(google.text(HEADER + "Some beta.\n"))
    _save_cold_read(google.doc_id, "Some beta.\n")
    for text, due in ((" one", False), (" word" * 31, True)):
        out = _apply(run_mcp_tool, google, {"op": "insert_after", "find": "beta", "text": text})
        assert out["output_state"] == "applied" and bool(out["cold_read"]) is due, out


MANY_WORDS = " word" * 31


def test_another_command_that_makes_a_cold_read_due_leaves_it_to_the_next_one_to_say_so(google, run_command) -> None:
    google.add(google.text(HEADER + "Some beta.\n"))
    _save_cold_read(google.doc_id, "Some beta.\n")
    for text, due in ((MANY_WORDS, False), (" one", True)):
        result = run_command("edit-insert", google.doc_id, "--after", "beta", "--text", text)
        assert result.state == "ok" and bool(result.out["cold_read"]) is due, result


@pytest.mark.parametrize("in_a_list", [True, False], ids=["doc_change_list_apply", "edit-replace"])
def test_a_command_that_removes_the_words_that_need_a_cold_read(google, run_command, run_mcp_tool, in_a_list) -> None:
    google.add(google.text(HEADER + "Some beta" + MANY_WORDS + ".\n"))
    _save_cold_read(google.doc_id, "Some beta.\n")
    if in_a_list:
        out = _apply(run_mcp_tool, google, {"op": "replace", "find": MANY_WORDS, "text": ""})
    else:
        out = run_command("edit-replace", google.doc_id, "--find", MANY_WORDS, "--replace", "").out
    assert out["changed"] is True and bool(out["cold_read"]) is not in_a_list, out


def test_a_draft_that_makes_a_cold_read_due_says_so(google, run_command, tmp_path) -> None:
    google.add(google.text(HEADER + "Some beta.\n"))
    _save_cold_read(google.doc_id, "Some beta.\n")
    draft = Path(run_command("doc_draft_save", google.doc_id, "--dir", str(tmp_path)).out["draft"])
    draft.write_text(draft.read_text().replace("beta", "beta" + MANY_WORDS))
    result = run_command("doc_draft_apply", str(draft))
    assert result.state == "applied" and result.out["cold_read"], result


BUILDS = "Builds: some_tool\n"


@pytest.mark.parametrize(
    ("above", "has_line", "below", "saved", "state", "due"),
    [
        (f"{HEADER}{BUILDS}{MORE}\n", True, OLD_TEXT, OLD_TEXT, "current", False),
        (f"{HEADER}{BUILDS}A line.\n", True, OLD_TEXT + MORE, OLD_TEXT, "changed_a_little", True),
        (f"{HEADER}{BUILDS}{MORE}\n", False, OLD_TEXT, BUILDS + OLD_TEXT, "changed_a_little", True),
        (f"A title\n{MORE}\n", True, OLD_TEXT, "A title\n" + OLD_TEXT, "changed_a_little", False),
    ],
    ids=["changed_above_the_line", "changed_below_it", "no_horizontal_line", "no_header_line"],
)
def test_all_above_an_early_horizontal_line_is_header(folder, run_command, cold_read_line, above, has_line, below, saved, state, due) -> None:
    doc = folder.add(folder.text(above), folder.horizontal_line() if has_line else [], folder.text(below + "\n"))
    doc.drive = {"parents": [folder.nn_folder_id]}
    _save_cold_read(folder.doc_id, saved)
    assert run_command("check_cold_read", folder.doc_id).state == state
    assert bool(cold_read_line()) is due  # a doc without a header line never gets the line


def _five_lines(folder):
    return folder.text("".join(f"Line {number}.\n" for number in range(5)))


# A horizontal line is early only within the first five lines that have text, with no heading or table before it (section 3).
NOT_EARLY = {
    "after_a_heading": lambda folder: folder.text("A heading\n", style="HEADING_1"),
    "after_a_table": lambda folder: folder.table(["a", "b"]) + folder.text("\n"),
    "after_the_fifth_line": _five_lines,
}


@pytest.mark.parametrize("between", NOT_EARLY.values(), ids=NOT_EARLY)
def test_a_horizontal_line_that_is_not_early_ends_no_header(folder, run_command, cold_read_line, between) -> None:
    before = between(folder)
    doc = folder.add(folder.text(HEADER), before, folder.text(MORE + "\n"), folder.horizontal_line(), folder.text(OLD_TEXT + "\n"))
    doc.drive = {"parents": [folder.nn_folder_id]}
    words = "".join(token["unit"] for token in before if token["kind"] == "char")
    _save_cold_read(folder.doc_id, words + OLD_TEXT)
    assert run_command("check_cold_read", folder.doc_id).state == "changed_a_little" and cold_read_line()


@pytest.mark.parametrize("between", NOT_EARLY.values(), ids=NOT_EARLY)
def test_a_tag_above_a_horizontal_line_that_is_not_early_exempts_no_doc(folder, run_command, between) -> None:
    doc = folder.add(folder.text(HEADER), between(folder), folder.text("Status of the tool: #placeholder\n"), folder.horizontal_line(), folder.text("Text.\n"))
    doc.drive = {"parents": [folder.nn_folder_id]}
    _save_cold_read("Another", "")
    assert run_command("check_cold_read", folder.doc_id).state == "never"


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


# The MCP server, and auth whoami (section 8).


def test_the_mcp_server_gives_short_instructions_and_only_the_promised_tools(google) -> None:
    server = sys.modules["nn_gdocs.nn_gdocs_mcp_server"].mcp
    assert 0 < len(server.instructions.split()) <= 300
    assert "In AGENTS, only suggest" in server.instructions and "Answered" in server.instructions
    tools = {tool.name: tool for tool in asyncio.run(server.list_tools())}
    without_one = {"delete_dead_threads", "doc_draft_save", "doc_draft_apply", "docs_text_find", "link_doc_names", "list_changes"}
    without_one |= {"check_table_widths", "check_cold_read", "notified_agents_change", "auth_status"}
    assert all(name.startswith("gdocs_") for name in tools) and not tools.keys() & {f"gdocs_{name}" for name in without_one}, tools


def test_whoami_gives_the_account_and_its_email(google, run_command, run_mcp_tool) -> None:
    out = run_command("auth", "whoami").out
    assert (out["account"], out["email"]) == ("claude", "agent@example.com") == tuple(run_mcp_tool("gdocs_whoami")[k] for k in ("account", "email"))
