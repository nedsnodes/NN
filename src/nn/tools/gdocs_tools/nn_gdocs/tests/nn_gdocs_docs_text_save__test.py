"""tools__contract, section 8: docs_text_save."""

from __future__ import annotations

import json
import stat
import threading
import time

import httpx
import pytest

from nn_gdocs.docs_text_save import _text_and_hrefs

HEADER = "Owner: x · #edit\n"


@pytest.fixture(autouse=True)
def nn_folder(google, monkeypatch) -> None:
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)


def _two_docs(google):
    first = google.add(
        google.text(HEADER + "See "),
        google.text("the page", link="https://example.com/a%20b"),
        google.text(" & more."),
        google.text(" Only suggested.", inserted_by="suggest.1"),
        google.text(" Going.", deleted_by="suggest.2"),
        google.text("\n"),
        google.table(["cell one", "cell two"]),
        google.text("End.\n"),
        title="first__AA",
    )
    google.add_tab(
        first,
        google.text("In the second tab.\n"),
        google.text("other", link="https://example.com/other"),
        google.text(" and "),
        google.text("the page", link="https://example.com/a%20b"),
        google.text("\n"),
    )
    first.comment_on("more", "comment.1", "The user")
    first.drive = {"parents": [google.nn_folder_id]}
    second = google.add(google.text(HEADER + "Short.\n"), doc_id="1secondDocOfTheFolder", title="second__AA")
    google.folders["below"] = [google.nn_folder_id]
    second.drive = {"parents": ["below"]}
    return first


@pytest.mark.parametrize("is_exported", [True, False], ids=["exported", "too big to export"])
def test_the_file_holds_each_docs_text_and_addresses(google, run_command, tmp_path, is_exported) -> None:
    first = _two_docs(google)
    if not is_exported:
        google.drive_failures[google.doc_id, "export"] = 403
    file = tmp_path / "docs.json"
    file.write_text("older")
    before = first.snapshot()
    result = run_command("docs_text_save", str(file))
    assert (result.state, result.exit_code, result.out["docs"], result.out["docs_failed"]) == ("saved", 0, 2, []), result
    docs = {doc["name"]: doc for doc in json.loads(file.read_text())}
    assert (
        set(docs) == {"first__AA", "second__AA"}
        and docs["first__AA"]["id"] == google.doc_id
        and [docs[name]["folder"] for name in ("first__AA", "second__AA")] == ["", "below"]
    )
    text = docs["first__AA"]["text"]
    assert all(words in text for words in ("See the page & more. Going.", "cell one", "cell two", "End.", "In the second tab.")), text
    assert "Only suggested" not in text and "Please look" not in text and "[a]" not in text, text
    assert docs["first__AA"]["hrefs"] == ["https://example.com/a%20b", "https://example.com/other"]
    assert stat.S_IMODE(file.stat().st_mode) == 0o600 and first.snapshot() == before and list(tmp_path.glob("*.tmp")) == []
    inode = file.stat().st_ino
    again = run_command("docs_text_save", str(file))
    assert (result.out["changed"], again.out["changed"], again.state) == (True, False, "saved") and file.stat().st_ino == inode
    file.chmod(0o644)
    assert run_command("docs_text_save", str(file)).out["changed"] is True and stat.S_IMODE(file.stat().st_mode) == 0o600


def test_a_doc_that_can_not_be_read_has_an_error_in_the_file(google, run_command, tmp_path) -> None:
    _two_docs(google)
    google.drive_failures[google.doc_id, "export"] = 403
    google.doc_failures[google.doc_id] = 403
    result = run_command("docs_text_save", str(tmp_path / "docs.json"))
    assert (result.state, result.exit_code, result.out["docs"]) == ("partly_saved", 1, 1), result
    assert [doc["document_id"] for doc in result.out["docs_failed"]] == [google.doc_id] and "first__AA" in result.reasons
    assert f"docs_text_save {tmp_path / 'docs.json'}" in result.reasons
    failed = next(doc for doc in json.loads((tmp_path / "docs.json").read_text()) if doc["name"] == "first__AA")
    assert failed["error"] and "text" not in failed


def test_the_older_file_stays_when_the_folder_can_not_be_listed(google, run_command, tmp_path) -> None:
    google.list_failure = 404
    file = tmp_path / "docs.json"
    file.write_text("older")
    result = run_command("docs_text_save", str(file))
    assert (result.state, result.exit_code) == ("error", 2) and file.read_text() == "older", result


def test_each_paragraph_item_and_cell_ends_a_line() -> None:
    page = (
        "<style>p {}</style><h1><span>Head</span></h1><p><span>one<b>two</b></span></p><p>three<br>four&nbsp;five</p><ul><li>item a</li><li>item b</li></ul>"
        "<table><tr><td><p>cell a</p></td><td><p>cell b</p></td></tr></table><p>last</p>"
    )
    lines = [line for line in _text_and_hrefs(page)["text"].split("\n") if line]
    assert lines == ["Head", "onetwo", "three", "four five", "item a", "item b", "cell a", "cell b", "last"]


def test_docs_that_can_not_be_exported_are_read_two_at_once_at_most(google, run_command, tmp_path) -> None:
    for number in range(6):
        doc = google.add(google.text(HEADER), doc_id=f"1largeDocOfTheFolder{number}", title=f"large_{number}")
        doc.drive = {"parents": [google.nn_folder_id]}
        google.drive_failures[doc.doc_id, "export"] = 403
    lock, under_way, most, answer = threading.Lock(), [0], [0], google.answer

    def slow_answer(request: httpx.Request) -> httpx.Response:
        if request.url.host != "docs.googleapis.com":
            return answer(request)
        with lock:
            under_way[0] += 1
            most[0] = max(most[0], under_way[0])
        time.sleep(0.02)
        try:
            return answer(request)
        finally:
            with lock:
                under_way[0] -= 1

    google.answer = slow_answer
    assert run_command("docs_text_save", str(tmp_path / "docs.json")).out["docs"] == 6 and 1 <= most[0] <= 2


@pytest.mark.parametrize("mark", ['<sup><a href="#ftnt1" id="ftnt_ref1">[1]</a></sup>', '<sup class="c3"><a href="#cmnt1" id="cmnt_ref1">[a]</a></sup>'])
def test_the_mark_of_a_note_doesnt_split_a_name(mark) -> None:
    assert _text_and_hrefs(f"<p>named{mark}__page</p>") == {"text": "named__page\n", "hrefs": []}
