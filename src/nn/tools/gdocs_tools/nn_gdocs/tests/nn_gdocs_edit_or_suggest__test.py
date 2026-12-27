"""tools__contract, section 3: when a change is made directly, when it becomes a suggestion, and the #last_edit time."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta

import pytest

EDIT_HEADER = "Owner: x · #edit\n"
SUGGEST_HEADER = "Owner: x · #suggest\n"
BODY = "Some beta text.\nThe end.\n"
OLD_TIME = "2020-01-02T03:04Z"


def _apply(run_mcp_tool, google, *changes, **more):
    return run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=list(changes), **more)


def _replace_beta(run_command, google, *more: str):
    return run_command("edit-replace", google.doc_id, "--find", "beta", "--replace", "NEW", *more)


def _assert_read_says(run_command, google, kind: str, *options: str) -> None:
    """Section 8: how_to_change, in what the read command gives, starts with the kind of doc."""
    result = run_command("read", google.doc_id, *options)
    assert result.state == "ok" and result.out["how_to_change"].startswith(f"{kind} doc"), result


def _assert_only_suggested(doc, before: str) -> None:
    """The user can still reject the change and get the old text back."""
    assert doc.view(accepted=False) == before and doc.view() != before
    assert doc.suggestions


def _assert_reason(out: dict, *, tag_chose_suggest: bool) -> None:
    """Only when the tag chose to suggest, mode_reason says what to do if a change is PAC. The MCP tools may write the names their own way."""
    reason = out.get("mode_reason") or ""
    if tag_chose_suggest:
        key_words = (
            r"\bPAC\b",
            r"\bAGENTS\b",
            r"\ball\b.*\bsuggestions\b",
            r"delete[-_]suggestion",
            r"\bmode\W{1,2}edit\b",
            r"\bother changes\b.*\bleave\b|\bleave\b.*\bother changes\b",
        )
        missing = [words for words in key_words if not re.search(words, reason)]
        assert missing == [], out
    else:
        assert not re.search(r"delete[-_]suggestion", reason), out


UNKNOWN_FIELD_HEADER = "Parent: x\nStatus: #live\nBuilds: z\nOwner: y · #suggest\nExports To: a\nRelated: b\n"

# Which docs are #suggest docs. Each case is the text above the body, and whether the doc is a #suggest doc.
HEADERS = {
    "first_line": ([("text", SUGGEST_HEADER)], True),
    "index_line": ([("text", "Index: x · #suggest\n")], True),
    "after_a_title_and_empty_lines": ([("text", "Title\n\n\nParent: x · Status: #raw · #suggest\n")], True),
    "fifth_line_with_text": ([("text", "One\nTwo\n\nThree\nFour\n" + SUGGEST_HEADER)], True),
    "sixth_line_with_text": ([("text", "One\nTwo\nThree\nFour\nFive\n" + SUGGEST_HEADER)], False),
    "a_later_header_line": ([("text", "Parent: x · #raw\nOwner: y\nStatus: #live · #suggest\n")], True),
    "both_tags_edit_first": ([("text", "Owner: x · #edit · #suggest\n")], True),
    "both_tags_suggest_first": ([("text", "Owner: x · #suggest · #edit\n")], True),
    "edit_tag_above_the_suggest_tag": ([("text", "Parent: x · #edit\nStatus: #raw · #suggest\n")], True),
    "suggest_tag_above_the_edit_tag": ([("text", "Parent: x · #suggest\nStatus: #raw · #edit\n")], True),
    "above_a_horizontal_line": ([("text", "Notes · #suggest\n"), ("line", "")], True),
    "with_a_horizontal_line_below": ([("text", SUGGEST_HEADER), ("line", "")], True),
    "more_than_five_header_lines": ([("text", "Title\nParent: x · #raw\nIndex: a\nOwner: b\nExports To: c\nStatus: #raw · #suggest\n")], True),
    "below_a_first_line_without_a_tag": ([("text", "Parent: x\nStatus: #suggest\n")], True),
    "below_header_lines_without_a_tag": ([("text", "Parent: x\nStatus: draft\nDocs with #suggest are different.\n")], False),
    "a_header_word_below_a_horizontal_line": ([("text", EDIT_HEADER), ("line", ""), ("text", "Status: waiting on the #suggest docs\n")], False),
    "a_line_like_a_header_below_a_horizontal_line": ([("text", "Parent: x\n"), ("line", ""), ("text", "Owner: bob likes #suggest docs\n")], False),
    "a_read_to_use_line_above_the_tag": ([("text", "Parent: x · #raw\nRead to use: a\nRelated: b\nStatus: #suggest\n")], True),
    "a_read_to_change_line_above_the_tag": ([("text", "Parent: x · #raw\nRelated: b\nRead to change: a\nStatus: #suggest\n")], True),
    "read_to_use_without_its_colon_above_the_tag": ([("text", "Parent: x · #raw\nRead to use a\nStatus: #suggest\n")], False),
    "only_a_read_to_use_line": ([("text", "Read to use: a · #suggest\n")], False),
    "only_a_read_to_change_line": ([("text", "Read to change: a · #suggest\n")], False),
    "below_a_title_and_a_horizontal_line": ([("text", "Title\n"), ("line", ""), ("text", "Parent: x · #suggest\n")], True),
    "a_horizontal_line_in_the_header_lines_paragraph": ([("text", "Owner: x · #suggest"), ("line", "")], True),
    "a_pending_table_above_the_tag": ([("text", "Parent: x\n"), ("inserted_table", ""), ("text", "Owner: y · #suggest\n")], True),
    "a_table_above_the_tag": ([("text", "Parent: x\n"), ("table", ""), ("text", "Owner: y · #suggest\n")], False),
    "a_field_with_another_name_above_the_tag": ([("text", UNKNOWN_FIELD_HEADER), ("line", "")], True),
    "a_pending_line_break_above_the_tag": (
        [("text", "Parent: x · #raw\nStatus: #raw\nRelated: A"), ("inserted", "\n"), ("text", " and B\nOwner: y · #suggest\n")],
        True,
    ),
    "a_pending_line_break_above_a_field_with_another_name": (
        [
            ("text", "Parent: x · "),
            ("inserted", "\n"),
            ("text", "#raw\nBuilds: z\nOwner: y · #suggest\nExports To: a\nRelated: b\n"),
            ("line", ""),
        ],
        True,
    ),
    "a_pending_line_break_in_the_tag": ([("text", "Parent: x · #raw\nOwner: y · #sug"), ("inserted", "\n"), ("text", "gest\n")], True),
    "a_pending_line_break_in_the_first_lines_tag": ([("text", "Owner: y · #sug"), ("inserted", "\n"), ("text", "gest\n")], True),
    "a_pending_horizontal_line_above_the_tag": ([("text", "Parent: x · #raw\n"), ("inserted_line", ""), ("text", "Status: #suggest\n")], True),
    "many_pending_lines_above_the_tag": ([("inserted", "New line.\n" * 12), ("text", SUGGEST_HEADER)], True),
    "only_tags": ([("text", "#live · #suggest\n")], True),
    "only_the_tag": ([("text", "#suggest\n")], True),
    "only_tags_with_a_horizontal_line_below": ([("text", "#live · #suggest\n"), ("line", "")], True),
    "only_tags_without_a_dot_between": ([("text", "#suggest #aspirational\n")], True),
    "only_tags_one_with_a_time": ([("text", f"#live · #suggest · #last_edit: {OLD_TIME}\n")], True),
    "only_tags_one_with_hyphens_and_a_time": ([("text", "#suggest · #last-full-review: 2026-01-02\n")], True),
    "a_header_line_below_only_tags_and_a_horizontal_line": ([("text", "#live\n"), ("line", ""), ("text", "Owner: x · #suggest\n")], False),
    "only_tags_below_only_tags_and_a_horizontal_line": ([("text", "#live\n"), ("line", ""), ("text", "#suggest\n")], False),
    "only_tags_below_a_title": ([("text", "Title\n\n#live · #suggest\n")], True),
    "only_tags_above_what_to_read": ([("text", "#live · #suggest\nRead to use: a\n")], True),
    "only_tags_below_what_to_read": ([("text", "Read to use: a\n#live · #suggest\n")], True),
    "only_tags_below_a_header_line": ([("text", "Parent: x\n#live · #suggest\n")], True),
    "only_tags_below_a_header_line_and_a_title": ([("text", "Parent: x\nTitle\n#suggest\n")], True),
    "the_tag_below_only_tags_and_a_title": ([("text", "#live · #edit\nTitle\n#suggest\n")], True),
    "only_tags_on_the_sixth_line": ([("text", "One\nTwo\nThree\nFour\nFive\n#live · #suggest\n")], False),
    "only_tags_below_a_tagged_header_and_a_title": ([("text", "Parent: x · #raw\nTitle\n#suggest\n")], False),
    "only_tags_below_a_header_line_and_a_horizontal_line": ([("text", "Parent: x\n"), ("line", ""), ("text", "#suggest\n")], False),
    "other_tags_above_a_header_line_with_the_tag": ([("text", "#raw\nWords.\nParent: x · #suggest\n")], True),
    "a_line_that_starts_with_the_tag": ([("text", "#suggest docs are different.\n")], False),
    "a_line_that_ends_with_the_tag": ([("text", "Some docs say #live · #suggest\n")], False),
    "only_tags_one_with_an_unknown_name": ([("text", "#nonsuch · #suggest\n")], True),
    "a_tag_with_a_word_behind_its_colon": ([("text", "#suggest: changes\n")], False),
    "a_line_with_a_longer_tag": ([("text", "#live · #suggested\n")], False),
    "only_tags_that_are_a_pending_insertion": ([("inserted", "#live · #suggest\n")], False),
    "only_tags_with_a_pending_word": ([("text", "#live · #suggest"), ("inserted", " maybe"), ("text", "\n")], True),
    "only_tags_without_suggest": ([("text", "#live\n")], False),
    "edit_tag": ([("text", EDIT_HEADER)], False),
    "no_header": ([("text", "Just text.\n")], False),
    "only_in_the_text": ([("text", EDIT_HEADER + "\nDocs with #suggest are different.\n")], False),
    "only_a_pending_insertion": ([("text", "Owner: x · #edit"), ("inserted", " · #suggest"), ("text", "\n")], False),
    "a_pending_deletion": ([("text", "Owner: x"), ("deleted", " · #suggest"), ("text", "\n")], True),
}


def _tokens(google, parts):
    tokens = []
    for kind, words in parts:
        if kind in ("table", "inserted_table"):
            tokens += google.table(["a", "b"], inserted_by="suggest.a" if kind == "inserted_table" else None)
        elif kind in ("line", "inserted_line"):
            tokens += google.horizontal_line(inserted_by="suggest.a" if kind == "inserted_line" else None)
        else:
            tokens += google.text(words, inserted_by="suggest.a" if kind == "inserted" else None, deleted_by="suggest.a" if kind == "deleted" else None)
    return tokens


@pytest.mark.parametrize(("parts", "is_suggest_doc"), HEADERS.values(), ids=HEADERS)
def test_the_header_tag_decides_whether_an_edit_is_direct_and_read_says_so(google, run_command, parts, is_suggest_doc) -> None:
    doc = google.add(_tokens(google, parts), google.text(BODY))
    if any(kind in ("inserted", "deleted", "inserted_line", "inserted_table") for kind, _ in parts):
        doc.add_thread("suggestion", "suggest.a", "The user")
    _assert_read_says(run_command, google, "#suggest" if is_suggest_doc else "#edit")
    before = doc.view(accepted=False)
    result = _replace_beta(run_command, google)
    assert result.state == "ok" and result.out["write_mode"] == ("SUGGEST" if is_suggest_doc else "EDIT"), result
    assert result.out["mode_reason"], result
    _assert_reason(result.out, tag_chose_suggest=is_suggest_doc)
    assert doc.view(accepted=False) == (before if is_suggest_doc else before.replace("beta", "NEW"))
    assert "Some NEW text." in doc.view()


@pytest.mark.parametrize("second_header", ["", EDIT_HEADER], ids=["no_header", "edit_header"])
def test_a_suggest_tag_in_the_first_tab_covers_the_other_tabs(google, run_command, second_header) -> None:
    doc = google.add(google.text(SUGGEST_HEADER), google.text("First tab.\n"))
    google.add_tab(doc, google.text(second_header + BODY))
    _assert_read_says(run_command, google, "#suggest", "--tab", "Second")
    result = _replace_beta(run_command, google, "--tab", "Second")
    assert result.out["write_mode"] == "SUGGEST", result
    assert doc.text(1, accepted=False) == second_header + BODY
    assert "NEW" in doc.text(1, accepted=True)


def test_a_suggest_tag_in_a_later_tab_covers_that_tab_only(google, run_command) -> None:
    doc = google.add(google.text(EDIT_HEADER), google.text(BODY))
    google.add_tab(doc, google.text(SUGGEST_HEADER + BODY))
    _assert_read_says(run_command, google, "#suggest", "--tab", "t.second")
    _assert_read_says(run_command, google, "#edit")
    assert _replace_beta(run_command, google, "--tab", "t.second").out["write_mode"] == "SUGGEST"
    assert doc.text(1, accepted=False) == SUGGEST_HEADER + BODY
    assert _replace_beta(run_command, google).out["write_mode"] == "EDIT"


READ_OPTIONS = [
    "--section Part",
    "--outline-only",
    "--tail-chars 4",
    "--include-comments",
    "--include-suggestions",
    "--include-links",
    "--include-closed",
]


@pytest.mark.parametrize("options", READ_OPTIONS)
@pytest.mark.parametrize(("header", "kind"), [(EDIT_HEADER, "#edit"), (SUGGEST_HEADER, "#suggest")], ids=["edit_doc", "suggest_doc"])
def test_every_read_says_what_kind_of_doc_it_is_also_without_the_header(google, run_command, header, kind, options) -> None:
    google.add(google.text(header), google.text("Part\n", style="HEADING_1"), google.text(BODY))
    _assert_read_says(run_command, google, kind, *options.split())


# The key words of each rule that how_to_change gives. They stand in one sentence.
RULES_FOR_EVERY_DOC = [
    ("only the user", "#edit", "#suggest", "tag"),
    ("doc_change_list_apply", "one"),
    ("every", "thread", "done", "suggested", "suggestion ids", "question", "deferred", "answered"),
    ("never resolve", "user"),
    ("gdocs_tools__runbook", "read"),
]
RULES_FOR_A_SUGGEST_DOC = [
    ("sort", "changes"),
    ("pac", "directly", "--mode edit", "apart"),
    ("every other", "suggestion", "header line"),
    ("rule", "pac", "only", "user", "approved"),
    ("agents", "only suggest", "pac", "no yes"),
    ("edit-replace-all", "format-tables", "refused"),
]
RULES_FOR_AN_EDIT_DOC = [("edit-replace-all", "no one else", "edits", "comments")]


def _has_rule(words: str, rule: tuple[str, ...]) -> bool:
    sentences = re.split(r"\.\s", " ".join(words.split()).lower())
    return any(all(re.search(rf"(?<!\w){re.escape(word)}(?!\w)", sentence) for word in rule) for sentence in sentences)


@pytest.mark.parametrize(
    ("header", "rules", "rules_for_the_other_kind"),
    [(EDIT_HEADER, RULES_FOR_AN_EDIT_DOC, RULES_FOR_A_SUGGEST_DOC), (SUGGEST_HEADER, RULES_FOR_A_SUGGEST_DOC, RULES_FOR_AN_EDIT_DOC)],
    ids=["edit_doc", "suggest_doc"],
)
def test_read_gives_the_rules_for_changing_this_kind_of_doc(google, run_command, header, rules, rules_for_the_other_kind) -> None:
    google.add(google.text(header + BODY))
    words = run_command("read", google.doc_id).out["how_to_change"]
    assert [rule for rule in RULES_FOR_EVERY_DOC + rules if not _has_rule(words, rule)] == [], words
    assert [rule for rule in rules_for_the_other_kind if _has_rule(words, rule)] == [], words


def test_on_a_suggest_doc_the_first_rule_is_to_sort_the_changes(google, run_command) -> None:
    google.add(google.text(SUGGEST_HEADER + BODY))
    words = run_command("read", google.doc_id).out["how_to_change"].lower()
    before, sort, after = words.partition("sort")
    assert sort and before.startswith("#suggest doc"), words
    other_rules = ("approved", "agents", "edit-replace-all", "format-tables", "doc_change_list_apply", "tag", "thread", "gdocs_tools__runbook")
    assert [word for word in other_rules if word in before] == [], words
    places = [after.find(word) for word in ("--mode edit", "every other", "approved")]
    assert -1 not in places and places == sorted(places), words


def test_the_help_says_to_check_the_account_before_the_first_change(run_command, capsys) -> None:
    with pytest.raises(SystemExit) as stopped:
        run_command("--help")
    words = capsys.readouterr().out
    assert stopped.value.code == 0 and _has_rule(words, ("auth whoami", "account", "first change")), words


@pytest.mark.parametrize("header", [EDIT_HEADER, SUGGEST_HEADER], ids=["edit_doc", "suggest_doc"])
@pytest.mark.parametrize("options", [{}, {"section": "Part"}, {"include_comments": True}], ids=["plain", "section", "include_comments"])
def test_the_mcp_tools_read_does_not_say_how_to_change_the_doc(google, run_mcp_tool, header, options) -> None:
    google.add(google.text(header), google.text("Part\n", style="HEADING_1"), google.text(BODY))
    out = run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id, **options)
    assert "beta" in out["text"] and "how_to_change" not in out, out


TEXT_COMMANDS = {
    "edit-insert": ["--after", "beta", "--text", " NEW"],
    "edit-link": ["--text", "beta", "--url", "https://example.com/"],
    "edit-append": ["--text", "NEW"],
}


@pytest.mark.parametrize("name", TEXT_COMMANDS)
def test_the_other_edit_commands_follow_the_tag_too(google, run_command, name) -> None:
    doc = google.add(google.text(SUGGEST_HEADER), google.text(BODY))
    dry_run = run_command(name, google.doc_id, *TEXT_COMMANDS[name], "--dry-run")
    assert (dry_run.state, dry_run.out["write_mode"]) == ("ok", "SUGGEST") and not doc.suggestions, dry_run
    _assert_reason(dry_run.out, tag_chose_suggest=True)
    result = run_command(name, google.doc_id, *TEXT_COMMANDS[name])
    assert (result.state, result.out["write_mode"]) == ("ok", "SUGGEST"), result
    _assert_reason(result.out, tag_chose_suggest=True)
    _assert_only_suggested(doc, SUGGEST_HEADER + BODY)


MCP_CHANGES = {
    "gdocs_edit_replace": {"find": "beta", "replace": "NEW"},
    "gdocs_edit_append": {"text": "NEW"},
    "gdocs_doc_change_list_apply": {"changes": [{"op": "replace", "find": "beta", "text": "NEW"}]},
}


@pytest.mark.parametrize("tool", MCP_CHANGES)
def test_the_mcp_tools_say_what_to_do_with_a_suggestion_that_the_tag_made(google, run_mcp_tool, tool) -> None:
    google.add(google.text(SUGGEST_HEADER), google.text(BODY))
    out = run_mcp_tool(tool, doc_id_or_url=google.doc_id, **MCP_CHANGES[tool])
    assert out["write_mode"] == "SUGGEST", out
    _assert_reason(out, tag_chose_suggest=True)


@pytest.mark.parametrize(
    ("with_header_change", "written"),
    [(False, "SUGGEST"), (True, "MIXED")],
    ids=["text_change", "header_and_text_change"],
)
def test_the_change_list_command_says_what_to_do_with_a_suggestion_that_the_tag_made(google, run_command, tmp_path, with_header_change, written) -> None:
    google.add(google.text(HEADER), google.text(BODY))
    changes = tmp_path / "changes.json"
    changes.write_text(json.dumps([HEADER_CHANGE, TEXT_CHANGE] if with_header_change else [TEXT_CHANGE]))
    result = run_command("doc_change_list_apply", google.doc_id, "--changes", str(changes))
    assert (result.state, result.out["write_mode"]) == ("applied", written), result
    _assert_reason(result.out, tag_chose_suggest=True)


@pytest.mark.parametrize("name", TEXT_COMMANDS)
@pytest.mark.parametrize(("header", "options"), [(EDIT_HEADER, []), (SUGGEST_HEADER, ["--mode", "edit"])], ids=["edit_doc", "mode_edit"])
def test_the_other_edit_commands_are_direct_on_an_edit_doc_or_with_mode_edit(google, run_command, name, header, options) -> None:
    doc = google.add(google.text(header), google.text(BODY))
    result = run_command(name, google.doc_id, *TEXT_COMMANDS[name], *options)
    assert (result.state, result.out["write_mode"]) == ("ok", "EDIT"), result
    _assert_reason(result.out, tag_chose_suggest=False)
    assert doc.view(accepted=False) == doc.view() != header + BODY and not doc.suggestions


@pytest.mark.parametrize(
    "argv",
    [
        ["suggest-replace", "--find", "beta", "--replace", "NEW"],
        ["suggest-insert", "--after", "beta", "--text", " NEW"],
        ["edit-append", "--suggest", "--text", "NEW"],
    ],
    ids=lambda argv: argv[0],
)
@pytest.mark.parametrize("header", [EDIT_HEADER, SUGGEST_HEADER], ids=["edit_doc", "suggest_doc"])
def test_a_suggestion_command_only_suggests_on_any_doc(google, run_command, header, argv) -> None:
    doc = google.add(google.text(header), google.text(BODY))
    result = run_command(argv[0], google.doc_id, *argv[1:])
    assert (result.state, result.out["write_mode"]) == ("ok", "SUGGEST"), result
    _assert_reason(result.out, tag_chose_suggest=False)
    _assert_only_suggested(doc, header + BODY)


@pytest.mark.parametrize("dry_run", [False, True])
def test_commands_that_can_not_suggest_are_refused_on_a_suggest_doc(google, run_command, run_mcp_tool, dry_run) -> None:
    doc = google.add(google.text(SUGGEST_HEADER), google.horizontal_line(), google.table(["a", "b"], ["c", "d"]), google.text(BODY))
    before = doc.snapshot()
    options = ["--dry-run"] if dry_run else []
    for argv in (["edit-replace-all", google.doc_id, "--text", "NEW", "--expected-revision-id", "rev-1"], ["format-tables", google.doc_id]):
        result = run_command(*argv, *options)
        assert (result.state, result.exit_code) == ("refused", 1), result
    for tool, arguments in (("gdocs_overwrite_body_below_rule", {"text": "NEW", "expected_revision_id": "rev-1"}), ("gdocs_format_tables", {})):
        assert run_mcp_tool(tool, doc_id_or_url=google.doc_id, dry_run=dry_run, **arguments).get("output_state") == "refused"
    assert doc.snapshot() == before


def test_commands_that_can_not_suggest_work_with_mode_edit(google, run_command) -> None:
    doc = google.add(google.text(SUGGEST_HEADER), google.horizontal_line(), google.table(["a", "b"], ["c", "d"]), google.text(BODY))
    result = run_command("format-tables", google.doc_id, "--mode", "edit")
    assert result.state == "ok" and result.out["changed"] is True, result
    # The layout is right now, so there is nothing left to refuse.
    again = run_command("format-tables", google.doc_id)
    assert (again.state, again.exit_code, again.out["changed"]) == ("ok", 0, False), again
    result = run_command("edit-replace-all", google.doc_id, "--text", "NEW", "--expected-revision-id", doc.revision_id, "--mode", "edit")
    assert result.state == "ok" and "NEW" in doc.view(accepted=False) and "beta" not in doc.view(accepted=False), result


def test_entry_post_is_direct_on_a_suggest_doc(google, run_command) -> None:
    doc = google.add(google.text(SUGGEST_HEADER), google.text(BODY))
    result = run_command("entry-post", google.doc_id, "--to", "agy", "NEW")
    assert result.state == "ok" and "NEW" in doc.view(accepted=False) and not doc.suggestions, result


# Changes to the header of a #suggest doc.

HEADER = "Parent: up · Owner: x · Status: #raw · #suggest\nRelated: other\n"


@pytest.mark.parametrize(("find", "new"), [("Owner: x", "Owner: somebody"), ("#raw", "#live"), ("other", "[another](https://example.com/)")])
def test_a_change_inside_one_header_line_is_direct(google, run_command, find, new) -> None:
    doc = google.add(google.text(HEADER), google.text(BODY))
    result = run_command("edit-replace", google.doc_id, "--find", find, "--replace", new)
    assert (result.state, result.out["write_mode"]) == ("ok", "EDIT"), result
    _assert_reason(result.out, tag_chose_suggest=False)
    assert doc.view(accepted=False) == (HEADER + BODY).replace(find, new) and not doc.suggestions


@pytest.mark.parametrize(
    ("lines", "find"),
    [
        ("Read to use: one\nRead to change: two\n", "one"),
        ("Read to use: one\nRead to change: two\n", "two"),
        ("Read to use: one\nRelated: three\n", "three"),
        ("Read to change: two\nRelated: three\n", "three"),
        ("Related: three\nRead to use: one\n", "one"),
    ],
    ids=["read_to_use", "read_to_change", "below_read_to_use", "below_read_to_change", "below_related"],
)
def test_the_lines_on_what_to_read_belong_to_the_header(google, run_command, run_mcp_tool, lines, find) -> None:
    header = f"Parent: up · #suggest\n{lines}"
    doc = google.add(google.text(header), google.text(BODY))
    result = run_command("edit-replace", google.doc_id, "--find", find, "--replace", "NEW")
    assert (result.state, result.out["write_mode"]) == ("ok", "EDIT") and not doc.suggestions, result
    changes = [{"op": "replace", "find": "NEW", "text": "newer"}, TEXT_CHANGE]
    out = _apply(run_mcp_tool, google, *changes)
    assert out["output_state"] == "applied" and [change["write_mode"] for change in out["changes"]] == ["EDIT", "SUGGEST"], out
    assert doc.view(accepted=False) == header.replace(find, "newer") + BODY
    assert doc.view() == header.replace(find, "newer") + BODY.replace("beta", "NEW")


@pytest.mark.parametrize(
    ("line", "find", "new"),
    [("Read to use: one", "Read to use: one", "See also: one"), ("Read to use: one", "Read to use:", "Read to use"), ("Read to use one", "two", "NEW")],
    ids=["drops_the_line", "drops_its_colon", "below_a_line_without_the_colon"],
)
def test_without_the_words_read_to_use_and_their_colon_the_header_ends(google, run_command, line, find, new) -> None:
    text = f"Parent: up · #suggest\n{line}\nStatus: two\n{BODY}"
    doc = google.add(google.text(text))
    result = run_command("edit-replace", google.doc_id, "--find", find, "--replace", new)
    assert (result.state, result.out["write_mode"]) == ("ok", "SUGGEST"), result
    _assert_only_suggested(doc, text)


@pytest.mark.parametrize(
    ("header", "find", "new", "mode"),
    [
        ("#live · #suggest\nRead to use: one\n", "one", "NEW", "EDIT"),
        ("#live · #suggest\n", "#live", "#raw", "EDIT"),
        ("#live · #suggest\n", "#live", "Words", "SUGGEST"),
        ("#live · #suggest\n", "#suggest", "#edit", "SUGGEST"),
        ("#live · #suggest\n", " · #suggest", "", "SUGGEST"),
        ("Owner: this is a sentence of mine\n#live · #suggest\n", "a sentence", "NEW", "SUGGEST"),
        ("Parent: x\nTitle\n#suggest\n", "Parent: x", "Parent: NEW", "SUGGEST"),
    ],
    ids=[
        "what_to_read",
        "another_tag",
        "a_word_that_is_no_tag",
        "suggest_to_edit",
        "without_suggest",
        "a_sentence_above_the_tags",
        "a_header_line_above_a_title",
    ],
)
def test_in_a_header_of_only_tags_agents_edit_all_but_the_suggest_tag(google, run_command, header, find, new, mode) -> None:
    doc = google.add(google.text(header), google.text(BODY))
    result = run_command("edit-replace", google.doc_id, "--find", find, "--replace", new)
    assert (result.state, result.out["write_mode"]) == ("ok", mode), result
    if mode == "SUGGEST":
        _assert_only_suggested(doc, header + BODY)
    else:
        assert doc.view(accepted=False) == (header + BODY).replace(find, new) and not doc.suggestions


def test_a_header_line_below_a_header_of_only_tags_and_a_horizontal_line_is_text(google, run_command) -> None:
    doc = google.add(google.text("#live · #suggest\n"), google.horizontal_line(), google.text("Parent: example · #raw\n" + BODY))
    for find, new, mode in (("#live", "#aspirational", "EDIT"), ("example", "NEW", "SUGGEST")):
        result = run_command("edit-replace", google.doc_id, "--find", find, "--replace", new)
        assert (result.state, result.out["write_mode"]) == ("ok", mode), result
    assert "#aspirational" in doc.view(accepted=False) and "NEW" not in doc.view(accepted=False)


def test_edit_link_is_direct_only_for_the_link_in_the_header(google, run_command) -> None:
    link = "https://example.com/"
    parts = [google.text("Parent: up · #suggest\nRead to use: "), google.text("page", link=link), google.text("\nSee "), google.text("page", link=link)]
    doc = google.add(*parts, google.text(" now.\n"))
    for occurrence, written in ((1, "EDIT"), (2, "SUGGEST")):
        result = run_command("edit-link", google.doc_id, "--text", "page", "--url", link + "new", "--occurrence", str(occurrence))
        assert (result.state, result.out["write_mode"]) == ("ok", written), result
        text = f"Parent: up · #suggest\nRead to use: [page]({link}new)\nSee [page]({link}) now.\n"
        assert doc.view(accepted=False) == text
    assert doc.view() == text.replace(f"({link})", f"({link}new)")


def test_a_header_change_below_the_docs_fifth_line_is_direct(google, run_command) -> None:
    header = "Title\nParent: x · #tag\nIndex: a\nOwner: b\nExports To: c\nStatus: #raw · #suggest\n"
    doc = google.add(google.text(header), google.text(BODY))
    result = run_command("edit-replace", google.doc_id, "--find", "#raw", "--replace", "#live")
    assert (result.state, result.out["write_mode"]) == ("ok", "EDIT"), result
    assert doc.view(accepted=False) == header.replace("#raw", "#live") + BODY and not doc.suggestions


@pytest.mark.parametrize(
    ("header", "sentence"),
    [
        ("Parent: x\nOwner: this is a sentence of mine\nStatus: #suggest\n", "a sentence of mine"),
        ("Owner: this is a sentence of mine\nOrdinary text.\nParent: y · #suggest\n", "a sentence of mine"),
        ("Parent: x\nStatus: #suggest\n", "x"),
    ],
    ids=["between_header_lines", "above_the_header", "the_first_line"],
)
@pytest.mark.parametrize("change", ["sentence", "tag"])
def test_a_header_line_without_a_tag_and_the_suggest_tag_are_never_edited_directly(google, run_command, header, sentence, change) -> None:
    doc = google.add(google.text(header), google.text("Some beta.\n"))
    find, new = (sentence, "NEW") if change == "sentence" else ("#suggest", "#edit")
    result = run_command("edit-replace", google.doc_id, "--find", find, "--replace", new)
    assert (result.state, result.out["write_mode"]) == ("ok", "SUGGEST"), result
    _assert_only_suggested(doc, header + "Some beta.\n")


@pytest.mark.parametrize("above", ["horizontal_line", "table"])
def test_a_header_below_a_horizontal_line_or_a_table_is_never_edited_directly(google, run_command, above) -> None:
    first = google.text("Title\n") + google.horizontal_line() if above == "horizontal_line" else google.table(["a", "b"])
    doc = google.add(first, google.text(HEADER), google.text(BODY))
    before = doc.view(accepted=False)
    result = run_command("edit-replace", google.doc_id, "--find", "#raw", "--replace", "#live")
    assert (result.state, result.out["write_mode"]) == ("ok", "SUGGEST"), result
    _assert_only_suggested(doc, before)


@pytest.mark.parametrize(("find", "mode"), [("up", "EDIT"), ("first", "SUGGEST"), ("second", "SUGGEST"), ("below", "SUGGEST")])
def test_a_header_line_that_a_pending_break_splits_and_the_lines_below_are_never_edited_directly(google, run_command, find, mode) -> None:
    parts = google.text("Parent: up · #raw\nRelated: first"), google.text("\n", inserted_by="suggest.a"), google.text(" second\nOwner: below · #suggest\n")
    doc = google.add(*parts, google.text(BODY))
    doc.add_thread("suggestion", "suggest.a", "The user")
    before = doc.view(accepted=False)
    result = run_command("edit-replace", google.doc_id, "--find", find, "--replace", "NEW")
    assert (result.state, result.out["write_mode"]) == ("ok", mode), result
    assert doc.view(accepted=False) == (before.replace(find, "NEW") if mode == "EDIT" else before) and "NEW" in doc.view()


@pytest.mark.parametrize("place", ["above", "after", "after_the_line_break"])
def test_a_pending_line_beside_a_header_line_leaves_it_editable(google, run_command, place) -> None:
    line = "Owner: x · Status: #raw · #suggest"
    parts = {
        "above": [("inserted", "Related: a\n"), ("text", line + "\n")],
        "after": [("text", line), ("inserted", "\nRelated: a"), ("text", "\n")],
        "after_the_line_break": [("text", line + "\n"), ("inserted", "Related: a\n")],
    }[place]
    doc = google.add(_tokens(google, parts), google.text(BODY))
    doc.add_thread("suggestion", "suggest.a", "The user")
    assert _replace_beta(run_command, google).out["write_mode"] == "SUGGEST"
    result = run_command("edit-replace", google.doc_id, "--find", "#raw", "--replace", "#live")
    assert (result.state, result.out["write_mode"]) == ("ok", "EDIT"), result
    assert doc.view(accepted=False) == line.replace("#raw", "#live") + "\n" + BODY and "Related: a\n" in doc.view()


def test_a_header_change_right_beside_a_pending_suggestion_is_a_suggestion(google, run_mcp_tool) -> None:
    doc = google.add(google.text("Owner: x"), google.text(" and y", inserted_by="suggest.a"), google.text(" · #suggest\n" + BODY))
    doc.add_thread("suggestion", "suggest.a", "The user")
    before = doc.view(accepted=False)
    changes = [{"op": "insert_before", "find": " · #suggest", "text": " and z"}]  # the text found isn't itself a suggestion
    out = run_mcp_tool("gdocs_doc_change_list_apply", doc_id_or_url=google.doc_id, changes=changes)
    assert (out["output_state"], out["write_mode"]) == ("applied", "SUGGEST"), out
    assert doc.view(accepted=False) == before and doc.view().startswith("Owner: x and y and z · #suggest\n"), doc.view()


def test_a_change_of_header_words_with_a_suggested_link_is_a_suggestion(google, run_command) -> None:
    doc = google.add(google.text("Owner: x · #suggest\n" + BODY))
    doc.tokens[doc.find("x")[0]]["style_changes"] = {"suggest.a": {"link": {"url": "https://example.com/"}}}
    doc.add_thread("suggestion", "suggest.a", "The user")
    before = doc.view(accepted=False)
    result = run_command("edit-replace", google.doc_id, "--find", "x", "--replace", "NEW", "--occurrence", "1")
    assert (result.state, result.out["write_mode"]) == ("ok", "SUGGEST"), result
    assert doc.view(accepted=False) == before and "NEW" in doc.view()


def test_a_header_line_that_shares_its_paragraph_with_a_horizontal_line_is_never_edited_directly(google, run_command) -> None:
    doc = google.add(google.text("Owner: x · #suggest"), google.horizontal_line(), google.text(BODY))
    before = doc.view(accepted=False)
    result = run_command("edit-replace", google.doc_id, "--find", "x", "--replace", "NEW", "--occurrence", "1")
    assert (result.state, result.out["write_mode"]) == ("ok", "SUGGEST"), result
    _assert_only_suggested(doc, before)


@pytest.mark.parametrize(("find", "new"), [("y", "NEW"), ("#suggest", "#edit"), ("Exports To: a", "Exports To: NEW")])
def test_a_header_line_below_a_field_with_another_name_is_never_edited_directly(google, run_command, find, new) -> None:
    doc = google.add(google.text(UNKNOWN_FIELD_HEADER), google.horizontal_line(), google.text(BODY))
    before = doc.view(accepted=False)
    result = run_command("edit-replace", google.doc_id, "--find", find, "--replace", new, "--occurrence", "1")
    assert (result.state, result.out["write_mode"]) == ("ok", "SUGGEST"), result
    _assert_only_suggested(doc, before)


@pytest.mark.parametrize(("find", "new"), [("#raw", "#live"), ("Related: example", "Related: NEW"), ("prose", "NEW")])
def test_lines_like_a_header_in_the_text_are_never_edited_directly(google, run_command, find, new) -> None:
    text = "Parent: x\nStatus: #suggest\nAn ordinary line.\nOwner: example · #raw\nRelated: example\nStatus: prose\n"
    doc = google.add(google.text(text))
    result = run_command("edit-replace", google.doc_id, "--find", find, "--replace", new)
    assert (result.state, result.out["write_mode"]) == ("ok", "SUGGEST"), result
    _assert_only_suggested(doc, text)


@pytest.mark.parametrize(
    ("find", "new"),
    [
        (" · #suggest", ""),
        ("#suggest", "#edit"),
        ("#raw", "#raw · #edit"),
        ("Owner: x", "Owner: x\nmore"),
        ("other\nSome", "other\nAny"),
        ("Related: other", "See also: other"),
        ("other", "other\n- one"),
        ("Parent: up · Owner: x", "up x"),
        ("Owner: x", "Owner: x\vmore"),
        ("#suggest", "#suggested"),
    ],
    ids=[
        "removes_the_tag",
        "alters_the_tag",
        "adds_a_tag",
        "adds_a_line_break",
        "reaches_the_text",
        "drops_a_header_line",
        "adds_a_bullet",
        "drops_the_first_line",
        "adds_a_soft_line_break",
        "alters_the_tags_word",
    ],
)
def test_any_other_header_change_is_a_suggestion(google, run_command, find, new) -> None:
    doc = google.add(google.text(HEADER), google.text(BODY))
    result = run_command("edit-replace", google.doc_id, "--find", find, "--replace", new)
    assert (result.state, result.out["write_mode"]) == ("ok", "SUGGEST"), result
    _assert_only_suggested(doc, HEADER + BODY)


@pytest.mark.parametrize("name", ["Related:", "Read to use:"])
def test_a_change_that_takes_a_soft_line_break_out_of_a_header_line_is_a_suggestion(google, run_command, run_mcp_tool, name) -> None:
    text = f"Owner: x · #suggest\n{name} one page\vWords of the user.\n{BODY}"
    for find, new in (("page\vWords of the user.", "NEW"), ("\vWords", "")):
        doc = google.add(google.text(text))
        result = run_command("edit-replace", google.doc_id, "--find", find, "--replace", new)
        assert (result.state, result.out["write_mode"]) == ("ok", "SUGGEST"), result
        _assert_only_suggested(doc, text)
        doc = google.add(google.text(text))
        out = _apply(run_mcp_tool, google, {"op": "replace", "find": find, "text": new})
        assert (out["output_state"], out["write_mode"]) == ("applied", "SUGGEST"), out
        _assert_only_suggested(doc, text)


def test_two_header_changes_that_together_change_the_tag_are_never_made(google, run_mcp_tool) -> None:
    doc = google.add(google.text("Owner: x · #e12t · #suggest\n"), google.text(BODY))
    before = doc.view(accepted=False)
    halves = [{"op": "replace", "find": "1", "text": "d"}, {"op": "replace", "find": "2", "text": "i"}]
    out = _apply(run_mcp_tool, google, *halves)
    assert out["output_state"] == "refused" and [c["status"] for c in out["changes"]] == ["refused"] * 2, out
    assert doc.view(accepted=False) == before


# Change lists on a #suggest doc.

HEADER_CHANGE = {"op": "replace", "find": "Owner: x", "text": "Owner: y"}
TEXT_CHANGE = {"op": "replace", "find": "beta", "text": "NEW"}


def test_a_mixed_doc_change_list_edits_the_header_and_suggests_the_rest(google, run_mcp_tool) -> None:
    doc = google.add(google.text(HEADER), google.text(BODY))
    doc.add_thread("comment", "comment.a", "The user")
    comment = {"op": "comment", "find": "end", "text": "Why?"}
    reply = {"op": "reply", "comment_id": "comment.a", "text": "Done"}
    out = _apply(run_mcp_tool, google, HEADER_CHANGE, TEXT_CHANGE, comment, reply, {"op": "append", "text": "LAST"})
    assert (out["output_state"], out["write_mode"]) == ("applied", "MIXED"), out
    _assert_reason(out, tag_chose_suggest=True)
    assert [c["status"] for c in out["changes"]] == ["applied"] * 5 and [c["index"] for c in out["changes"]] == list(range(5)), out
    assert out["changes"][0]["write_mode"] == "EDIT" and out["changes"][1]["write_mode"] == "SUGGEST", out
    assert doc.view(accepted=False).replace("{end: Why?}", "") == HEADER.replace("Owner: x", "Owner: y") + BODY
    assert "NEW" in doc.text(accepted=True) and "LAST" in doc.text(accepted=True)
    assert "Why?" in [c["headPost"]["content"] for c in doc.comments] and doc.comments[0]["replies"][0]["content"] == "Done"


TWO_PAGES = "Owner: x · #suggest\nRelated: alpha page · #raw\nExports To: alpha page\n"
FIRST_PAGE = {"find": "alpha page", "occurrence": 1}
TO_BETA = {"op": "replace", **FIRST_PAGE, "text": "beta page"}
TO_PROSE = {"op": "replace", "find": "Related: alpha page", "text": "Some prose now"}  # a suggestion, because it takes a header line away
TO_NEW_TAG = {"op": "replace", **FIRST_PAGE, "text": "new · #edit"}  # a suggestion, because it adds a tag


@pytest.mark.parametrize(
    ("changes", "second_status", "expected", "is_direct"),
    [
        ([TO_PROSE, TO_BETA], "overlaps_other_change", "Some prose now", False),
        ([TO_BETA, TO_PROSE], "overlaps_other_change", "Related: beta page", False),
        ([TO_NEW_TAG, FIRST_PAGE | {"op": "insert_before", "text": "see "}], "applied", "Related: see new · #edit", False),
        ([FIRST_PAGE | {"op": "insert_after", "text": " too"}, TO_NEW_TAG], "applied", "Related: new · #edit too", False),
        ([TO_NEW_TAG, {"op": "insert_before", "find": " · #raw", "text": " too"}], "applied", "Related: new · #edit too", False),
        ([TO_NEW_TAG, {"op": "insert_after", "find": "Related: ", "text": "see "}], "applied", "Related: see new · #edit", True),
    ],
    ids=["overlap", "overlap_header_change_first", "insert_before_its_words", "insert_after_its_words", "insert_where_it_ends", "insert_where_it_starts"],
)
def test_a_header_change_that_touches_a_suggestion_of_its_list_is_one_too(google, run_mcp_tool, changes, second_status, expected, is_direct) -> None:
    doc = google.add(google.text(TWO_PAGES), google.text(BODY))
    out = _apply(run_mcp_tool, google, *changes)
    assert [c["status"] for c in out["changes"]] == ["applied", second_status], out
    assert out["output_state"] == ("applied" if second_status == "applied" else "partly_applied"), out
    assert out["write_mode"] == ("MIXED" if is_direct else "SUGGEST"), out
    assert doc.view() == TWO_PAGES.replace("Related: alpha page", expected) + BODY
    assert doc.view(accepted=False) == (TWO_PAGES.replace("Related: ", "Related: see ") if is_direct else TWO_PAGES) + BODY


def test_a_header_change_beside_a_suggestion_elsewhere_lands_at_its_occurrence(google, run_mcp_tool) -> None:
    doc = google.add(google.text(TWO_PAGES), google.text(BODY))
    out = _apply(run_mcp_tool, google, TEXT_CHANGE, TO_BETA)
    assert out["output_state"] == "applied" and [c["write_mode"] for c in out["changes"]] == ["SUGGEST", "EDIT"], out
    header = TWO_PAGES.replace("Related: alpha", "Related: beta")
    assert doc.view(accepted=False) == header + BODY and doc.view() == header + BODY.replace("beta", "NEW")


def test_header_changes_behind_a_line_break_that_the_same_list_suggests_are_not_written(google, run_command, tmp_path) -> None:
    header = "Owner: x · #suggest\nRelated: alpha page · #raw\nExports To: gamma page\n"
    doc = google.add(google.text(header), google.text(BODY))
    pairs = [("alpha page", "new page\nsecond line"), ("Owner: x", "Owner: y"), ("#raw", "#live"), ("gamma", "delta")]
    changes = tmp_path / "changes.json"
    changes.write_text(json.dumps([{"op": "replace", "find": find, "text": text} for find, text in pairs]))
    result = run_command("doc_change_list_apply", google.doc_id, "--changes", str(changes))
    assert (result.state, result.exit_code) == ("partly_applied", 1), result
    assert [c["status"] for c in result.out["changes"]] == ["applied", "applied", "not_in_header", "not_in_header"], result
    written = header.replace("Owner: x", "Owner: y") + BODY
    assert doc.view(accepted=False) == written and doc.view() == written.replace("alpha page", "new page\nsecond line")


def test_a_comment_on_header_words_goes_beside_a_header_change_and_not_on_it(google, run_mcp_tool) -> None:
    doc = google.add(google.text("Parent: NN · Owner: x · #suggest\n"), google.text(BODY))
    comments = [{"op": "comment", "find": find, "text": "Why?"} for find in ("Owner: x", "Parent: NN")]
    out = _apply(run_mcp_tool, google, HEADER_CHANGE, *comments)
    assert [c["status"] for c in out["changes"]] == ["applied", "overlaps_other_change", "applied"], out
    assert "Owner: y" in doc.text(accepted=False) and [c["quoted"] for c in doc.comments] == ["Parent: NN"], out


def test_when_the_suggestions_fail_the_header_is_not_changed(google, run_mcp_tool) -> None:
    doc = google.add(google.text(HEADER), google.text(BODY))
    before = doc.snapshot()
    google.write_failure = 403
    out = _apply(run_mcp_tool, google, HEADER_CHANGE, TEXT_CHANGE)
    assert out.get("output_state", "error") == "error" and google.writes_received == 1, out
    assert doc.snapshot() == before


@pytest.mark.parametrize(("failure", "state", "status"), [(403, "error", "not_written"), (503, "error", "unverified")])
def test_when_only_the_header_write_fails_the_result_says_so(google, run_command, tmp_path, failure, state, status) -> None:
    doc = google.add(google.text(HEADER), google.text(BODY))
    google.after_write = lambda: setattr(google, "write_failure", failure)
    changes = tmp_path / "changes.json"
    changes.write_text(json.dumps([HEADER_CHANGE, TEXT_CHANGE]))
    result = run_command("doc_change_list_apply", google.doc_id, "--changes", str(changes))
    assert (result.state, result.exit_code) == (state, 2), result
    assert [c["status"] for c in result.out["changes"]] == [status, "applied"], result
    assert re.search(r"\bonly\b.*\bheader\b.*\bagain\b|\bagain\b.*\bonly\b.*\bheader\b", result.reasons, re.IGNORECASE | re.DOTALL), result
    assert status != "unverified" or re.search(r"\bread(ing)?\b", result.reasons), result
    assert "NEW" in doc.view() and "Owner: x" in doc.view()


def test_a_header_write_that_keeps_meeting_other_changes_is_not_written(google, run_command, tmp_path) -> None:
    doc = google.add(google.text(HEADER), google.text(BODY))
    google.before_write = lambda: doc.someone_inserts("The end", "More. ") if google.writes_received > 1 else None
    changes = tmp_path / "changes.json"
    changes.write_text(json.dumps([HEADER_CHANGE, TEXT_CHANGE]))
    result = run_command("doc_change_list_apply", google.doc_id, "--changes", str(changes))
    assert (result.state, result.exit_code) == ("partly_applied", 1), result
    assert [c["status"] for c in result.out["changes"]] == ["not_written", "applied"], result
    assert "header" in result.reasons.lower() and "Owner: x" in doc.view() and "NEW" in doc.view(), result


@pytest.mark.parametrize("with_text_change", [False, True], ids=["alone", "with_a_text_change"])
def test_a_change_whose_line_has_left_the_header_is_not_made_directly(google, run_mcp_tool, with_text_change) -> None:
    doc = google.add(google.text(HEADER), google.text(BODY))
    header_write = 2 if with_text_change else 1

    def someone_cuts_the_line_off_the_header() -> None:
        if google.writes_received == header_write:
            doc.someone_inserts("Related:", "A plain line.\n")

    google.before_write = someone_cuts_the_line_off_the_header
    change = {"op": "replace", "find": "other", "text": "another"}
    out = _apply(run_mcp_tool, google, change, *([TEXT_CHANGE] if with_text_change else []))
    assert "Related: other\n" in doc.view(accepted=False), (out, doc.view())
    expected = (["not_in_header", "applied"], "partly_applied") if with_text_change else (["not_in_header"], "refused")
    assert ([c["status"] for c in out["changes"]], out["output_state"]) == expected, out


@pytest.mark.parametrize(
    ("header", "mode", "written"),
    [(HEADER, "edit", "EDIT"), (EDIT_HEADER, "suggest", "SUGGEST"), (HEADER, "suggest", "SUGGEST")],
    ids=["edit_on_a_suggest_doc", "suggest_on_an_edit_doc", "suggest_on_a_suggest_doc"],
)
def test_a_doc_change_lists_mode_overrides_the_tag(google, run_mcp_tool, header, mode, written) -> None:
    doc = google.add(google.text(header), google.text(BODY))
    before = doc.view()
    out = _apply(run_mcp_tool, google, TEXT_CHANGE, mode=mode)
    assert (out["output_state"], out["write_mode"]) == ("applied", written), out
    _assert_reason(out, tag_chose_suggest=False)
    assert ("beta" in doc.view(accepted=False)) == (mode == "suggest") and doc.view() == before.replace("beta", "NEW")


@pytest.mark.parametrize(
    ("header", "change", "written"),
    [
        (EDIT_HEADER, TEXT_CHANGE, "EDIT"),
        (HEADER, HEADER_CHANGE, "EDIT"),
    ],
    ids=["edit_doc", "header_change"],
)
def test_a_change_list_that_is_only_direct_does_not_say_to_withdraw_a_suggestion(google, run_mcp_tool, header, change, written) -> None:
    doc = google.add(google.text(header), google.text(BODY))
    doc.add_thread("comment", "comment.a", "The user")
    out = _apply(run_mcp_tool, google, change)
    assert out["output_state"] == "applied" and not doc.suggestions, out
    _assert_reason(out, tag_chose_suggest=False)
    assert out["write_mode"] == written, out


@pytest.mark.parametrize(
    ("change", "options"),
    [
        (TEXT_CHANGE, {"dry_run": True}),
        ({"op": "comment", "find": "end", "text": "Why?"}, {}),
        ({"op": "reply", "comment_id": "comment.a", "text": "Done"}, {}),
    ],
    ids=["dry_run", "comment", "reply"],
)
def test_a_change_list_that_makes_no_suggestion_gives_the_same_reason_as_one_that_does(google, run_mcp_tool, change, options) -> None:
    doc = google.add(google.text(SUGGEST_HEADER), google.text(BODY))
    doc.add_thread("comment", "comment.a", "The user")
    out = _apply(run_mcp_tool, google, change, **options)
    assert out["output_state"] == "applied" and not doc.suggestions, out
    _assert_reason(out, tag_chose_suggest=True)
    suggested = _apply(run_mcp_tool, google, TEXT_CHANGE)
    assert doc.suggestions and out["mode_reason"] == suggested["mode_reason"], (out, suggested)


# The #last_edit time.


def _minutes(start: datetime) -> set[str]:
    first = start.replace(second=0, microsecond=0)
    return {(first + timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%MZ") for m in range(int((datetime.now(UTC) - first).total_seconds() // 60) + 1)}


@pytest.mark.parametrize("old", [OLD_TIME, "2020-01-02", "pending"])
@pytest.mark.parametrize("tag", ["#last_edit", "#last-edit"])
def test_a_direct_edit_sets_the_time_and_keeps_the_tags_spelling(google, run_command, tag, old) -> None:
    start = datetime.now(UTC)
    doc = google.add(google.text(f"Owner: x · #edit · {tag}: {old} · #last_fast_review: 2020-05-05\n"), google.text(BODY))
    result = _replace_beta(run_command, google)
    found = re.match(rf"Owner: x · #edit · {tag}: (\S+) · #last_fast_review: 2020-05-05\n", doc.view())
    assert found and found[1] in _minutes(start), doc.view()
    last_edit = result.out["last_edit"]
    assert (last_edit["action"], last_edit["previous"], last_edit["stamped"], last_edit["date"]) == ("stamp", old, True, found[1]), result
    assert google.writes_received == 1


STAMPED_HEADER = f"Owner: x · #edit · #last_edit: {OLD_TIME}\n"


@pytest.mark.parametrize(
    "argv",
    [
        ["edit-insert", "--after", "beta", "--text", " NEW"],
        ["edit-link", "--text", "beta", "--url", "https://example.com/"],
        ["edit-append", "--text", "NEW"],
        ["entry-post", "--to", "agy", "NEW"],
        ["edit-replace-all", "--text", "NEW", "--expected-revision-id", "rev-1"],
        ["format-tables"],
        ["accept-suggestion", "--suggestion-id", "suggest.a"],
    ],
    ids=lambda argv: argv[0],
)
def test_every_direct_change_of_text_or_layout_sets_the_time(google, run_command, argv) -> None:
    doc = google.add(
        google.text(STAMPED_HEADER), google.horizontal_line(), google.table(["a"], ["b"]), google.text("More.", inserted_by="suggest.a"), google.text(BODY)
    )
    doc.add_thread("suggestion", "suggest.a", "Agent")
    result = run_command(argv[0], google.doc_id, *argv[1:])
    assert result.state == "ok" and OLD_TIME not in doc.view() and "#last_edit: 20" in doc.view(), (result, doc.view())
    assert google.writes_received == 1


@pytest.mark.parametrize(
    "argv",
    [
        ["suggest-replace", "--find", "beta", "--replace", "NEW"],
        ["comment", "--quote", "beta", "--text", "Why?"],
        ["reply", "--comment-id", "comment.a", "--text", "Done"],
        ["edit-replace", "--find", "beta", "--replace", "NEW", "--dry-run"],
        ["edit-replace", "--find", "Owner: x", "--replace", "Owner: y"],
        ["rename", "--title", "New title"],
    ],
    ids=["suggestion", "comment", "reply", "dry_run", "header_change", "rename"],
)
def test_other_changes_leave_the_time_alone(google, run_command, argv) -> None:
    doc = google.add(google.text(STAMPED_HEADER), google.text(BODY))
    doc.add_thread("comment", "comment.a", "The user")
    result = run_command(argv[0], google.doc_id, *argv[1:])
    assert result.exit_code == 0 and f"#last_edit: {OLD_TIME}\n" in doc.view(), result
    if argv[0] in ("suggest-replace", "comment", "reply"):
        assert result.out["last_edit"] is None, result
    if "--dry-run" in argv:
        assert result.out["last_edit"]["action"] == "would_stamp" and result.out["last_edit"]["stamped"] is False, result
    if "Owner: x" in argv:
        assert result.out["last_edit"]["action"].startswith("skipped_"), result


@pytest.mark.parametrize(("line", "is_stamped"), [("Status: #raw", False), ("#raw", False), ("Some prose.", True)], ids=["header_line", "only_tags", "text"])
def test_a_new_line_below_the_header_sets_the_time_unless_it_is_a_header_line(google, run_command, line, is_stamped) -> None:
    doc = google.add(google.text(STAMPED_HEADER + "Related: a\n" + BODY))
    assert run_command("edit-insert", google.doc_id, "--after", "Related: a", "--text", f"\n{line}").state == "ok"
    assert f"Related: a\n{line}\n" in doc.view() and (OLD_TIME not in doc.view()) == is_stamped, doc.view()


@pytest.mark.parametrize("name", ["Read to use:", "Read to change:"])
def test_a_header_line_on_what_to_read_leaves_the_time_alone(google, run_command, name) -> None:
    doc = google.add(google.text(STAMPED_HEADER + BODY))
    for command, *options in (
        ["edit-insert", "--after", OLD_TIME, "--text", f"\n{name} one"],
        ["edit-replace", "--find", f"{name} one", "--replace", f"{name} two"],
    ):
        assert run_command(command, google.doc_id, *options).state == "ok"
    assert doc.view() == f"{STAMPED_HEADER}{name} two\n{BODY}"
    assert run_command("edit-insert", google.doc_id, "--after", f"{name} two", "--text", "\nSome prose.").state == "ok"
    assert f"{name} two\nSome prose.\n" in doc.view() and OLD_TIME not in doc.view(), doc.view()


@pytest.mark.parametrize("is_dry_run", [False, True], ids=["real_run", "dry_run"])
@pytest.mark.parametrize("way", ["command", "mcp"])
def test_an_entrys_result_says_what_happened_to_the_time(google, run_command, run_mcp_tool, way, is_dry_run) -> None:
    def post() -> dict:
        if way == "mcp":
            return run_mcp_tool("gdocs_entry_post", doc_id_or_url=google.doc_id, to=["agy"], text="NEW", dry_run=is_dry_run)
        return run_command("entry-post", google.doc_id, "--to", "agy", "NEW", *(["--dry-run"] if is_dry_run else [])).out

    start = datetime.now(UTC)
    doc = google.add(google.text(STAMPED_HEADER), google.text(BODY))
    last_edit = post()["last_edit"]
    assert (last_edit["action"], last_edit["previous"], last_edit["stamped"]) == ("would_stamp" if is_dry_run else "stamp", OLD_TIME, not is_dry_run)
    assert last_edit["date"] in _minutes(start) and (f"#last_edit: {last_edit['date']}\n" in doc.view()) != is_dry_run
    google.add(google.text(EDIT_HEADER), google.text(BODY))
    last_edit = post()["last_edit"]
    assert last_edit["action"] == "missing" and last_edit["stamped"] is False


def test_a_change_to_the_times_own_value_is_kept(google, run_command) -> None:
    doc = google.add(google.text(STAMPED_HEADER), google.text(BODY))
    result = run_command("edit-replace", google.doc_id, "--find", OLD_TIME, "--replace", "2021-01-01T00:00Z")
    assert result.state == "ok" and "#last_edit: 2021-01-01T00:00Z\n" in doc.view(), result


def test_a_header_without_the_tag_does_not_get_one(google, run_command) -> None:
    doc = google.add(google.text(EDIT_HEADER), google.text("Mentions #last_edit: 2020-01-01 here. " + BODY))
    result = _replace_beta(run_command, google)
    assert result.out["last_edit"]["action"] == "missing" and result.out["last_edit"]["stamped"] is False, result
    assert doc.view().startswith(EDIT_HEADER + "Mentions #last_edit: 2020-01-01 here. ")


NOT_EARLY = {
    "heading": lambda google: google.text("A heading\n", style="HEADING_1"),
    "table": lambda google: google.table(["a", "b"]),
    "five_lines": lambda google: google.text("".join(f"Line {number}.\n" for number in range(5))),
}


@pytest.mark.parametrize("above", [None, *NOT_EARLY])
def test_a_time_above_a_horizontal_line_counts_without_a_header_line_when_the_line_is_early(google, run_command, above) -> None:
    before = NOT_EARLY[above](google) if above else []
    doc = google.add(before, google.text(f"Notes · #last_edit: {OLD_TIME}\n"), google.horizontal_line(), google.text(BODY))
    start = datetime.now(UTC)
    result = _replace_beta(run_command, google)
    assert result.state == "ok", result
    assert any(f"Notes · #last_edit: {time}\n" in doc.view() for time in ([OLD_TIME] if above else _minutes(start))), doc.view()


def test_a_time_at_the_start_of_its_line_counts_whatever_its_look(google, run_command) -> None:
    bold = [token | {"text_style": {"bold": True}} for token in google.text("#last-edit:")]
    doc = google.add(bold, google.text(" pending\n"), google.horizontal_line(), google.text(BODY))
    start = datetime.now(UTC)
    assert _replace_beta(run_command, google).out["last_edit"]["action"] == "stamp"
    assert any(doc.text().startswith(f"#last-edit: {time}\n") for time in _minutes(start)), doc.text()


def test_a_tag_whose_value_is_no_time_stays(google, run_command) -> None:
    header = "Owner: x · #edit · #last-edit: YYYY-MM-DD\n"
    doc = google.add(google.text(header + BODY))
    assert _replace_beta(run_command, google).out["last_edit"]["action"] == "missing" and doc.text().startswith(header), doc.text()


def test_a_time_in_a_sentence_above_an_early_horizontal_line_is_no_tag(google, run_command) -> None:
    doc = google.add(google.text("Write #last_edit: pending here.\n"), google.horizontal_line(), google.text(BODY))
    assert _replace_beta(run_command, google).out["last_edit"]["action"] == "missing"
    assert doc.text().startswith("Write #last_edit: pending here.\n"), doc.text()


@pytest.mark.parametrize("place", ["header", "other_tab"])
def test_accepting_a_suggestion_outside_the_first_tabs_text_leaves_the_time(google, run_command, place) -> None:
    new = google.text(" and y", inserted_by="suggest.a")
    in_header = place == "header"
    doc = google.add(google.text("Owner: x"), new if in_header else [], google.text(f" · #edit · #last_edit: {OLD_TIME}\n" + BODY))
    google.add_tab(doc, google.text("Second"), [] if in_header else new, google.text(".\n"))
    doc.add_thread("suggestion", "suggest.a", "Agent")
    result = run_command("accept-suggestion", google.doc_id, "--suggestion-id", "suggest.a")
    assert result.state == "ok" and " and y" in doc.text(0 if in_header else 1, accepted=False), result
    assert f"#last_edit: {OLD_TIME}\n" in doc.text(), doc.text()


@pytest.mark.parametrize(
    ("above", "below"),
    [("#live · #edit", ""), ("#raw\nWords.\nOwner: x · #edit", ""), ("Title\n#live", "Read to use: a\n")],
    ids=["only_tags", "a_field_line_below_a_tag_line", "below_a_title"],
)
def test_a_direct_edit_sets_the_time_in_a_short_header(google, run_command, above, below) -> None:
    start = datetime.now(UTC)
    doc = google.add(google.text(f"{above} · #last_edit: {OLD_TIME}\n{below}"), google.text(BODY))
    last_edit = _replace_beta(run_command, google).out["last_edit"]
    assert (last_edit["action"], last_edit["previous"]) == ("stamp", OLD_TIME) and last_edit["date"] in _minutes(start), last_edit
    assert doc.view() == f"{above} · #last_edit: {last_edit['date']}\n{below}{BODY.replace('beta', 'NEW')}"


@pytest.mark.parametrize("changed", [0, 1], ids=["first_tab", "second_tab"])
def test_a_direct_edit_sets_the_time_of_its_own_tab_alone(google, run_command, changed) -> None:
    doc = google.add(google.text(STAMPED_HEADER + BODY))
    google.add_tab(doc, google.text(STAMPED_HEADER + BODY))
    assert _replace_beta(run_command, google, "--tab", doc.tabs[changed].tab_id).out["last_edit"]["action"] == "stamp"
    assert OLD_TIME not in doc.text(changed) and "#last_edit: 20" in doc.text(changed) and "Some NEW" in doc.text(changed)
    assert doc.text(1 - changed) == STAMPED_HEADER + BODY


def test_a_direct_edit_leaves_a_time_that_is_only_suggested(google, run_command) -> None:
    doc = google.add(google.text("Owner: x · #edit"), google.text(f" · #last_edit: {OLD_TIME}", inserted_by="suggest.a"), google.text("\n" + BODY))
    doc.add_thread("suggestion", "suggest.a", "The user")
    result = _replace_beta(run_command, google)
    assert result.out["last_edit"]["action"] == "missing" and doc.text().startswith(f"Owner: x · #edit · #last_edit: {OLD_TIME}\nSome NEW"), result


def test_a_direct_edit_leaves_a_time_with_a_pending_deletion_in_it(google, run_command) -> None:
    parts = [google.text("Owner: x · #edit · #last_edit: 2020-"), google.text("11", deleted_by="suggest.a"), google.text("01-02\n" + BODY)]
    doc = google.add(*parts)
    doc.add_thread("suggestion", "suggest.a", "The user")
    assert _replace_beta(run_command, google).state == "ok" and doc.text().startswith("Owner: x · #edit · #last_edit: 2020-1101-02\nSome NEW"), doc.text()


def test_a_pending_change_elsewhere_in_the_header_does_not_stop_the_time(google, run_command) -> None:
    changed = [google.text("x", deleted_by="suggest.a"), google.text("y", inserted_by="suggest.a")]
    doc = google.add(google.text("Owner: "), *changed, google.text(f" · #edit · #last_edit: {OLD_TIME}\n" + BODY))
    doc.add_thread("suggestion", "suggest.a", "The user")
    assert _replace_beta(run_command, google).out["last_edit"]["action"] == "stamp"
    assert OLD_TIME not in doc.text() and doc.text().startswith("Owner: xy · #edit · #last_edit: 20"), doc.text()


def test_a_time_that_is_already_this_minute_is_unchanged(google, run_command) -> None:
    google.add(google.text(STAMPED_HEADER), google.text(BODY))
    _replace_beta(run_command, google)
    again = run_command("edit-append", google.doc_id, "--text", "x").out["last_edit"]
    if again["action"] != "unchanged":  # the minute changed between the two commands
        assert again["action"] == "stamp" and again["previous"] != again["date"], again


def test_on_a_suggest_doc_the_header_time_changes_only_with_mode_edit(google, run_command) -> None:
    header = f"Owner: x · #suggest · #last_edit: {OLD_TIME}\n"
    doc = google.add(google.text(header), google.text(BODY))
    _replace_beta(run_command, google)
    assert doc.view(accepted=False) == header + BODY and OLD_TIME in doc.view()
    run_command("edit-replace", google.doc_id, "--find", "The end", "--replace", "Done", "--mode", "edit")
    assert OLD_TIME not in doc.view(accepted=False)
