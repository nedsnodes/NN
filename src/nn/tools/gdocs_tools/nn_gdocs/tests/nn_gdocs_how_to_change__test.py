"""tools__contract, section 8: how_to_change in the results of the commands that place a change in a doc's text."""

from __future__ import annotations

import json

import pytest

EDIT_HEADER = "Owner: x · #edit\n"
SUGGEST_HEADER = "Owner: x · #suggest\n"
BODY = "Some beta text.\nThe end.\n"

# The options of each command, and those that it needs on a #suggest doc. {changes} stands for a file with a list.
WRITES = {
    "edit-replace": (["--find", "beta", "--replace", "NEW"], []),
    "suggest-replace": (["--find", "beta", "--replace", "NEW"], []),
    "edit-insert": (["--after", "beta", "--text", " NEW"], []),
    "suggest-insert": (["--after", "beta", "--text", " NEW"], []),
    "edit-append": (["--text", "NEW"], []),
    "edit-link": (["--text", "beta", "--url", "https://example.com/"], []),
    "edit-replace-all": (["--text", "NEW", "--expected-revision-id", "rev-1"], ["--mode", "edit"]),
    "format-tables": ([], ["--mode", "edit"]),
    "comment": (["--quote", "beta", "--text", "Why?"], []),
    "doc_change_list_apply": (["--changes", "{changes}"], []),
}
MCP_WRITES = {
    "gdocs_edit_replace": {"find": "beta", "replace": "NEW"},
    "gdocs_suggest_replace": {"find": "beta", "replace": "NEW"},
    "gdocs_edit_insert": {"after": "beta", "text": " NEW"},
    "gdocs_suggest_insert": {"after": "beta", "text": " NEW"},
    "gdocs_edit_append": {"text": "NEW"},
    "gdocs_edit_link": {"text": "beta", "url": "https://example.com/"},
    "gdocs_overwrite_body_below_rule": {"text": "NEW", "expected_revision_id": "rev-1"},
    "gdocs_format_tables": {},
    "gdocs_comment": {"quote": "beta", "text": "Why?"},
    "gdocs_doc_change_list_apply": {"changes": [{"op": "replace", "find": "beta", "text": "NEW"}]},
}
TEXT_CHANGE = {"op": "replace", "find": "beta", "text": "NEW"}
HEADER_CHANGE = {"op": "replace", "find": "Owner: x", "text": "Owner: y"}
MISSING_TEXT = {"op": "replace", "find": "no such words", "text": "NEW"}
COMMENT = {"op": "comment", "find": "end", "text": "Why?"}


def _how_to_change(run_command, doc_id: str, kind: str, *options: str) -> str:
    """What read gives for the tab. Other tests check its rules."""
    words = run_command("read", doc_id, *options).out["how_to_change"]
    assert words.startswith(f"{kind} doc"), words
    return words


def _changes_file(tmp_path, *changes) -> str:
    path = tmp_path / "changes.json"
    path.write_text(json.dumps(changes))
    return str(path)


def _write(run_command, google, tmp_path, name: str, *more: str):
    options = [_changes_file(tmp_path, TEXT_CHANGE) if option == "{changes}" else option for option in WRITES[name][0]]
    result = run_command(name, google.doc_id, *options, *more)
    assert (result.state, result.exit_code) == ("applied" if name == "doc_change_list_apply" else "ok", 0), result
    return result


# comment has no --dry-run.
RUNS = [(name, kind, False) for name in WRITES for kind in ("#edit", "#suggest")] + [(name, "#suggest", True) for name in WRITES if name != "comment"]


@pytest.mark.parametrize(("name", "kind", "dry_run"), RUNS, ids=[f"{name}-{kind[1:]}_doc{'-dry_run' * dry_run}" for name, kind, dry_run in RUNS])
def test_a_write_says_how_to_change_the_doc_as_read_does(google, run_command, tmp_path, name, kind, dry_run) -> None:
    google.add(google.text(f"Owner: x · {kind}\n"), google.horizontal_line(), google.table(["a", "b"], ["c", "d"]), google.text(BODY))
    expected = _how_to_change(run_command, google.doc_id, kind)
    more = (WRITES[name][1] if kind == "#suggest" else []) + (["--dry-run"] if dry_run else [])
    result = _write(run_command, google, tmp_path, name, *more)
    assert (result.out["changed"], result.out["dry_run"], google.writes_received > 0) == (True, dry_run, not dry_run), result
    assert result.out["how_to_change"] == expected, result


@pytest.mark.parametrize("argv", [["edit-replace", "--find", "beta", "--replace", "beta"], ["format-tables"]], ids=lambda argv: argv[0])
def test_a_write_with_nothing_to_change_says_it_too(google, run_command, argv) -> None:
    google.add(google.text(EDIT_HEADER), google.text(BODY))
    result = run_command(argv[0], google.doc_id, *argv[1:])
    assert (result.state, result.out["changed"], google.writes_received) == ("ok", False, 0), result
    assert result.out["how_to_change"] == _how_to_change(run_command, google.doc_id, "#edit"), result


@pytest.mark.parametrize(
    ("first", "second", "kinds"),
    [(EDIT_HEADER, SUGGEST_HEADER, ("#edit", "#suggest")), (SUGGEST_HEADER, "", ("#suggest", "#suggest"))],
    ids=["tag_in_the_second_tab", "tag_in_the_first_tab"],
)
def test_a_write_says_it_for_the_tab_that_it_changes(google, run_command, first, second, kinds) -> None:
    doc = google.add(google.text(first), google.text(BODY))
    google.add_tab(doc, google.text(second + BODY))
    for kind, tab in zip(kinds, ([], ["--tab", "t.second"]), strict=True):
        result = run_command("edit-replace", google.doc_id, "--find", "beta", "--replace", "NEW", *tab)
        assert result.state == "ok" and result.out["how_to_change"] == _how_to_change(run_command, google.doc_id, kind, *tab), result


@pytest.mark.parametrize(
    ("changes", "state"),
    [([TEXT_CHANGE, MISSING_TEXT], "partly_applied"), ([MISSING_TEXT], "refused"), ([COMMENT], "applied")],
    ids=["partly_applied", "refused", "only_a_comment"],
)
def test_every_change_list_result_with_changes_says_it(google, run_command, tmp_path, changes, state) -> None:
    google.add(google.text(SUGGEST_HEADER), google.text(BODY))
    result = run_command("doc_change_list_apply", google.doc_id, "--changes", _changes_file(tmp_path, *changes))
    assert result.state == state and len(result.out["changes"]) == len(changes), result
    assert result.out["how_to_change"] == _how_to_change(run_command, google.doc_id, "#suggest"), result


def test_a_change_list_whose_header_write_fails_says_it(google, run_command, tmp_path) -> None:
    google.add(google.text(SUGGEST_HEADER), google.text(BODY))
    expected = _how_to_change(run_command, google.doc_id, "#suggest")
    google.after_write = lambda: setattr(google, "write_failure", 403)
    result = run_command("doc_change_list_apply", google.doc_id, "--changes", _changes_file(tmp_path, HEADER_CHANGE, TEXT_CHANGE))
    assert result.state == "error" and [change["status"] for change in result.out["changes"]] == ["not_written", "applied"], result
    assert result.out["how_to_change"] == expected, result


def test_a_change_list_for_two_docs_says_it_for_each_doc_but_not_from_mcp(google, run_command, run_mcp_tool, tmp_path) -> None:
    kinds = {google.doc_id: "#edit", "1SecondDoc-0123456789-abcdefghijklmnopqrstuv": "#suggest"}
    for doc_id, kind in kinds.items():
        google.add(google.text(f"Owner: x · {kind}\n"), google.text(BODY), doc_id=doc_id)
    changes = [{**TEXT_CHANGE, "doc": doc_id} for doc_id in kinds]
    out = run_mcp_tool("gdocs_doc_change_list_apply", changes=changes, dry_run=True)
    assert len(out["docs"]) == 2 and "how_to_change" not in json.dumps(out), out
    result = run_command("doc_change_list_apply", "--changes", _changes_file(tmp_path, *changes))
    assert result.state == "applied" and {doc["document_id"] for doc in result.out["docs"]} == set(kinds), result
    for doc in result.out["docs"]:
        assert doc["how_to_change"] == _how_to_change(run_command, doc["document_id"], kinds[doc["document_id"]]), result


@pytest.mark.parametrize("tool", MCP_WRITES)
def test_the_mcp_tools_leave_it_out(google, run_mcp_tool, tool) -> None:
    google.add(google.text(EDIT_HEADER), google.horizontal_line(), google.table(["a", "b"], ["c", "d"]), google.text(BODY))
    out = run_mcp_tool(tool, doc_id_or_url=google.doc_id, **MCP_WRITES[tool])
    assert out.get("output_state") in ("ok", "applied") and out["changed"] is True, out
    assert "how_to_change" not in out, out
