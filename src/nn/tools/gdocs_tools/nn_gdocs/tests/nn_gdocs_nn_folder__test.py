"""tools__contract, section 2, "The NN folder": the folder that NN_GDOCS_DEFAULT_FOLDER names, or else folder_id in ~/.config/nn-agents/nn-agents.json.

The tests of the commands themselves set the variable. These set the file, and check that the commands then find the same folder.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

HEADER = "Owner: x · #edit\n"
OTHER_FOLDER_ID = "OtherFolder_abcdefghijklmnopqrstuv"
NAMED_ID = "IdNamed_0123456789-abcdefghijklmnopqrstuvwx"  # a doc in the NN folder
OTHER_ID = "IdOther_0123456789-abcdefghijklmnopqrstuvwx"  # a doc in the other folder
NAMED_URL = f"https://docs.google.com/document/d/{NAMED_ID}/edit"


def write_config(content: str) -> None:
    config = Path.home() / ".config/nn-agents/nn-agents.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(content)


@pytest.fixture
def docs(google):
    """Two folders with a doc in each, and the doc that the tests change, which is in neither. No NN folder is set."""
    google.folders[OTHER_FOLDER_ID] = ["root"]
    for doc_id, title, folder in ((NAMED_ID, "named__page", google.nn_folder_id), (OTHER_ID, "other__page", OTHER_FOLDER_ID)):
        google.add(google.text(f"Text of {title}.\n"), doc_id=doc_id, title=title).drive = {"parents": [folder]}
    return google.add(google.text(HEADER + "Text.\n"))


@pytest.fixture
def folder_in_file(google, docs) -> None:
    write_config(json.dumps({"another_setting": "x", "folder_id": google.nn_folder_id}))


@pytest.fixture(params=["command", "mcp"])
def call(request, run_command, run_mcp_tool):
    """Run a command, or the MCP tool for it. ``doc`` and ``folder`` are given to each in its own way."""
    tools = {"read": "gdocs_read", "list-folder": "gdocs_list_folder", "edit-append": "gdocs_edit_append"}

    def run(name: str, doc: str | None = None, **options) -> dict:
        if request.param == "mcp":
            names = {"folder": "folder_id_or_url"}
            place = {"doc_id_or_url": doc} if doc else {}
            return run_mcp_tool(tools[name], **place, **{names.get(key, key): value for key, value in options.items()})
        return run_command(name, *([doc] if doc else []), *(part for key, value in options.items() for part in (f"--{key}", value))).out

    return run


def names_in(out: dict) -> set[str]:
    assert out.get("output_state") == "ok", out
    return {file["name"] for file in out["files"]}


# The folder comes from the file alone.


def test_names_become_links_and_reads_show_them_short(google, folder_in_file, docs, call) -> None:
    out = call("edit-append", google.doc_id, text="See named__page, [[named__page]] and other__page.")
    assert out.get("output_state") == "ok" and out["warnings"] == [], out
    link = f"[named__page]({NAMED_URL})"
    assert f"See {link}, {link} and other__page." in docs.view()
    assert "See [[named__page]], [[named__page]] and other__page." in call("read", google.doc_id)["text"]


def test_read_takes_a_title(folder_in_file, call) -> None:
    assert "Text of named__page." in call("read", "named__page")["text"]
    assert call("read", "other__page").get("output_state") == "not_found"


def test_list_folder_lists_it(folder_in_file, call) -> None:
    names = names_in(call("list-folder"))
    assert "named__page" in names and "other__page" not in names


def test_list_folder_gives_the_id_of_each_folder_below(google, folder_in_file, run_command) -> None:
    google.folders |= {"below": [google.nn_folder_id], "deeper": ["below"], "elsewhere": ["root"]}
    google.folder_names |= {"below": "plans", "deeper": "old plans"}
    assert run_command("list-folder").out["folders"] == [{"id": "below", "folder": "plans"}, {"id": "deeper", "folder": "plans/old plans"}]


def test_create_puts_the_doc_in_it(google, folder_in_file, run_command) -> None:
    out = run_command("create", "--title", "Fresh").out
    assert out.get("output_state") == "ok" and out["folder_id"] == google.nn_folder_id, out
    assert google.docs[out["document_id"]].drive["parents"] == [google.nn_folder_id]


def test_check_table_widths_looks_in_it(google, folder_in_file, run_command) -> None:
    wide = google.table(["a", "b"])
    wide[0]["columns"] = [{"widthType": "FIXED_WIDTH", "width": {"magnitude": 330, "unit": "PT"}}] * 2
    for doc_id in (NAMED_ID, OTHER_ID):
        google.docs[doc_id].tokens[-1:-1] = google.text("\n") + [dict(token) for token in wide]
    result = run_command("check-table-widths")
    assert result.state == "wide_tables_found" and NAMED_ID in json.dumps(result.out) and OTHER_ID not in json.dumps(result.out), result


def test_check_cold_read_exempts_only_docs_outside_it(folder_in_file, run_command) -> None:
    (Path.home() / ".local/state/nn-agents/cold_reads").mkdir(parents=True)
    assert run_command("check_cold_read", NAMED_ID).state == "never"
    assert run_command("check_cold_read", OTHER_ID).state == "exempt"
    for doc_id, state in ((NAMED_ID, "changed_a_little"), (OTHER_ID, "exempt")):
        record = {"read_at": "2026-01-01T00:00:00Z", "text": "word " * 20}
        (Path.home() / f".local/state/nn-agents/cold_reads/{doc_id}.json").write_text(json.dumps(record))
        assert run_command("check_cold_read", doc_id).state == state


@pytest.mark.parametrize(
    ("title", "folder", "state"),
    [
        ("NN Test — x", "Below", "trashed"),
        ("[EXP COPY] x", "Below", "trashed"),
        ("Real page", "Below", "refused"),
        ("Real page", OTHER_FOLDER_ID, "trashed"),
    ],
)
@pytest.mark.parametrize("source", ["file", "variable"])
def test_trash_protects_the_real_docs_in_it(google, docs, run_command, monkeypatch, source, title, folder, state) -> None:
    google.folders["Below"] = [google.nn_folder_id]
    if source == "file":
        write_config(json.dumps({"folder_id": google.nn_folder_id}))
    else:
        monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    docs.title, docs.drive = title, {"parents": [folder]}
    result = run_command("trash", google.doc_id)
    assert result.state == state and docs.drive.get("trashed", False) == (state == "trashed"), result


@pytest.mark.parametrize("why", ["another_editor", "another_owner"])
def test_trash_keeps_its_other_checks(google, folder_in_file, docs, run_command, why) -> None:
    if why == "another_editor":
        docs.editors.append("user@example.com")
    else:
        docs.drive = {"ownedByMe": False, "owners": [{"emailAddress": "user@example.com"}]}
    before = docs.snapshot()
    assert run_command("trash", google.doc_id).state == "refused" and docs.snapshot() == before


# The variable wins over the file.


def test_the_variable_wins_over_the_file(google, folder_in_file, docs, call, run_command, monkeypatch) -> None:
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", OTHER_FOLDER_ID)
    names = names_in(call("list-folder"))
    assert "other__page" in names and "named__page" not in names
    assert run_command("create", "--title", "Fresh").out["folder_id"] == OTHER_FOLDER_ID
    assert call("edit-append", google.doc_id, text="See named__page and other__page.").get("output_state") == "ok"
    assert f"See named__page and [other__page](https://docs.google.com/document/d/{OTHER_ID}/edit)." in docs.view()


# No NN folder: the variable is set to nothing, or it isn't set and the file gives no folder.

NO_FOLDER = {
    "variable_set_to_nothing": None,
    "no_file": "",
    "not_json": "{folder_id",
    "not_utf_8": "\udcff",
    "not_an_object": '["folder_id"]',
    "no_folder_id": '{"another_setting": "x"}',
    "a_number": '{"folder_id": 7}',
    "null": '{"folder_id": null}',
    "a_list": f'{{"folder_id": ["{OTHER_FOLDER_ID}"]}}',
}


@pytest.fixture(params=NO_FOLDER.values(), ids=NO_FOLDER)
def no_folder(request, google, docs, monkeypatch) -> None:
    if request.param is None:
        write_config(json.dumps({"folder_id": google.nn_folder_id}))
        monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", "")
    elif request.param:
        write_config("{}")
        (Path.home() / ".config/nn-agents/nn-agents.json").write_bytes(request.param.encode(errors="surrogateescape"))


def test_without_a_folder_nothing_is_linked_and_reads_show_addresses(google, no_folder, docs, call) -> None:
    docs.tokens[-1:-1] = google.text(" ") + google.text("named__page", link=NAMED_URL)
    out = call("read", google.doc_id)
    assert out.get("output_state") == "ok" and f"[named__page]({NAMED_URL})" in out["text"], out
    out = call("edit-append", google.doc_id, text=" Then named__page.")
    assert out.get("output_state") == "ok" and out["warnings"] == [], out
    assert " Then named__page." in docs.view() and google.lists_received == 0


def test_without_a_folder_a_title_or_a_default_folder_does_not_work(google, no_folder, call, run_command, run_mcp_tool) -> None:
    out = call("read", "named__page")
    assert "raised" in out or out["output_state"] in ("not_found", "error"), out
    with pytest.raises(SystemExit) as wrong_usage:
        run_command("list-folder")
    assert wrong_usage.value.code == 2 and "raised" in run_mcp_tool("gdocs_list_folder")


def test_without_a_folder_check_table_widths_needs_one(no_folder, run_command) -> None:
    with pytest.raises(SystemExit) as wrong_usage:
        run_command("check-table-widths")
    assert wrong_usage.value.code == 2


def test_without_a_folder_trash_is_refused(google, no_folder, docs, run_command) -> None:
    docs.title = "NN Test — x"
    before = docs.snapshot()
    assert run_command("trash", google.doc_id).state == "refused" and docs.snapshot() == before


def test_without_a_folder_create_uses_the_accounts_own_drive(google, no_folder, run_command) -> None:
    out = run_command("create", "--title", "Fresh").out
    assert out.get("output_state") == "ok" and "folder_id" in out and out["folder_id"] is None, out
    assert google.docs[out["document_id"]].drive["parents"] == ["root"]


# Section 7: create's folder_id, when the call names the place.


@pytest.mark.parametrize("form", ["{}", "https://drive.google.com/drive/folders/{}?usp=sharing"], ids=["id", "link"])
def test_create_gives_the_id_of_the_folder_it_was_given(google, folder_in_file, run_command, form) -> None:
    out = run_command("create", "--title", "Fresh", "--folder", form.format(OTHER_FOLDER_ID)).out
    assert out.get("output_state") == "ok" and out["folder_id"] == OTHER_FOLDER_ID, out
    assert google.docs[out["document_id"]].drive["parents"] == [OTHER_FOLDER_ID]


def test_create_gives_the_folder_of_the_doc_beside_it(google, folder_in_file, run_command) -> None:
    out = run_command("create", "--title", "Fresh", "--beside", OTHER_ID).out
    assert out.get("output_state") == "ok" and out["folder_id"] == OTHER_FOLDER_ID, out
