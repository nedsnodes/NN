"""tools__contract, section 7: create --beside, which puts a new doc in the folder of another one."""

from __future__ import annotations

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
