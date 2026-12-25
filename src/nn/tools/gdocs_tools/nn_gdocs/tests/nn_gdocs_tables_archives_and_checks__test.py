"""tools__contract, sections 4, 7 and 8: table changes in a change list, archive-entries, and the commands that look things up."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

HEADER = "Owner: x · #edit\n"
SUGGEST_HEADER = "Owner: x · #suggest\n"


def _apply(run_mcp_tool, google, *changes):
    return run_mcp_tool("gdocs_change_list_apply", doc_id_or_url=google.doc_id, changes=list(changes))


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


# Table changes in a change list (section 4).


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


# archive-entries (section 7).


def _entry(hours_ago: float, words: str) -> str:
    time = datetime.now(UTC) - timedelta(hours=hours_ago)
    return f"[{time:%Y-%m-%d %H:%M} UTC — agy → claude] {words}\n"


OLD = [_entry(100 - n, f"Entry {n}.") for n in range(4)]


def _archive(run_command, google, *options: str, apply: bool = True):
    argv = ["--archive-title-prefix", "Archive", "--folder", google.nn_folder_id, *(["--apply"] if apply else []), *options]
    return run_command("archive-entries", google.doc_id, *argv)


def _archives(google) -> list:
    return [doc for doc_id, doc in google.docs.items() if doc_id != google.doc_id]


@pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER], ids=["edit_doc", "suggest_doc"])
def test_old_entries_move_and_the_newest_stays(google, run_command, header) -> None:
    doc = google.add(google.text(header + "Intro.\n" + "".join(OLD)))
    before = doc.snapshot()
    assert _archive(run_command, google, apply=False).state == "ok" and doc.snapshot() == before and not _archives(google)
    assert _archive(run_command, google).state == "ok"
    assert doc.view(accepted=False) == header + "Intro.\n" + OLD[3]
    (archive,) = _archives(google)
    assert archive.title == f"Archive {OLD[0][1:11]}" and all(entry.strip() in archive.view() for entry in OLD[:3]) and OLD[3].strip() not in archive.view()
    assert _archive(run_command, google).state == "ok" and len(_archives(google)) == 1


@pytest.mark.parametrize("why", ["young", "held", "suggestion", "comment"])
def test_moving_stops_at_the_first_entry_that_must_stay(google, run_command, why) -> None:
    entries = [*OLD]
    options = []
    if why == "young":
        entries = [OLD[0], *(_entry(3 - n, f"Young {n}.") for n in range(3))]
    if why == "held":
        options = ["--hold-header", OLD[1].split("]")[0] + "]"]
    parts = [google.text(HEADER + entries[0] + entries[1].rstrip("\n"))]
    if why == "suggestion":
        parts.append(google.text(" more", inserted_by="suggest.a"))
    doc = google.add(*parts, google.text("\n" + "".join(entries[2:])))
    if why == "suggestion":
        doc.add_thread("suggestion", "suggest.a", "The user")
    if why == "comment":
        doc.comment_on("Entry 1", "comment.a", "The user")
    assert _archive(run_command, google, *options).state == "ok"
    assert doc.view(accepted=False) == HEADER + "".join(entries[1:])


def test_an_entry_with_a_closed_comment_moves(google, run_command) -> None:
    doc = google.add(google.text(HEADER + "".join(OLD)))
    doc.comment_on("Entry 1", "comment.a", "The user", status="RESOLVED")
    assert _archive(run_command, google).state == "ok" and doc.view(accepted=False) == HEADER + OLD[3]


def test_the_newest_entry_stays_however_old_it_is_and_its_zone_counts(google, run_command) -> None:
    # 20 hours old, but it would look 28 hours old if PST were taken for UTC.
    pst = datetime.now(UTC) - timedelta(hours=28)
    young = f"[{pst:%Y-%m-%d %H:%M} PST — agy → claude] Young.\n"
    doc = google.add(google.text(HEADER + OLD[0] + young + _entry(1, "Newest.")))
    assert _archive(run_command, google).state == "ok" and OLD[0] not in doc.view() and young in doc.view()
    doc = google.add(google.text(HEADER + OLD[0]))
    assert _archive(run_command, google).state == "ok" and doc.view() == HEADER + OLD[0]


def test_a_copy_that_reads_back_differently_deletes_nothing(google, run_command) -> None:
    doc = google.add(google.text(HEADER + "".join(OLD)))

    def someone_changes_the_copy() -> None:
        for archive in _archives(google):
            if "Entry 1" in archive.view():
                archive.someone_deletes("Entry 1")

    google.after_write = someone_changes_the_copy
    result = _archive(run_command, google)
    assert (result.state, result.exit_code) == ("error", 2) and doc.view() == HEADER + "".join(OLD), result


def test_an_entry_posted_during_the_move_is_kept(google, run_command) -> None:
    doc = google.add(google.text(HEADER + "".join(OLD)))
    posted = _entry(0, "Posted meanwhile.")

    def another_agent_posts() -> None:
        if any("Entry 2" in archive.view() for archive in _archives(google)) and posted not in doc.view():
            doc.tokens.extend(google.text(posted))
            doc.revision += 1

    google.before_write = another_agent_posts
    assert _archive(run_command, google).state == "ok" and doc.view().endswith(posted)
    google.before_write = None
    assert _archive(run_command, google).state == "ok"
    everything = doc.view() + "".join(archive.view() for archive in _archives(google))
    assert [everything.count(entry.strip()) for entry in (*OLD, posted)] == [1] * 5 and doc.view().endswith(posted)


def test_the_newest_archive_is_filled_first(google, run_command) -> None:
    google.add(google.text(HEADER + "".join(OLD)))
    for number, date in enumerate(("2020-01-02", "2020-01-01")):
        archive = google.add(
            google.text(f"[{date} 09:00 UTC — agy → claude] Earlier.\n"), doc_id=f"Archive{number}_abcdefghijklmnopqrstuvwxyz", title=f"Archive {date}"
        )
        archive.drive = {"parents": [google.nn_folder_id]}
    assert _archive(run_command, google).state == "ok"
    newest, older = _archives(google)
    assert all(entry.strip() in newest.view() for entry in OLD[:3]) and "Entry" not in older.view()


def test_a_full_archive_is_followed_by_a_new_one(google, run_command) -> None:
    entries = [_entry(24 * (9 - n), f"Entry {n}.") for n in range(6)]
    doc = google.add(google.text(HEADER + "".join(entries)))
    limit = 2 * len(entries[0]) + 10
    assert _archive(run_command, google, "--archive-max-chars", str(limit)).state == "ok"
    archives = _archives(google)
    assert doc.view() == HEADER + entries[5] and len(archives) > 1
    for archive in archives:
        held = [entry for entry in entries if entry.strip() in archive.view()]
        assert held and archive.title == f"Archive {held[0][1:11]}" and len(archive.view()) <= limit, (archive.title, archive.view())
    everything = "".join(archive.view() for archive in archives)
    assert [everything.count(entry.strip()) for entry in entries] == [1] * 5 + [0]


@pytest.mark.parametrize("failure", [httpx.ReadTimeout, 503], ids=["ReadTimeout", "503"])
def test_an_archive_run_that_can_not_read_changes_nothing(google, run_command, failure) -> None:
    doc = google.add(google.text(HEADER + "".join(OLD)))
    before = doc.snapshot()
    google.read_failure = failure
    result = _archive(run_command, google)
    assert (result.state, result.exit_code) == ("error", 2) and google.writes_received == 0 and doc.snapshot() == before, result


@pytest.mark.parametrize("writes_before", [0, 1, 2, 3])
@pytest.mark.parametrize("lands", [False, True])
def test_a_stopped_archive_run_loses_nothing_and_the_next_run_makes_no_second_copy(google, run_command, writes_before, lands) -> None:
    doc = google.add(google.text(HEADER + "".join(OLD)))

    def fail_from_that_write_on() -> None:
        if google.writes_received > writes_before:
            google.write_failure, google.write_lands = 503, lands

    google.before_write = fail_from_that_write_on
    assert _archive(run_command, google).state == "error"
    everything = doc.view() + "".join(archive.view() for archive in _archives(google))
    assert all(entry.strip() in everything for entry in OLD)
    google.before_write = google.write_failure = None
    assert _archive(run_command, google).state == "ok"
    everything = doc.view() + "".join(archive.view() for archive in _archives(google))
    assert [everything.count(entry.strip()) for entry in OLD] == [1] * 4 and doc.view() == HEADER + OLD[3]


def _dated(date: str, words: str) -> str:
    return f"[{date} 09:00 UTC — agy → claude] {words}\n"


def test_archives_that_start_on_the_same_date_get_a_number(google, run_command) -> None:
    entries = [_dated("2020-01-01", f"Entry {n}.") for n in range(4)]
    doc = google.add(google.text(HEADER + "".join(entries)))
    room_for_one = str(len(entries[0]) + 5)
    assert _archive(run_command, google, "--archive-max-chars", room_for_one).state == "ok"
    archives = {archive.title: archive for archive in _archives(google)}
    assert list(archives) == ["Archive 2020-01-01", "Archive 2020-01-01 (2)", "Archive 2020-01-01 (3)"]
    assert all(entry.strip() in archive.view() for entry, archive in zip(entries, archives.values(), strict=False))
    # The next run goes on with the newest of them.
    doc.tokens.extend(google.text(_dated("2020-01-02", "Newest.")))
    assert _archive(run_command, google).state == "ok" and len(_archives(google)) == 3
    assert entries[3].strip() in archives["Archive 2020-01-01 (3)"].view() and "Entry" not in doc.view()


def test_an_entry_longer_than_an_archive_may_be_gets_one_of_its_own(google, run_command) -> None:
    entries = [_dated(f"2020-01-0{n}", words) for n, words in enumerate(("Short one.", "Long. " * 100, "Short two.", "Newest."), start=1)]
    doc = google.add(google.text(HEADER + "".join(entries)))
    assert _archive(run_command, google, "--archive-max-chars", "300").state == "ok"
    assert doc.view() == HEADER + entries[3]
    held = {archive.title: [n for n, entry in enumerate(entries) if entry.strip() in archive.view()] for archive in _archives(google)}
    assert held == {"Archive 2020-01-01": [0], "Archive 2020-01-02": [1], "Archive 2020-01-03": [2]}


def test_an_entry_header_after_a_line_break_in_a_paragraph_stops_the_run_before_anything_moves(google, run_command) -> None:
    # \v is a line break within a paragraph.
    entries = [_dated("2020-01-01", "One."), _dated("2020-01-02", "Two.\v" + _dated("2020-01-03", "Three.").strip()), _dated("2020-01-04", "Four.")]
    doc = google.add(google.text(HEADER + "".join(entries)))
    before = doc.snapshot()
    result = _archive(run_command, google)
    assert (result.state, result.exit_code) == ("error", 2), result
    assert google.writes_received == 0 and doc.snapshot() == before and not _archives(google)


def test_a_header_quoted_in_an_entrys_line_is_part_of_its_text(google, run_command) -> None:
    quoting = _dated("2020-01-01", "One. " + _dated("2020-01-02", "Quoted.").strip())
    newest = _dated("2020-01-03", "Newest.")
    doc = google.add(google.text(HEADER + quoting + newest))
    assert _archive(run_command, google).state == "ok" and doc.view() == HEADER + newest
    (archive,) = _archives(google)
    assert archive.title == "Archive 2020-01-01" and quoting.strip() in archive.view()


@pytest.mark.parametrize(("changes", "state"), [(2, "ok"), (3, "error")])
def test_a_deletion_that_meets_other_changes_is_tried_three_times(google, run_command, changes, state) -> None:
    doc = google.add(google.text(HEADER + "Intro.\n" + "".join(OLD)))
    made = []

    def someone_types_in_the_doc() -> None:
        if google.writing_to == google.doc_id and len(made) < changes:
            made.append("x")
            doc.someone_inserts("Intro.", "x")

    google.before_write = someone_types_in_the_doc
    result = _archive(run_command, google)
    assert (result.state, len(made)) == (state, changes), result
    assert doc.view() == HEADER + "x" * changes + "Intro.\n" + (OLD[3] if state == "ok" else "".join(OLD))
    assert _archive(run_command, google).state == "ok"
    everything = doc.view() + "".join(archive.view() for archive in _archives(google))
    assert [everything.count(entry.strip()) for entry in OLD] == [1] * 4 and doc.view().endswith("Intro.\n" + OLD[3])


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


def test_a_docs_id_wins_over_another_docs_title(folder, run_command) -> None:
    folder.add(folder.text(HEADER + "Found by ID.\n"))
    _add_by_title(folder, folder.doc_id)
    assert "Found by ID." in run_command("read", folder.doc_id).out["text"]


@pytest.mark.parametrize(
    ("width", "options", "mode", "state", "exit_code"),
    [
        (324.4, [], "PAGELESS", "ok", 0),
        (325, [], "PAGELESS", "wide_tables_found", 1),
        (330, [], "PAGES", "ok", 0),
        (330, ["--max-width", "700"], "PAGELESS", "ok", 0),
        (150, ["--max-width", "200"], "PAGELESS", "wide_tables_found", 1),
    ],
    ids=["within_a_point", "too_wide", "in_a_tab_with_pages", "within_max_width", "over_max_width"],
)
@pytest.mark.parametrize("below", [False, True], ids=["top_tab", "tab_under_another"])
def test_check_table_widths_finds_tables_that_are_too_wide(folder, run_command, width, options, mode, state, exit_code, below) -> None:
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


def test_check_table_widths_needs_a_real_limit_and_an_answer(folder, run_command) -> None:
    for limit in ("0", "-5", "nan"):
        result = run_command("check-table-widths", f"--max-width={limit}")
        assert (result.state, result.exit_code) == ("error", 2), result
    folder.read_failure = 503
    result = run_command("check-table-widths")
    assert (result.state, result.exit_code) == ("error", 2), result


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
        (HEADER, "Page__cold_read", False, "exempt", 0),
        ("Owner: x · #self_readable\n", "Page", False, "exempt", 0),
        (HEADER, "Page__candidate__AA", False, "never", 1),
        (HEADER + "The #dynamic tag in the text.\n", "Page", False, "never", 1),
    ],
    ids=["current", "never", "candidate", "placeholder", "dynamic", "cold_read", "self_readable", "candidate_inside_the_title", "tag_in_the_text"],
)
def test_check_cold_read_gives_the_docs_state(folder, run_command, header, title, saved, state, exit_code) -> None:
    doc = folder.add(folder.text(header + OLD_TEXT + "\n"), title=title)
    doc.drive = {"parents": [folder.nn_folder_id]}
    _save_cold_read(folder.doc_id if saved else "Another", OLD_TEXT)
    result = run_command("check_cold_read", folder.doc_id)
    assert (result.state, result.exit_code) == (state, exit_code), result


def _save_cold_read(doc_id: str, words: str) -> None:
    records = Path(os.environ["HOME"]) / ".local/state/nn-agents/cold_reads"
    records.mkdir(parents=True, exist_ok=True)
    (records / f"{doc_id}.json").write_text(json.dumps({"read_at": "2026-01-01T00:00:00Z", "text": words}))


@pytest.mark.parametrize(("changed", "state"), [(30, "current"), (31, "changed")])
@pytest.mark.parametrize("how", ["added", "removed", "replaced"])
def test_a_doc_needs_a_new_cold_read_after_more_than_30_changed_words(folder, run_command, how, changed, state) -> None:
    words = [f"w{i}" for i in range(100)]
    now = {
        "added": [*words, *(f"x{i}" for i in range(changed))],
        "removed": words[changed:],
        "replaced": [*(f"x{i}" for i in range(changed)), *words[changed:]],
    }
    doc = folder.add(folder.text("Owner: a changed header · #edit\n" + " ".join(now[how]) + "\n"), title="Page")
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


def test_a_doc_outside_the_nn_folder_is_exempt_and_without_the_setting_unknown(folder, run_command, monkeypatch) -> None:
    folder.add(folder.text(HEADER + "Text.\n"))
    _save_cold_read("Another", "")
    assert run_command("check_cold_read", folder.doc_id).state == "exempt"
    monkeypatch.delenv("NN_GDOCS_DEFAULT_FOLDER")
    result = run_command("check_cold_read", folder.doc_id)
    assert (result.state, result.exit_code) == ("unknown", 2), result


def test_the_scratchpad_needs_no_cold_read(folder, run_command) -> None:
    folder.add(folder.text(HEADER + "Text.\n")).drive = {"parents": [folder.nn_folder_id]}
    _save_cold_read("Another", "")
    config = Path(os.environ["HOME"]) / ".config/nn-agents/nn-agents.json"
    config.parent.mkdir(parents=True)
    for scratchpad, state in (("AnotherDoc", "never"), (folder.doc_id, "exempt")):
        config.write_text(json.dumps({"scratchpad_id": scratchpad}))
        assert run_command("check_cold_read", folder.doc_id).state == state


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
    "gdocs_change_list_apply": {"changes": [{"op": "replace", "find": "beta", "text": "NEW"}]},
}


@pytest.fixture(params=[*COLD_READ_COMMANDS, *COLD_READ_TOOLS])
def cold_read_line(request, google, run_command, run_mcp_tool):
    """Run one command or MCP tool on the doc, and give its cold_read line."""

    def run() -> str | None:
        if request.param in COLD_READ_COMMANDS:
            out = run_command(request.param, google.doc_id, *COLD_READ_COMMANDS[request.param]).out
        else:
            out = run_mcp_tool(request.param, doc_id_or_url=google.doc_id, **COLD_READ_TOOLS[request.param])
        assert out.get("output_state") in ("ok", "applied"), out
        return out.get("cold_read")

    return run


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
def test_a_result_says_when_a_cold_read_is_due(google, cold_read_line, header, saved, due) -> None:
    google.add(google.text(header + "Some beta.\n"))
    _save_cold_read(google.doc_id if saved else "Another", saved or "")
    line = cold_read_line()
    assert isinstance(line, str) and line if due else line is None, line


@pytest.mark.parametrize("record", [None, "not JSON"], ids=["no_folder_of_records", "unusable_record"])
def test_a_cold_read_that_can_not_be_checked_fails_no_command(google, cold_read_line, record) -> None:
    google.add(google.text(HEADER + "Some beta.\n"))
    if record:
        _save_cold_read(google.doc_id, "")
        (Path(os.environ["HOME"]) / f".local/state/nn-agents/cold_reads/{google.doc_id}.json").write_text(record)
    assert cold_read_line() is None


def test_check_cold_read_takes_a_suggested_deletion_as_accepted(folder, run_command) -> None:
    doc = folder.add(folder.text(HEADER + "Kept. "), folder.text(MORE, deleted_by="suggest.a"), folder.text("\n"), title="Page")
    doc.drive = {"parents": [folder.nn_folder_id]}
    _save_cold_read(folder.doc_id, "Kept.\n")
    assert run_command("check_cold_read", folder.doc_id).state == "current"
    _save_cold_read(folder.doc_id, "Kept. " + MORE + "\n")
    assert run_command("check_cold_read", folder.doc_id).state == "changed"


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


def test_auth_status_checks_when_the_sign_in_expires_with_google_only(google, run_command, monkeypatch) -> None:
    from nn_gdocs import agent_oauth_tokens  # imported here, because the google fixture imports nn_gdocs afresh

    (token_file,) = Path(os.environ["NN_GDOCS_CONFIG_DIR"], "tokens").iterdir()
    token_file.write_text(json.dumps(json.loads(token_file.read_text()) | {"token_uri": "https://example.com/token"}))
    answer = {"access_token": "made-up-new", "expires_in": 3600, "token_type": "Bearer"}
    asked = []

    def answer_check(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.host)
        return httpx.Response(200, json=answer)

    real_check = agent_oauth_tokens.refresh_token_expires_in
    client = httpx.Client(transport=httpx.MockTransport(answer_check))
    refreshed = SimpleNamespace(status=200, headers={}, data=json.dumps(answer).encode())
    monkeypatch.setattr("nn_gdocs.agent_oauth_tokens.Request", lambda: lambda *_args, **_more: refreshed)
    monkeypatch.setattr("nn_gdocs.nn_gdocs__cli.refresh_token_expires_in", lambda account: real_check(account, http_client=client))
    result = run_command("auth", "status")
    assert asked and all(host.endswith(".googleapis.com") for host in asked), asked
    assert "made-up-" not in json.dumps(result.out) + result.stderr


def test_whoami_gives_the_account_and_its_email(google, run_command, run_mcp_tool) -> None:
    out = run_command("auth", "whoami").out
    assert (out["account"], out["email"]) == ("claude", "agent@example.com") == tuple(run_mcp_tool("gdocs_whoami")[k] for k in ("account", "email"))
