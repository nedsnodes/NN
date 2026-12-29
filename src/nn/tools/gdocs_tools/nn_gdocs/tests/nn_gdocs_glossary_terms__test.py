"""tools__contract, sections 2 and 9: NN's glossary terms become green in new text, where they stay plain, text that lands at a green term, and the kept
list of terms.

In the expected text of these tests, {words} are green, [words](address) is a link, and «words» have another font or color. The line break of a paragraph
counts as well, so a color that leaks onto it shows as {words\n}. A fixture also checks, at every write, that text already in the doc keeps its font and color.
"""

from __future__ import annotations

import copy
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

GLOSSARY_ID = "GlossaryForTests_0123456789-abcdefghijklmno"
SECOND_ID, THIRD_ID = "SecondGlossary_0123456789-abcdefghijklmno", "ThirdGlossary_0123456789-abcdefghijklmno"
TERMS = ["tester", "test plan", "test plan row", "NN Glossary", "uv run", "#edit", "read_it", "work"]
TITLES = {"IdContract_0123456789-abcdefghijklmnopqrstuv": "tools__contract", "IdGlossary_0123456789-abcdefghijklmnopqrstuv": "NN Glossary"}
LINKS = {title: f"[{title}](https://docs.google.com/document/d/{doc_id}/edit)" for doc_id, title in TITLES.items()}
OTHER = "https://example.com/old"
SUGGEST = "Owner: x · #suggest\n"


def _look(style: dict) -> str | None:
    """What a reader sees of a text style: green, a link's address (and whether it has a look too), other, or None for ordinary text."""
    font, color = style.get("weightedFontFamily") or {}, (style.get("foregroundColor") or {}).get("color")
    if style.get("link", {}).get("url"):
        return style["link"]["url"] + (" with a font or color" if font or color else "")
    if not font and not color:
        return None
    rgb = [round(255 * (color or {}).get("rgbColor", {}).get(name, 0)) for name in ("red", "green", "blue")]
    is_green = font.get("fontFamily") == "Roboto Mono" and font.get("weight", 400) == 400 and rgb == [0x18, 0x80, 0x38]
    return "green" if is_green else "other"


def shown(doc, *, tab: int = 0, accepted: bool = True, breaks_count: bool = True) -> str:
    """The words of a tab with their looks, with suggestions accepted or rejected. The looks of line breaks can be left out."""
    units, last = [], None
    for token in [*doc.tabs[tab].tokens, {"kind": "end"}]:
        if token["kind"] not in ("char", "end") or token.get("deleted_by" if accepted else "inserted_by"):
            continue
        style = token.get("text_style", {})
        if accepted and token.get("style_changes"):
            style = next(iter(token["style_changes"].values()))
        look = _look(style) if breaks_count or token.get("unit") != "\n" else None
        if look != last:
            units += {None: "", "green": "}", "other": "»"}.get(last, f"]({last})")
            units += {None: "", "green": "{", "other": "«"}.get(look, "[")
            last = look
        units += token.get("unit", "")
    return "".join(units).encode("utf-16-le", "surrogatepass").decode("utf-16-le")


def style_breaks(doc) -> None:
    """Give every line break in the doc a font, so that nothing_else_changes_its_look also sees one that is cleared."""
    for token in doc.tokens:
        if token.get("unit") == "\n":
            token["text_style"] = {"weightedFontFamily": {"fontFamily": "Georgia", "weight": 400}}


def _without_link(style: dict) -> dict:
    return {name: value for name, value in style.items() if name != "link"}


@pytest.fixture(autouse=True)
def nothing_else_changes_its_look(google, monkeypatch) -> None:
    """At every write, text that was in the doc keeps its font and color, line breaks included, and gets no suggested one.

    A failed check counts as something that the fake Google can't answer, which fails the test when it ends.
    """
    kind_of_doc = type(google.add(google.text("x\n")))
    google.docs.clear()
    google.is_replacing_all = False
    write = kind_of_doc.batch_update

    def checked(doc, body):
        old = [(token, copy.deepcopy(token)) for tab in doc.tabs for token in tab.tokens if token["kind"] == "char"]
        if google.is_replacing_all:  # the tab's last line break then gets the ordinary look
            old = [(token, before) for token, before in old if token is not doc.tokens[-1]]
        answer = write(doc, body)
        for token, before in old:
            now = [_without_link(style) for style in (token["text_style"], *token["style_changes"].values())]
            ordinary = _without_link(before["text_style"])
            assert all(style == ordinary for style in now) or token["style_changes"] == before["style_changes"] and now[0] == ordinary, (
                f"{token['unit']!r} was already in the doc, and its look changed from {before} to {token}"
            )
        return answer

    monkeypatch.setattr(kind_of_doc, "batch_update", checked)


def configure(**settings) -> None:
    config = Path.home() / ".config/nn-agents/nn-agents.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(json.dumps(settings))


def _keep(path: str, *, age: timedelta = timedelta(minutes=10), **content) -> Path:
    kept = Path.home() / ".local/state/nn-gdocs" / path
    kept.parent.mkdir(parents=True, exist_ok=True)
    kept.write_text(json.dumps({"saved_at": (datetime.now(UTC) - age).strftime("%Y-%m-%dT%H:%M:%SZ"), **content}))
    return kept


def keep_terms(terms, *, glossary_id: str = GLOSSARY_ID, **options) -> Path:
    return _keep(f"glossary-terms/{glossary_id}.json", terms=terms, **options)


@pytest.fixture
def folder(google, monkeypatch) -> None:
    """The NN folder, with the titles of its docs in the kept list, and the glossary's ID in the config file."""
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    _keep(f"doc-titles/{google.nn_folder_id}.json", docs=TITLES)
    configure(glossary_id=GLOSSARY_ID)


@pytest.fixture
def terms(folder) -> None:
    """The same, with TERMS in the kept list of terms."""
    keep_terms(TERMS)


@pytest.fixture
def glossary(google, folder):
    """The same, with no kept list of terms, but a glossary doc that has the terms tester and test plan."""
    return add_glossary(google, GLOSSARY_ID, "tester, test plan")


def add_glossary(google, glossary_id: str, terms: str):
    return google.add(google.text("Words.\n"), google.table(["Term", "Meaning"], [terms, "x"]), google.text("End.\n"), doc_id=glossary_id)


@pytest.fixture
def run_ok(google, run_command):
    """Run a command on the doc, and check that its state is ok."""

    def run(name: str, *argv: str) -> dict:
        result = run_command(name, google.doc_id, *argv)
        assert result.state == "ok", result
        return result.out

    return run


@pytest.fixture
def apply(google, run_mcp_tool):
    """Apply a doc_change_list to the doc, and check that every change was found in the doc afterwards."""

    def run(*changes: dict, **options) -> dict:
        out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=list(changes), **options)
        assert out.get("output_state") == "applied", out
        return out

    return run


@pytest.fixture
def replace(run_ok):
    return lambda find, new: run_ok("edit-replace", "--find", find, "--replace", new)


@pytest.fixture
def insert(run_ok):
    return lambda after, new: run_ok("edit-insert", "--after", after, "--text", new)


# Every command that writes new text into a doc. The new text starts and ends with a term.

NEW = "tester or test plan"
SHOWN = "{tester} or {test plan}"
COMMANDS = {
    "edit-replace": ({"find": "old", "replace": NEW}, f"🎉 Start {SHOWN}"),
    "suggest-replace": ({"find": "old", "replace": NEW}, f"🎉 Start {SHOWN}"),
    "edit-insert": ({"after": "old", "text": f" {NEW}"}, f"🎉 Start old {SHOWN}"),
    "suggest-insert": ({"after": "old", "text": f" {NEW}"}, f"🎉 Start old {SHOWN}"),
    "edit-append": ({"text": f" {NEW}"}, None),
    "edit-replace-all": ({"text": NEW, "expected-revision-id": "rev-1"}, None),
}
each_command = pytest.mark.parametrize("name", COMMANDS)


@each_command
@pytest.mark.parametrize("header", ["", SUGGEST], ids=["edit_doc", "suggest_doc"])
def test_terms_in_new_text_become_green(google, terms, run_ok, name, header) -> None:
    if name == "edit-replace-all" and header:
        pytest.skip("refused on a #suggest doc")
    old = f"{header}🎉 Start old end.\nNext.\n"
    doc = google.add(google.text(old))
    google.is_replacing_all = name == "edit-replace-all"
    style_breaks(doc)
    out = run_ok(name, *(part for key, value in COMMANDS[name][0].items() for part in (f"--{key}", value)))
    expected = {"edit-append": f"{old[:-1]} {SHOWN}\n", "edit-replace-all": f"{SHOWN}\n"}.get(name) or f"{header}{COMMANDS[name][1]} end.\nNext.\n"
    assert shown(doc, breaks_count=google.is_replacing_all) == expected and out["warnings"] == [], out
    if header or name.startswith("suggest"):
        assert out["write_mode"] == "SUGGEST" and shown(doc, accepted=False, breaks_count=False) == old


CHANGES = [
    ({"op": "replace", "find": "old", "text": NEW}, "old", SHOWN),
    ({"op": "append", "text": f" {NEW}"}, "End.", f"End. {SHOWN}"),
    ({"op": "table_row_insert", "find": "one", "cells": ["two", NEW]}, "first\n", f"first\ntwo\n{SHOWN}\n"),
    ({"op": "table_cell_set", "row_key": "one", "column": "Meaning", "text": NEW}, "first", SHOWN),
]


@pytest.mark.parametrize("header", ["Owner: x · #edit\n", SUGGEST], ids=["edit_doc", "suggest_doc"])
def test_terms_in_a_doc_change_list_become_green(google, terms, apply, header) -> None:
    doc = google.add(google.text(header + "🎉 Start old\n"), google.table(["Name", "Meaning"], ["one", "first"]), google.text("End.\n"))
    before = expected = shown(doc)
    for _, old, new in CHANGES:
        expected = expected.replace(old, new)
    out = apply(*(change for change, _, _ in CHANGES))
    assert shown(doc) == expected and out["warnings"] == []
    assert shown(doc, accepted=False) == (before if header == SUGGEST else expected)


# The old lines, and the new ones. A line that stays the same isn't new text.
SEVERAL_LINES = {
    "as_many_lines": ("one\nHas tester\nthree", "tester 1\nHas tester\n3 test plan", "{tester} 1\nHas tester\n3 {test plan}"),
    "another_number_of_lines": ("one\ntwo\nthree", "tester\nnew test plan\nx\ny tester", "{tester}\nnew {test plan}\nx\ny {tester}"),
}


@pytest.mark.parametrize("name", ["edit-replace", "suggest-replace"])
@pytest.mark.parametrize(("old", "new", "expected"), SEVERAL_LINES.values(), ids=SEVERAL_LINES)
def test_terms_in_the_new_lines_of_a_replacement_over_several_paragraphs_become_green(google, terms, run_ok, name, old, new, expected) -> None:
    doc = google.add(google.text(f"Above.\n{old}\nEnd.\n"))
    out = run_ok(name, "--find", old, "--replace", new)
    assert shown(doc) == f"Above.\n{expected}\nEnd.\n" and out["warnings"] == [], out
    assert name == "edit-replace" or shown(doc, accepted=False) == f"Above.\n{old}\nEnd.\n"


# Which terms count. A tester in the same text must become green each time.


@pytest.mark.parametrize(
    ("new", "expected"),
    [
        ("test plan row", "{test plan row}"),
        ("test plan, test plan row, test plan", "{test plan}, {test plan row}, {test plan}"),
        ("Test plan, TESTER, Uv run", "Test plan, TESTER, Uv run"),
        ("testers, protester, networks", "testers, protester, networks"),
        ("read_it, #edit", "{read_it}, {#edit}"),
        ("test plan rows", "{test plan} rows"),
    ],
    ids=["longer", "longer_and_shorter", "letter_case", "inside_words", "marks_in_a_term", "longer_one_does_not_fit"],
)
def test_only_exact_terms_become_green(google, terms, run_ok, new, expected) -> None:
    doc = google.add(google.text("Text.\n"))
    out = run_ok("edit-append", "--text", f" {new} and tester.")
    assert shown(doc) == f"Text. {expected} and {{tester}}.\n" and out["warnings"] == []


@pytest.mark.parametrize("before", ["a", "/", "#"])
def test_a_term_directly_after_such_a_character_stays_plain(google, terms, run_ok, before) -> None:
    doc = google.add(google.text("Text.\n"))
    run_ok("edit-append", "--text", f" See {before}test plan and tester.")
    assert shown(doc) == f"Text. See {before}test plan and {{tester}}.\n"


@pytest.mark.parametrize("after", ["a", "-", ".md", "@example.com"])
def test_a_term_directly_before_such_a_character_stays_plain(google, terms, run_ok, after) -> None:
    doc = google.add(google.text("Text.\n"))
    run_ok("edit-append", "--text", f" See test plan{after} and tester.")
    assert shown(doc) == f"Text. See test plan{after} and {{tester}}.\n"


@pytest.mark.parametrize(
    ("new", "expected"),
    [
        (f"[all of test plan here]({OTHER})", None),
        ("`test plan`", None),
        ("```\ntest plan\n```", None),
        ("`a` test plan `b`", "`a` {test plan} `b`"),
        ("https://example.com/?q=(tester)", None),
        ("[[test plan]] [[see tester now]]", None),
        ("NN Glossary", LINKS["NN Glossary"]),
        ("tools__contract, test plan", f"{LINKS['tools__contract']}, {{test plan}}"),
    ],
)
def test_terms_in_links_code_and_brackets_get_no_color(google, terms, run_ok, new, expected) -> None:
    doc = google.add(google.text("Text.\n"))
    run_ok("edit-append", "--text", f"\n{new}\nThen tester")
    assert shown(doc) == f"Text.\n{expected or new}\nThen {{tester}}\n"


# create --from-md, where Google itself gives the text between backticks the look of a term.


@pytest.fixture
def create(google, run_command, tmp_path):
    """Make a doc from Markdown, and give the doc and the result."""

    def run(markdown: str):
        page = tmp_path / "page.md"
        page.write_text(markdown)
        out = run_command("create", "--title", "Fresh page", "--from-md", str(page)).out
        assert out.get("output_state") == "ok", out
        return google.docs[out["document_id"]], out

    return run


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("A **tester**, or test plan row.", "A {tester}, or {test plan row}."),
        ("read\\_it, src\\_tester", "{read_it}, src_tester"),
        ("`a tester b`", "{a tester b}"),
        ("## A tester", "A tester"),
        ("| tester | b |\n| --- | --- |\n| A tester | x |", "{tester}\nb\nA {tester}\nx"),
        (f"[all of tester here]({OTHER}), tools\\_\\_contract", f"[all of tester here]({OTHER}), {LINKS['tools__contract']}"),
    ],
    ids=["terms", "backslashes", "in_code", "heading", "table", "links"],
)
def test_create_colors_terms_by_the_same_rules(google, terms, create, line, expected) -> None:
    doc, out = create(f"Intro.\n\n{line}\n\nThen tester.\n")
    assert shown(doc) == f"Intro.\n\n{expected}\n\nThen {{tester}}.\n" and out["warnings"] == []


# Headings and header lines.


@pytest.mark.parametrize("style", ["HEADING_1", "TITLE"])
def test_a_term_that_replaces_a_heading_stays_plain(google, terms, replace, style) -> None:
    doc = google.add(google.text("Top\n", style=style), google.text("End\n"))
    replace("Top", "tester")
    replace("End", "tester")
    assert shown(doc) == "tester\n{tester}\n"


def test_a_term_in_the_docs_header_stays_plain(google, terms, insert) -> None:
    doc = google.add(google.text("Parent: x · Owner: y · #not_user_approved\nRelated: z\nText\n"))
    for after in ("y", "z", "Text"):
        insert(after, " tester")
    assert shown(doc) == "Parent: x · Owner: y tester · #not_user_approved\nRelated: z tester\nText {tester}\n"


@pytest.mark.parametrize("header", ["Parent: x · #not_user_approved", "Parent: x", "#live · #edit"], ids=["long", "untagged", "only_tags"])
def test_a_term_in_the_header_lines_on_what_to_read_stays_plain_and_a_name_becomes_a_link(google, terms, insert, replace, header) -> None:
    doc = google.add(google.text(f"{header}\nRead to use: one\nRead to change: two\nText\n"))
    insert("one", " tester, tools__contract")
    replace("two", "tester or tools__contract")
    insert("Text", " tester")
    link = LINKS["tools__contract"]
    assert shown(doc) == f"{header}\nRead to use: one tester, {link}\nRead to change: tester or {link}\nText {{tester}}\n"


@pytest.mark.parametrize(("way", "first"), [("create", "Parent: x · #not_user_approved\n"), ("gdocs_create", ""), ("edit-replace-all", "")])
def test_a_term_in_the_header_lines_on_what_to_read_of_a_new_text_stays_plain(google, terms, create, run_ok, run_mcp_tool, way, first) -> None:
    text = f"{first}Read to use: tester, tools__contract\nRead to change: a tester\nText tester\n"
    if way == "create":
        doc, _ = create(text)
    elif way == "gdocs_create":
        doc = google.docs[run_mcp_tool("gdocs_create", title="Fresh page", markdown=text)["document_id"]]
    else:
        doc = google.add(google.text("Old.\n"))
        google.is_replacing_all = True
        run_ok("edit-replace-all", "--text", text.rstrip("\n"), "--expected-revision-id", "rev-1")
    assert shown(doc) == f"{first}Read to use: tester, {LINKS['tools__contract']}\nRead to change: a tester\nText {{tester}}\n"


# Docs and commands that are left out.

ELSEWHERE = "Other_0123456789-abcdefghijklmnopqrstuvwxyz"


def _append_to_both(google, run_mcp_tool, text: str = " tester") -> str:
    """Append the text to the doc and to one elsewhere, and give both as shown."""
    doc, other = google.docs[google.doc_id], google.add(google.text("Text.\n"), doc_id=ELSEWHERE, title="Elsewhere")
    changes = [{"op": "append", "text": text}, {"op": "append", "doc": ELSEWHERE, "text": text}]
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=changes)
    assert out.get("output_state") == "applied" and all(result["warnings"] == [] for result in out["docs"]), out
    return shown(doc) + shown(other)


def test_no_terms_are_colored_in_a_doc_with_such_a_title(google, terms, run_mcp_tool) -> None:
    google.add(google.text("Text.\n"), title="some__prompt")
    assert _append_to_both(google, run_mcp_tool) == "Text. tester\nText. {tester}\n"


def test_no_terms_are_colored_in_a_published_doc(google, terms, run_mcp_tool) -> None:
    configure(glossary_id=GLOSSARY_ID, more_glossary_ids=[SECOND_ID], website_docs=["another", google.doc_id])
    keep_terms(["painter"], glossary_id=SECOND_ID)
    google.add(google.text("Text.\n"))
    assert _append_to_both(google, run_mcp_tool, " tester, painter") == "Text. tester, painter\nText. {tester}, {painter}\n"
    assert not {GLOSSARY_ID, SECOND_ID} & set(google.docs_read)  # each has a kept list of its own


def test_a_damaged_list_of_website_docs_stops_all_color(google, terms, run_mcp_tool) -> None:
    configure(glossary_id=GLOSSARY_ID, website_docs="x")
    google.add(google.text("Text.\n"))
    assert _append_to_both(google, run_mcp_tool) == "Text. tester\n" * 2


def test_entries_and_comments_color_no_terms(google, terms, run_ok) -> None:
    doc = google.add(google.text("Text.\n"))
    run_ok("comment", "--quote", "Text", "--text", "A tester")
    assert run_ok("entry-post", "--to", "agy", "Ask a tester")["warnings"] == []
    run_ok("edit-append", "--text", "\ntester")
    assert doc.comments[0]["headPost"]["content"] == "A tester"
    assert re.fullmatch(r"Text\.\n\[[^{}]*\] Ask a tester\n\{tester\}\n", shown(doc)), shown(doc)


def test_link_doc_names_colors_nothing(google, terms, run_ok) -> None:
    doc = google.add(google.text("A tester and tools__contract and test plan\n"))
    run_ok("link_doc_names")
    run_ok("edit-append", "--text", " tester")
    assert shown(doc) == f"A tester and {LINKS['tools__contract']} and test plan {{tester}}\n"


# Text that lands at a green term. Real code from backticks looks the same, and only its words tell it apart.


def green(google, words: str) -> list[dict]:
    return [token | {"text_style": copy.deepcopy(google.code_style)} for token in google.text(words)]


@pytest.fixture(params=["edit_doc", "suggest_doc"])
def around(request, google):
    """A doc with these green words between other words."""

    def make(words: str, before: str = "A ", after: str = " now"):
        header = SUGGEST if request.param == "suggest_doc" else ""
        doc = google.add(google.text(f"{header}First.\n{before}"), green(google, words), google.text(f"{after}\nNext.\n"))
        style_breaks(doc)
        return doc, lambda: shown(doc, breaks_count=False).removeprefix(f"{header}First.\n").removesuffix("\nNext.\n")

    return make


@pytest.mark.parametrize(
    ("new", "expected"),
    [
        (" more", " more"),
        (" or test plan", " or {test plan}"),
        (" of tools__contract", f" of {LINKS['tools__contract']}"),
        (", x\nThen tester", ", x\nThen {tester}"),
    ],
    ids=["words", "term", "name", "two_lines"],
)
def test_text_after_a_green_term_is_ordinary(around, terms, insert, new, expected) -> None:
    _, look = around("tester")
    insert("tester", new)
    assert look() == f"A {{tester}}{expected} now"


@pytest.mark.parametrize(
    ("find", "new", "expected"),
    [
        ("tester", "runner, #new_word", "A {runner, #new_word} now"),
        ("tester", "a runner", "A a runner now"),
        ("tester", "tester.", "A {tester}. now"),
        ("tester", "tools__contract", f"A {LINKS['tools__contract']} now"),
        ("A tester", "Something", "Something now"),
        ("ster", "xt", "A {text} now"),
    ],
    ids=["words", "with_a_space", "with_a_mark", "a_name", "more_than_the_term", "its_end"],
)
def test_text_that_replaces_a_green_term(around, terms, replace, find, new, expected) -> None:
    _, look = around("tester")
    replace(find, new)
    assert look() == expected


def test_a_line_that_is_only_a_green_term_is_no_code_when_a_draft_changes_it(google, terms, run_command, tmp_path) -> None:
    doc = google.add(google.text("Owner: x · #edit\n"), green(google, "tester"), google.text("\nEnd.\n"))
    doc.comment_on("tester", "comment.user", "The user")
    file = Path(run_command("doc_draft_save", google.doc_id, "--dir", str(tmp_path)).out["draft"])
    assert file.read_text().count("tester\n") == 1, file.read_text()
    file.write_text(file.read_text().replace("tester\n", "- tester is required\n"))
    result = run_command("doc_draft_apply", str(file))
    assert result.state == "applied" and not any("font" in warning for warning in result.out["warnings"]), result
    assert doc.lines()[1] == ("bullet", "tester is required") and shown(doc).splitlines()[1] == "{tester} is required"
    assert "".join(token["unit"] for token in doc.tokens if token.get("anchors")) == "tester"


# What counts as a word there: letters, digits and _, with - or . inside it, and # or $ before it.


@pytest.mark.parametrize(("new", "expected"), [("runner, $fail", "{runner, $fail}"), ("tester.", "{tester}."), ("runner.", "runner.")])
@pytest.mark.parametrize("header", ["Owner: x · #edit\n", SUGGEST], ids=["edit_doc", "suggest_doc"])
def test_only_words_in_a_new_row_below_a_green_cell_are_green_as_a_whole(google, terms, apply, header, new, expected) -> None:
    doc = _table_with_a_term(google, header, green(google, "tester\n"))
    apply({"op": "table_row_insert", "find": "one", "cells": ["two", new]})
    assert shown(doc, breaks_count=False) == f"{header}Key\nTerm\none\n{{tester}}\ntwo\n{expected}\nEnd.\n"


def test_text_that_replaces_a_part_of_a_green_list_counts_as_code(around, terms, replace) -> None:
    _, look = around("tester, #edit")
    replace("#edit", "tools__contract")
    assert look() == "A {tester, tools__contract} now"


def _table_with_a_term(google, header: str, term: list[dict]):
    """A table in which these characters, line break included, are the cell beside the key one."""
    doc = google.add(google.text(header), google.table(["Key", "Term"], ["one", "WORD"]), google.text("End.\n"))
    start = next(i for i in range(len(doc.tokens)) if "".join(t.get("unit", "") for t in doc.tokens[i : i + 4]) == "WORD")
    doc.tokens[start : start + 5] = term
    return doc


# An empty paragraph whose line break is green, as Google leaves it in an empty cell below a green one.

INTO_EMPTY = "a runner of tools__contract and tester"


def _table_with_an_empty_cell(google, header: str, line_break: list[dict]):
    doc = google.add(google.text(header), google.table(["Key", "Term"], ["one", ""]), google.text("End.\n"))
    cell = next(i for i in range(len(doc.tokens)) if "".join(t.get("unit", "") for t in doc.tokens[i : i + 4]) == "one\n") + 5
    assert doc.tokens[cell]["unit"] == "\n" and doc.tokens[cell - 1]["kind"] == "cell"
    doc.tokens[cell : cell + 1] = line_break
    return doc


@pytest.mark.parametrize("header", ["Owner: x · #edit\n", SUGGEST], ids=["edit_doc", "suggest_doc"])
@pytest.mark.parametrize(
    ("new", "expected"), [(INTO_EMPTY, f"a runner of {LINKS['tools__contract']} and {{tester}}"), ("runner", "runner"), ("tester", "{tester}")]
)
def test_text_in_an_empty_green_cell_is_ordinary(google, terms, apply, header, new, expected) -> None:
    doc = _table_with_an_empty_cell(google, header, green(google, "\n"))
    apply({"op": "table_cell_set", "row_key": "one", "column": "Term", "text": new})
    assert shown(doc, breaks_count=False) == f"{header}Key\nTerm\none\n{expected}\nEnd.\n"


def test_edit_replace_all_never_takes_over_the_old_look(google, terms, run_ok) -> None:
    google.is_replacing_all = True
    doc = google.add(green(google, "uv run x"), google.text(" and more\n", font="Courier New"))
    run_ok("edit-replace-all", "--text", "A runner\nand tools__contract, tester", "--expected-revision-id", "rev-1")
    assert shown(doc) == f"A runner\nand {LINKS['tools__contract']}, {{tester}}\n"


# Where the terms come from.


def test_the_terms_are_in_the_first_columns_of_the_first_tabs_tables(google, folder, run_ok) -> None:
    pending = google.table(["Head", "x"], ["kept", "x"], ["gone", "x"], ["added", "x"])
    for words, key in (("gone", "deleted_by"), ("added", "inserted_by")):
        units = [token.get("unit", "") for token in pending]
        start = next(i for i in range(len(units)) if "".join(units[i : i + len(words)]) == words)
        for token in pending[start : start + len(words)]:
            token[key] = ["suggest.1"]
    glossary = google.add(
        google.text("outside\n"),
        google.table(["Head", "Mean"], ["one, two words,three", "second"]),
        google.text("between\n"),
        pending,
        google.text("End.\n"),
        doc_id=GLOSSARY_ID,
    )
    google.add_tab(glossary, google.text("x\n"), google.table(["Head", "x"], ["later", "x"]), google.text("\n"))
    doc = google.add(google.text("Text.\n"))
    out = run_ok("edit-append", "--text", " one two words three second Head Mean outside between kept gone added later")
    assert shown(doc) == "Text. {one} {two words} {three} second Head Mean outside between {kept} gone {added} later\n" and out["warnings"] == []


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        ({"glossary_id": GLOSSARY_ID, "more_glossary_ids": [SECOND_ID, THIRD_ID]}, "{tester}, {painter}, {sculptor}, {tester desk}"),
        ({"glossary_id": GLOSSARY_ID, "more_glossary_ids": SECOND_ID}, "{tester}, painter, sculptor, {tester} desk"),
        ({"glossary_id": GLOSSARY_ID, "more_glossary_ids": [SECOND_ID, 1]}, "{tester}, painter, sculptor, {tester} desk"),
        ({"more_glossary_ids": [SECOND_ID]}, "tester, {painter}, sculptor, {tester desk}"),
        ({"glossary_id": 1, "more_glossary_ids": [SECOND_ID]}, "tester, {painter}, sculptor, {tester desk}"),
    ],
    ids=["three", "more_is_no_list", "more_has_a_number", "only_more", "glossary_id_is_a_number"],
)
def test_the_terms_of_every_glossary_in_the_settings_become_green(google, glossary, run_ok, settings, expected) -> None:
    add_glossary(google, SECOND_ID, "painter, tester desk")
    add_glossary(google, THIRD_ID, "sculptor")
    configure(**settings)
    doc = google.add(google.text("Text.\n"))
    out = run_ok("edit-append", "--text", " tester, painter, sculptor, tester desk")
    assert shown(doc) == f"Text. {expected}\n" and out["warnings"] == [], out


def test_the_glossary_is_read_once_and_then_kept(google, glossary, run_ok) -> None:
    add_glossary(google, SECOND_ID, "painter")
    configure(glossary_id=GLOSSARY_ID, more_glossary_ids=[SECOND_ID])
    doc = google.add(google.text("Text.\n"))
    run_ok("edit-append", "--text", " tester, painter")
    reads = [google.docs_read.count(glossary_id) for glossary_id in (GLOSSARY_ID, SECOND_ID)]
    assert all(reads)
    run_ok("edit-append", "--text", ", test plan, painter")
    assert [google.docs_read.count(glossary_id) for glossary_id in (GLOSSARY_ID, SECOND_ID)] == reads
    assert shown(doc) == "Text. {tester}, {painter}, {test plan}, {painter}\n"


def test_a_kept_list_that_cannot_be_used_is_ignored_and_written_again(google, glossary, run_ok) -> None:
    doc = google.add(google.text("Text.\n"))
    keep_terms(["runner"]).write_text("{")
    assert run_ok("edit-append", "--text", " runner, tester")["warnings"] == []
    reads = google.docs_read.count(GLOSSARY_ID)
    assert reads > 0
    run_ok("edit-append", "--text", ", tester")
    assert google.docs_read.count(GLOSSARY_ID) == reads and shown(doc) == "Text. runner, {tester}, {tester}\n"


@pytest.mark.parametrize(
    ("more", "failing", "expected"),
    [([], GLOSSARY_ID, "tester, painter"), ([SECOND_ID], GLOSSARY_ID, "tester, {painter}"), ([SECOND_ID], SECOND_ID, "{tester}, painter")],
    ids=["the_only_one", "the_first_of_two", "the_second_of_two"],
)
def test_without_a_readable_glossary_the_text_goes_in_plain_with_a_warning(google, glossary, run_ok, more, failing, expected) -> None:
    add_glossary(google, SECOND_ID, "painter")
    configure(glossary_id=GLOSSARY_ID, more_glossary_ids=more)
    doc = google.add(google.text("Text.\n"))
    google.doc_failures[failing] = 403
    out = run_ok("edit-append", "--text", " tester, painter of tools__contract")
    assert shown(doc) == f"Text. {expected} of {LINKS['tools__contract']}\n" and out["changed"] is True, out
    warnings = "\n".join(out["warnings"])
    assert [glossary_id for glossary_id in (GLOSSARY_ID, SECOND_ID) if glossary_id in warnings] == [failing], out
    google.doc_failures.clear()
    assert run_ok("edit-append", "--text", " tester")["warnings"] == [] and shown(doc).endswith(" {tester}\n")


def test_without_a_glossary_id_nothing_is_green_and_google_gets_no_extra_calls(google, terms, run_ok) -> None:
    configure()
    doc = google.add(google.text("Text.\n"))
    out = run_ok("edit-append", "--text", " tester")
    assert shown(doc) == "Text. tester\n" and out["warnings"] == []
    assert set(google.docs_read) == {google.doc_id} and google.lists_received == 0
    requests = google.requests_received
    run_ok("edit-append", "--text", " 12")  # text that could hold no term
    assert google.requests_received == 2 * requests


@pytest.mark.parametrize(("mode", "words"), [("suggest", ["Ask a tester", "two", "three"]), ("edit", ["one", "Ask a tester", "three"])])
def test_numbered_lines_with_a_term_in_place_of_fewer_paragraphs_have_their_words_in_order(google, terms, apply, mode, words) -> None:
    doc = google.add(google.text("Alpha\nBeta\nEnd.\n"))
    new = "\n".join(f"{number}. {line}" for number, line in enumerate(words, 1))
    apply({"op": "replace", "find": "Alpha\nBeta", "text": new}, mode=mode)
    assert doc.matches([*(("any", line) for line in words), ("text", "End.")]), doc.lines()
