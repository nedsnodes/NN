"""tools__contract, section 4: paragraph_kind_set, insert_before and ends_list in a doc_change_list."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

HEADER = "Owner: x · #edit · #last_edit: 2026-01-02T03:04Z\n"
SUGGEST_HEADER = "Owner: x · #suggest\n"
HEADERS = pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER], ids=["edit", "suggest"])


@pytest.fixture
def apply(google, run_command, tmp_path):
    """Apply a doc_change_list to the doc; the result is the command's output."""

    def run(*changes: dict, **options: str):
        file = tmp_path / "changes.json"
        file.write_text(json.dumps(changes), encoding="utf-8")
        flags = [part for name, value in options.items() for part in (f"--{name}", value)]
        return run_command("doc_change_list_apply", google.doc_id, "--changes", str(file), *flags)

    return run


def _set(find: str, kind: str, **more: int) -> dict:
    return {"op": "paragraph_kind_set", "find": find, "kind": kind, **more}


def _statuses(result) -> list[str]:
    return [change["status"] for change in result.out["changes"]]


def _doc(google, *parts, header: str = HEADER):
    return google.add(google.text(header + "Above.\n"), *parts, google.text("Below.\n"))


@HEADERS
@pytest.mark.parametrize("kind, shown", [("h1", "h1"), ("h6", "h6"), ("bullet", "bullet"), ("normal_text", "text")])
@pytest.mark.parametrize("old", ["text", "heading", "bullet", "nested bullet", "number", "heading with a bullet"])
def test_a_paragraph_gets_its_new_kind_and_keeps_its_words_links_and_comments(google, apply, run_mcp_tool, header, old, kind, shown) -> None:
    bullet = {"heading with a bullet": True}.get(old, old if old in ("bullet", "nested bullet", "number") else False)
    more = {"bullet": bullet, "style": "HEADING_2" if "heading" in old else None}
    doc = _doc(google, google.text("See ", **more), google.text("Anna", link="https://example.com/a", **more), google.text(" today.\n", **more), header=header)
    assert run_mcp_tool("gdocs_comment", doc_id_or_url=google.doc_id, quote="Anna", text="Who?")["output_state"] == "ok"
    before = doc.text()
    result = apply(_set("Anna", kind))
    expected = "nested bullet" if (old, kind) == ("nested bullet", "bullet") else shown
    assert result.state == "applied" and _statuses(result) == ["applied"], result
    assert doc.lines()[1:] == [("text", "Above."), (expected, "See Anna today."), ("text", "Below.")]
    assert result.out["changed"] == (expected != old)
    assert doc.text(accepted=True) == before
    if header == SUGGEST_HEADER:
        assert bool(result.out["changes"][0].get("suggestion_ids")) == result.out["changed"], result
        assert doc.lines(accepted=False)[2][0] == {"text": "text", "heading": "h2", "heading with a bullet": "h2 bullet"}.get(old, old)
    linked = [t["unit"] for t in doc.tabs[0].tokens if t["kind"] == "char" and "link" in t["text_style"]]
    assert "".join(linked) == "Anna" and "{Anna: Who?}" in doc.view(), doc.view()


@HEADERS
def test_text_below_a_nested_item_becomes_a_bullet_at_the_top_level(google, apply, header) -> None:
    doc = _doc(google, google.text("one\n", bullet=True), google.text("two\n", bullet="nested bullet"), google.text("Plan\n"), header=header)
    assert apply(_set("Plan", "bullet")).state == "applied"
    assert doc.lines()[2:-1] == [("bullet", "one"), ("nested bullet", "two"), ("bullet", "Plan")] and doc.wrong_indents() == [], doc.lines()
    if header == SUGGEST_HEADER:
        assert doc.lines(accepted=False)[2:-1] == [("bullet", "one"), ("nested bullet", "two"), ("text", "Plan")] and doc.wrong_indents(accepted=False) == []


@pytest.mark.parametrize(
    ("header", "above"),
    [(HEADER, [("number", "one"), ("nested number", "two")]), (SUGGEST_HEADER, [("number", "one")])],
    ids=["below_a_nested_one", "below_a_top_level_one_suggested"],
)
def test_a_nested_numbered_item_becomes_a_bullet_at_the_top_level(google, apply, header, above) -> None:
    items = [google.text(f"{words}\n", bullet=kind) for kind, words in [*above, ("nested number", "three")]]
    doc = _doc(google, *items, header=header)
    assert apply(_set("three", "bullet")).state == "applied"
    assert doc.lines()[2:-1] == [*above, ("bullet", "three")] and doc.wrong_indents() == [], (doc.lines(), doc.wrong_indents())
    if header == SUGGEST_HEADER:
        assert doc.lines(accepted=False)[2:-1] == [*above, ("nested number", "three")] and doc.wrong_indents(accepted=False) == []


@pytest.mark.parametrize(
    ("header", "style", "old", "kind", "new"),
    [(HEADER, None, "nested bullet", "h2", "h2"), (SUGGEST_HEADER, "HEADING_2", "h2 nested bullet", "bullet", "nested bullet")],
    ids=["item", "heading_suggested"],
)
def test_a_nested_item_gets_its_new_kind_below_a_marked_line_that_is_put_above_it(google, apply, header, style, old, kind, new) -> None:
    doc = _doc(google, google.text("one\n", bullet=True), google.text("two\n", bullet="nested bullet", style=style), header=header)
    assert apply(_set("two", kind), {"op": "insert_before", "find": "two", "text": "- New\n"}).state == "applied"
    lines = doc.lines()
    assert doc.matches([*lines[:2], ("bullet", "one"), ("any", "New"), (new, "two"), lines[-1]]), (lines, doc.wrong_indents())
    if header == SUGGEST_HEADER:
        assert doc.lines(accepted=False)[2:-1] == [("bullet", "one"), (old, "two")] and doc.wrong_indents(accepted=False) == []


@HEADERS
def test_a_new_kind_goes_with_changes_around_it_and_in_its_words(google, apply, header) -> None:
    doc = _doc(google, google.text("Ask Anna today.\n"), header=header)
    result = apply(
        {"op": "replace", "find": "Ask", "text": "Tell"},
        _set("today", "h2"),
        {"op": "insert_before", "find": "Ask Anna", "text": "A line above.\n"},
        {"op": "insert_after", "find": "today.", "text": "\nA line below."},
        {"op": "comment", "find": "today", "text": "Why?"},
    )
    assert result.state == "applied", result
    assert doc.lines()[2:-1] == [("text", "A line above."), ("h2", "Tell Anna today."), ("text", "A line below.")]
    if header == SUGGEST_HEADER:
        assert doc.lines(accepted=False)[2:-1] == [("text", "Ask Anna today.")]


@HEADERS
def test_a_line_above_a_paragraph_that_becomes_a_bullet_or_loses_one_is_normal_text(google, apply, header) -> None:
    doc = _doc(google, google.text("one\n"), google.text("Between.\n"), google.text("two\n", bullet=True), header=header)
    result = apply(
        _set("one", "bullet"),
        {"op": "insert_before", "find": "one", "text": "New one.\n"},
        _set("two", "normal_text"),
        {"op": "insert_before", "find": "two", "text": "New two.\n"},
    )
    assert result.state == "applied", result
    assert doc.lines()[2:-1] == [("text", "New one."), ("bullet", "one"), ("text", "Between."), ("text", "New two."), ("text", "two")]


@HEADERS
@pytest.mark.parametrize("old, kind", [(old, kind) for old in ("bullet", "nested bullet", "number") for kind in ("h2", "bullet", "normal_text")])
@pytest.mark.parametrize(
    "new_line",
    [
        {"op": "insert_after", "find": "Plan", "text": "\nNew."},
        {"op": "replace", "find": "an", "text": "an\nNew."},
        {"op": "insert_after", "find": "Plan\n", "text": "New.\n"},
    ],
    ids=["insert", "replace", "whole line"],
)
@pytest.mark.parametrize("is_first", [True, False])
def test_a_new_line_below_an_item_that_leaves_its_list_is_normal_text(google, apply, header, old, kind, new_line, is_first) -> None:
    doc = _doc(google, google.text("Plan\n", bullet=old), google.text("Next\n", bullet=old), header=header)
    changes = [_set("P", kind), new_line]
    result = apply(*(changes if is_first else reversed(changes)))
    stays = kind == "bullet" and old != "number"
    first = old if stays else {"normal_text": "text"}.get(kind, kind)
    assert result.state == "applied", result
    lines = doc.lines()
    new = "any" if old == "nested bullet" else old if stays else "text"
    assert doc.matches([*lines[:2], (first, "Plan"), (new, "New."), (old, "Next"), lines[-1]]), (lines, doc.wrong_indents())


@pytest.mark.parametrize(
    "other",
    [
        _set("words here", "h3"),
        {"op": "replace", "find": "Some words", "text": "- Some words"},
        {"op": "replace", "find": "Some words here.", "text": "## Some words here."},
        {"op": "replace", "find": "here.\n", "text": ""},
        {"op": "replace", "find": "here.\nBel", "text": "here. Bel"},
        {"op": "replace", "find": "Above.\n", "text": "New above.\n"},
        {"op": "replace", "find": "ve.\n", "text": ""},
        {"op": "insert_after", "find": "words", "text": "\nand"},
        {"op": "replace", "find": "words here", "text": "words\nhere"},
        {"op": "insert_after", "find": "here", "text": "\nand"},
        {"op": "insert_before", "find": "Some words", "text": "- New "},
    ],
    ids=[
        "same op",
        "bullet mark",
        "heading mark",
        "line break",
        "line break and more",
        "whole line above",
        "end of the line above",
        "split",
        "split of the text found",
        "split behind it",
        "mark in front",
    ],
)
@pytest.mark.parametrize("is_first", [True, False])
def test_a_second_change_of_the_kind_or_the_line_break_overlaps(google, apply, other, is_first) -> None:
    _doc(google, google.text("Some words here.\n"))
    changes = [_set("here", "h2"), other]
    result = apply(*(changes if is_first else reversed(changes)))
    assert result.state == "partly_applied" and _statuses(result) == ["applied", "overlaps_other_change"], result


def test_what_can_not_get_a_kind_is_refused(google, apply) -> None:
    doc = google.add(google.text(HEADER + "One.\nTwo.\n"), google.table(["Name", "State"], ["alpha", "on"]), google.text("Last.\n"))
    before = doc.text()
    result = apply(_set("One.\nTwo", "h1"), _set("alpha", "h1"), _set("One", "text"), _set("Three", "h1"))
    assert result.state == "refused" and _statuses(result) == ["invalid", "invalid", "invalid", "not_found"], result
    assert "one paragraph" in result.out["changes"][0]["reason"] and "table cell" in result.out["changes"][1]["reason"]
    assert "normal_text" in result.out["changes"][2]["reason"], result
    assert doc.text() == before


@pytest.mark.parametrize(("find", "new"), [("Above.\n", ""), ("Above.\nSome", "Some")], ids=["the_line_alone", "with_words_below_it_that_stay"])
def test_a_line_above_can_go_while_a_paragraph_gets_its_kind(google, apply, find, new) -> None:
    doc = _doc(google, google.text("Some words here.\n"))
    result = apply({"op": "replace", "find": find, "text": new}, _set("Some", "h2"))
    assert result.state == "applied" and doc.lines()[1:] == [("h2", "Some words here."), ("text", "Below.")], (result, doc.lines())


def test_a_new_line_above_a_paragraph_that_starts_with_a_chip_is_normal_text(google, apply) -> None:
    doc = _doc(google, google.chip("dateElement", "Jan 5"), google.text(" is due.\n"))
    result = apply(_set("due", "h2"), {"op": "insert_after", "find": "Above.\n", "text": "New line.\n"})
    assert result.state == "applied" and doc.lines()[2:4] == [("text", "New line."), ("h2", " is due.")], (result, doc.lines())


def test_a_paragraph_beside_a_code_block(google, apply) -> None:
    doc = _doc(google, google.text("\ue907uv sync\n\ue907Text.\n"))
    result = apply(_set("uv sync", "h2"), _set("Text.", "h3"), {"op": "insert_before", "find": "Text.", "text": "New.\n"})
    assert _statuses(result) == ["invalid", "applied", "applied"] and "code block" in result.out["changes"][0]["reason"], result
    assert [(kind, words.strip("\ue907")) for kind, words in doc.lines()[2:-1]] == [("text", "uv sync"), ("text", "New."), ("h3", "Text.")], doc.lines()


@pytest.mark.parametrize("kind", ["h2", "bullet"])
def test_a_second_suggestion_of_a_kind_is_refused_while_the_first_is_pending(google, apply, kind) -> None:
    _doc(google, google.text("Some words.\n"), header=SUGGEST_HEADER)
    assert apply(_set("Some", "h2")).state == "applied"
    result = apply(_set("Some", kind))
    assert result.state == "refused" and _statuses(result) == ["overlaps_pending_suggestion"], result
    assert all(command in result.out["changes"][0]["reason"] for command in ("delete-suggestion", "reply")), result


@pytest.mark.parametrize("suggested", ["words", "break inserted", "break deleted", "break above inserted", "break above deleted"])
def test_a_kind_beside_a_pending_suggestion_is_refused(google, apply, suggested) -> None:
    parts = {
        "words": [google.text("Some "), google.text("words", inserted_by="suggest.a"), google.text(" here.\n")],
        "break inserted": [google.text("Some words"), google.text("\n", inserted_by="suggest.a"), google.text(" here.\n")],
        "break deleted": [google.text("Some words"), google.text("\n", deleted_by="suggest.a"), google.text("here.\n")],
        "break above inserted": [google.text("Before"), google.text("\n", inserted_by="suggest.a"), google.text("Some words here.\n")],
        "break above deleted": [google.text("Before"), google.text("\n", deleted_by="suggest.a"), google.text("Some words here.\n")],
    }[suggested]
    _doc(google, *parts, header=SUGGEST_HEADER)
    result = apply(_set("words" if suggested == "words" else "Some", "h2"))
    assert _statuses(result) == ["overlaps_pending_suggestion"] and result.state == "refused", result


def test_a_paragraph_that_starts_with_a_tab_gets_no_bullet(google, apply) -> None:
    _doc(google, google.text("\tSome words.\n"))
    result = apply(_set("Some", "bullet"))
    assert _statuses(result) == ["invalid"] and "delete the tab first, in a list of its own" in result.out["changes"][0]["reason"], result
    assert apply(_set("Some", "h2")).state == "applied"


@HEADERS
@pytest.mark.parametrize("new, kind", [("## Roadmap", "h2"), ("- Roadmap", "bullet")])
def test_a_new_line_above_one_that_a_replace_gives_a_mark_is_normal_text(google, apply, header, new, kind) -> None:
    doc = _doc(google, google.text("Plan\n"), header=header)
    result = apply({"op": "replace", "find": "Plan", "text": new}, {"op": "insert_before", "find": "Plan", "text": "Intro\n"})
    assert result.state == "applied" and doc.lines()[2:-1] == [("text", "Intro"), (kind, "Roadmap")], (result, doc.lines())


def test_the_kind_that_a_paragraph_has_already_is_not_written(google, apply) -> None:
    doc = _doc(google, google.text("Part\n", style="HEADING_2"))
    result = apply(_set("Part", "h2"))
    assert result.state == "applied" and result.out["changed"] is False and google.writes_received == 0, result
    assert apply(_set("Part", "h3")).state == "applied" and ("h3", "Part") in doc.lines()


def test_a_header_line_gets_a_suggested_kind(google, apply) -> None:
    doc = _doc(google, header=SUGGEST_HEADER)
    result = apply(_set("Owner", "h1"), {"op": "replace", "find": "x ·", "text": "y ·"})
    assert result.state == "applied" and [c["write_mode"] for c in result.out["changes"]] == ["SUGGEST", "EDIT"], result
    assert doc.lines(accepted=False)[0] == ("text", "Owner: y · #suggest") and doc.lines()[0][0] == "h1"


def test_a_line_in_a_typed_code_block_gets_a_kind_only_when_asked_for(google, apply) -> None:
    doc = _doc(google, google.text("```\nmake test\nmake all\n```\n"))
    result = apply({"op": "replace", "find": "make test", "text": "# make test"}, _set("make all", "h2"))
    assert result.state == "applied", result
    assert doc.lines()[2:-1] == [("text", "```"), ("text", "# make test"), ("h2", "make all"), ("text", "```")]


@HEADERS
def test_ends_list_makes_new_lines_below_an_item_normal_text(google, apply, header) -> None:
    doc = _doc(google, google.text("an item\n", bullet=True), header=header)
    result = apply({"op": "insert_after", "find": "an item", "text": "\nPlain.", "ends_list": True})
    assert result.state == "applied" and doc.lines()[2:-1] == [("bullet", "an item"), ("text", "Plain.")], (result, doc.lines())


@HEADERS
@pytest.mark.parametrize("anchor", [{"op": "insert_after", "find": "one\n"}, {"op": "insert_before", "find": "two"}], ids=["after", "before"])
def test_ends_list_holds_for_whole_lines_between_two_items(google, apply, header, anchor) -> None:
    doc = _doc(google, google.text("one\ntwo\n", bullet=True), header=header)
    result = apply({**anchor, "text": "Plain.\n", "ends_list": True})
    assert result.state == "applied" and doc.lines()[2:-1] == [("bullet", "one"), ("text", "Plain."), ("bullet", "two")], (result, doc.lines())


@pytest.mark.parametrize(
    "change", [{"op": "insert_after", "find": "Top", "text": "\n"}, {"op": "replace", "find": "Top", "text": "New\n"}, {"op": "append", "text": "New\n"}]
)
def test_the_suggested_style_of_an_empty_line_is_in_the_suggestion_ids(google, apply, change) -> None:
    doc = google.add(google.text(SUGGEST_HEADER), google.text("Top\n", style="HEADING_2"))
    result = apply(change)
    pending = {suggestion for token in doc.tokens for suggestion in token.get("paragraph_changes", {})}
    assert result.state == "applied" and pending and pending <= set(result.out["changes"][0]["suggestion_ids"]), (result, pending)


@pytest.mark.parametrize("command", ["accept-suggestion", "reject-suggestion"])
@pytest.mark.parametrize("as_draft", [False, True], ids=["change_list", "draft"])
def test_the_ids_of_a_heading_that_becomes_text_and_loses_words_leave_nothing_pending(google, apply, run_command, tmp_path, as_draft, command) -> None:
    """The fake adds a suggestion of its own here, which resets the text style of the deleted words. The real Google does that in some such changes only."""
    doc = _doc(google, google.text("Old words here\n", style="HEADING_2"))
    if as_draft:
        file = Path(run_command("doc_draft_save", google.doc_id, "--dir", str(tmp_path / "draft")).out["draft"])
        file.write_text(file.read_text().replace("## Old words here", "words here"))
        result = run_command("doc_draft_apply", str(file), "--mode", "suggest")
    else:
        result = apply(_set("words", "normal_text"), {"op": "replace", "find": "Old ", "text": ""}, mode="suggest")
    assert result.state == "applied" and len(doc.suggestions) > 2, (result, doc.suggestions)
    for suggestion in {suggestion for change in result.out["changes"] for suggestion in change["suggestion_ids"]}:
        assert run_command(command, google.doc_id, "--suggestion-id", suggestion).state == "ok"
    line = ("text", "words here") if command == "accept-suggestion" else ("h2", "Old words here")
    assert doc.suggestions == [] and doc.lines()[1:] == doc.lines(accepted=False)[1:] == [("text", "Above."), line, ("text", "Below.")], doc.tokens


@pytest.mark.parametrize(
    ("style", "kind", "find", "new"),
    [
        (None, "h2", "bb", "[xx](https://example.com/new)"),
        ("HEADING_2", "normal_text", "bb", "xx"),
        ("HEADING_2", "bullet", "bb", "[xx](https://example.com/new)"),
        ("HEADING_2", "normal_text", "Aa ", ""),
    ],
    ids=["heading_and_new_link", "text_and_no_link", "bullet_and_new_link", "text_and_deleted_words"],
)
def test_rejecting_the_ids_of_a_new_kind_leaves_the_change_of_the_words_pending(google, apply, run_command, style, kind, find, new) -> None:
    parts = [google.text(words, style=style, link=link) for words, link in (("Aa ", None), ("bb", "https://example.com/a"), (" cc\n", None))]
    doc = _doc(google, *parts)
    old_kind, before = doc.lines()[2][0], doc.view(accepted=False)
    result = apply(_set("cc", kind), {"op": "replace", "find": find, "text": new, "preserve_link": False}, mode="suggest")
    assert result.state == "applied", result
    of_kind, of_words = (set(change["suggestion_ids"]) for change in result.out["changes"])
    wanted = doc.view()
    for suggestion in of_kind:
        assert run_command("reject-suggestion", google.doc_id, "--suggestion-id", suggestion).state == "ok"
    assert {thread["suggestionId"] for thread in doc.suggestions} == of_words and of_words, (result, doc.suggestions)
    assert (doc.view(), doc.view(accepted=False), doc.lines()[2][0]) == (wanted, before, old_kind)


def test_insert_before_goes_below_a_table_and_directly_into_a_header_line(google, apply) -> None:
    doc = google.add(google.text(SUGGEST_HEADER), google.table(["a", "b"], ["1", "2"]), google.text("End.\n"))
    result = apply({"op": "insert_before", "find": "End.", "text": "New.\n"}, {"op": "insert_before", "find": "x ·", "text": "y and "})
    assert result.state == "applied" and [c["write_mode"] for c in result.out["changes"]] == ["SUGGEST", "EDIT"], result
    assert doc.lines()[-2:] == [("text", "New."), ("text", "End.")] and doc.lines(accepted=False)[0] == ("text", "Owner: y and x · #suggest")


def _line_stays_normal_text(google, doc, words: str, keeps_suggestions: bool = False) -> None:
    """After each write, the line that ends with these words is normal text, whatever kind the write gave it.

    With keeps_suggestions, the write's suggestions of a kind stay pending, but each only takes a bullet away."""

    def take_kind_off() -> None:
        _, end = doc.find(words)
        normal = {"namedStyleType": "NORMAL_TEXT"}
        kept = {name: {"paragraph_style": normal, "bullet": {}} for name in doc.tokens[end]["paragraph_changes"] if keeps_suggestions}
        assert kept or not keeps_suggestions, doc.tokens[end]
        doc.tokens[end].update(paragraph_style=normal, bullet=None, paragraph_changes=kept)

    google.after_write = take_kind_off


def _says_that_the_words_are_in_the_doc(warnings: list[str], words: str) -> bool:
    return any(words in warning and re.search(r"(?<!not )(?<!n't )\bin the doc", warning) for warning in warnings)


@pytest.mark.parametrize(
    ("kind", "mode"), [("h2", "edit"), ("bullet", "edit"), ("bullet", "suggest")], ids=["h2", "bullet", "suggestion_that_takes_a_bullet_away"]
)
def test_a_kind_that_someone_changes_back_during_the_write_is_unverified(google, apply, kind, mode) -> None:
    doc = _doc(google, google.text("Some words.\n"))
    _line_stays_normal_text(google, doc, "Some words.", keeps_suggestions=mode == "suggest")
    result = apply(_set("Some", kind), mode=mode)
    assert result.out["changed"] is True and _statuses(result) == ["unverified"], result
    assert _says_that_the_words_are_in_the_doc(result.out["warnings"], "Some words"), result


@HEADERS
@pytest.mark.parametrize(
    ("change", "body"),
    [
        ({"op": "replace", "find": "Here.", "text": "- Alpha words\n- Beta words"}, ["bullet: Alpha words", "text: Beta words", "text: Below."]),
        (
            {"op": "insert_after", "find": "Here.", "text": "\nAlpha words\n## Beta words"},
            ["text: Here.", "text: Alpha words", "text: Beta words", "text: Below."],
        ),
        (
            {"op": "insert_before", "find": "Here.", "text": "1. Alpha words\n2. Beta words\n"},
            ["number: Alpha words", "text: Beta words", "text: Here.", "text: Below."],
        ),
        ({"op": "append", "text": "\n- Alpha words\n- Beta words"}, ["text: Here.", "text: Below.", "bullet: Alpha words", "text: Beta words"]),
        (None, ["text: Here.", "bullet: Alpha words", "text: Beta words", "text: Below."]),
    ],
    ids=["replace_bullet", "insert_after_heading", "insert_before_number", "append_bullet", "draft"],
)
def test_a_new_line_that_did_not_get_its_kind_is_unverified_and_named(google, apply, run_command, tmp_path, header, change, body) -> None:
    doc = _doc(google, google.text("Here.\n"), header=header)
    _line_stays_normal_text(google, doc, "Beta words")
    if change:
        result = apply({"op": "replace", "find": "Above", "text": "Over"}, change)
    else:
        draft = Path(run_command("doc_draft_save", google.doc_id, "--dir", str(tmp_path / "draft")).out["draft"])
        draft.write_text(draft.read_text().replace("Above", "Over").replace("Here.\n", "Here.\n- Alpha words\n- Beta words\n"))
        result = run_command("doc_draft_apply", str(draft))
    assert [f"{kind}: {words}" for kind, words in doc.lines()[1:] if words] == ["text: Over.", *body]
    statuses = _statuses(result)  # those of a draft are in no promised order
    assert (statuses if change else sorted(statuses)) == ["applied", "unverified"], result
    assert (result.state, result.exit_code, result.out["changed"]) == ("partly_applied", 1, True), result
    warnings = result.out["warnings"]
    assert _says_that_the_words_are_in_the_doc(warnings, "Beta words") and not any("Alpha words" in warning for warning in warnings), result


@pytest.mark.parametrize("anchor", [{"op": "insert_before", "find": "Page"}, {"op": "insert_after", "find": "Above.\n"}], ids=["before", "after"])
@pytest.mark.parametrize("text", ["New.\n", "New "])
def test_text_put_in_front_of_a_link_does_not_go_into_it(google, apply, anchor, text) -> None:
    doc = _doc(google, google.text("Page", link="https://example.com/a"), google.text(" explains.\n"))
    assert apply({**anchor, "text": text}).state == "applied"
    assert f"Above.\n{text}Page explains.\n" in doc.text()
    assert "".join(t["unit"] for t in doc.tabs[0].tokens if t["kind"] == "char" and "link" in t["text_style"]) == "Page"


@pytest.mark.parametrize(
    "words, other",
    [
        ("1.\tPlan\n", {"op": "replace", "find": "1.", "text": ""}),
        ("1. Plan\n", {"op": "replace", "find": "1. ", "text": "\t"}),
        ("Plan\n", {"op": "insert_before", "find": "Plan", "text": "New.\n\t"}),
        ("TODO 1.\tPlan\n", {"op": "replace", "find": "1.", "text": ""}),
    ],
    ids=["number off", "tab in place of a number", "tab in front", "words behind others"],
)
def test_a_new_bullet_beside_a_change_that_puts_a_tab_at_its_start_overlaps(google, apply, words, other) -> None:
    doc = _doc(google, google.text(words))
    result = apply(other, _set("Plan", "bullet"))
    assert _statuses(result) == ["applied", "overlaps_other_change"] and "\tPlan" in doc.text(), result


def test_a_number_and_its_tab_go_while_the_line_becomes_a_bullet(google, apply) -> None:
    doc = _doc(google, google.text("1.\tPlan\n"))
    assert apply({"op": "replace", "find": "1.\t", "text": ""}, _set("Plan", "bullet")).state == "applied"
    assert doc.lines()[2] == ("bullet", "Plan")


def test_a_line_break_behind_a_chip_in_front_of_the_text_found_overlaps(google, apply) -> None:
    _doc(google, google.chip("dateElement", "Jan 5"), google.text(" is due.\n"))
    result = apply(_set("due", "h2"), {"op": "insert_before", "find": " is due", "text": " or later\n"})
    assert _statuses(result) == ["applied", "overlaps_other_change"], result


def test_ends_list_that_is_not_true_or_false_is_invalid(google, apply) -> None:
    _doc(google, google.text("one\n", bullet=True))
    result = apply({"op": "insert_after", "find": "one", "text": "\nNew.", "ends_list": "true"})
    assert _statuses(result) == ["invalid"] and "ends_list" in result.out["changes"][0]["reason"], result


def test_an_append_fills_an_empty_last_item(google, apply) -> None:
    doc = google.add(google.text(HEADER + "Above.\n"), google.text("one\n", bullet=True), google.text("\n", bullet=True))
    assert apply({"op": "append", "text": "New.\n"}).state == "applied"
    assert doc.lines()[2:] == [("bullet", "one"), ("bullet", "New."), ("text", "")], doc.lines()


def test_a_numbered_match_in_the_header_is_edited_directly_beside_a_new_kind(google, apply) -> None:
    doc = google.add(google.text("Owner: ann, ann \u00b7 #suggest\n\n---\n\nSome words.\n"))
    result = apply({"op": "replace", "find": "ann", "text": "bob", "occurrence": 2}, _set("Some", "h2"))
    assert result.state == "applied" and "ann, bob" in doc.text(accepted=False), (result, doc.text(accepted=False))


@pytest.mark.parametrize("is_first", [True, False])
@pytest.mark.parametrize(
    "other",
    [
        {"op": "insert_before", "find": "Plan", "text": "- Intro "},
        {"op": "replace", "find": "Above.\n", "text": "Top.\n- Intro "},
        {"op": "replace", "find": "Above.\n", "text": "- Top "},
    ],
    ids=["in_front", "last_line_of_a_replace", "only_line_of_a_replace"],
)
def test_two_marks_for_one_paragraph_overlap(google, apply, other, is_first) -> None:
    _doc(google, google.text("Plan\n"))
    changes = [{"op": "replace", "find": "Plan", "text": "## Plan"}, other]
    result = apply(*(changes if is_first else reversed(changes)))
    assert _statuses(result) == ["applied", "overlaps_other_change"], result


def test_a_line_break_inside_the_text_found_overlaps(google, apply) -> None:
    _doc(google, google.text("Some words here.\n"))
    result = apply(_set("Some words here", "h2"), {"op": "insert_after", "find": "Some", "text": "\nand"})
    assert _statuses(result) == ["applied", "overlaps_other_change"], result


def test_a_heading_that_would_hide_the_suggest_tag_is_refused(google, apply) -> None:
    google.add(google.text("Notes \u00b7 #suggest\n"), google.horizontal_line(), google.text("\nWords.\n"))
    result = apply(_set("Notes", "h1"))
    assert _statuses(result) == ["invalid"] and "#suggest" in result.out["changes"][0]["reason"], result
    assert apply(_set("Words", "h1")).out["write_mode"] == "SUGGEST"


@HEADERS
def test_a_marked_line_in_a_numbered_list_is_a_bullet(google, apply, header) -> None:
    doc = _doc(google, google.text("one\n", bullet="number"), google.text("two\n", bullet="number"), header=header)
    assert apply({"op": "insert_after", "find": "one", "text": "\n- New"}).state == "applied"
    assert doc.lines()[2:-1] == [("number", "one"), ("bullet", "New"), ("number", "two")]


def test_a_line_above_a_bullet_whose_words_change_stays_in_the_list(google, apply) -> None:
    doc = _doc(google, google.text("one\n", bullet=True), google.text("two\n", bullet=True))
    result = apply({"op": "replace", "find": "- two", "text": "- two more"}, {"op": "insert_after", "find": "one\n", "text": "New\n"})
    assert result.state == "applied" and doc.lines()[2:-1] == [("bullet", "one"), ("bullet", "New"), ("bullet", "two more")], (result, doc.lines())


def test_ends_list_changes_nothing_outside_a_list(google, apply) -> None:
    doc = _doc(google, google.text("one\n"), header=SUGGEST_HEADER)
    with_it = apply({"op": "insert_after", "find": "one", "text": "\nNew.", "ends_list": True})
    assert with_it.state == "applied" and not any(token.get("paragraph_changes") for token in doc.tokens), with_it


def test_a_heading_suggested_above_an_empty_item_leaves_that_one_alone_and_names_its_suggestions(google, apply) -> None:
    doc = _doc(google, google.text("one\n\nthree\n", bullet=True), header=SUGGEST_HEADER)
    before = doc.lines()
    result = apply({"op": "insert_after", "find": "one\n", "text": "# New\n"})
    assert doc.lines() == [*before[:3], ("h1", "New"), *before[3:]] and doc.lines(accepted=False) == before, doc.lines()
    pending = {suggestion["suggestionId"] for suggestion in doc.suggestions}
    assert result.state == "applied" and pending and pending == set(result.out["changes"][0]["suggestion_ids"]), (result, pending)


@pytest.mark.parametrize(
    "change",
    [
        {"op": "insert_before", "find": "Notes", "text": "# Introduction\n"},
        {"op": "replace", "find": "Notes \u00b7 #suggest", "text": "# Notes \u00b7 #suggest"},
        {"op": "insert_after", "find": "#suggest", "text": "\n## More"},
        {"op": "insert_after", "find": "#suggest\n", "text": "## More\n"},
        {"op": "insert_after", "find": "#suggest\n\n", "text": "## More\n"},
        {"op": "replace", "find": "Notes \u00b7 #suggest\n", "text": "# Notes \u00b7 #suggest\n"},
    ],
    ids=["before", "replace", "after", "whole line at the blank line", "whole line at the rule", "whole line replaced"],
)
def test_new_text_with_a_heading_that_would_hide_the_suggest_tag_is_refused(google, apply, change) -> None:
    doc = google.add(google.text("Notes \u00b7 #suggest\n\n"), google.horizontal_line(), google.text("\nWords.\n"))
    before = doc.text()
    result = apply(change)
    assert _statuses(result) == ["invalid"] and "#suggest" in result.out["changes"][0]["reason"] and doc.text() == before, result
    assert apply({"op": "insert_after", "find": "Words.", "text": "\n## More"}).state == "applied"


def test_a_line_between_an_item_that_leaves_its_list_and_a_reworded_one_is_normal_text(google, apply) -> None:
    doc = _doc(google, google.text("one\n", bullet=True), google.text("two\n", bullet=True))
    changes = [_set("one", "h2"), {"op": "insert_after", "find": "one\n", "text": "New\n"}, {"op": "replace", "find": "- two", "text": "- two more"}]
    result = apply(*changes)
    assert result.state == "applied" and doc.lines()[2:-1] == [("h2", "one"), ("text", "New"), ("bullet", "two more")], (result, doc.lines())


def test_a_replace_over_two_numbered_items_keeps_the_first_ones_number(google, apply) -> None:
    doc = _doc(google, google.text("Intro\n", bullet="number"), google.text("Goals\n", bullet="number", style="HEADING_2"))
    assert apply({"op": "replace", "find": "Intro\n", "text": "Overview\n"}).state == "applied"
    assert doc.lines()[2] == ("number", "Overview"), doc.lines()


def test_a_numbered_line_in_place_of_an_item_and_the_code_below_it_is_applied(google, apply) -> None:
    doc = _doc(google, google.text("first\n", bullet="number"), google.text("cmd\n", font="Courier New"))
    result = apply({"op": "replace", "find": "1. first\ncmd\n", "text": "5. step\n"})
    assert result.state == "applied" and _statuses(result) == ["applied"], result
    assert "step" in doc.text() and "first" not in doc.text() and "cmd" not in doc.text(), doc.text()


def test_a_kind_named_by_a_whole_line_goes_with_a_new_line_below(google, apply) -> None:
    doc = _doc(google, google.text("Plan\n"))
    result = apply(_set("Plan\n", "h2"), {"op": "insert_after", "find": "Plan", "text": "\nSummary"})
    assert result.state == "applied" and doc.lines()[2:-1] == [("h2", "Plan"), ("text", "Summary")], (result, doc.lines())


@HEADERS
@pytest.mark.parametrize(
    ("kind", "before", "behind"),
    [("h2", "Run ", " today."), ("bullet", "Run ", " today."), ("h2", "", "")],
    ids=["heading", "bullet", "heading_all_in_one_look"],
)
def test_a_new_kind_keeps_the_look_of_the_words(google, apply, header, kind, before, behind) -> None:
    code = google.text("uv sync", font="Roboto Mono")
    for token in code:
        token["text_style"] |= {"bold": True, "foregroundColor": {"color": {"rgbColor": {"red": 1.0}}}}
    doc = _doc(google, google.text(before), code, google.text(f"{behind}\n"), header=header)

    def looks() -> list[tuple[str, dict]]:
        return [(token["unit"], token["text_style"]) for token in doc.tokens if token["kind"] == "char" and token["unit"] != "\n" and token["text_style"]]

    old = looks()
    result = apply(_set("uv sync", kind))
    assert result.state == "applied", result
    for suggestion in result.out["changes"][0].get("suggestion_ids", []):
        doc._settle(suggestion, accept=True)
    assert doc.lines(accepted=False)[2] == (kind, f"{before}uv sync{behind}")  # nothing of the change is pending any more
    assert len(old) == len("uv sync") and looks() == old


def test_a_heading_goes_above_the_rule_where_the_suggest_tag_does_not_need_it(google, apply) -> None:
    google.add(google.text("Owner: x \u00b7 #suggest\n"), google.horizontal_line(), google.text("\nWords.\n"))
    assert apply({"op": "insert_after", "find": "#suggest\n", "text": "## More\n"}).state == "applied"
    assert apply({"op": "insert_after", "find": "Words.", "text": " More."}).out["write_mode"] == "SUGGEST"
