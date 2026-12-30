"""tools__contract, section 2: text that occurs more than once, and text to find that is empty, for the commands that find text in a doc.

Also section 8 on text to find that holds the mark of a smart chip."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import pytest

HEADER = "Owner: x · #edit\n"
SUGGEST_HEADER = "Owner: x · #suggest\n"
URL = "https://example.com/"


@dataclass(frozen=True)
class FindingCommand:
    """A command that finds "beta" in a doc, and what it makes of it."""

    name: str
    options: dict[str, str]
    tool_arguments: dict[str, str]
    result: str
    suggests: bool = False
    has_dry_run: bool = True

    def argv(self, doc_id: str) -> list[str]:
        return [self.name, doc_id, *(part for option in self.options.items() for part in option)]

    @property
    def tool(self) -> str | None:
        """Its MCP tool, if it has one."""
        return {"edit-replace": "gdocs_edit_replace", "suggest-insert": "gdocs_suggest_insert"}.get(self.name)


def _replace(name: str, **more: Any) -> FindingCommand:
    return FindingCommand(name, {"--find": "beta", "--replace": "NEW"}, {"find": "beta", "replace": "NEW"}, "NEW", **more)


def _insert(name: str, **more: Any) -> FindingCommand:
    return FindingCommand(name, {"--after": "beta", "--text": "NEW"}, {"after": "beta", "text": "NEW"}, "betaNEW", **more)


COMMANDS = [
    _replace("edit-replace"),
    _replace("suggest-replace", suggests=True),
    _insert("edit-insert"),
    _insert("suggest-insert", suggests=True),
    FindingCommand("edit-link", {"--text": "beta", "--url": URL}, {"text": "beta", "url": URL}, f"[beta]({URL})"),
    FindingCommand("comment", {"--quote": "beta", "--text": "Why?"}, {"quote": "beta", "text": "Why?"}, "{beta: Why?}beta", suggests=True, has_dry_run=False),
]
each_command = pytest.mark.parametrize("command", COMMANDS, ids=lambda c: c.name)


@each_command
@pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER], ids=["edit_doc", "suggest_doc"])
def test_text_that_occurs_more_than_once_is_refused_with_the_number_of_matches(google, run_command, run_mcp_tool, command, header) -> None:
    doc = google.add(google.text(header), google.text("A beta and beta.\n" + "More beta.\n" * 5))
    before = doc.snapshot()
    result = run_command(*command.argv(google.doc_id))
    assert (result.state, result.exit_code) == ("refused", 1), result
    assert re.search(r"\b7\b", result.reasons), result.reasons
    if command.tool:
        tool_result = run_mcp_tool(command.tool, doc_id_or_url=google.doc_id, **command.tool_arguments)
        assert tool_result.get("output_state") == "refused", tool_result
        assert re.search(r"\b7\b", "\n".join(tool_result["reasons"])), tool_result
    assert doc.snapshot() == before


def _marked_matches(shown: str) -> list[tuple[str, str]]:
    """The numbered words around each "beta" that has a mark on both sides, whatever the mark is."""
    return re.findall(r"\b(before\d) [^\w\s]+beta[^\w\s]+ (after\d)\b", shown)


@each_command
@pytest.mark.parametrize(("matches", "shown"), [(7, 3), (2, 2)])
def test_the_refusal_marks_the_first_three_matches_and_names_both_ways_forward(google, run_command, run_mcp_tool, command, matches, shown) -> None:
    google.add(google.text(HEADER), google.text("".join(f"Line before{n} beta after{n} it.\n" for n in range(1, matches + 1))))
    expected = [(f"before{n}", f"after{n}") for n in range(1, shown + 1)]
    reasons = [run_command(*command.argv(google.doc_id)).reasons]
    if command.tool:
        reasons.append("\n".join(run_mcp_tool(command.tool, doc_id_or_url=google.doc_id, **command.tool_arguments)["reasons"]))
    for reason in reasons:
        assert _marked_matches(reason) == expected, reason
        assert re.search(r"\bmore\b.*\btext\b", reason) and re.search(r"\boccurrence\b", reason), reason


@pytest.mark.parametrize("command", [c for c in COMMANDS if c.has_dry_run], ids=lambda c: c.name)
def test_a_dry_run_writes_nothing(google, run_command, run_mcp_tool, command) -> None:
    doc = google.add(google.text(HEADER), google.text("One beta.\n"))
    before = doc.snapshot()
    if command.tool:
        out = run_mcp_tool(command.tool, doc_id_or_url=google.doc_id, dry_run=True, **command.tool_arguments)
    else:
        out = run_command(*command.argv(google.doc_id), "--dry-run").out
    assert (out["output_state"], out["changed"], out["dry_run"], out["revision_id"]) == ("ok", True, True, doc.revision_id), out
    assert doc.snapshot() == before and google.writes_received == 0


@pytest.mark.parametrize("command", [c for c in COMMANDS if c.has_dry_run], ids=lambda c: c.name)
def test_a_dry_run_refuses_repeated_text_too(google, run_command, run_mcp_tool, command) -> None:
    doc = google.add(google.text(HEADER), google.text("One beta.\nTwo beta.\n"))
    before = doc.snapshot()
    result = run_command(*command.argv(google.doc_id), "--dry-run")
    assert (result.state, result.exit_code) == ("refused", 1), result
    if command.tool:
        tool_result = run_mcp_tool(command.tool, doc_id_or_url=google.doc_id, dry_run=True, **command.tool_arguments)
        assert tool_result.get("output_state") == "refused", tool_result
    assert doc.snapshot() == before


@pytest.mark.parametrize(
    ("command", "through_mcp"),
    [*((command, False) for command in COMMANDS), *((command, True) for command in COMMANDS if command.tool)],
    ids=[*(command.name for command in COMMANDS), *(command.tool for command in COMMANDS if command.tool)],
)
@pytest.mark.parametrize("occurrence", [1, 2, 3])
def test_occurrence_picks_the_match_counted_from_one(google, run_command, run_mcp_tool, command, occurrence, through_mcp) -> None:
    doc = google.add(google.text(HEADER), google.text("One 😀 beta, two beta.\nThree beta.\n"))
    if through_mcp:
        out = run_mcp_tool(command.tool, doc_id_or_url=google.doc_id, occurrence=occurrence, **command.tool_arguments)
    else:
        out = run_command(*command.argv(google.doc_id), "--occurrence", str(occurrence)).out
    assert out.get("output_state") == "ok", out
    words = ["beta"] * 3
    words[occurrence - 1] = command.result
    assert doc.view() == HEADER + "One 😀 {}, two {}.\nThree {}.\n".format(*words)


@each_command
def test_an_occurrence_past_the_last_match_is_not_found(google, run_command, run_mcp_tool, command) -> None:
    doc = google.add(google.text(HEADER), google.text("One beta, two beta.\n"))
    before = doc.snapshot()
    result = run_command(*command.argv(google.doc_id), "--occurrence", "3")
    assert (result.state, result.exit_code) == ("not_found", 1), result
    assert "only 2 times" in result.reasons, result
    if command.tool:
        tool_result = run_mcp_tool(command.tool, doc_id_or_url=google.doc_id, occurrence=3, **command.tool_arguments)
        assert tool_result.get("output_state") == "not_found" and "only 2 times" in "\n".join(tool_result["reasons"]), tool_result
    assert doc.snapshot() == before


@each_command
@pytest.mark.parametrize("occurrence", [0, -1])
def test_an_occurrence_below_one_is_an_error(google, run_command, run_mcp_tool, command, occurrence) -> None:
    doc = google.add(google.text(HEADER), google.text("One beta.\n"))
    before = doc.snapshot()
    result = run_command(*command.argv(google.doc_id), f"--occurrence={occurrence}")
    assert (result.state, result.exit_code) == ("error", 2), result
    if command.tool:
        tool_result = run_mcp_tool(command.tool, doc_id_or_url=google.doc_id, occurrence=occurrence, **command.tool_arguments)
        assert "raised" in tool_result, tool_result
    assert doc.snapshot() == before


@each_command
def test_empty_text_to_find_is_an_error(google, run_command, run_mcp_tool, command) -> None:
    doc = google.add(google.text("One\ntwo words\n"))
    before = doc.snapshot()
    result = run_command(*["" if part == "beta" else part for part in command.argv(google.doc_id)])
    assert (result.state, result.exit_code) == ("error", 2), result
    if command.tool:
        tool_arguments = {name: "" if value == "beta" else value for name, value in command.tool_arguments.items()}
        tool_result = run_mcp_tool(command.tool, doc_id_or_url=google.doc_id, **tool_arguments)
        assert "raised" in tool_result, tool_result
    assert doc.snapshot() == before


def test_empty_text_to_find_is_invalid_in_a_doc_change_list(google, run_mcp_tool) -> None:
    doc = google.add(google.text("One\ntwo words\n"))
    before = doc.snapshot()
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[{"op": "replace", "find": "", "text": "x"}])
    assert [change["status"] for change in out["changes"]] == ["invalid"] and doc.snapshot() == before, out


@pytest.mark.parametrize("nothing", ["", " "], ids=["empty", "only_whitespace"])
def test_a_section_without_words_is_an_error(google, run_command, run_mcp_tool, nothing) -> None:
    google.add(google.text("First part\n", style="HEADING_1"), google.text("A beta.\n"))
    result = run_command("read", google.doc_id, "--section", nothing)
    assert (result.state, result.exit_code) == ("error", 2), result
    assert "raised" in run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id, section=nothing)


@each_command
def test_words_with_a_pending_deletion_are_not_a_match(google, run_command, command) -> None:
    doc = google.add(google.text(HEADER), google.text("Old "), google.text("beta", deleted_by="suggest.a"), google.text(", new beta.\n"))
    doc.add_thread("suggestion", "suggest.a", "Reviewer")
    result = run_command(*command.argv(google.doc_id))
    assert result.state == "ok", result
    assert doc.view() == f"{HEADER}Old , new {command.result}.\n"


@each_command
def test_words_with_a_pending_insertion_count_only_for_a_suggestion_or_comment(google, run_command, command) -> None:
    doc = google.add(google.text(HEADER), google.text("Added "), google.text("beta", inserted_by="suggest.a"), google.text(", old beta.\n"))
    doc.add_thread("suggestion", "suggest.a", "Reviewer")
    before = doc.snapshot()
    result = run_command(*command.argv(google.doc_id))
    if command.suggests:
        assert result.state == "refused" and re.search(r"\b2\b", result.reasons), result
        assert doc.snapshot() == before
    else:
        assert result.state == "ok", result
        assert doc.view(accepted=False) == f"{HEADER}Added , old {command.result}.\n"


@pytest.mark.parametrize("command", [c for c in COMMANDS if c.name in ("edit-replace", "edit-insert")], ids=lambda c: c.name)
def test_an_edit_that_becomes_a_suggestion_counts_pending_insertions(google, run_command, command) -> None:
    doc = google.add(google.text(SUGGEST_HEADER), google.text("Added "), google.text("beta", inserted_by="suggest.a"), google.text(", old beta.\n"))
    doc.add_thread("suggestion", "suggest.a", "Reviewer")
    before = doc.snapshot()
    result = run_command(*command.argv(google.doc_id))
    assert result.state == "refused" and re.search(r"\b2\b", result.reasons), result
    assert doc.snapshot() == before


@pytest.mark.parametrize(
    "change",
    [
        {"op": "replace", "find": "beta", "text": "NEW"},
        {"op": "insert_after", "find": "beta", "text": "NEW"},
        {"op": "comment", "find": "beta", "text": "Why?"},
    ],
    ids=lambda c: c["op"],
)
def test_a_doc_change_list_reports_repeated_text_as_ambiguous(google, run_mcp_tool, change) -> None:
    doc = google.add(google.text(HEADER), google.text("One beta, two beta.\n"))
    before = doc.snapshot()
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[change])
    assert out["output_state"] == "refused" and out["changes"][0]["status"] == "ambiguous", out
    assert doc.snapshot() == before
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[{**change, "occurrence": 2}])
    assert out["output_state"] == "applied", out
    new = {"replace": "NEW", "insert_after": "betaNEW", "comment": "{beta: Why?}beta"}[change["op"]]
    assert doc.view() == f"{HEADER}One beta, two {new}.\n"


def test_edit_link_never_counts_a_pending_insertion_even_when_it_suggests(google, run_command, run_mcp_tool) -> None:
    doc = google.add(google.text(SUGGEST_HEADER), google.text("Added "), google.text("beta", inserted_by="suggest.a"), google.text(", old beta.\n"))
    doc.add_thread("suggestion", "suggest.a", "Reviewer")
    result = run_command("edit-link", google.doc_id, "--text", "beta", "--url", URL)
    assert (result.state, result.out["write_mode"]) == ("ok", "SUGGEST"), result
    assert doc.view() == f"{SUGGEST_HEADER}Added beta, old [beta]({URL}).\n"


@pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER], ids=["edit_doc", "suggest_doc"])
def test_edit_links_occurrence_skips_pending_insertions(google, run_command, header) -> None:
    doc = google.add(google.text(header), google.text("beta", inserted_by="suggest.a"), google.text(" one beta, two beta.\n"))
    doc.add_thread("suggestion", "suggest.a", "Reviewer")
    argv = ["edit-link", google.doc_id, "--text", "beta", "--url", URL]
    repeated = run_command(*argv)
    assert repeated.state == "refused" and re.search(r"\b2\b", repeated.reasons), repeated
    assert run_command(*argv, "--occurrence", "3").state == "not_found"
    assert run_command(*argv, "--occurrence", "2").state == "ok"
    assert doc.view() == f"{header}beta one beta, two [beta]({URL}).\n"


def _replace_occurrence(google, run_command, find: str, occurrence: int | None = None):
    return run_command("edit-replace", google.doc_id, "--find", find, "--replace", "NEW", *([f"--occurrence={occurrence}"] if occurrence else []))


def test_matches_that_overlap_count_one_by_one(google, run_command) -> None:
    doc = google.add(google.text(HEADER + "banana and analysis.\n"))
    repeated = _replace_occurrence(google, run_command, "ana")
    assert repeated.state == "refused" and re.search(r"\b3\b", repeated.reasons), repeated
    assert _replace_occurrence(google, run_command, "ana", 2).state == "ok" and doc.text() == HEADER + "banNEW and analysis.\n"


def test_a_match_that_can_not_be_changed_still_counts(google, run_command) -> None:
    doc = google.add(google.text(HEADER + "red "), google.text("X", deleted_by="suggest.a"), google.text("fox and red fox.\n"))
    doc.add_thread("suggestion", "suggest.a", "Reviewer")
    before = doc.snapshot()
    assert _replace_occurrence(google, run_command, "red fox").state == "refused" and doc.snapshot() == before
    assert _replace_occurrence(google, run_command, "red fox", 1).state == "error" and doc.snapshot() == before
    assert _replace_occurrence(google, run_command, "red fox", 2).state == "ok" and doc.view() == HEADER + "red fox and NEW.\n"


def test_the_lines_of_a_table_of_contents_do_not_count(google, run_command) -> None:
    contents = google.table_of_contents(google.text("Budget\n"))
    doc = google.add(google.text(HEADER), contents, google.text("Budget\n", style="HEADING_1"), google.text("See Budget.\n"))
    assert _replace_occurrence(google, run_command, "Budget", 2).state == "ok"
    assert doc.text() == HEADER + "Budget\nBudget\nSee NEW.\n"


@pytest.mark.parametrize(("matches", "shown"), [(7, 3), (2, 2)])
def test_a_doc_change_list_marks_the_first_three_matches_in_the_changes_matches(google, run_mcp_tool, matches, shown) -> None:
    google.add(google.text(HEADER), google.text("".join(f"Line before{n} beta after{n} it.\n" for n in range(1, matches + 1))))
    change = {"op": "replace", "find": "beta", "text": "NEW"}
    (entry,) = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[change])["changes"]
    assert entry["status"] == "ambiguous", entry
    assert [_marked_matches(match) for match in entry["matches"]] == [[(f"before{n}", f"after{n}")] for n in range(1, shown + 1)], entry


# The mark of a smart chip, <chip: WORDS>, which read shows but which isn't text in the doc.

CHIP = "<chip: Jan 5>"


def _finding(command: FindingCommand, words: str) -> FindingCommand:
    """The same command, looking for other words than beta."""
    options, arguments = ({name: words if value == "beta" else value for name, value in old.items()} for old in (command.options, command.tool_arguments))
    return FindingCommand(command.name, options, arguments, command.result.replace("beta", words))


def _speaks_of_a_chip(reason: str) -> bool:
    return bool(re.search(r"\bchip", reason.replace(CHIP, "")))


@pytest.mark.parametrize(("command", "words"), list(zip(COMMANDS, [CHIP, f"Due {CHIP}, then"] * 3, strict=True)), ids=[c.name for c in COMMANDS])
def test_the_mark_of_a_real_chip_is_no_text_to_find(google, run_command, run_mcp_tool, command, words) -> None:
    doc = google.add(google.text(HEADER + "Due "), google.chip("dateElement", "Jan 5"), google.text(", then.\n"))
    before, looking = doc.snapshot(), _finding(command, words)
    result = run_command(*looking.argv(google.doc_id))
    assert (result.state, result.exit_code) == ("error", 2) and _speaks_of_a_chip(result.reasons), result
    if command.tool:
        out = run_mcp_tool(command.tool, doc_id_or_url=google.doc_id, **looking.tool_arguments)
        assert _speaks_of_a_chip(out.get("raised", "")), out
    assert doc.snapshot() == before and google.writes_received == 0


@pytest.mark.parametrize(
    "change",
    [
        {"op": "replace", "text": "NEW"},
        {"op": "insert_after", "text": "NEW"},
        {"op": "insert_before", "text": "NEW"},
        {"op": "comment", "text": "Why?"},
        {"op": "paragraph_kind_set", "kind": "h2"},
        {"op": "table_row_insert", "cells": ["a", "b"]},
    ],
    ids=lambda change: change["op"],
)
def test_the_mark_of_a_real_chip_makes_only_its_change_in_a_list_invalid(google, run_mcp_tool, change) -> None:
    table = google.table(["Name", "State"], ["Due X", "on"])
    place = next(i for i, token in enumerate(table) if token.get("unit") == "X")
    table[place : place + 1] = google.chip("dateElement", "Jan 5")
    doc = google.add(google.text(HEADER), table, google.text("End.\n"))
    changes = [change | {"find": f"Due {CHIP}"}, {"op": "replace", "find": "End", "text": "Fin"}]
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=changes)
    assert [entry["status"] for entry in out["changes"]] == ["invalid", "applied"] and _speaks_of_a_chip(out["changes"][0]["reason"]), out
    assert doc.text_with_chips() == HEADER + "Name\nState\nDue ⟨Jan 5⟩\non\nFin.\n" and not doc.comments


@each_command
def test_a_match_with_a_real_chip_in_its_middle_is_an_error_that_shows_the_chip(google, run_command, run_mcp_tool, command) -> None:
    doc = google.add(google.text(HEADER + "Due "), google.chip("dateElement", "Jan 5"), google.text(", then.\n"))
    before, looking = doc.snapshot(), _finding(command, "Due , then")
    result = run_command(*looking.argv(google.doc_id))
    assert (result.state, result.exit_code) == ("error", 2) and CHIP in result.reasons, result
    if command.tool:
        out = run_mcp_tool(command.tool, doc_id_or_url=google.doc_id, **looking.tool_arguments)
        assert CHIP in out.get("raised", ""), out
    assert doc.snapshot() == before and google.writes_received == 0


@pytest.mark.parametrize("change", [{"op": "replace", "text": "NEW"}, {"op": "comment", "text": "Why?"}], ids=lambda change: change["op"])
def test_a_match_with_a_real_chip_in_its_middle_makes_only_its_change_in_a_list_invalid(google, run_mcp_tool, change) -> None:
    doc = google.add(google.text(HEADER + "Due "), google.chip("dateElement", "Jan 5"), google.text(", then.\nEnd.\n"))
    changes = [change | {"find": "Due , then"}, {"op": "replace", "find": "End", "text": "Fin"}]
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=changes)
    assert [entry["status"] for entry in out["changes"]] == ["invalid", "applied"] and CHIP in out["changes"][0]["reason"], out
    assert doc.text_with_chips() == HEADER + "Due ⟨Jan 5⟩, then.\nFin.\n" and not doc.comments


@each_command
def test_a_typed_mark_is_found_as_text_and_a_real_chip_does_not_count(google, run_command, command) -> None:
    doc = google.add(google.text(HEADER + "Real "), google.chip("dateElement", "Jan 5"), google.text(f", typed {CHIP}.\n"))
    looking = _finding(command, CHIP)
    result = run_command(*looking.argv(google.doc_id))
    assert result.state == "ok", result
    assert doc.view() == f"{HEADER}Real , typed {looking.result}.\n" and "Real ⟨Jan 5⟩, typed" in doc.text_with_chips()


@pytest.mark.parametrize(
    ("change", "after"), [({"op": "replace", "text": "NEW"}, "NEW"), ({"op": "insert_after", "text": " NEW"}, f"{CHIP} NEW")], ids=["replace", "insert_after"]
)
def test_a_typed_mark_beside_a_real_chip_is_the_only_match_in_a_doc_change_list(google, run_mcp_tool, change, after) -> None:
    doc = google.add(google.text(HEADER + "Real "), google.chip("dateElement", "Jan 5"), google.text(f", typed {CHIP}.\n"))
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=[change | {"find": CHIP}])
    assert (out["output_state"], doc.text_with_chips()) == ("applied", f"{HEADER}Real ⟨Jan 5⟩, typed {after}.\n"), out


@each_command
def test_words_beside_a_chip_are_found_and_the_chip_stays(google, run_command, command) -> None:
    doc = google.add(google.text(HEADER + "See beta"), google.chip("dateElement", "Jan 5"), google.text(", then.\n"))
    result = run_command(*command.argv(google.doc_id))
    assert result.state == "ok", result
    assert doc.view() == f"{HEADER}See {command.result}, then.\n" and "⟨Jan 5⟩, then.\n" in doc.text_with_chips()
