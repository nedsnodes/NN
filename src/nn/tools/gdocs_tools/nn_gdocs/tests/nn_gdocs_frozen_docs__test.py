"""tools__contract, section 3, "Pages kept elsewhere", frozen docs: what a command reads comes from the page's file, and Google's old text is never given as the page's."""

from __future__ import annotations

import importlib
import json
import os
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

TITLE = "frozen__page"
OTHER_ID = "IdOther_0123456789-abcdefghijklmnopqrstuvwxy"
HEADER = "Owner: page_manager · #edit\n\n---\n\n"
FIRST_LINE = "(The home of the page frozen__page is elsewhere.)\n\n"
BODY = HEADER + "## Newest part\n\nFresh words with a [link](https://example.com/a) and **bold** ones.\n\n- One item\n"
OLD = "Stale"  # a word that only Google's old text has


@pytest.fixture
def page(google, monkeypatch, tmp_path):
    """A frozen doc that holds old text, a pending suggestion and a comment, with its page's file. write() writes the file, and freeze() the list."""
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)
    (Path.home() / ".local/state/nn-agents/cold_reads").mkdir(parents=True)
    module = importlib.import_module("nn_gdocs.pages_kept_elsewhere")
    listed, folders = tmp_path / "pages_kept_elsewhere.json", (tmp_path / "pages", tmp_path / "closed")
    for folder in folders:
        folder.mkdir()
    monkeypatch.setattr(module, "PAGES_KEPT_ELSEWHERE", listed)
    monkeypatch.setattr(module, "PAGE_FOLDERS", folders)
    doc = google.add(
        google.text("Owner: page_manager · #edit\n"),
        google.horizontal_line(),
        google.text("Stale part\n", style="HEADING_2"),
        google.text("Stale words"),
        google.text(" and more", inserted_by="suggest.agent"),
        google.text(".\n"),
        title=TITLE,
    )
    doc.drive = {"parents": [google.nn_folder_id]}
    doc.add_thread("suggestion", "suggest.agent", "Agent")
    doc.add_thread("comment", "comment.user", "The user")

    def freeze(google_doc: str = "frozen", title: str = TITLE) -> None:
        doc.title = title
        pages = {title: {"doc_id": google.doc_id, "google_doc": google_doc}}
        listed.write_text(json.dumps({"change_command": "page_tool change TITLE --with CHANGES", "pages": pages}))

    def write(body: str = BODY, folder: int = 0) -> Path:
        file = folders[folder] / f"{TITLE}.md"
        file.write_text(FIRST_LINE + body, encoding="utf-8")
        return file

    freeze()
    return SimpleNamespace(doc=doc, freeze=freeze, write=write, folders=folders)


# Each way to read a doc's text, with the words of the file that it must give.
READS: dict[str, tuple[list[str], str]] = {
    "read": (["read"], "Fresh words"),
    "marks": (["read", "--pending_suggestions", "mark"], "Fresh words"),
    "addresses": (["read", "--link_addresses"], "https://example.com/a"),
    "section": (["read", "--section", "newest"], "Fresh words"),
    "outline": (["read", "--outline-only"], "Newest part"),
    "tail": (["read", "--tail-chars", "30"], "One item"),
    "lines": (["read", "--lines_with", "words", "--format", "json"], "Fresh words"),
    "export": (["export"], "Fresh words"),
    "export_applied": (["export", "--pending-suggestions", "apply"], "Fresh words"),
    "cold_read": (["check_cold_read", "--with_text"], "Fresh words"),
}
TOOLS = {"gdocs_read": "Fresh words", "gdocs_export_md": "Fresh words"}


@pytest.mark.parametrize("name", [*READS, *TOOLS])
def test_the_text_of_a_frozen_doc_comes_from_its_file_or_not_at_all(google, run_command, run_mcp_tool, page, name) -> None:
    def run() -> dict[str, Any]:
        if name in TOOLS:
            return run_mcp_tool(name, doc_id_or_url=google.doc_id)
        command, *options = READS[name][0]
        return run_command(command, google.doc_id, *options).out

    out = run()  # the file isn't there
    assert "raised" in out or out["output_state"] == "error", out
    assert OLD not in json.dumps(out), out
    words = TOOLS[name] if name in TOOLS else READS[name][1]
    for folder in (1, 0):  # the second folder counts only without a file in the first
        file = page.write(BODY.replace("item", f"item{folder}"), folder)
        out = run()
        assert words in json.dumps(out, ensure_ascii=False) and OLD not in json.dumps(out), out
        assert out["text_from"] == str(file), out
    page.freeze("kept_up_to_date")
    out = run()
    assert OLD in json.dumps(out), out
    assert "Fresh" not in json.dumps(out) and "text_from" not in out, out


@pytest.mark.parametrize("options", [["--format", "text"], ["--lines_with", "words"]], ids=["text", "lines"])
def test_a_read_of_a_frozen_doc_as_plain_text_gives_the_file(google, capsys, page, options) -> None:
    def run() -> tuple[int, str]:
        capsys.readouterr()
        code = sys.modules["nn_gdocs.nn_gdocs__cli"].run_nn_gdocs_cli(["--account", "claude", "read", google.doc_id, *options])
        return code, capsys.readouterr().out

    assert run() == (2, "")
    page.write()
    code, out = run()
    assert code == 0 and "Fresh words" in out and OLD not in out, out


def test_a_frozen_doc_is_read_as_its_file_stands_with_the_threads_of_the_google_doc(google, run_command, tmp_path, page) -> None:
    page.doc.drive["properties"] = {"nn_owner": "other_manager"}
    page.write()
    out = run_command("read", google.doc_id).out
    assert out["text"].strip() == BODY.strip() and out["suggestions"] == [], out
    header = out["header_before_first_hr"]
    assert "Owner: page_manager" in header and "Newest" not in header and OLD not in header, out
    assert [thread["id"] for thread in out["threads_awaiting_agent"]] == ["comment.user"] and out["owner"] == "other_manager", out
    target = tmp_path / "out.md"
    assert run_command("export", google.doc_id, "-o", str(target)).state == "ok" and target.read_text(encoding="utf-8").strip() == BODY.strip()
    page.write(BODY.replace("Fresh", "Fresher"))
    assert run_command("read", google.doc_id).out["revision_id"] != out["revision_id"]


@pytest.mark.parametrize(
    ("title", "file"),
    [
        ("tools__test_plan", "test_plans/tools__test_plan.md"),
        ("tools_risky_cases__list", "risky_cases/tools_risky_cases__list.md"),
        ("yes/no__page", "../pages/yes_no__page.md"),
    ],
)
def test_a_frozen_page_is_found_where_its_kind_of_page_lies(google, run_command, page, title, file) -> None:
    page.freeze(title=title)
    path = (page.folders[1] / file).resolve()
    path.parent.mkdir(exist_ok=True)
    path.write_text(FIRST_LINE + BODY, encoding="utf-8")
    out = run_command("read", google.doc_id).out
    assert out["text"].strip() == BODY.strip() and out["text_from"] == str(path), out


def test_a_write_beside_the_text_takes_the_revision_id_of_a_read_of_a_frozen_doc(google, run_command, tmp_path, page) -> None:
    settings = Path.home() / ".config/nn-agents/nn-agents.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"agents": {"tools_manager": {}}}))
    page.write("Older text.\n")
    assert run_command("notified_agents_change", google.doc_id, "--add", "tools_manager").state == "ok"

    def remove() -> Any:
        return run_command("notified_agents_change", google.doc_id, "--remove_all", "--if_revision_id", revision)

    def reply(words: str) -> Any:
        changes = tmp_path / "changes.json"
        changes.write_text(json.dumps([{"op": "reply", "comment_id": "comment.user", "text": words}]))
        return run_command("doc_change_list_apply", google.doc_id, "--changes", str(changes), "--expected-revision-id", revision)

    revision = run_command("read", google.doc_id).out["revision_id"]
    page.write()
    assert [remove().state, reply("Answered: no.").state] == ["conflict", "conflict"]
    revision = run_command("read", google.doc_id).out["revision_id"]
    page.doc.someone_replies("comment.user", "One more question.")  # only the Google Doc changes now
    assert [remove().state, reply("Answered: no.").state] == ["conflict", "conflict"]
    read = run_command("read", google.doc_id).out
    assert read["notified_agents"] == ["tools_manager"] and len(read["threads_awaiting_agent"]) == 1, read
    revision = read["revision_id"]
    result = remove()
    assert (result.state, result.out["notified_agents"]) == ("ok", []), result
    revision = run_command("read", google.doc_id).out["revision_id"]
    first = reply("Answered: yes.")
    assert (first.state, first.exit_code) == ("applied", 0), first
    revision = first.out["revision_id"]
    second = reply("Answered: and soon.")
    assert (second.state, second.exit_code) == ("applied", 0), second
    assert [posted["content"] for posted in page.doc.comments[0]["replies"]] == ["One more question.", "Answered: yes.", "Answered: and soon."]


def test_a_draft_of_a_frozen_doc_is_refused_with_the_command_for_the_page(google, run_command, tmp_path, page) -> None:
    page.write()
    result = run_command("doc_draft_save", google.doc_id, "--dir", str(tmp_path / "draft"))
    assert (result.state, result.exit_code) == ("refused", 1) and f"page_tool change {TITLE} --with CHANGES" in result.reasons, result
    assert not list((tmp_path / "draft").glob("*"))


def test_a_search_names_the_frozen_docs_that_it_left_out_and_the_saved_text_of_all_docs_has_theirs(google, run_command, tmp_path, page) -> None:
    file = page.write()
    other = google.add(google.text("Stale and Fresh words.\n"), doc_id=OTHER_ID, title="other__page")
    other.drive = {"parents": [google.nn_folder_id]}
    for word in ("Stale", "Fresh"):
        result = run_command("docs_text_find", word)
        assert [doc["document_id"] for doc in result.out["docs"]] == [OTHER_ID], result
        assert result.out["docs_left_out"] == [{"document_id": google.doc_id, "title": TITLE, "file": str(file)}], result
    saved = tmp_path / "docs.json"

    def save() -> tuple[Any, dict[str, Any]]:
        result = run_command("docs_text_save", str(saved))
        return result, {doc["id"]: doc for doc in json.loads(saved.read_text())}

    result, docs = save()
    assert result.state == "saved" and docs.keys() == {google.doc_id, OTHER_ID}, result
    frozen = docs[google.doc_id]
    assert "Fresh words" in frozen["text"] and OLD not in frozen["text"] and "https://example.com/a" in frozen["hrefs"], frozen
    file.unlink()
    result, docs = save()
    assert result.state == "partly_saved" and [doc["document_id"] for doc in result.out["docs_failed"]] == [google.doc_id], result
    assert "error" in docs[google.doc_id] and "text" not in docs[google.doc_id], docs
    page.freeze("kept_up_to_date")
    assert run_command("docs_text_find", "Stale").out["docs_left_out"] == []


@pytest.mark.parametrize(
    "link", ["[[old__plan]]", f"[the plan](https://docs.google.com/document/d/{OTHER_ID}/edit)", ""], ids=["title", "address", "only_in_the_old_text"]
)
def test_links_to_a_doc_count_in_the_file_of_a_frozen_page_and_not_in_its_old_text(google, run_command, page, link) -> None:
    settings = Path.home() / ".config/nn-agents/nn-agents.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"website_docs": ["another"]}))
    page.write(f"{BODY}\nSee {link or 'nothing'}.\n")
    if not link:
        for token in page.doc.tokens[slice(*page.doc.find("Stale words"))]:
            token["text_style"] = {"link": {"url": f"https://docs.google.com/document/d/{OTHER_ID}/edit"}}
    plan = google.add(google.text("Owner: page_manager · #edit\nDone.\n"), doc_id=OTHER_ID, title="old__plan")
    plan.drive = {"parents": [google.nn_folder_id]}
    plan.revisions = []
    plan.add_edit("Agent", "2026-01-01T03:04:05.000Z")
    before = plan.snapshot()
    result = run_command("trash", OTHER_ID, "--junk", "Its work is done", "--expect-title", "old__plan")
    if link:
        assert result.state == "refused" and TITLE in result.reasons and plan.snapshot() == before, result
    else:
        assert result.state == "trashed", result


def test_a_rename_lists_the_old_title_in_the_file_of_a_frozen_page(google, run_command, page) -> None:
    google.add(google.text("Text.\n"), doc_id=OTHER_ID, title="old__plan").drive = {"parents": [google.nn_folder_id]}
    file = page.write(f"{BODY}\nSee [[old__plan]].\n")
    before, text = page.doc.snapshot(), file.read_text(encoding="utf-8")
    result = run_command("rename", OTHER_ID, "--title", "new__plan")
    assert (result.state, result.exit_code) == ("renamed", 0), result
    assert google.doc_id in [left["document_id"] for left in result.out["links_left"]], result
    assert page.doc.snapshot() == before and file.read_text(encoding="utf-8") == text


def test_a_warning_says_when_text_without_undecided_changes_was_asked_for(google, run_command, page) -> None:
    """The file can hold changes on which the user hasn't decided, and doesn't mark them."""
    page.write()

    def warnings(*argv: str) -> set[str]:
        return set(run_command(argv[0], google.doc_id, *argv[1:]).out.get("warnings", []))

    for command, option in (("read", "--pending_suggestions"), ("export", "--pending-suggestions")):
        without = warnings(command, option, "apply")
        for asked in ([option, "exclude"], [option, "mark"] if command == "read" else []):
            (added,) = warnings(command, *asked) - without
            assert "user" in added, (command, asked, added)
    assert warnings("read") == warnings("read", "--pending_suggestions", "apply")


@pytest.mark.parametrize(("in_file", "in_google", "warns"), [("#live", "#not_user_approved", False), ("#not_user_approved", "#live", True)])
def test_an_approval_of_a_frozen_doc_is_compared_with_the_header_in_its_file(google, run_command, page, in_file, in_google, warns) -> None:
    doc = google.add(google.text(f"Owner: page_manager · {in_google} · #edit\n"), google.horizontal_line(), google.text("Stale words.\n"), title=TITLE)
    doc.drive = {"parents": [google.nn_folder_id]}
    file = page.write(BODY.replace("#edit", f"{in_file} · #edit"))
    text, words = file.read_text(encoding="utf-8"), doc.text()
    # With only the time, no text is approved, so the one warning that there can be is about the header.
    result = run_command(APPROVE[0], google.doc_id, *APPROVE[1:], "--time", "2026-01-01T10:00Z")
    assert result.state == "ok" and "nn_user_approval" in doc.drive["properties"], result
    warnings = result.out.get("warnings", [])
    assert len(warnings) == warns and all("#not_user_approved" in warning for warning in warnings), result
    assert file.read_text(encoding="utf-8") == text and doc.text() == words


APPROVE = ["doc_approval_record", "--tag", "live", "--approved_by_user", "Yes", "--said_in", "session 1, 10:00Z"]


@pytest.mark.parametrize(("in_file", "in_google", "warns"), [("page_manager", "", True), ("other_manager", "Owner: page_manager · ", False)])
def test_a_new_owner_of_a_frozen_doc_is_compared_with_the_header_in_its_file(google, run_command, page, in_file, in_google, warns) -> None:
    settings = Path.home() / ".config/nn-agents/nn-agents.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"agents": {"page_manager": {}, "other_manager": {}}}))
    doc = google.add(google.text(f"{in_google}#edit\n"), google.horizontal_line(), google.text("Stale words.\n"), title=TITLE)
    doc.drive = {"parents": [google.nn_folder_id]}
    page.write(f"Owner: {in_file}\n\n#edit\n\n---\n\nFresh words.\n")
    result = run_command("doc_owner_set", google.doc_id, "--owner", "other_manager")
    assert result.state == "ok" and doc.drive["properties"]["nn_owner"] == "other_manager", result
    warnings = result.out.get("warnings", [])
    assert len(warnings) == warns and all("page_manager" in warning for warning in warnings), result


def test_an_approval_warns_that_it_covers_changes_on_which_the_user_has_not_decided(google, run_command, page) -> None:
    page.write(BODY.replace("#edit", "#live · #edit"))  # with the right tag, no other warning

    def warnings(*options: str) -> list[str]:
        result = run_command(APPROVE[0], google.doc_id, *APPROVE[1:], *options)
        assert result.state == "ok", result
        return result.out.get("warnings", [])

    assert warnings("--time", "2026-01-01T10:00Z") == []  # only the time, so no text is approved
    for options in (["--dry-run"], []):
        (warning,) = warnings(*options)
        assert "--withdraw" in warning and "--time" in warning, (options, warning)  # how to record the approval without the text


def test_the_owner_review_and_approval_of_a_frozen_doc_come_from_drive_or_else_from_its_file(google, run_command, page) -> None:
    doc = google.add(google.text("Owner: old_manager · #not_user_approved · #edit\n"), google.horizontal_line(), google.text("Stale words.\n"), title=TITLE)
    doc.drive = {"parents": [google.nn_folder_id]}
    page.write(BODY.replace("#edit", "#last_full_review: 2026-01-02T10:00Z · #last_user_approval: 2026-01-03T10:00Z · #edit"))
    out = run_command("read", google.doc_id).out
    assert (out["owner"], out["owner_from"]) == ("page_manager", "header"), out
    found = {name: (out[name]["time"][:10], out[name]["from"]) for name in ("last_full_review", "user_approval")}
    assert found == {"last_full_review": ("2026-01-02", "header"), "user_approval": ("2026-01-03", "header")}, out
    doc.drive["properties"] = {"nn_owner": "other_manager"}
    out = run_command("read", google.doc_id).out
    assert (out["owner"], out["owner_from"]) == ("other_manager", "drive"), out


# Cold reads and reviews.


def _rich_doc(google) -> list[list[dict]]:
    """A page in which each kind of mark stands more than ten times, so that one that counted as a word would show."""
    parts = [google.text("Owner: page_manager · #edit\n"), google.horizontal_line()]
    for n in range(12):
        parts += [
            google.text(f"Part {n} of all\n", style="HEADING_2"),
            google.text(f"Plain words {n} with my_long_name, <agent> and a "),
            google.text(f"linked place {n}", link=f"https://example.com/{n}"),
            google.text(" in the middle, and "),
            google.text(f"run_it --now {n}", font="Roboto Mono"),
            google.text(" as code.\n"),
            google.text(f"First item {n}\n", bullet=True),
            google.text(f"Item below it {n}\n", bullet="nested bullet"),
            google.text(f"Step {n}\n", bullet="number"),
        ]
    return [*parts, google.table(["Name", "Meaning"], *([f"name {n}", f"what it means | says {n}"] for n in range(12))), google.text("The end.\n")]


def _freeze_as_it_is(google, run_command, page) -> tuple[dict[str, Any], str]:
    """Give the doc rich text and a cold-read record of it, and freeze it with the same words in the file. The result is what check_cold_read gave before, and the file's text."""
    page.freeze("kept_up_to_date")
    drive = page.doc.drive
    google.add(*_rich_doc(google), title=TITLE).drive = drive
    before = run_command("check_cold_read", google.doc_id, "--with_text").out
    record = Path.home() / ".local/state/nn-agents/cold_reads" / f"{google.doc_id}.json"
    record.write_text(json.dumps({"read_at": "2026-01-01T00:00:00Z", "text": before["text"]}))
    exported = run_command("export", google.doc_id).out["markdown"]
    body = re.sub(r"\\([^\w\s|])|\\(_)", r"\1\2", exported)  # the pages' files have no backslashes before marks, but for a | in a table row
    page.write(body)
    page.freeze()
    return before, body


def test_a_page_with_the_same_words_needs_no_cold_read_when_it_is_frozen(google, run_command, page) -> None:
    before, _ = _freeze_as_it_is(google, run_command, page)
    result = run_command("check_cold_read", google.doc_id, "--with_text")
    assert (result.state, result.exit_code) == ("current", 0) and result.out["words_changed"] <= 10, result
    paragraphs = [line for line in before["text"].splitlines() if re.match(r"(Part|Plain words|First item|Item below|Step) ", line)]
    assert len(paragraphs) == 60 and set(paragraphs) <= set(result.out["text"].splitlines()), result


@pytest.mark.parametrize(("added", "state"), [(25, "changed_a_little"), (120, "changed")])
def test_a_change_of_a_frozen_pages_file_makes_a_cold_read_due(google, run_command, run_mcp_tool, page, added, state) -> None:
    _, body = _freeze_as_it_is(google, run_command, page)
    page.write(body + "\n\n" + " ".join(f"new{n}" for n in range(added)) + "\n")
    result = run_command("check_cold_read", google.doc_id)
    assert (result.state, result.exit_code) == (state, 1), result
    for out in (run_command("read", google.doc_id).out, run_mcp_tool("gdocs_read", doc_id_or_url=google.doc_id)):
        assert out["cold_read"], out


def test_a_review_and_an_approval_of_a_frozen_doc_count_until_the_file_changes(google, run_command, page) -> None:
    page.write()
    fingerprint = run_command("check_cold_read", google.doc_id).out["fingerprint"]
    assert run_command("doc_full_review_record", google.doc_id, "--fingerprint", fingerprint).state == "ok"
    approval = ["--tag", "live", "--approved_by_user", "Yes", "--said_in", "session 1, 10:00Z"]
    assert run_command("doc_approval_record", google.doc_id, *approval).state == "ok"
    out = run_command("read", google.doc_id).out
    assert [out[name]["text_changed"] for name in ("last_full_review", "user_approval")] == [False, False], out
    page.write(BODY + "\nAnother rule.\n")
    out = run_command("read", google.doc_id).out
    assert [out[name]["text_changed"] for name in ("last_full_review", "user_approval")] == [True, True], out
    assert run_command("check_cold_read", google.doc_id).out["fingerprint"] != fingerprint


def test_the_time_of_a_change_is_that_of_the_file(google, run_command, page) -> None:
    page.doc.revisions = []
    page.doc.add_edit("The user", "2026-01-01T03:04:05.000Z")
    file = page.write()

    def times(written: datetime) -> tuple[str, str, str]:
        os.utime(file, (written.timestamp(), written.timestamp()))
        activity = run_command("check_cold_read", google.doc_id, "--with_activity").out["activity"]
        (listed,) = [found for found in run_command("list-folder").out["files"] if found["id"] == google.doc_id]
        return activity["text_changed_at"], activity["user_changed_at"], listed["modifiedTime"][:19]

    assert times(datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)) == ("2026-05-06T07:08:09Z", "2026-01-01T03:04:05Z", "2026-05-06T07:08:09")
    assert times(datetime(2025, 5, 6, 7, 8, 9, tzinfo=UTC)) == ("2025-05-06T07:08:09Z", "2026-01-01T03:04:05Z", "2026-01-01T00:00:00")
