"""tools__contract, section 7: create --beside, which puts a new doc in the folder of another one, the record of the docs that create made, and a failed layout."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

LINK = "https://docs.google.com/document/d/{}/edit?tab=t.0"


@pytest.fixture
def neighbor(google, monkeypatch):
    """A doc in a folder that isn't the one that NN_GDOCS_DEFAULT_FOLDER names."""
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    google.folders["OtherFolder_abcdefghijklmnopqrstuv"] = ["root"]
    doc = google.add(google.text("Owner: x · #edit · #last_edit: 2020-01-01\nText.\n"))
    doc.drive = {"parents": ["OtherFolder_abcdefghijklmnopqrstuv"]}
    return doc


@pytest.fixture(params=["command", "mcp"])
def create(request, google, run_command, run_mcp_tool):
    """Run create as the command or as the MCP tool, and give its result."""

    def run(**options) -> dict:
        if request.param == "mcp":
            return run_mcp_tool("gdocs_create", title="Fresh", **options)
        return run_command("create", "--title", "Fresh", *(part for key, value in options.items() for part in (f"--{key}", value))).out

    return run


@pytest.mark.parametrize("form", ["{}", LINK], ids=["id", "link"])
def test_a_new_doc_goes_in_the_folder_of_the_doc_beside_it(google, neighbor, create, form) -> None:
    before = neighbor.snapshot()
    out = create(beside=form.format(google.doc_id))
    assert out.get("output_state") == "ok", out
    new = google.docs[out["document_id"]]
    assert new is not neighbor and new.title == out["title"] == "Fresh" and new.doc_id in out["url"]
    assert new.drive["parents"] == ["OtherFolder_abcdefghijklmnopqrstuv"]
    assert new.tabs[0].document_style["documentFormat"]["documentMode"] == "PAGELESS"
    assert neighbor.snapshot() == before


def test_a_doc_made_from_markdown_can_go_beside_another(google, neighbor, run_command, tmp_path) -> None:
    page = tmp_path / "page.md"
    page.write_text("# Page\n")
    result = run_command("create", "--title", "Fresh", "--beside", google.doc_id, "--from-md", str(page))
    assert result.state == "ok" and google.docs[result.out["document_id"]].drive["parents"] == ["OtherFolder_abcdefghijklmnopqrstuv"], result


def test_a_folder_and_a_doc_together_are_wrong_usage(google, neighbor, run_command, run_mcp_tool) -> None:
    with pytest.raises(SystemExit) as wrong_usage:
        run_command("create", "--title", "Fresh", "--folder", google.nn_folder_id, "--beside", google.doc_id)
    assert wrong_usage.value.code == 2
    assert "raised" in run_mcp_tool("gdocs_create", title="Fresh", beside=google.doc_id, folder_id_or_url=google.nn_folder_id)
    assert google.writes_received == 0


@pytest.mark.parametrize(
    ("drive", "state"),
    [(None, "not_found"), ({"trashed": True}, "error"), ({"parents": None}, "error"), ({"parents": []}, "error")],
    ids=["no_such_doc", "in_the_trash", "folder_not_visible", "no_folder"],
)
def test_no_doc_is_made_beside_one_that_can_not_be_used(google, neighbor, create, drive, state) -> None:
    if drive is None:
        google.docs.clear()
    else:
        neighbor.drive |= drive
    docs = len(google.docs)
    out = create(beside=google.doc_id)
    assert out.get("output_state") == state or (state == "error" and "raised" in out), out
    assert google.writes_received == 0 and len(google.docs) == docs


def test_no_doc_is_made_when_the_folder_can_not_be_looked_up(google, neighbor, run_command) -> None:
    google.read_failure = 503
    result = run_command("create", "--title", "Fresh", "--beside", google.doc_id)
    assert (result.state, result.exit_code) == ("error", 2) and google.writes_received == 0, result


# The record of the docs that create made.


def _record() -> Path:
    return Path.home() / ".local/state/nn-gdocs/created_docs.jsonl"


def _lines() -> list[dict]:
    return [json.loads(line) for line in _record().read_text().splitlines()]


@pytest.mark.parametrize(("name", "agent"), [("tools_tester", "tools_tester"), (None, None), ("", None)], ids=["set", "not_set", "set_to_nothing"])
def test_each_new_doc_adds_a_line_with_the_agent_that_made_it(google, create, monkeypatch, name, agent) -> None:
    monkeypatch.delenv("NN_AGENT_NAME", raising=False)
    if name is not None:
        monkeypatch.setenv("NN_AGENT_NAME", name)
    start = datetime.now(UTC).replace(microsecond=0)
    results = [create(), create()]
    made = [out["document_id"] for out in results]
    assert [out["warnings"] for out in results] == [[], []]
    end = datetime.now(UTC)
    lines = _lines()
    times = [line.pop("created_at") for line in lines]
    assert lines == [{"doc_id": doc_id, "title": "Fresh", "account": "claude", "agent": agent} for doc_id in made]
    assert all(start <= datetime.strptime(time, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC) <= end for time in times), times


def test_a_doc_whose_layout_failed_is_in_the_record(google, create) -> None:
    google.after_write = lambda: setattr(google, "write_failure", 403)
    out = create()
    (new,) = google.docs
    assert ("raised" in out or out["output_state"] == "error") and [line["doc_id"] for line in _lines()] == [new], out


@pytest.mark.parametrize("through_mcp", [False, True], ids=["command", "mcp"])
def test_a_new_doc_that_someone_changes_before_its_layout_keeps_the_change_and_gets_no_layout(google, run_command, run_mcp_tool, tmp_path, through_mcp) -> None:
    markdown = "# Page\n\n- one\n- two\n\n| a | b |\n| --- | --- |\n| c | d |\n"
    after_their_change = []

    def someone_changes_the_new_doc() -> None:
        if google.docs_read and not after_their_change:  # create has read the doc that it made
            (new,) = google.docs.values()
            new.someone_inserts("Page", "Their words. ")
            after_their_change.append(new.snapshot())

    google.before_write = someone_changes_the_new_doc
    if through_mcp:
        words = run_mcp_tool("gdocs_create", title="Fresh", markdown=markdown).get("raised", "")
    else:
        page = tmp_path / "page.md"
        page.write_text(markdown)
        result = run_command("create", "--title", "Fresh", "--from-md", str(page))
        assert (result.state, result.exit_code) == ("error", 2), result
        words = result.reasons
    (new,) = google.docs.values()
    assert after_their_change == [new.snapshot()], words
    assert new.doc_id in words and re.search(r"\b(not|n't|never)\b.*\bcreate\b.*\bagain\b", words, re.IGNORECASE | re.DOTALL), words
    assert [line["doc_id"] for line in _lines()] == [new.doc_id]


@pytest.mark.parametrize("why", ["google_refuses", "no_such_neighbor"])
def test_a_doc_that_was_not_made_is_not_in_the_record(google, create, why) -> None:
    if why == "google_refuses":
        google.write_failure = 403
    out = create(**({"beside": google.doc_id} if why == "no_such_neighbor" else {}))
    assert out.get("output_state") != "ok" and not google.docs and not _record().exists(), out


@pytest.mark.parametrize("in_the_way", ["file_for_the_folder", "folder_for_the_file"])
def test_a_doc_is_still_made_when_its_line_can_not_be_written(google, create, in_the_way) -> None:
    if in_the_way == "file_for_the_folder":
        _record().parent.parent.mkdir(parents=True)
        _record().parent.write_text("")
    else:
        _record().mkdir(parents=True)
    out = create()
    assert out.get("output_state") == "ok" and out["document_id"] in google.docs, out
    assert len(out["warnings"]) == 1, out
    assert google.docs[out["document_id"]].tabs[0].document_style["documentFormat"]["documentMode"] == "PAGELESS"
