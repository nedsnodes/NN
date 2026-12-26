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

import httpx
import pytest

GLOSSARY_ID = "GlossaryForTests_0123456789-abcdefghijklmno"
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


def style_last_break(doc) -> None:
    """Give only the tab's last line break a font, which it must keep."""
    doc.tokens[-1]["text_style"] = {"weightedFontFamily": {"fontFamily": "Georgia", "weight": 400}}


def assert_only_normal_lines_are_green(doc) -> None:
    """Each line with a green term is normal text, and each with a plain one is a heading, a title or a subtitle."""
    for (kind, words), look in zip(doc.lines(), shown(doc).split("\n"), strict=False):
        assert "tester" not in words or (kind == "text") is ("{" in look), (kind, look)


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


def keep_terms(terms, **options) -> Path:
    return _keep(f"glossary-terms/{GLOSSARY_ID}.json", terms=terms, **options)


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
    return google.add(google.text("Words.\n"), google.table(["Term", "Meaning"], ["tester, test plan", "x"]), google.text("End.\n"), doc_id=GLOSSARY_ID)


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
    """Apply a change list to the doc, and check that every change was found in the doc afterwards."""

    def run(*changes: dict, **options) -> dict:
        out = run_mcp_tool("gdocs_change_list_apply", doc_id_or_url=google.doc_id, changes=list(changes), **options)
        assert out.get("output_state") == "applied", out
        return out

    return run


@pytest.fixture(params=["edit-replace", "suggest-replace", "change_list"])
def replace(request, run_ok, apply):
    """Replace text in the doc, by each of the three ways."""

    def run(find: str, new: str) -> dict:
        if request.param == "change_list":
            return apply({"op": "replace", "find": find, "text": new})
        return run_ok(request.param, "--find", find, "--replace", new)

    return run


@pytest.fixture(params=["edit-insert", "suggest-insert", "change_list"])
def insert(request, run_ok, apply):
    """Insert text into the doc, by each of the three ways."""

    def run(after: str, new: str) -> dict:
        if request.param == "change_list":
            return apply({"op": "insert_after", "find": after, "text": new})
        return run_ok(request.param, "--after", after, "--text", new)

    return run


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


@pytest.fixture(params=["command", "mcp"])
def write(request, google, run_command, run_mcp_tool):
    """Run one of COMMANDS on the doc, as the command or as the MCP tool."""

    def run(name: str) -> dict:
        options = COMMANDS[name][0]
        if request.param == "command":
            return run_command(name, google.doc_id, *(part for key, value in options.items() for part in (f"--{key}", value))).out
        tool = "gdocs_overwrite_body_below_rule" if name == "edit-replace-all" else f"gdocs_{name.replace('-', '_')}"
        return run_mcp_tool(tool, doc_id_or_url=google.doc_id, **{key.replace("-", "_"): value for key, value in options.items()})

    return run


@each_command
@pytest.mark.parametrize("header", ["", SUGGEST], ids=["edit_doc", "suggest_doc"])
@pytest.mark.parametrize("rest", ["", " end."], ids=["paragraph_end", "mid_paragraph"])
def test_terms_in_new_text_become_green(google, terms, write, name, header, rest) -> None:
    if name == "edit-replace-all" and header:
        pytest.skip("refused on a #suggest doc")
    old = f"{header}🎉 Start old{rest}\nNext.\n"
    doc = google.add(google.text(old))
    google.is_replacing_all = name == "edit-replace-all"
    style_breaks(doc)
    out = write(name)
    expected = {"edit-append": f"{old[:-1]} {SHOWN}\n", "edit-replace-all": f"{SHOWN}\n"}.get(name) or f"{header}{COMMANDS[name][1]}{rest}\nNext.\n"
    assert out.get("output_state") == "ok" and shown(doc, breaks_count=google.is_replacing_all) == expected and out["warnings"] == [], out
    if header or name.startswith("suggest"):
        assert out["write_mode"] == "SUGGEST" and shown(doc, accepted=False, breaks_count=False) == old


CHANGES = {
    "replace": ({"op": "replace", "find": "old", "text": NEW}, "old", SHOWN),
    "insert_after": ({"op": "insert_after", "find": "old", "text": f" {NEW}"}, "old", f"old {SHOWN}"),
    "append": ({"op": "append", "text": f" {NEW}"}, "End.", f"End. {SHOWN}"),
    "table_row_insert": ({"op": "table_row_insert", "find": "one", "cells": ["two", NEW]}, "first\n", f"first\ntwo\n{SHOWN}\n"),
    "table_cell_set": ({"op": "table_cell_set", "row_key": "one", "column": "Meaning", "text": NEW}, "first", SHOWN),
}


@pytest.mark.parametrize("header", ["Owner: x · #edit\n", SUGGEST], ids=["edit_doc", "suggest_doc"])
@pytest.mark.parametrize("ops", [*([op] for op in CHANGES), ["replace", "append", "table_row_insert", "table_cell_set"]], ids=[*CHANGES, "several"])
def test_terms_in_a_change_list_become_green(google, terms, apply, ops, header) -> None:
    doc = google.add(google.text(header + "🎉 Start old\n"), google.table(["Name", "Meaning"], ["one", "first"]), google.text("End.\n"))
    before = expected = shown(doc)
    for op in ops:
        _, old, new = CHANGES[op]
        expected = expected.replace(old, new)
    out = apply(*(CHANGES[op][0] for op in ops))
    assert shown(doc) == expected and out["warnings"] == []
    assert shown(doc, accepted=False) == (before if header == SUGGEST else expected)


@each_command
def test_a_dry_run_writes_nothing(google, terms, run_ok, name) -> None:
    doc = google.add(google.text("🎉 Start old end.\n"))
    before = doc.snapshot()
    out = run_ok(name, *(part for key, value in COMMANDS[name][0].items() for part in (f"--{key}", value)), "--dry-run")
    assert doc.snapshot() == before and out["changed"] is True and out["warnings"] == []


def test_a_term_in_a_later_tab_becomes_green_there(google, terms, run_ok) -> None:
    doc = google.add(google.text("A first tab with some words.\n"))
    google.add_tab(doc, google.text("Text\n"))
    run_ok("edit-insert", "--after", "Text", "--text", " of a tester", "--tab", "Second")
    assert (shown(doc), shown(doc, tab=1)) == ("A first tab with some words.\n", "Text of a {tester}\n")


def test_an_append_that_tries_again_colors_the_term_at_its_new_place(google, terms, run_ok) -> None:
    doc = google.add(google.text("Text.\n"))

    def someone_else_writes_once() -> None:
        google.before_write = None
        doc.someone_inserts("Text", "Some more words. ")

    google.before_write = someone_else_writes_once
    run_ok("edit-append", "--text", " See tester")
    assert shown(doc) == "Some more words. Text. See {tester}\n"


def test_a_term_in_bullets_and_several_lines_becomes_green_but_not_in_a_heading(google, terms, run_ok) -> None:
    doc = google.add(google.text("Text.\n"))
    run_ok("edit-append", "--text", "\n# A tester\n- 🙂 tester\ntester\n\n###### tester\ntest plan, tester")
    assert shown(doc) == "Text.\nA tester\n🙂 {tester}\n{tester}\n\ntester\n{test plan}, {tester}\n"
    assert [kind for kind, _ in doc.lines()] == ["text", "h1", "bullet", "text", "text", "h6", "text"]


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


@pytest.mark.parametrize("before", ["a", "é", "7", "_", "/", ".", "-", "#", "$"])
def test_a_term_directly_after_such_a_character_stays_plain(google, terms, run_ok, before) -> None:
    doc = google.add(google.text("Text.\n"))
    run_ok("edit-append", "--text", f" See {before}test plan and tester.")
    assert shown(doc) == f"Text. See {before}test plan and {{tester}}.\n"


@pytest.mark.parametrize("after", ["a", "é", "7", "_", "/", "-", ".md", ".7", "._", "@example.com", "@é", "@7", "@_"])
def test_a_term_directly_before_such_a_character_stays_plain(google, terms, run_ok, after) -> None:
    doc = google.add(google.text("Text.\n"))
    run_ok("edit-append", "--text", f" See test plan{after} and tester.")
    assert shown(doc) == f"Text. See test plan{after} and {{tester}}.\n"


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("(", ")"),
        ('"', '"'),
        ("“", "”"),
        ("**", "**"),
        ("🙂", "🙂"),
        (":", ":"),
        ("[", "]"),
        ("\\", "\\"),
        ("@", "("),
        ("=", "="),
        ("~", "~"),
        ("", "."),
        ("", "..."),
        ("", " @ noon"),
        ("", "@"),
        ("", "@(here)"),
    ],
)
def test_a_term_beside_other_marks_becomes_green(google, terms, run_ok, before, after) -> None:
    doc = google.add(google.text("Text.\n"))
    run_ok("edit-append", "--text", f" See {before}test plan{after}")
    assert shown(doc) == f"Text. See {before}{{test plan}}{after}\n"


@pytest.mark.parametrize(
    ("old", "after", "new", "expected"),
    [
        ("Our test now.\n", "test", " plan, tester,", "Our test plan, {tester}, now.\n"),
        ("Our row now.\n", "Our", " tester, test plan", "Our {tester}, test plan row now.\n"),
        ("In src/ now.\n", "src/", "test plan, tester", "In src/test plan, {tester} now.\n"),
        ("In s now.\n", "In ", "tester, test plan", "In {tester}, test plans now.\n"),
        ("Ask @example.com now.\n", "Ask ", "tester, test plan", "Ask {tester}, test plan@example.com now.\n"),
        ("`run it` now.\n", "run ", "test plan`, tester, `", "`run test plan`, {tester}, `it` now.\n"),
        ("```\nuv sync\n```\nEnd.\n", "uv sync", "\ntest plan", "```\nuv sync\ntest plan\n```\nEnd.\n"),
        ("\ue907uv sync\n\ue907\nEnd.\n", "uv sync", "\ntest plan", "\ue907uv sync\ntest plan\n\ue907\nEnd.\n"),
    ],
    ids=[
        "starts_in_the_doc",
        "longer_one_ends_in_the_doc",
        "slash_before",
        "letter_after",
        "address_after",
        "backticks_around",
        "typed_block",
        "googles_block",
    ],
)
def test_text_already_in_the_doc_counts(google, terms, insert, run_ok, old, after, new, expected) -> None:
    doc = google.add(google.text(old))
    insert(after, new)
    run_ok("edit-append", "--text", " tester")
    assert shown(doc) == f"{expected[:-1]} {{tester}}\n"


@pytest.mark.parametrize(
    ("new", "expected"),
    [
        (f"[all of test plan here]({OTHER})", None),
        (f"[test plan]({OTHER})", None),
        ("`test plan`", None),
        ("```\ntest plan\n```", None),
        ("~~~\ntest plan\n~~~", None),
        ("`a` test plan `b`", "`a` {test plan} `b`"),
        ("https://example.com/?q=(tester)", None),
        ("HTTPS://example.com/?q=tester, Http://example.com/?q=tester", None),
        ("HTTPS://example.com/?q=path:tools__contract", None),
        ("https://example.com/?q= tester", "https://example.com/?q= {tester}"),
        ("[[test plan]] [[see tester now]]", None),
        ("NN Glossary", LINKS["NN Glossary"]),
        ("[[NN Glossary]]", LINKS["NN Glossary"]),
        ("tools__contract, test plan", f"{LINKS['tools__contract']}, {{test plan}}"),
    ],
)
def test_terms_in_links_code_and_brackets_get_no_color(google, terms, run_ok, new, expected) -> None:
    doc = google.add(google.text("Text.\n"))
    run_ok("edit-append", "--text", f"\n{new}\nThen tester")
    assert shown(doc) == f"Text.\n{expected or new}\nThen {{tester}}\n"


@pytest.mark.parametrize("font", ["Courier New", "Menlo"])
def test_a_term_that_takes_a_monospaced_font_gets_no_color(google, terms, insert, run_ok, font) -> None:
    doc = google.add(google.text("Use "), google.text("uv sync", font=font), google.text(" now.\n"))
    insert("uv sync", " tester")
    run_ok("edit-append", "--text", " tester")
    assert shown(doc) == "Use «uv sync tester» now. {tester}\n"


def test_a_term_beside_text_in_another_font_becomes_green_and_that_text_keeps_its_font(google, terms, insert) -> None:
    doc = google.add(google.text("Use this", font="Georgia"), google.text("\nEnd.\n"))
    insert("this", " tester")
    assert re.sub("[«»]", "", shown(doc)) == "Use this {tester}\nEnd.\n"


# A term that is also a name of an NN doc.


@pytest.mark.parametrize("why", ["own_title", "title_of_two_docs", "no_list_of_titles", "no_folder"])
def test_a_term_that_is_a_name_that_stays_plain_becomes_green(google, terms, run_ok, monkeypatch, why) -> None:
    kept = f"doc-titles/{google.nn_folder_id}.json"
    if why == "title_of_two_docs":
        _keep(kept, docs={**TITLES, "IdTwin_0123456789-abcdefghijklmnopqrstuvwxyz": "NN Glossary"})
    elif why == "no_list_of_titles":
        _keep(kept, docs=TITLES, age=timedelta(hours=2))
        google.list_failure = 503
    elif why == "no_folder":
        monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", "")
    doc = google.add(google.text("Text.\n"), title="NN Glossary" if why == "own_title" else "Page")
    run_ok("edit-append", "--text", " NN Glossary, tester")
    assert shown(doc) == "Text. {NN Glossary}, {tester}\n"


# create --from-md, where Google itself gives the text between backticks the look of a term.


@pytest.fixture(params=["command", "mcp"])
def create(request, google, run_command, run_mcp_tool, tmp_path):
    """Make a doc from Markdown, as the command or as the MCP tool, and give the doc and the result."""

    def run(markdown: str, title: str = "Fresh page"):
        if request.param == "mcp":
            out = run_mcp_tool("gdocs_create", title=title, markdown=markdown)
        else:
            page = tmp_path / "page.md"
            page.write_text(markdown)
            out = run_command("create", "--title", title, "--from-md", str(page)).out
        assert out.get("output_state") == "ok", out
        return google.docs[out["document_id"]], out

    return run


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("A tester, or test plan row.", "A {tester}, or {test plan row}."),
        ("read\\_it, \\#edit, read_it, #edit", "{read_it}, {#edit}, {read_it}, {#edit}"),
        ("src\\_tester, tester\\_x, \\#tester, tester\\-x, tester\\.py", "src_tester, tester_x, #tester, tester-x, tester.py"),
        ("**tester** (tester) tester's", "{tester} ({tester}) {tester}'s"),
        ("`uv sync`tester", "{uv sync}tester"),
        ("tester`uv sync`", "tester{uv sync}"),
        ("`a tester b` `read\\_it`", "{a tester b} {read\\_it}"),
        ("# A tester", "A tester"),
        ("## A tester, `uv sync`", "A tester, {uv sync}"),
        (
            "| tester | b |\n| --- | --- |\n| A tester | read\\_it |\n| `a tester b` | src/tester |",
            "{tester}\nb\nA {tester}\n{read_it}\n{a tester b}\nsrc/tester",
        ),
        (f"[all of tester here]({OTHER}), [tester]({OTHER})", f"[all of tester here]({OTHER}), [tester]({OTHER})"),
        ("NN Glossary, tools\\_\\_contract", f"{LINKS['NN Glossary']}, {LINKS['tools__contract']}"),
        ("[[test plan]] https://example.com/?q=(tester)", "[[test plan]] https://example.com/?q=(tester)"),
        ("Testers, src/tester.md", "Testers, src/tester.md"),
        ("tester@example.com, tester @ noon", "tester@example.com, {tester} @ noon"),
        ("HTTPS://example.com/?q=tester or Http://example.com/?q=tester", "HTTPS://example.com/?q=tester or Http://example.com/?q=tester"),
    ],
    ids=[
        "terms",
        "backslash_in_a_term",
        "backslash_beside_a_term",
        "marks",
        "after_code",
        "before_code",
        "in_code",
        "heading",
        "heading_with_code",
        "table",
        "links",
        "names",
        "brackets_and_address",
        "other_words",
        "email_address",
        "address_in_capitals",
    ],
)
def test_create_colors_terms_by_the_same_rules(google, terms, create, line, expected) -> None:
    doc, out = create(f"Intro.\n\n{line}\n\nThen tester.\n")
    assert shown(doc) == f"Intro.\n\n{expected}\n\nThen {{tester}}.\n" and out["warnings"] == []


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("agent\\_tasks\\_\\_list", "agent_tasks__list"),
        ("agent_tasks__list", "agent_tasks__list"),
        ("x\\#edit", "x#edit"),
        ("\\_\\_list", "{__list}"),
        ("(\\_\\_list) \\#edit", "({__list}) {#edit}"),
    ],
)
def test_create_judges_a_term_that_starts_with_an_escaped_mark_by_the_text_before_it(google, terms, create, line, expected) -> None:
    keep_terms([*TERMS, "__list"])
    doc, _ = create(f"See {line} now.\n\nThen tester.\n")
    assert shown(doc) == f"See {expected} now.\n\nThen {{tester}}.\n"


@pytest.mark.parametrize(
    ("line", "expected", "emphasized"),
    [
        ("The **tester**s run", "The testers run", "tester"),
        ("**tester**, x", "{tester}, x", "tester"),
        ("pre**tester** x", "pretester x", "tester"),
        ("a **test plan**7 x", "a test plan7 x", "test plan"),
        ("The *tester*s run", "The testers run", "tester"),
        ("(*tester*) x", "({tester}) x", "tester"),
        ("***tester***s, ***test plan***", "testers, {test plan}", "testertest plan"),
        ("The **a tester**s run", "The a testers run", "a tester"),
        ("The **tester a**s run", "The {tester} as run", "tester a"),
    ],
)
def test_create_keeps_asterisks_as_marks_around_a_term(google, terms, create, line, expected, emphasized) -> None:
    doc, _ = create(f"{line}\n\nThen tester.\n")
    assert shown(doc) == f"{expected}\n\nThen {{tester}}.\n"
    assert "".join(t["unit"] for t in doc.tokens if t["kind"] == "char" and {"bold", "italic"} & set(t["text_style"])) == emphasized


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        ("Press the ` key, then ask a tester.", "Press the ` key, then ask a tester."),
        ("A tester has a ` key.", "A tester has a ` key."),
        ("A tester\nhas a ` key.\nThe test plan row", "A tester\nhas a ` key.\nThe test plan row"),
        ("Press ` now,\nthen ` and tester", "Press ` now,\nthen ` and tester"),
        ("`uv sync`, a ` key and tester", "{uv sync}, a ` key and tester"),
        ("Press the ` key of tools\\_\\_contract", f"Press the ` key of {LINKS['tools__contract']}"),
        ("Press `uv sync`,\nthen `x` and tester", "Press {uv sync},\nthen {x} and {tester}"),
    ],
    ids=["before_the_term", "after_the_term", "on_another_line", "one_on_each_of_two_lines", "after_code", "a_name", "all_with_partners"],
)
def test_create_keeps_the_words_of_a_paragraph_with_a_backtick_without_a_partner(google, terms, create, lines, expected) -> None:
    doc, _ = create(f"First tester.\n\n{lines}\n\nThen tester.\n")
    assert shown(doc) == f"First {{tester}}.\n\n{expected}\n\nThen {{tester}}.\n"


@pytest.mark.parametrize(
    ("line", "expected", "bold"),
    [
        ("__test plan__ is ready", "test plan is ready", "test plan"),
        ("__test and tester", "{__test} and {tester}", ""),
        ("__test and __test", "{__test} and {__test}", ""),
        ("__a tester b__ and tester", "a tester b and {tester}", "a tester b"),
        ("__One__ tester __two__", "One {tester} two", "Onetwo"),
        ("A tester (__test plan__)", "A {tester} (test plan)", "test plan"),
        ("**a tester** and __test plan__", "a {tester} and test plan", "a testertest plan"),
    ],
    ids=["at_the_start", "no_bold", "twice_no_bold", "inside_and_after", "between_two", "at_the_end", "beside_asterisks"],
)
def test_create_keeps_underscores_as_marks_of_bold(google, terms, create, line, expected, bold) -> None:
    keep_terms([*TERMS, "__test"])
    doc, _ = create(f"{line}\n\nThen tester.\n")
    assert shown(doc) == f"{expected}\n\nThen {{tester}}.\n"
    assert "".join(t["unit"] for t in doc.tokens if t["kind"] == "char" and "bold" in t["text_style"]) == bold


def test_create_leaves_a_code_block_as_google_makes_it(google, terms, create) -> None:
    page = "Intro.\n```\ntester\nx read\\_it\n```\nThen {}.\n"
    plain, _ = create(page.format("nothing"))
    doc, _ = create(page.format("tester"))
    assert shown(doc) == shown(plain).replace("nothing", "{tester}") and "{tester\nx read\\_it\n}" in shown(doc)


def test_the_header_lines_of_a_created_doc_stay_plain(google, terms, create) -> None:
    doc, _ = create(f"{HEADER.lstrip()}\nA tester\nOwner: tester\n")
    assert shown(doc) == f"{HEADER.lstrip()}\nA {{tester}}\nOwner: {{tester}}\n"


@pytest.mark.parametrize("title", ["some__prompt", "some__instructions", "some__handoff"])
def test_create_colors_nothing_in_a_doc_with_such_a_title(google, terms, create, title) -> None:
    doc, _ = create("A tester\n", title=title)
    other, _ = create("A tester\n", title=f"{title}_notes")
    assert (shown(doc), shown(other)) == ("A tester\n", "A {tester}\n")


def test_create_does_not_fail_without_a_readable_glossary(google, glossary, create) -> None:
    google.doc_failures[GLOSSARY_ID] = 503
    doc, out = create("A tester\n")
    assert out["warnings"] and shown(doc) == "A tester\n"


# Headings and header lines.

HEADING_STYLES = ["HEADING_1", "HEADING_6", "TITLE", "SUBTITLE"]


@pytest.mark.parametrize("style", HEADING_STYLES)
def test_only_the_lines_between_the_first_and_last_become_green_in_a_heading(google, terms, insert, style) -> None:
    doc = google.add(google.text("Top now\n", style=style), google.text("End.\n"))
    insert("Top", " tester\ntester\nA tester")
    assert shown(doc) == "Top tester\n{tester}\nA tester now\nEnd.\n"


@pytest.mark.parametrize("style", HEADING_STYLES)
def test_a_term_that_replaces_a_heading_stays_plain(google, terms, replace, style) -> None:
    doc = google.add(google.text("Top\n", style=style), google.text("End\n"))
    replace("Top", "tester")
    replace("End", "tester")
    assert shown(doc) == "tester\n{tester}\n"


@pytest.mark.parametrize("style", HEADING_STYLES)
@pytest.mark.parametrize(
    ("after", "new", "expected"),
    [
        ("Top", "\nA tester", "Above.\nTop\nA {tester}\nEnd.\n"),
        ("Top", " tester\nA tester", "Above.\nTop tester\nA {tester}\nEnd.\n"),
        ("Top", " tester", "Above.\nTop tester\nEnd.\n"),
        ("Above.\n", "A tester\n", "Above.\nA {tester}\nTop\nEnd.\n"),
        ("Above.\n", "A tester ", "Above.\nA tester Top\nEnd.\n"),
        ("Above.\n", "# A tester\ntester\n", "Above.\nA tester\n{tester}\nTop\nEnd.\n"),
    ],
    ids=["below", "in_it_and_below", "in_it", "above", "at_its_start", "a_heading_and_a_line_above"],
)
def test_a_term_in_a_paragraph_beside_a_heading_becomes_green(google, terms, insert, style, after, new, expected) -> None:
    doc = google.add(google.text("Above.\n"), google.text("Top\n", style=style), google.text("End.\n"))
    insert(after, new)
    assert shown(doc) == expected
    assert_only_normal_lines_are_green(doc)


@pytest.mark.parametrize("style", HEADING_STYLES)
@pytest.mark.parametrize("way", ["direct", "suggest", "change_list"])
def test_a_term_in_a_paragraph_appended_below_a_heading_becomes_green(google, terms, run_ok, apply, way, style) -> None:
    doc = google.add(google.text("Top\n", style=style))
    if way == "change_list":
        apply({"op": "append", "text": " tester\nA tester"})
    else:
        run_ok("edit-append", "--text", " tester\nA tester", *(["--suggest"] if way == "suggest" else []))
    assert shown(doc) == "Top tester\nA {tester}\n"
    assert_only_normal_lines_are_green(doc)


@pytest.mark.parametrize(
    ("find", "new", "expected"),
    [("Top\nText", "tester\ntester", "tester\n{tester}\nEnd.\n"), ("Top\n", "tester\n", "tester\nText\nEnd.\n")],
    ids=["into_the_next_paragraph", "with_its_line_break"],
)
def test_a_replacement_that_starts_in_a_heading(google, terms, replace, find, new, expected) -> None:
    doc = google.add(google.text("Top\n", style="HEADING_2"), google.text("Text\nEnd.\n"))
    replace(find, new)
    assert shown(doc) == expected
    assert_only_normal_lines_are_green(doc)


@pytest.mark.parametrize("header", ["", SUGGEST], ids=["edit_doc", "suggest_doc"])
@pytest.mark.parametrize("style", HEADING_STYLES)
def test_a_term_in_a_table_cell_with_a_heading_style_stays_plain(google, terms, apply, header, style) -> None:
    doc = google.add(google.text(f"{header}Intro.\n"), google.table(["Name", "Meaning"], ["one", "first"], ["two", "second"]), google.text("End.\n"))
    first = next(i for i in range(len(doc.tokens)) if "".join(t.get("unit", "") for t in doc.tokens[i : i + 6]) == "first\n")
    doc.tokens[first + 5]["paragraph_style"] = {"namedStyleType": style}
    apply(*({"op": "table_cell_set", "row_key": key, "column": "Meaning", "text": "A tester"} for key in ("one", "two")))
    assert shown(doc) == f"{header}Intro.\nName\nMeaning\none\nA tester\ntwo\nA {{tester}}\nEnd.\n"


@pytest.mark.parametrize("tag", ["#edit", "#suggest"])
@pytest.mark.parametrize(
    ("new", "expected"),
    [
        ("\nA tester", "\nA {tester}"),
        ("\n\nA tester", "\n\nA {tester}"),
        ("\nOwner: tester", "\nOwner: tester"),
        ("\nRelated: tester\nA tester", "\nRelated: tester\nA {tester}"),
        (" tester\nA tester", " tester\nA {tester}"),
    ],
    ids=["a_line", "after_an_empty_line", "a_header_line", "a_header_line_and_a_line", "in_the_header_and_below"],
)
def test_a_term_in_a_paragraph_added_below_the_header_becomes_green(google, terms, insert, tag, new, expected) -> None:
    doc = google.add(google.text(f"Owner: y · {tag}\nStatus: z\nText.\n"))
    insert("Status: z", new)
    assert shown(doc) == f"Owner: y · {tag}\nStatus: z{expected}\nText.\n"


def test_a_term_in_the_docs_header_stays_plain(google, terms, insert) -> None:
    doc = google.add(google.text("Parent: x · Owner: y · #raw\nRelated: z\nText\n"))
    for after in ("y", "z", "Text"):
        insert(after, " tester")
    assert shown(doc) == "Parent: x · Owner: y tester · #raw\nRelated: z tester\nText {tester}\n"


HEADER = "\nParent: tester\nIndex: tester\n\nOwner: tester\nExports To: tester\nStatus: tester\nRelated: tester\n"


@pytest.mark.parametrize("above", ["", "Above."], ids=["whole_tab", "below_a_line"])
def test_header_lines_in_the_text_of_edit_replace_all_stay_plain(google, terms, run_ok, above) -> None:
    kept = [google.text(f"{above}\n"), google.horizontal_line()] if above else []
    doc = google.add(*kept, google.text("Old.\n"))
    run_ok("edit-replace-all", "--text", f"{HEADER}A tester\nOwner: tester", "--expected-revision-id", "rev-1")
    assert shown(doc).endswith(f"{HEADER.lstrip()}A {{tester}}\nOwner: {{tester}}\n")


@pytest.fixture(params=["edit-replace-all", "create"])
def make_whole(request, google, run_ok, run_command, tmp_path):
    """Write this text as a doc's whole text, by either of the two commands that can, and give the doc."""

    def run(words: str):
        if request.param == "edit-replace-all":
            doc = google.add(google.text("Old.\n"))
            run_ok("edit-replace-all", "--text", words, "--expected-revision-id", "rev-1")
            return doc
        page = tmp_path / "page.md"
        page.write_text(words)
        result = run_command("create", "--title", "Fresh page", "--from-md", str(page))
        assert result.state == "ok", result
        return google.docs[result.out["document_id"]]

    return run


@pytest.mark.parametrize(
    ("above", "is_header"),
    [("My tester\n\n", True), ("# My tester\n", True), ("One\nTwo\n\nThree\nFour\n", True), ("One\nTwo\nThree\nFour\n\nFive\n", False)],
    ids=["title", "heading", "fifth_line", "sixth_line"],
)
def test_header_lines_below_a_title_stay_plain(google, terms, make_whole, above, is_header) -> None:
    doc = make_whole(f"{above}Owner: tester · #suggest\n\nStatus: tester\nA tester\nRelated: tester\n")
    header = "Owner: tester · #suggest\n\nStatus: tester\n"
    expected = header if is_header else header.replace("tester", "{tester}")
    title = above.removeprefix("# ") if above.startswith("# ") else above.replace("tester", "{tester}")
    assert shown(doc) == f"{title}{expected}A {{tester}}\nRelated: {{tester}}\n"


@pytest.mark.parametrize(
    "lines",
    [
        "**Parent:** tester · #raw\n**Owner: tester · #kiss**\n",
        "*Owner:* tester\n***Status:*** tester\n",
        "__Owner:__ tester\n_Related:_ tester\n",
        "**My page**\n\n**Owner:** tester\nStatus: tester\n",
        "Owner: tester\n\n**Related:** tester\n",
    ],
    ids=["bold", "italic", "underscores", "below_a_title", "second_line"],
)
def test_header_lines_with_marks_before_their_first_word_stay_plain(google, terms, make_whole, lines) -> None:
    look = shown(make_whole(f"{lines}A tester\n**Owner:** tester\n"))
    header, body = look.split("A {tester}\n")
    assert header.count("tester") == lines.count("tester") and "{" not in header and "{tester}" in body


@pytest.fixture(params=["direct", "suggest", "change_list"])
def append(request, run_ok, apply):
    """Append text to the doc, by each of the three ways."""

    def run(new: str, tab: str | None = None) -> dict:
        if request.param == "change_list":
            return apply({"op": "append", "text": new}, **({"tab_id": tab} if tab else {}))
        return run_ok("edit-append", "--text", new, *(["--suggest"] if request.param == "suggest" else []), *(["--tab", tab] if tab else []))

    return run


@pytest.mark.parametrize("above", ["", "My page\n\n"], ids=["at_the_top", "below_a_title"])
def test_header_lines_in_the_first_text_of_an_empty_doc_stay_plain(google, terms, append, above) -> None:
    doc = google.add(google.text("\n"))
    append(f"{above}Owner: tester · #edit\n\n**Related:** tester\nA tester\nStatus: tester")
    assert shown(doc) == f"{above}Owner: tester · #edit\n\n**Related:** tester\nA {{tester}}\nStatus: {{tester}}\n"


def test_header_lines_in_the_first_text_of_an_empty_tab_stay_plain(google, terms, append) -> None:
    doc = google.add(google.text("Text.\n"))
    google.add_tab(doc, google.text("\n"))
    append("Owner: tester\nA tester", tab="t.second")
    assert shown(doc, tab=1) == "Owner: tester\nA {tester}\n"


def test_such_lines_appended_to_a_doc_with_text_are_no_header(google, terms, append) -> None:
    doc = google.add(google.text("Text.\n"))
    append("\nOwner: tester\nA tester")
    assert shown(doc) == "Text.\nOwner: {tester}\nA {tester}\n"


# Docs and commands that are left out.

ELSEWHERE = "Other_0123456789-abcdefghijklmnopqrstuvwxyz"


def _append_to_both(google, run_mcp_tool) -> str:
    """Append a term to the doc and to one elsewhere, and give the doc as shown."""
    doc, other = google.docs[google.doc_id], google.add(google.text("Text.\n"), doc_id=ELSEWHERE, title="Elsewhere")
    changes = [{"op": "append", "text": " tester"}, {"op": "append", "doc": ELSEWHERE, "text": " tester"}]
    out = run_mcp_tool("gdocs_change_list_apply", doc_id_or_url=google.doc_id, changes=changes)
    assert out.get("output_state") == "applied" and all(result["warnings"] == [] for result in out["docs"]), out
    return shown(doc) + shown(other)


@pytest.mark.parametrize("title", ["some__prompt", "some__instructions", "some__handoff"])
def test_no_terms_are_colored_in_a_doc_with_such_a_title(google, terms, run_mcp_tool, title) -> None:
    google.add(google.text("Text.\n"), title=title)
    assert _append_to_both(google, run_mcp_tool) == "Text. tester\nText. {tester}\n"


def test_no_terms_are_colored_in_a_published_doc(google, terms, run_mcp_tool) -> None:
    configure(glossary_id=GLOSSARY_ID, website_docs=["another", google.doc_id])
    google.add(google.text("Text.\n"))
    assert _append_to_both(google, run_mcp_tool) == "Text. tester\nText. {tester}\n"


@pytest.mark.parametrize(
    ("value", "is_green"),
    [([], True), ("x", False), ({}, False), (7, False), (None, False), ([7], False), (["x", None], False), (False, False)],
    ids=repr,
)
def test_a_damaged_list_of_website_docs_stops_all_color(google, terms, run_mcp_tool, value, is_green) -> None:
    configure(glossary_id=GLOSSARY_ID, website_docs=value)
    google.add(google.text("Text.\n"))
    assert _append_to_both(google, run_mcp_tool) == ("Text. {tester}\n" if is_green else "Text. tester\n") * 2


def test_entries_and_comments_color_no_terms(google, terms, run_ok) -> None:
    doc = google.add(google.text("Text.\n"))
    run_ok("comment", "--quote", "Text", "--text", "A tester")
    assert run_ok("entry-post", "--to", "agy", "Ask a tester")["warnings"] == []
    run_ok("edit-append", "--text", "\ntester")
    assert doc.comments[0]["headPost"]["content"] == "A tester"
    assert re.fullmatch(r"Text\.\n\[[^{}]*\] Ask a tester\n\{tester\}\n", shown(doc)), shown(doc)


@pytest.mark.parametrize("words", ["tester", "tester, #edit", ""], ids=["term", "list", "empty_paragraph"])
@pytest.mark.parametrize("way", ["command", "mcp"])
@pytest.mark.parametrize("tag", ["#edit", "#suggest"])
def test_an_entry_after_a_green_term_is_ordinary(google, terms, run_ok, run_mcp_tool, way, tag, words) -> None:
    end = [google.text("Text "), green(google, words), google.text("\n")] if words else [google.text("Text\n"), green(google, "\n")]
    doc = google.add(google.text(f"Owner: x · {tag}\n"), *end)
    if words:
        style_last_break(doc)
    if way == "command":
        run_ok("entry-post", "--to", "agy", "Ask a tester\nof tools__contract")
    else:
        run_mcp_tool("gdocs_entry_post", doc_id_or_url=google.doc_id, to=["agy"], text="Ask a tester\nof tools__contract")
    look = shown(doc, breaks_count=bool(words))
    above, last = (f"Text {{{words}}}\n", "«\n»") if words else ("Text\n", "\n")
    entry = re.fullmatch(re.escape(f"Owner: x · {tag}\n{above}") + r"\n?\[[^{}«»]*→ agy\] Ask a tester\nof tools__contract" + last, look)
    assert entry, look


def test_archived_entries_get_no_color(google, terms, run_ok) -> None:
    google.add(google.text("Intro.\n" + "".join(f"[2026-01-0{day} 10:00 PST — claude → agy] A tester\n" for day in (1, 2))))
    run_ok("archive-entries", "--archive-title-prefix", "Archive", "--folder", google.nn_folder_id, "--apply")
    (archive,) = [other for other in google.docs.values() if other.doc_id != google.doc_id]
    assert "A tester\n" in shown(archive)
    run_ok("edit-append", "--text", " tester")
    assert shown(google.docs[google.doc_id]).endswith("A tester {tester}\n")


def test_link_doc_names_colors_nothing(google, terms, run_ok) -> None:
    doc = google.add(google.text("A tester and tools__contract and test plan\n"))
    run_ok("link_doc_names")
    run_ok("edit-append", "--text", " tester")
    assert shown(doc) == f"A tester and {LINKS['tools__contract']} and test plan {{tester}}\n"


@pytest.mark.parametrize(("options", "expected"), [([], f"[tester]({OTHER})"), (["--no-preserve-link"], "{tester}")], ids=["kept", "dropped"])
@pytest.mark.parametrize("name", ["edit-replace", "suggest-replace"])
def test_a_term_that_replaces_a_link_is_green_only_without_the_link(google, terms, run_ok, name, options, expected) -> None:
    doc = google.add(google.text("See "), google.text("old words", link=OTHER), google.text(" now\n"))
    run_ok(name, "--find", "old words", "--replace", "tester", *options)
    assert shown(doc) == f"See {expected} now\n"


@pytest.fixture(params=["edit-replace", "suggest-replace", "change_list"])
def replace_without_link(request, run_ok, apply):
    """Replace text with --no-preserve-link, by each of the three ways."""

    def run(find: str, new: str) -> dict:
        if request.param == "change_list":
            return apply({"op": "replace", "find": find, "text": new, "preserve_link": False})
        return run_ok(request.param, "--find", find, "--replace", new, "--no-preserve-link")

    return run


@pytest.mark.parametrize("was_green", [True, False], ids=["green", "plain"])
@pytest.mark.parametrize("rest", ["", " now"], ids=["paragraph_end", "mid_paragraph"])
@pytest.mark.parametrize("found_as", ["tools__contract", "[[tools__contract]]"], ids=["words", "short_form"])
def test_the_same_text_without_its_link_keeps_only_its_terms_green(google, terms, replace_without_link, was_green, rest, found_as) -> None:
    contract = next(doc_id for doc_id, title in TITLES.items() if title == "tools__contract")
    link = google.text("tools__contract", link=f"https://docs.google.com/document/d/{contract}/edit")
    term = green(google, "tester") if was_green else google.text("tester")
    doc = google.add(google.text("See "), link, google.text(" and "), term, google.text(f"{rest}\nEnd.\n"))
    style_breaks(doc)
    assert replace_without_link(f"See {found_as} and tester", "See tools__contract and tester")["changed"] is True
    assert shown(doc, breaks_count=False) == f"See tools__contract and {{tester}}{rest}\nEnd.\n"


@pytest.mark.parametrize("term", ["tester", "NN Glossary"], ids=["term", "term_that_is_also_a_name"])
def test_a_linked_term_replaced_with_itself_becomes_green_without_its_link(google, terms, replace_without_link, term) -> None:
    doc = google.add(google.text("See "), google.text(term, link=OTHER), google.text(" now\n"))
    replace_without_link(term, term)
    assert shown(doc) == f"See {{{term}}} now\n"


def test_the_same_text_is_not_written_although_it_holds_a_term(google, terms, replace) -> None:
    google.add(google.text("A tester now.\n"))
    assert replace("tester", "tester")["changed"] is False and google.writes_received == 0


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


@pytest.mark.parametrize("after", ["", " now"], ids=["paragraph_end", "mid_paragraph"])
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
def test_text_after_a_green_term_is_ordinary(around, terms, insert, new, expected, after) -> None:
    _, look = around("tester", after=after)
    insert("tester", new)
    assert look() == f"A {{tester}}{expected}{after}"


def test_text_after_a_green_term_takes_no_font_from_the_words_around_it(google, terms, insert) -> None:
    doc = google.add(google.text("A ", font="Georgia"), green(google, "tester"), google.text(" now\n", font="Georgia"))
    insert("tester", " or runner")
    assert shown(doc) == "«A »{tester} or runner« now\n»"


@pytest.mark.parametrize("words", ["tester", "tester, #edit"], ids=["term", "list"])
@pytest.mark.parametrize("options", [[], ["--suggest"]], ids=["direct", "suggest"])
@pytest.mark.parametrize("new", [" and more", "\nEnd", "\nA tester"], ids=["same_line", "new_line", "new_line_with_a_term"])
def test_an_append_after_a_green_term_leaves_the_last_line_break_alone(google, terms, run_ok, new, options, words) -> None:
    doc = google.add(google.text("A "), green(google, words), google.text("\n"))
    style_last_break(doc)
    run_ok("edit-append", "--text", new, *options)
    assert shown(doc) == f"A {{{words}}}{new.replace('tester', '{tester}')}«\n»"


def test_an_append_after_a_green_term_is_ordinary(google, terms, run_ok) -> None:
    doc = google.add(google.text("A tester\n"))
    run_ok("edit-replace", "--find", "tester", "--replace", "test plan")
    run_ok("edit-append", "--text", " and more")
    run_ok("edit-append", "--text", "\ntester")
    run_ok("edit-append", "--text", "\nEnd")
    assert shown(doc) == "A {test plan} and more\n{tester}\nEnd\n"


def test_text_before_a_green_term_at_the_start_of_a_paragraph_is_ordinary(around, terms, insert) -> None:
    _, look = around("tester", before="")
    insert("First.\n", "My ")
    assert look() == "My {tester} now"


@pytest.mark.parametrize(
    ("find", "new", "expected"),
    [
        ("tester", "runner", "A {runner} now"),
        ("tester", "a runner", "A a runner now"),
        ("tester", "test plan", "A {test plan} now"),
        ("tester", "runner, #new_word", "A {runner, #new_word} now"),
        ("tester", "tester, a runner", "A {tester}, a runner now"),
        ("tester", "tools__contract", f"A {LINKS['tools__contract']} now"),
        ("tester", "src/tester.md", "A src/tester.md now"),
        ("tester", "https://example.com/tester", "A https://example.com/tester now"),
        ("tester", "tester, src/tester.md", "A {tester}, src/tester.md now"),
        ("A tester", "Something", "Something now"),
        ("tester now", "runner", "A runner"),
        ("test", "wait", "A {waiter} now"),
        ("ster", "xt", "A {text} now"),
        ("tester", "", "A  now"),
    ],
    ids=[
        "one_word",
        "with_a_space",
        "another_term",
        "a_list",
        "not_a_list",
        "a_name",
        "a_path",
        "an_address",
        "a_list_with_a_path",
        "more_than_the_term",
        "from_the_term_on",
        "its_start",
        "its_end",
        "deleted",
    ],
)
def test_text_that_replaces_a_green_term(around, terms, replace, find, new, expected) -> None:
    _, look = around("tester")
    replace(find, new)
    assert look() == expected


@pytest.mark.parametrize(
    ("new", "expected"),
    [("# tester", "tester"), ("tester,\nrunner", "{tester},\nrunner"), ("runner\ntester", "runner\n{tester}")],
    ids=["a_heading", "a_term_and_a_line", "a_line_and_a_term"],
)
def test_a_heading_or_lines_that_replace_a_green_term(around, terms, replace, new, expected) -> None:
    doc, look = around("tester", before="", after="")
    replace("tester", new)
    assert look() == expected
    assert [kind for kind, words in doc.lines() if words == "tester"] in ([], ["h1" if new.startswith("#") else "text"])


@pytest.mark.parametrize("words", ["tester", "tester, #edit"], ids=["term", "list"])
@pytest.mark.parametrize(
    ("new", "expected"),
    [("See tools__contract\n", f"See {LINKS['tools__contract']}\n"), ("runner\n", "runner\n"), ("A tester\n", "A {tester}\n")],
    ids=["a_name", "a_word", "a_term"],
)
def test_a_line_replaced_right_above_a_green_term_is_ordinary(google, around, terms, replace, words, new, expected) -> None:
    _, look = around(words, before="Old\n")
    replace("Old\n", new)
    assert look() == f"{expected}{{{words}}} now"


@pytest.mark.parametrize(("new", "expected"), [("a runner", "a runner"), ("runner, #new_word", "{runner, #new_word}")], ids=["words", "a_list"])
def test_text_that_replaces_a_green_term_at_the_end_of_a_paragraph(around, terms, replace, new, expected) -> None:
    _, look = around("tester", after="")
    replace("tester", new)
    assert look() == f"A {expected}"


# What counts as a word there: letters, digits and _, with - or . inside it, and # or $ before it.

WORDS_AND_MARKS = pytest.mark.parametrize(
    ("new", "expected"),
    [
        ("AGENTS.md", "{AGENTS.md}"),
        ("$fail", "{$fail}"),
        ("test-run_2", "{test-run_2}"),
        ("AGENTS.md, $fail", "{AGENTS.md, $fail}"),
        ("tester.", "{tester}."),
        ("(tester)", "({tester})"),
        ("tester,", "{tester},"),
        ("runner.", "runner."),
        ("runner-", "runner-"),
        (".runner", ".runner"),
        ("runner, tester.", "runner, {tester}."),
    ],
)


@WORDS_AND_MARKS
def test_only_words_that_replace_a_green_term_stay_green_as_a_whole(around, terms, replace, new, expected) -> None:
    _, look = around("tester")
    replace("tester", new)
    assert look() == f"A {expected} now"


@WORDS_AND_MARKS
@pytest.mark.parametrize("header", ["Owner: x · #edit\n", SUGGEST], ids=["edit_doc", "suggest_doc"])
def test_only_words_in_a_new_row_below_a_green_cell_are_green_as_a_whole(google, terms, apply, header, new, expected) -> None:
    doc = _table_with_a_term(google, header, green(google, "tester\n"))
    apply({"op": "table_row_insert", "find": "one", "cells": ["two", new]})
    assert shown(doc, breaks_count=False) == f"{header}Key\nTerm\none\n{{tester}}\ntwo\n{expected}\nEnd.\n"


TERM_AND_MARKS = pytest.mark.parametrize(("new", "expected"), [("tester.", "{tester}."), ("(tester)", "({tester})"), ("tester,", "{tester},")])
SEE_CONTRACT = f" See {LINKS['tools__contract']}"


@TERM_AND_MARKS
@pytest.mark.parametrize("after", ["", " now"], ids=["paragraph_end", "mid_paragraph"])
@pytest.mark.parametrize("way", ["edit", "suggest", "change_list"])
def test_text_after_a_term_with_marks_that_replaced_a_green_term_is_ordinary(around, terms, run_ok, apply, way, new, expected, after) -> None:
    _, look = around("tester", after=after)
    if way == "change_list":
        apply({"op": "replace", "find": "tester", "text": new})
        apply({"op": "insert_after", "find": new, "text": " See tools__contract"})
    else:
        run_ok(f"{way}-replace", "--find", "tester", "--replace", new)
        run_ok(f"{way}-insert", "--after", new, "--text", " See tools__contract")
    assert look() == f"A {expected}{SEE_CONTRACT}{after}"


@TERM_AND_MARKS
@pytest.mark.parametrize("header", ["Owner: x · #edit\n", SUGGEST], ids=["edit_doc", "suggest_doc"])
def test_an_append_after_a_term_with_marks_that_replaced_a_green_term_is_ordinary(google, terms, replace, append, header, new, expected) -> None:
    doc = google.add(google.text(f"{header}A "), green(google, "tester"), google.text("\n"))
    replace("tester", new)
    append(" See tools__contract")
    assert shown(doc) == f"{header}A {expected}{SEE_CONTRACT}\n"


LIST = "tester, #edit"


@pytest.mark.parametrize("after", ["", " now"], ids=["paragraph_end", "mid_paragraph"])
@pytest.mark.parametrize("words", [LIST, "tester,test plan, #edit"], ids=["two", "three"])
def test_text_after_a_green_list_of_terms_is_ordinary(around, terms, insert, words, after) -> None:
    _, look = around(words, after=after)
    insert(words, " of tools__contract")
    assert look() == f"A {{{words}}} of {LINKS['tools__contract']}{after}"


@pytest.mark.parametrize("after", ["", " now"], ids=["paragraph_end", "mid_paragraph"])
@pytest.mark.parametrize(
    ("words", "new", "expected"),
    [
        (LIST, "runner", "{runner}"),
        (LIST, "runner, #new_word", "{runner, #new_word}"),
        (LIST, "a runner", "a runner"),
        (LIST, "src/tester.md", "src/tester.md"),
        (LIST, "a tester of tools__contract", f"a {{tester}} of {LINKS['tools__contract']}"),
        (LIST, "tester, tools__contract", f"{{tester}}, {LINKS['tools__contract']}"),
        ("tester, #new_word", "a tester of tools__contract", "{a tester of tools__contract}"),
    ],
    ids=["one_word", "a_list", "words", "a_path", "with_a_term_and_a_name", "a_list_with_a_name", "code"],
)
def test_text_that_replaces_a_green_list(around, terms, replace, words, new, expected, after) -> None:
    _, look = around(words, after=after)
    replace(words, new)
    assert look() == f"A {expected}{after}"


@pytest.mark.parametrize("new", ["tools__contract", "runner", "a tester"])
@pytest.mark.parametrize("part", ["tester", "#edit"], ids=["first", "last"])
def test_text_that_replaces_a_part_of_a_green_list_counts_as_code(around, terms, replace, part, new) -> None:
    _, look = around("tester, #edit")
    replace(part, new)
    assert look() == f"A {{{'tester, #edit'.replace(part, new)}}} now"


# A green term or list of which only a part is bold: Google then gives it in several pieces.


def make_bold(doc, words: str) -> None:
    """Make the first use of these words in the doc bold."""
    start = next(i for i in range(len(doc.tokens)) if "".join(t.get("unit", "") for t in doc.tokens[i : i + len(words)]) == words)
    for token in doc.tokens[start : start + len(words)]:
        token["text_style"]["bold"] = True


BOLD_IN_PART = pytest.mark.parametrize(
    ("words", "bold"),
    [("tester", "test"), ("tester", "ster"), ("tester", "est"), (LIST, "tester"), (LIST, "#edit"), (LIST, "r, #")],
    ids=["its_start", "its_end", "its_middle", "first_of_a_list", "last_of_a_list", "across_a_list"],
)


@BOLD_IN_PART
@pytest.mark.parametrize("after", ["", " now"], ids=["paragraph_end", "mid_paragraph"])
def test_text_after_a_green_term_that_is_bold_in_part_is_ordinary(around, terms, insert, words, bold, after) -> None:
    doc, look = around(words, after=after)
    make_bold(doc, bold)
    insert(words, " or test plan of tools__contract")
    assert look() == f"A {{{words}}} or {{test plan}} of {LINKS['tools__contract']}{after}"


@BOLD_IN_PART
@pytest.mark.parametrize(
    ("new", "expected"),
    [("runner", "{runner}"), ("a runner of tools__contract", f"a runner of {LINKS['tools__contract']}")],
    ids=["one_word", "words_and_a_name"],
)
def test_text_that_replaces_a_green_term_that_is_bold_in_part(around, terms, replace, words, bold, new, expected) -> None:
    doc, look = around(words)
    make_bold(doc, bold)
    replace(words, new)
    assert look() == f"A {expected} now"


@BOLD_IN_PART
def test_text_before_a_green_term_that_is_bold_in_part_is_ordinary(around, terms, insert, words, bold) -> None:
    doc, look = around(words, before="")
    make_bold(doc, bold)
    insert("First.\n", "My tools__contract ")
    assert look() == f"My {LINKS['tools__contract']} {{{words}}} now"


@pytest.mark.parametrize(("find", "bold"), [("test", "test"), ("ster", "test"), ("test", "ster")], ids=["the_bold_part", "across", "the_other_part"])
def test_text_that_replaces_a_part_of_such_a_term_counts_as_code(around, terms, replace, find, bold) -> None:
    doc, look = around("tester")
    make_bold(doc, bold)
    replace(find, "a tools__contract ")
    assert look() == f"A {{{'tester'.replace(find, 'a tools__contract ')}}} now"


@pytest.mark.parametrize(("code", "bold"), [("uv run x", "uv run"), ("a tester", "tester"), ("tester, #new_word", "tester")])
def test_text_after_real_code_that_is_bold_in_part_counts_as_code(around, terms, insert, code, bold) -> None:
    doc, look = around(code)
    make_bold(doc, bold)
    insert(code, " tester tools__contract")
    assert look() == f"A {{{code} tester tools__contract}} now"


@pytest.mark.parametrize("header", ["Owner: x · #edit\n", SUGGEST], ids=["edit_doc", "suggest_doc"])
@pytest.mark.parametrize("way", ["over_it", "below_it"])
@pytest.mark.parametrize(("new", "expected"), [("runner", "{runner}"), ("a tester", "a {tester}")], ids=["one_word", "words"])
def test_a_cell_over_or_below_a_green_term_that_is_bold_in_part(google, terms, apply, header, way, new, expected) -> None:
    doc = google.add(google.text(header), google.table(["Key", "Term"], ["one", "tester"]), google.text("End.\n"))
    start = next(i for i in range(len(doc.tokens)) if "".join(t.get("unit", "") for t in doc.tokens[i : i + 6]) == "tester")
    doc.tokens[start : start + 6] = green(google, "tester")
    make_bold(doc, "test")
    if way == "over_it":
        apply({"op": "table_cell_set", "row_key": "one", "column": "Term", "text": new})
    else:
        apply({"op": "table_row_insert", "find": "one", "cells": ["two", new]})
    rows = f"one\n{expected}\n" if way == "over_it" else f"one\n{{tester}}\ntwo\n{expected}\n"
    assert shown(doc, breaks_count=False) == f"{header}Key\nTerm\n{rows}End.\n"


# A pending deletion at a green term. What counts is the text as it reads with all suggestions accepted.

IN_CONTRACT = f" in {LINKS['tools__contract']}"


@pytest.mark.parametrize(
    ("new", "look"),
    [("test plan", "{test plan}"), ("#edit, work", "{#edit, work}"), ("test plan, #edit", "{test plan}, {#edit}")],
    ids=["term", "list_of_single_words", "two_terms"],
)
@pytest.mark.parametrize("after", ["", " now"], ids=["paragraph_end", "mid_paragraph"])
def test_text_put_after_a_suggested_replacement_of_a_green_term_is_ordinary(google, terms, replace, insert, new, look, after) -> None:
    doc = google.add(google.text(f"{SUGGEST}A "), green(google, "tester"), google.text(f"{after}\nNext.\n"))
    replace("tester", new)
    insert(new, " in tools__contract")
    assert shown(doc) == f"{SUGGEST}A {look}{IN_CONTRACT}{after}\nNext.\n"
    assert shown(doc, accepted=False) == f"{SUGGEST}A {{tester}}{after}\nNext.\n"


def test_an_append_after_a_suggested_replacement_of_a_green_term_is_ordinary(google, terms, replace, append) -> None:
    doc = google.add(google.text(f"{SUGGEST}A "), green(google, "tester"), google.text("\n"))
    replace("tester", "test plan")
    append(" in tools__contract")
    assert shown(doc) == f"{SUGGEST}A {{test plan}}{IN_CONTRACT}\n"
    assert shown(doc, accepted=False) == f"{SUGGEST}A {{tester}}\n"


def _partly_deleted(google, before: str, kept: str, after: str):
    """A doc with green words, of which those before and after the kept ones are pending deletion."""
    doc = google.add(google.text(f"{SUGGEST}A "), green(google, before + kept + after), google.text(" now\n"))
    start = len(f"{SUGGEST}A ") + 1
    for token in [*doc.tokens[start : start + len(before)], *doc.tokens[start + len(before + kept) :][: len(after)]]:
        token["deleted_by"] = ["suggest.old"]
    assert shown(doc) == f"{SUGGEST}A {{{kept}}} now\n"
    return doc


PARTLY_DELETED = pytest.mark.parametrize(
    ("before", "kept", "after", "is_term"),
    [
        ("", "tester", ", #edit", True),
        ("tester, ", "#edit", "", True),
        ("", "test plan", " row", True),
        ("a ", "tester", "", True),
        ("", "tester", "s", True),
        ("", "test", " plan", False),
        ("tester, ", "#new_word", "", False),
    ],
    ids=["end_of_a_list", "start_of_a_list", "longer_term", "code_before_a_term", "code_after_a_term", "no_term_left", "no_term_left_of_a_list"],
)


@PARTLY_DELETED
def test_text_after_green_words_that_are_partly_pending_deletion(google, terms, insert, before, kept, after, is_term) -> None:
    doc = _partly_deleted(google, before, kept, after)
    insert(kept, " in tools__contract")
    expected = f"{{{kept}}}{IN_CONTRACT}" if is_term else f"{{{kept} in tools__contract}}"
    assert shown(doc) == f"{SUGGEST}A {expected} now\n"


@PARTLY_DELETED
def test_text_that_replaces_green_words_that_are_partly_pending_deletion(google, terms, replace, before, kept, after, is_term) -> None:
    doc = _partly_deleted(google, before, kept, after)
    replace(kept, "one in tools__contract")
    expected = f"one{IN_CONTRACT}" if is_term else "{one in tools__contract}"
    assert shown(doc) == f"{SUGGEST}A {expected} now\n"


@pytest.fixture(params=["edit_doc", "suggest_doc"])
def half_deleted(request, google, folder):
    """Make a doc whose last line has a green term with one part pending deletion, so that it reads as the term tester."""
    keep_terms([*TERMS, "tester_x", "x_tester"])
    header = SUGGEST if request.param == "suggest_doc" else ""

    def make(before: str, deleted: str, last: str = ""):
        kept, gone = green(google, "tester"), green(google, deleted)
        for token in gone:
            token["deleted_by"] = ["suggest.old"]
        words = [*kept, *gone] if deleted == "_x" else [*gone, *kept]
        doc = google.add(google.text(f"{header}First.\n{before}"), words, google.text(f"{last}\n"))
        style_last_break(doc)
        original = shown(doc, accepted=False)

        def look() -> str:
            assert not header or shown(doc, accepted=False) == original
            return shown(doc).removeprefix(f"{header}First.\n").removesuffix("«\n»")

        return look

    return make


HALF_DELETED = pytest.mark.parametrize("deleted", ["_x", "x_"], ids=["its_end", "its_start"])


@HALF_DELETED
def test_an_append_after_a_term_that_is_half_deleted_is_ordinary(half_deleted, append, deleted) -> None:
    look = half_deleted("A ", deleted)
    append(" in tools__contract")
    assert look() == f"A {{tester}}{IN_CONTRACT}"


@HALF_DELETED
@pytest.mark.parametrize("last", ["", " now"], ids=["paragraph_end", "mid_paragraph"])
def test_text_after_a_term_that_is_half_deleted_is_ordinary(half_deleted, insert, deleted, last) -> None:
    look = half_deleted("A ", deleted, last)
    insert("tester", " in tools__contract")
    assert look() == f"A {{tester}}{IN_CONTRACT}{last}"


@HALF_DELETED
def test_text_before_a_term_that_is_half_deleted_is_ordinary(half_deleted, insert, deleted) -> None:
    look = half_deleted("", deleted)
    insert("First.\n", "My tools__contract ")
    assert look() == f"My {LINKS['tools__contract']} {{tester}}"


@HALF_DELETED
@pytest.mark.parametrize(("new", "expected"), [("one in tools__contract", f"one{IN_CONTRACT}"), ("runner", "{runner}")], ids=["words", "one_word"])
def test_text_that_replaces_a_term_that_is_half_deleted(half_deleted, replace, deleted, new, expected) -> None:
    look = half_deleted("A ", deleted)
    replace("tester", new)
    assert look() == f"A {expected}"


# Section 4: an insertion into one pending suggestion, which its green term and its link split into parts with different looks.


@pytest.fixture(params=["inserted_by", "deleted_by", "style_changes"])
def pending(request, google):
    """A doc with one pending insertion, deletion or change of format that holds a green term, a link and a line break."""

    def make(header: str):
        link = google.text("tools__contract", link=LINKS["tools__contract"].split("(")[1][:-1])
        words = [*google.text(" See "), *green(google, "tester"), *google.text(" now, or "), *link, *google.text("\nand work too.")]
        for token in words:
            token[request.param] = {"suggest.old": {**token["text_style"], "bold": True}} if request.param == "style_changes" else ["suggest.old"]
        doc = google.add(google.text(f"{header}First words here."), words, google.text(" Last words there.\nNext.\n"))
        doc.add_thread("suggestion", "suggest.old", "The user")
        return doc

    make.kind = request.param
    return make


@pytest.mark.parametrize("header", ["Owner: x · #edit\n", SUGGEST], ids=["edit_doc", "suggest_doc"])
@pytest.mark.parametrize(
    ("find", "is_inside"),
    [("See ", True), ("See tester", True), ("now, or ", True), ("tools__contract", True), ("and work", True), ("First words", False), ("Last words", False)],
)
def test_only_an_insertion_inside_a_pending_suggestion_is_refused(google, terms, run_mcp_tool, pending, header, find, is_inside) -> None:
    doc = pending(header)
    before = doc.snapshot()
    out = run_mcp_tool("gdocs_change_list_apply", doc_id_or_url=google.doc_id, changes=[{"op": "insert_after", "find": find, "text": " more"}])
    status = out["changes"][0]["status"]
    if not is_inside or pending.kind == "style_changes":
        assert status == "applied" and f"{find} more" in doc.text(), out
    else:  # words that are pending deletion aren't there to be found, nor, for a direct edit, are words that are only suggested
        is_found = pending.kind == "inserted_by" and header == SUGGEST
        assert status in (["overlaps_pending_suggestion"] if is_found else ["overlaps_pending_suggestion", "not_found"]), out
        assert google.writes_received == 0 and doc.snapshot() == before


def _table_with_a_term(google, header: str, term: list[dict]):
    """A table in which these characters, line break included, are the cell beside the key one."""
    doc = google.add(google.text(header), google.table(["Key", "Term"], ["one", "WORD"]), google.text("End.\n"))
    start = next(i for i in range(len(doc.tokens)) if "".join(t.get("unit", "") for t in doc.tokens[i : i + 4]) == "WORD")
    doc.tokens[start : start + 5] = term
    return doc


@pytest.mark.parametrize("header", ["Owner: x · #edit\n", SUGGEST], ids=["edit_doc", "suggest_doc"])
@pytest.mark.parametrize("place", ["cell", "paragraph"])
@pytest.mark.parametrize(("start", "end"), [("", ""), ("", "_x"), ("x_", "")], ids=["whole", "its_end_deleted", "its_start_deleted"])
def test_text_after_a_term_whose_line_break_is_green_too_is_ordinary(google, folder, insert, header, place, start, end) -> None:
    keep_terms([*TERMS, "tester_x", "x_tester"])
    term = green(google, f"{start}tester{end}\n")
    for token in [*term[: len(start)], *term[len(f"{start}tester") : -1]]:
        token["deleted_by"] = ["suggest.old"]
    doc = _table_with_a_term(google, header, term) if place == "cell" else google.add(google.text(f"{header}First.\n"), term, google.text("End.\n"))
    original, before = shown(doc, accepted=False), shown(doc, breaks_count=False)
    insert("tester", " in tools__contract")
    assert shown(doc, breaks_count=False) == before.replace("{tester}", f"{{tester}}{IN_CONTRACT}")
    assert header != SUGGEST or shown(doc, accepted=False) == original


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


@pytest.mark.parametrize("header", ["Owner: x · #edit\n", SUGGEST], ids=["edit_doc", "suggest_doc"])
@pytest.mark.parametrize(
    ("new", "expected"), [("runner", "runner"), ("tester", "{tester}"), (INTO_EMPTY, f"a runner of {LINKS['tools__contract']} and {{tester}}")]
)
def test_a_new_row_below_an_empty_green_cell_is_ordinary(google, terms, apply, header, new, expected) -> None:
    doc = _table_with_an_empty_cell(google, header, green(google, "\n"))
    apply({"op": "table_row_insert", "find": "one", "cells": ["two", new]})
    assert shown(doc, breaks_count=False) == f"{header}Key\nTerm\none\n\ntwo\n{expected}\nEnd.\n"


def test_an_empty_cell_added_below_a_green_term_is_filled_with_ordinary_text(google, terms, apply) -> None:
    doc = _table_with_an_empty_cell(google, "", [*green(google, "tester"), *google.text("\n")])
    apply({"op": "table_row_insert", "find": "one", "cells": ["two", ""]})
    apply({"op": "table_cell_set", "row_key": "two", "column": "Term", "text": INTO_EMPTY})
    assert shown(doc, breaks_count=False) == f"Key\nTerm\none\n{{tester}}\ntwo\na runner of {LINKS['tools__contract']} and {{tester}}\nEnd.\n"


def test_text_in_an_empty_cell_in_another_monospaced_font_counts_as_code(google, terms, apply) -> None:
    doc = _table_with_an_empty_cell(google, "", google.text("\n", font="Courier New"))
    apply({"op": "table_cell_set", "row_key": "one", "column": "Term", "text": INTO_EMPTY})
    assert shown(doc, breaks_count=False) == f"Key\nTerm\none\n«{INTO_EMPTY}»\nEnd.\n"


def test_without_a_glossary_id_text_in_an_empty_green_cell_counts_as_code(google, terms, apply) -> None:
    configure()
    doc = _table_with_an_empty_cell(google, "", green(google, "\n"))
    out = apply({"op": "table_cell_set", "row_key": "one", "column": "Term", "text": INTO_EMPTY})
    assert shown(doc, breaks_count=False) == f"Key\nTerm\none\n{{{INTO_EMPTY}}}\nEnd.\n" and out["warnings"] == []


def test_text_in_an_empty_green_paragraph_is_ordinary(google, terms, insert) -> None:
    doc = google.add(google.text("First.\n"), green(google, "\n"), google.text("Next.\n"))
    insert("First.\n", INTO_EMPTY)
    assert shown(doc, breaks_count=False) == f"First.\na runner of {LINKS['tools__contract']} and {{tester}}\nNext.\n"


@pytest.mark.parametrize("options", [[], ["--suggest"]], ids=["direct", "suggest"])
def test_an_append_to_an_empty_green_paragraph_is_ordinary(google, terms, run_ok, options) -> None:
    doc = google.add(google.text("First.\n"), green(google, "\n"))
    run_ok("edit-append", "--text", INTO_EMPTY, *options)
    assert shown(doc, breaks_count=False) == f"First.\na runner of {LINKS['tools__contract']} and {{tester}}\n"


def test_text_put_into_the_middle_of_a_green_term_counts_as_code(around, terms, insert) -> None:
    _, look = around("test plan")
    insert("test", " of tools__contract tester")
    assert look() == "A {test of tools__contract tester plan} now"


@pytest.mark.parametrize("code", ["uv run x", "testers", "tester test plan", "tester, #new_word", "tester #edit", "tester; #edit"])
def test_text_after_real_code_counts_as_code(around, terms, insert, code) -> None:
    _, look = around(code)
    insert(code, " tester tools__contract")
    assert look() == f"A {{{code} tester tools__contract}} now"


@pytest.mark.parametrize("header", ["Owner: x · #edit\n", SUGGEST], ids=["edit_doc", "suggest_doc"])
@pytest.mark.parametrize("old", ["tester", "tester, #edit"], ids=["one_term", "a_list"])
@pytest.mark.parametrize("way", ["over_it", "below_it"])
@pytest.mark.parametrize(
    ("new", "expected"),
    [
        ("tester, #new_word", "{tester, #new_word}"),
        ("runner, walker, x", "{runner, walker, x}"),
        ("runner,walker", "{runner,walker}"),
        ("two words", "two words"),
        ("runner", "{runner}"),
        ("tester, tools__contract", f"{{tester}}, {LINKS['tools__contract']}"),
        ("tools__contract, runner", f"{LINKS['tools__contract']}, runner"),
        ("tester, two words", "{tester}, two words"),
        ("two words, tester", "two words, {tester}"),
    ],
)
def test_a_list_of_words_over_or_below_a_green_cell(google, terms, apply, header, way, old, new, expected) -> None:
    doc = google.add(google.text(header), google.table(["Key", "Term"], ["one", "WORD"]), google.text("End.\n"))
    start = next(i for i in range(len(doc.tokens)) if "".join(t.get("unit", "") for t in doc.tokens[i : i + 4]) == "WORD")
    doc.tokens[start : start + 5] = green(google, f"{old}\n")  # its line break is green too, as in a row that was made below a green cell
    if way == "over_it":
        apply({"op": "table_cell_set", "row_key": "one", "column": "Term", "text": new})
    else:
        apply({"op": "table_row_insert", "find": "one", "cells": ["two", new]})
    rows = f"one\n{expected}\n" if way == "over_it" else f"one\n{{{old}}}\ntwo\n{expected}\n"
    assert shown(doc, breaks_count=False) == f"{header}Key\nTerm\n{rows}End.\n"


@pytest.mark.parametrize("header", ["Owner: x · #edit\n", SUGGEST], ids=["edit_doc", "suggest_doc"])
@pytest.mark.parametrize(
    ("above", "new", "expected"),
    [
        ("{tester}", "runner", "{runner}"),
        ("{tester}", "a runner", "a runner"),
        ("{tester}", "src/tester.md", "src/tester.md"),
        ("{tester}", "a tester", "a {tester}"),
        ("{tester}", "tools__contract", LINKS["tools__contract"]),
        ("{uv run x}", "a tester", "{a tester}"),
        ("{tester, #new_word}", "a tester of tools__contract", "{a tester of tools__contract}"),
        ("my {tester}", "runner", "runner"),
        ("{tester} my", "runner", "runner"),
    ],
    ids=["one_word", "with_a_space", "a_path", "with_a_term", "a_name", "below_code", "below_a_list_with_another_word", "term_last", "term_first"],
)
def test_a_new_table_row_below_a_green_cell(google, terms, apply, header, above, new, expected) -> None:
    words = above.replace("{", "").replace("}", "")
    doc = google.add(google.text(header), google.table(["Term", "Meaning"], [words, "first"]), google.text("End.\n"))
    start = next(i for i in range(len(doc.tokens)) if "".join(t.get("unit", "") for t in doc.tokens[i : i + len(words)]) == words)
    for token in doc.tokens[start + above.index("{") : start + above.index("}") - 1]:
        token["text_style"] = copy.deepcopy(google.code_style)
    old = shown(doc)
    apply({"op": "table_row_insert", "find": "first", "cells": [new, "second"]})
    # The contract doesn't say how the line break of a new cell looks.
    assert shown(doc, breaks_count=False) == old.replace("first\n", f"first\n{expected}\nsecond\n")


@pytest.mark.parametrize("last", ["tester", "runner"], ids=["ends_in_a_term", "ends_in_a_word"])
def test_edit_replace_all_never_takes_over_the_old_look(google, terms, run_ok, last) -> None:
    google.is_replacing_all = True
    doc = google.add(green(google, "uv run x"), google.text(" and more\n", font="Courier New"))
    run_ok("edit-replace-all", "--text", f"A runner\nand tools__contract, {last}", "--expected-revision-id", "rev-1")
    assert shown(doc) == f"A runner\nand {LINKS['tools__contract']}, {'{tester}' if last == 'tester' else last}\n"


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


def _table_with_a_pending_part(google, kind: str, key: str) -> list[dict]:
    """A table with the words kept and maybe, in which the part that holds maybe is only suggested."""
    tokens = google.table(["Head", "x"], ["maybe", "x"]) if kind == "table" else google.table(["Head", "x"], ["kept", "x"], ["maybe", "x"])
    word = next(i for i in range(len(tokens)) if "".join(t.get("unit", "") for t in tokens[i : i + 5]) == "maybe")
    part = next(i for i in range(word, -1, -1) if tokens[i]["kind"] == kind)
    tokens[part][key] = ["suggest.1"]
    return tokens


@pytest.mark.parametrize("kind", ["cell", "row", "table"])
@pytest.mark.parametrize(("key", "is_term"), [("deleted_by", False), ("inserted_by", True)], ids=["deletion", "insertion"])
def test_a_part_of_a_table_that_is_only_suggested_counts_as_accepted(google, folder, run_ok, kind, key, is_term) -> None:
    ordinary = google.table(["Head", "x"], ["tester", "x"])
    google.add(google.text("a\n"), ordinary, google.text("b\n"), _table_with_a_pending_part(google, kind, key), google.text("c\n"), doc_id=GLOSSARY_ID)
    doc = google.add(google.text("Text.\n"))
    run_ok("edit-append", "--text", " maybe, tester")
    assert shown(doc) == f"Text. {'{maybe}' if is_term else 'maybe'}, {{tester}}\n"


def test_the_glossary_is_read_once_and_then_kept(google, glossary, run_ok) -> None:
    doc = google.add(google.text("Text.\n"))
    run_ok("edit-append", "--text", " tester")
    reads = google.docs_read.count(GLOSSARY_ID)
    assert reads > 0
    run_ok("edit-append", "--text", ", test plan")
    assert google.docs_read.count(GLOSSARY_ID) == reads and shown(doc) == "Text. {tester}, {test plan}\n"


def test_a_fresh_kept_list_is_used_without_reading_the_glossary(google, glossary, run_ok) -> None:
    keep_terms(["runner"], age=timedelta(minutes=50))
    doc = google.add(google.text("Text.\n"))
    run_ok("edit-append", "--text", " runner, tester")
    assert GLOSSARY_ID not in google.docs_read and shown(doc) == "Text. {runner}, tester\n"


@pytest.mark.parametrize(
    "spoil",
    [
        lambda: keep_terms(["runner"], age=timedelta(minutes=70)),
        lambda: keep_terms(["runner"], age=-timedelta(days=1)),
        lambda: keep_terms(["runner"]).write_text("{"),
        lambda: keep_terms(["runner"]).write_text("[]"),
        lambda: keep_terms(["runner"]).write_text(json.dumps({"terms": ["runner"]})),
        lambda: keep_terms(["runner"]).write_text(json.dumps({"saved_at": "today", "terms": ["runner"]})),
        lambda: keep_terms({"runner": 1}),
        lambda: keep_terms("runner"),
        lambda: keep_terms(["runner", 7]),
        lambda: keep_terms(["runner"]).write_bytes(b"\xff\xfe\x00"),
    ],
    ids=["too_old", "in_the_future", "broken_json", "a_list", "no_time", "a_bad_time", "terms_is_an_object", "terms_is_a_string", "a_number", "not_text"],
)
def test_a_kept_list_that_cannot_be_used_is_ignored_and_written_again(google, glossary, run_ok, spoil) -> None:
    doc = google.add(google.text("Text.\n"))
    spoil()
    assert run_ok("edit-append", "--text", " runner, tester")["warnings"] == []
    reads = google.docs_read.count(GLOSSARY_ID)
    assert reads > 0
    run_ok("edit-append", "--text", ", tester")
    assert google.docs_read.count(GLOSSARY_ID) == reads and shown(doc) == "Text. runner, {tester}, {tester}\n"


@pytest.mark.parametrize("new", [" 12 + 3 = 15!", "\n# A tester", " `tester`", "\n```\ntester\n```"], ids=["no_letter", "heading", "code", "code_block"])
def test_the_glossary_is_not_read_when_nothing_could_become_green(google, glossary, run_ok, new) -> None:
    google.add(google.text("Text.\n"))
    run_ok("edit-append", "--text", new)
    assert GLOSSARY_ID not in google.docs_read
    google.add(google.text("Text.\n"))
    run_ok("edit-append", "--text", " x")
    assert GLOSSARY_ID in google.docs_read


def test_the_glossary_is_not_read_for_the_same_text_in_a_change_list(google, glossary, run_mcp_tool) -> None:
    google.add(google.text("A tester now.\n"))
    out = run_mcp_tool("gdocs_change_list_apply", doc_id_or_url=google.doc_id, changes=[{"op": "replace", "find": "tester", "text": "tester"}])
    assert "raised" not in out and google.writes_received == 0 and GLOSSARY_ID not in google.docs_read, out


@pytest.mark.parametrize(
    ("title", "argv"),
    [
        ("some__prompt", ["edit-append", "--text", " tester"]),
        ("Page", ["comment", "--quote", "tester", "--text", "tester"]),
        ("Page", ["entry-post", "--to", "agy", "tester"]),
        ("Page", ["link_doc_names"]),
        ("Page", ["edit-replace", "--find", "tester", "--replace", "tester"]),
    ],
    ids=["left_out_doc", "comment", "entry", "link_doc_names", "same_text"],
)
def test_the_glossary_is_not_read_where_no_terms_are_colored(google, glossary, run_ok, title, argv) -> None:
    google.add(google.text("A tester of tools__contract now.\n"), title=title)
    run_ok(*argv)
    assert GLOSSARY_ID not in google.docs_read


FAILURES = [403, 404, 503, httpx.ReadTimeout, httpx.ConnectError]


@pytest.mark.parametrize("failure", FAILURES, ids=lambda failure: getattr(failure, "__name__", str(failure)))
@pytest.mark.parametrize("is_kept", [False, True], ids=["no_kept_list", "kept_too_long"])
def test_without_a_readable_glossary_the_text_goes_in_plain_with_a_warning(google, glossary, run_ok, failure, is_kept) -> None:
    doc = google.add(google.text("Text.\n"))
    if is_kept:
        keep_terms(TERMS, age=timedelta(hours=2))
    if failure == 404:
        del google.docs[GLOSSARY_ID]
    else:
        google.doc_failures[GLOSSARY_ID] = failure
    out = run_ok("edit-append", "--text", " tester of tools__contract")
    assert shown(doc) == f"Text. tester of {LINKS['tools__contract']}\n" and out["changed"] is True and out["warnings"], out
    google.doc_failures.clear()
    google.docs[GLOSSARY_ID] = glossary
    assert run_ok("edit-append", "--text", " tester")["warnings"] == [] and shown(doc).endswith(" {tester}\n")


def test_without_a_readable_glossary_text_at_a_green_term_counts_as_code(google, glossary, run_ok, apply) -> None:
    google.doc_failures[GLOSSARY_ID] = 503
    doc = google.add(google.text("A "), green(google, "tester"), google.text(" now\n"))
    assert run_ok("edit-insert", "--after", "tester", "--text", " of tools__contract")["warnings"]
    assert shown(doc) == "A {tester of tools__contract} now\n"
    doc = _table_with_an_empty_cell(google, "Owner: x · #edit\n", green(google, "\n"))
    assert apply({"op": "table_cell_set", "row_key": "one", "column": "Term", "text": "a tester"})["warnings"]
    assert "\none\n{a tester}\nEnd.\n" in shown(doc, breaks_count=False)


@each_command
def test_no_command_fails_without_a_readable_glossary(google, glossary, write, name) -> None:
    doc = google.add(google.text("🎉 Start old end.\n"))
    google.doc_failures[GLOSSARY_ID] = 503
    out = write(name)
    assert out.get("output_state") == "ok" and out["warnings"] and NEW in shown(doc), out


def test_a_change_list_does_not_fail_without_a_readable_glossary(google, glossary, apply) -> None:
    doc = google.add(google.text("Text.\n"))
    google.doc_failures[GLOSSARY_ID] = 503
    assert apply({"op": "append", "text": " tester"})["warnings"] and shown(doc) == "Text. tester\n"


@pytest.mark.parametrize("config", [None, "{", "[]", "{}", '{"glossary_id": 7}', '{"glossary_id": null}', '{"glossary_id": ["x"]}'])
def test_without_a_glossary_id_nothing_is_green_and_google_gets_no_extra_calls(google, terms, run_ok, config) -> None:
    path = Path.home() / ".config/nn-agents/nn-agents.json"
    path.unlink() if config is None else path.write_text(config)
    doc = google.add(google.text("Text.\n"))
    out = run_ok("edit-append", "--text", " tester")
    assert shown(doc) == "Text. tester\n" and out["warnings"] == []
    assert set(google.docs_read) == {google.doc_id} and google.lists_received == 0
    requests = google.requests_received
    run_ok("edit-append", "--text", " 12")  # text that could hold no term
    assert google.requests_received == 2 * requests
