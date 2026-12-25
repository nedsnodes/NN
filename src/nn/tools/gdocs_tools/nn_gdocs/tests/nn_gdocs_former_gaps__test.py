"""tools__contract, sections 4, 5, 8 and 9: promises that were known gaps when the other tests were written."""

from __future__ import annotations

import json
import os
from pathlib import Path

import httpx
import pytest

HEADER = "Owner: x · #edit · #last_edit: 2020-01-01\n"
SUGGEST_HEADER = "Owner: x · #suggest · #last_edit: 2020-01-01\n"
URL = "https://example.com/"


def _apply(run_mcp_tool, google, *changes):
    return run_mcp_tool("gdocs_change_list_apply", doc_id_or_url=google.doc_id, changes=list(changes))


# Section 4: a replacement that is the same as the text it replaces.


@pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER], ids=["edit_doc", "suggest_doc"])
@pytest.mark.parametrize(
    "words",
    ["beta", "Owner: x", "- one", "linked", "More.\nA beta.", "A beta.\n- one"],
    ids=["text", "header", "bullet", "link", "two_lines", "a_line_and_a_bullet"],
)
@pytest.mark.parametrize("form", ["edit-replace", "suggest-replace", "dry_run", "mcp", "change_list"])
def test_a_replacement_with_the_same_text_changes_nothing(google, run_command, run_mcp_tool, header, words, form) -> None:
    doc = google.add(google.text(header + "More.\nA beta.\n"), google.text("one\n", bullet=True), google.text("linked", link=URL), google.text(" end.\n"))
    before = doc.snapshot()
    if form == "mcp":
        out = run_mcp_tool("gdocs_edit_replace", doc_id_or_url=google.doc_id, find=words, replace=words)
    elif form == "change_list":
        out = _apply(run_mcp_tool, google, {"op": "replace", "find": words, "text": words})
    else:
        options = ["--dry-run"] if form == "dry_run" else []
        out = run_command("edit-replace" if options else form, google.doc_id, "--find", words, "--replace", words, *options).out
    assert out.get("output_state") in ("ok", "applied") and out["changed"] is False, out
    assert google.writes_received == 0 and doc.snapshot() == before


@pytest.mark.parametrize(
    ("find", "new", "options", "expected"),
    [
        ("linked", "linked", ["--no-preserve-link"], "A beta. linked end.\n"),
        ("beta", f"[beta]({URL})", [], f"A [beta]({URL}). [linked]({URL}) end.\n"),
        ("beta", "Beta", [], f"A Beta. [linked]({URL}) end.\n"),
    ],
    ids=["drops_the_link", "adds_a_link", "letter_case"],
)
def test_a_replacement_that_changes_only_the_link_or_the_case_is_made(google, run_command, find, new, options, expected) -> None:
    doc = google.add(google.text("Owner: x · #edit\nA beta. "), google.text("linked", link=URL), google.text(" end.\n"))
    result = run_command("edit-replace", google.doc_id, "--find", find, "--replace", new, *options)
    assert result.state == "ok" and result.out["changed"] is True and doc.view() == "Owner: x · #edit\n" + expected, (result, doc.view())


def test_a_change_list_still_makes_its_other_changes(google, run_mcp_tool) -> None:
    doc = google.add(google.text("Owner: x · #edit\nA beta.\nThe end.\n"))
    out = _apply(run_mcp_tool, google, {"op": "replace", "find": "beta", "text": "beta"}, {"op": "replace", "find": "end", "text": "start"})
    assert (out["output_state"], out["changed"]) == ("applied", True) and doc.view() == "Owner: x · #edit\nA beta.\nThe start.\n", out


# Section 5: an empty reply.


@pytest.mark.parametrize("options", [[], ["--resolve"], ["--reopen"]], ids=["reply", "resolve", "reopen"])
def test_an_empty_reply_to_a_comment_is_an_error(google, run_command, run_mcp_tool, options) -> None:
    doc = google.add(google.text("Text.\n"))
    doc.add_thread("comment", "comment.a", "Agent")
    before = doc.snapshot()
    result = run_command("reply", google.doc_id, "--comment-id", "comment.a", "--text", "", *options)
    assert (result.state, result.exit_code) == ("error", 2), result
    assert "raised" in run_mcp_tool("gdocs_reply", doc_id_or_url=google.doc_id, comment_id="comment.a", text="")
    assert google.writes_received == 0 and doc.snapshot() == before


def test_an_empty_reply_to_a_suggestion_or_in_a_change_list_is_not_sent(google, run_command, run_mcp_tool) -> None:
    doc = google.add(google.text("Text"), google.text(" more", inserted_by="suggest.a"), google.text(".\n"))
    doc.add_thread("suggestion", "suggest.a", "The user")
    result = run_command("reply", google.doc_id, "--suggestion-id", "suggest.a", "--text", "")
    assert (result.state, result.exit_code) == ("error", 2), result
    out = _apply(run_mcp_tool, google, {"op": "reply", "suggestion_id": "suggest.a", "text": ""})
    assert out["output_state"] == "refused" and out["changes"][0]["status"] == "invalid", out
    assert google.writes_received == 0


# Section 4: a full scratchpad.


def test_the_message_of_a_full_scratchpad_names_the_module_that_archives_it(google, run_command) -> None:
    config = Path(os.environ["HOME"]) / ".config/nn-agents/nn-agents.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"scratchpad_id": google.doc_id}))
    google.add(google.text("Owner: x · #edit\n"), google.text("x") * 1_050_000, google.text("\n"))
    google.write_failure = "FULL"
    result = run_command("edit-append", google.doc_id, "--text", "NEW")
    assert result.state == "error" and "nn.operations.maintenance.scratchpad_entries_archive" in result.reasons, result


# Section 8: the tag #writers_own_notes, and Google's own code blocks.


def test_a_doc_of_the_writers_own_notes_needs_no_cold_read(google, run_command, monkeypatch) -> None:
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    (Path(os.environ["HOME"]) / ".local/state/nn-agents/cold_reads").mkdir(parents=True)
    for header, state in (("Owner: x · #raw\n", "never"), ("Owner: x · #raw · #writers_own_notes\n", "exempt")):
        google.add(google.text(header + "Text.\n")).drive = {"parents": [google.nn_folder_id]}
        assert run_command("check_cold_read", google.doc_id).state == state
        assert bool(run_command("read", google.doc_id).out.get("cold_read")) == (state == "never")


def test_a_line_in_googles_own_code_block_is_not_a_heading(google, run_command, run_mcp_tool) -> None:
    google.add(
        google.text("Commands\n", style="HEADING_1"),
        google.text("\ue907# install\nuv sync\n# run\n\ue907\nBetween.\n\ue907# again\n\ue907\nStill here.\n"),
        google.text("Next\n", style="HEADING_1"),
        google.text("Done.\n"),
    )
    section = run_command("read", google.doc_id, "--section", "commands").out["text"]
    assert all(words in section for words in ("# install", "# run", "Between.", "# again", "Still here.")) and "Done." not in section
    for words in ("install", "run", "again"):
        assert run_command("read", google.doc_id, "--section", words).state == "not_found"
        assert run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id, section=words)["output_state"] == "not_found"
    outline = json.dumps(run_command("read", google.doc_id, "--outline-only").out["outline"])
    assert "Commands" in outline and "Next" in outline and not any(words in outline for words in ("install", "run", "again")), outline


# Section 9: the sign-in secrets go only to Google.


def test_the_check_of_when_the_sign_in_expires_goes_to_google_whatever_the_token_file_says(google) -> None:
    from nn_gdocs import agent_oauth_tokens  # imported here, because the google fixture imports nn_gdocs afresh

    (token_file,) = Path(os.environ["NN_GDOCS_CONFIG_DIR"], "tokens").iterdir()
    token_file.write_text(json.dumps(json.loads(token_file.read_text()) | {"token_uri": "https://example.com/token"}))
    asked = []

    def answer_check(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.host)
        return httpx.Response(200, json={"access_token": "made-up-new", "expires_in": 3600, "token_type": "Bearer"})

    agent_oauth_tokens.refresh_token_expires_in("claude", http_client=httpx.Client(transport=httpx.MockTransport(answer_check)))
    assert asked and all(host.endswith(".googleapis.com") for host in asked), asked
