"""tools__contract, section 7: after a rename, the links to the doc in other NN docs get its new title, and rename --changes renames many docs."""

from __future__ import annotations

import io
import json
import re
import sys
from pathlib import Path

import httpx
import pytest

OLD, NEW = "old__page", "new__page"
TARGET = "IdTarget_0123456789-abcdefghijklmnopqrstuvwx"  # the doc that is renamed
SECOND = "IdSecond_0123456789-abcdefghijklmnopqrstuvwx"
THIRD = "IdThird_0123456789-abcdefghijklmnopqrstuvwxy"
PAGE = "IdPage_0123456789-abcdefghijklmnopqrstuvwxyz"  # a doc that links to it
OTHER_PAGE = "IdOther_0123456789-abcdefghijklmnopqrstuvwxy"
OLD_TIME = "2026-01-01T00:00Z"
EDIT_HEADER = f"Owner: x · #edit · #last_edit: {OLD_TIME}\n"


def address(doc_id: str) -> str:
    return f"https://docs.google.com/document/d/{doc_id}/edit"


URL = address(TARGET)


@pytest.fixture
def add(google, monkeypatch):
    """Add a doc to the NN folder, or to the given one."""
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)

    def add_doc(doc_id: str, title: str, *tokens, parent: str = google.nn_folder_id):
        doc = google.add(*(tokens or [google.text("Text.\n")]), doc_id=doc_id, title=title)
        doc.drive = {"parents": [parent]}
        return doc

    return add_doc


@pytest.fixture
def target(add):
    return add(TARGET, OLD)


@pytest.fixture
def link(google):
    """Text that holds a link with these words."""
    return lambda words=OLD, url=URL: google.text(words, link=url)


@pytest.fixture
def page(google, add, link):
    """An #edit doc with one link to the renamed doc."""
    return add(PAGE, "a page", google.text(EDIT_HEADER + "See "), link(), google.text(".\n"))


def changed_docs(out: dict) -> list[tuple[str, str, str, int]]:
    return [(d["document_id"], d["doc_title"], d["url"], d["count"]) for d in out["links_changed"]]


def test_links_with_the_old_title_change_everywhere_in_an_edit_doc(google, add, target, link, run_command) -> None:
    bold = [token | {"text_style": token["text_style"] | {"bold": True}} for token in link("page")]
    in_cell = [token | {"text_style": {"link": {"url": URL}}} if token.get("unit", "\n") != "\n" else token for token in google.table([OLD])]
    sharing = link(url=f"{URL}?usp=sharing")
    title_of_another = link(url=address(OTHER_PAGE))
    add(OTHER_PAGE, "another page")
    doc = add(
        PAGE,
        "a page",
        google.text(EDIT_HEADER + "Text "),
        *(link(), google.text(", "), link("old__"), bold, google.text(", "), sharing, google.text("\n")),
        *(link(), google.text(" in a heading\n", style="HEADING_2"), in_cell),
        *(google.text(f"{OLD}, "), link("the old page"), google.text(", "), title_of_another, google.text("\n")),
    )
    google.add_tab(doc, link(), google.text("\n"))
    result = run_command("rename", TARGET, "--title", NEW)
    assert (result.state, result.exit_code, target.title) == ("renamed", 0, NEW), result
    new = f"[{NEW}]({URL})"
    header, body = doc.view().split("\n", 1)
    assert body == (f"Text {new}, {new}, [{NEW}]({URL}?usp=sharing)\n{new} in a heading\n{new}\n{OLD}, [the old page]({URL}), [{OLD}]({address(OTHER_PAGE)})\n")
    assert doc.text(1) == f"{NEW}\n" and doc.tabs[1].tokens[1]["text_style"]["link"]["url"] == URL
    assert re.search(r"#last_edit: \d{4}-\d\d-\d\dT\d\d:\d\dZ$", header) and OLD_TIME not in header
    assert changed_docs(result.out) == [(PAGE, "a page", address(PAGE), 6)]
    assert result.out["links_left"] == [] and result.out["docs_failed"] == []


def test_in_a_suggest_doc_only_the_header_changes(google, add, target, link, run_command) -> None:
    tags = f" · Status: #suggest · #last_edit: {OLD_TIME}\nThe text names "
    doc = add(PAGE, "a page", google.text("Parent: "), link(), google.text(tags), link(), google.text(".\n"))
    result = run_command("rename", TARGET, "--title", NEW)
    assert (result.state, result.exit_code) == ("renamed", 0), result
    assert doc.view() == f"Parent: [{NEW}]({URL}){tags}[{OLD}]({URL}).\n" and doc.suggestions == []
    assert changed_docs(result.out) == [(PAGE, "a page", address(PAGE), 1)]
    [left] = result.out["links_left"]
    assert (left["document_id"], left["doc_title"], left["url"], left["words"], left["new_title"]) == (PAGE, "a page", address(PAGE), OLD, NEW)
    assert "The text names" in left["context"] and left["why"]


def test_a_link_that_a_pending_suggestion_partly_touches_stays(google, add, target, link, run_command) -> None:
    pending = google.text("new ", link=URL, inserted_by="suggest.1")
    doc = add(PAGE, "a page", google.text(EDIT_HEADER + "See "), link("old__"), pending, link("page"), google.text(".\n"))
    before = doc.snapshot()
    result = run_command("rename", TARGET, "--title", NEW)
    assert (result.state, result.exit_code, target.title) == ("renamed", 0, NEW), result
    assert doc.snapshot() == before and result.out["links_changed"] == result.out["docs_failed"] == []
    [left] = result.out["links_left"]
    assert (left["document_id"], left["words"], left["new_title"]) == (PAGE, OLD, NEW) and left["why"]


@pytest.mark.parametrize("suggested", [{"link": {"url": URL}, "bold": True}, {"link": {"url": "https://example.com/"}}], ids=["format", "address"])
def test_a_link_with_a_suggestion_of_another_format_or_address_stays(google, add, target, link, run_command, suggested) -> None:
    pending = [token | {"style_changes": {"suggest.1": suggested}} for token in link()]
    doc = add(PAGE, "a page", google.text(EDIT_HEADER + "First "), pending, google.text(", then "), link(), google.text(".\n"))
    doc.add_thread("suggestion", "suggest.1", "Someone")
    result = run_command("rename", TARGET, "--title", NEW)
    assert (result.state, result.exit_code, target.title) == ("renamed", 0, NEW), result
    assert doc.view(accepted=False).endswith(f"\nFirst [{OLD}]({URL}), then [{NEW}]({URL}).\n")
    assert [token for token in doc.tokens if token.get("style_changes")] == pending
    assert changed_docs(result.out) == [(PAGE, "a page", address(PAGE), 1)] and result.out["docs_failed"] == []
    [left] = result.out["links_left"]
    assert (left["document_id"], left["words"], left["new_title"]) == (PAGE, OLD, NEW) and left["why"]


def test_only_a_deletion_inside_a_link_keeps_it_as_it_is(google, add, target, link, run_command) -> None:
    deleted_in_link = google.text(" edition", link=URL, deleted_by="suggest.1")
    deleted_after_link = google.text(" and more", deleted_by="suggest.2")
    first = [google.text(EDIT_HEADER + "See "), link(), deleted_in_link]
    doc = add(PAGE, "a page", *first, google.text(", then "), link(), deleted_after_link, google.text(".\n"))
    result = run_command("rename", TARGET, "--title", NEW)
    assert (result.state, result.exit_code, target.title) == ("renamed", 0, NEW), result
    assert doc.view(accepted=False).endswith(f"\nSee [{OLD} edition]({URL}), then [{NEW}]({URL}) and more.\n")
    assert [token for token in doc.tokens if token.get("deleted_by")] == deleted_in_link + deleted_after_link
    assert changed_docs(result.out) == [(PAGE, "a page", address(PAGE), 1)]
    assert result.out["links_left"] == result.out["docs_failed"] == []


def test_the_scratchpad_archives_and_docs_outside_the_nn_folder_stay(google, add, target, link, run_command) -> None:
    config = Path.home() / ".config/nn-agents/nn-agents.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"scratchpad_id": PAGE}))
    google.folders |= {"old_docs": [google.nn_folder_id], "elsewhere": ["root"]}
    google.folder_names["old_docs"] = "archived"
    docs = [
        add(PAGE, "NN Scratchpad", link(), google.text("\n")),
        add(OTHER_PAGE, "NN Scratchpad Archive 2026-12-01", link(), google.text("\n")),
        add(SECOND, "an old page", link(), google.text("\n"), parent="old_docs"),
        add(THIRD, "a page elsewhere", link(), google.text("\n"), parent="elsewhere"),
    ]
    before = [doc.snapshot() for doc in docs]
    result = run_command("rename", TARGET, "--title", NEW)
    assert result.state == "renamed" and result.out["links_changed"] == [], result
    assert [doc.snapshot() for doc in docs] == before


def test_a_run_again_with_the_old_title_finishes_the_links(target, page, run_command) -> None:
    target.title = NEW
    before = page.snapshot()
    result = run_command("rename", TARGET, "--title", NEW)
    assert (result.state, result.out["links_changed"]) == ("renamed", []) and page.snapshot() == before, result
    again = ["rename", TARGET, "--title", NEW, "--expect-title", OLD]
    result = run_command(*again, "--dry-run")
    assert (result.state, result.exit_code, result.out["changed"]) == ("would_rename", 0, True) and page.snapshot() == before, result
    result = run_command(*again)
    assert (result.state, result.exit_code, result.out["changed"]) == ("renamed", 0, True), result
    assert len(result.out["links_changed"]) == 1 and f"See [{NEW}]({URL})." in page.view()


@pytest.mark.parametrize("how", ["one", "changes"])
@pytest.mark.parametrize("failure", ["changed_meanwhile", "unreadable", "not_listed"])
def test_a_doc_that_fails_stays_as_it_is_and_the_run_is_unfinished(google, add, target, page, link, run_command, tmp_path, failure, how) -> None:
    if how == "one":
        first = [TARGET, "--title", NEW]
        again = [*first, "--expect-title", OLD]
    else:
        change = {"doc": TARGET, "title": NEW}
        first = ["--changes", write_list(tmp_path, [change], "first.json")]
        again = ["--changes", write_list(tmp_path, [change | {"expect_title": OLD}], "again.json")]
    other = add(OTHER_PAGE, "another page", google.text("See "), link(), google.text(".\n"))

    def someone_types() -> None:
        if target.title == NEW:  # so this write is one to a doc with links
            page.someone_inserts("See", "Hello. ")

    if failure == "changed_meanwhile":
        google.before_write = someone_types
    elif failure == "unreadable":
        google.doc_failures[PAGE] = 403
    else:
        google.list_failure = 403
    result = run_command("rename", *first)
    expected = ("error", 2) if failure == "not_listed" else ("unfinished", 1)
    assert ((result.state, result.exit_code), target.title, result.out["changed"]) == (expected, NEW, True) and result.reasons, result
    assert f"See [{OLD}]({URL})." in page.view()
    if how == "changes":
        assert "expect_title" in result.reasons, result  # what to add to the list to run it again
    elif failure == "not_listed":
        assert OLD in result.reasons  # the title to run it again with
    failed = result.out["docs_failed"]
    if failure == "not_listed":
        assert failed == result.out["links_changed"] == result.out["links_left"] == [] and OLD in other.view()
    else:
        assert [(d["document_id"], d["doc_title"], d["url"]) for d in failed] == [(PAGE, "a page", address(PAGE))] and failed[0]["why"]
        assert other.view() == f"See [{NEW}]({URL}).\n"
    google.before_write = google.list_failure = None
    google.doc_failures.clear()
    result = run_command("rename", *again)
    assert (result.state, result.exit_code, result.out["docs_failed"]) == ("renamed", 0, []), result
    assert f"See [{NEW}]({URL})." in page.view() and other.view() == f"See [{NEW}]({URL}).\n"


def test_a_doc_whose_export_times_out_is_read_instead(google, target, page, run_command) -> None:
    google.drive_failures[PAGE, "export"] = httpx.ReadTimeout
    result = run_command("rename", TARGET, "--title", NEW)
    assert (result.state, result.exit_code, result.out["docs_failed"]) == ("renamed", 0, []), result
    assert f"See [{NEW}]({URL})." in page.view()


def test_when_the_rename_may_have_landed_the_reason_gives_the_old_title(google, target, page, run_command) -> None:
    google.write_failure, google.write_lands = 503, True
    result = run_command("rename", TARGET, "--title", NEW)
    assert (result.state, result.exit_code, target.title) == ("error", 2, NEW) and OLD in result.reasons, result


@pytest.mark.parametrize("failure", ["unfinished", "no_clear_answer"])
def test_after_a_rename_by_title_the_advice_names_the_doc_by_its_id(google, target, page, run_command, failure) -> None:
    """The doc no longer has the title that the command named it by."""
    if failure == "unfinished":
        google.doc_failures[PAGE] = 403
    else:
        google.write_failure, google.write_lands = 503, True
    result = run_command("rename", OLD, "--title", NEW)
    assert result.state == ("unfinished" if failure == "unfinished" else "error") and target.title == NEW, result
    assert TARGET in result.reasons and OLD in result.reasons and f"See [{OLD}]({URL})." in page.view(), result

    google.doc_failures.clear()
    google.write_failure = None
    result = run_command("rename", TARGET, "--title", NEW, "--expect-title", OLD)  # what the advice says
    assert (result.state, result.exit_code) == ("renamed", 0) and f"See [{NEW}]({URL})." in page.view(), result


@pytest.mark.parametrize("how", ["one", "changes"])
def test_a_dry_run_says_what_would_change_and_writes_nothing(google, target, page, run_command, tmp_path, how) -> None:
    before = [target.snapshot(), page.snapshot()]
    argv = [TARGET, "--title", NEW] if how == "one" else ["--changes", write_list(tmp_path, [{"doc": TARGET, "title": NEW}])]
    result = run_command("rename", *argv, "--dry-run")
    assert (result.state, result.exit_code, result.out["dry_run"]) == ("would_rename", 0, True), result
    assert changed_docs(result.out) == [(PAGE, "a page", address(PAGE), 1)]
    assert [target.snapshot(), page.snapshot()] == before and google.writes_received == 0


@pytest.mark.parametrize("how", ["one", "changes"])
def test_titles_only_leaves_the_links_in_other_docs(google, target, page, run_command, tmp_path, how) -> None:
    before = [target.snapshot(), page.snapshot()]
    argv = [TARGET, "--title", NEW] if how == "one" else ["--changes", write_list(tmp_path, [{"doc": TARGET, "title": NEW}])]
    result = run_command("rename", *argv, "--titles_only", "--dry-run")
    assert (result.state, result.exit_code) == ("would_rename", 0) and not result.out.get("links_changed"), result
    assert [target.snapshot(), page.snapshot()] == before and google.writes_received == 0
    result = run_command("rename", *argv, "--titles_only")
    assert (result.state, result.exit_code, target.title, result.out["links_left"]) == ("renamed", 0, NEW, []), result
    assert page.snapshot() == before[1] and not result.out.get("links_changed")


def test_without_an_nn_folder_only_the_title_changes(target, page, run_command, monkeypatch) -> None:
    monkeypatch.delenv("NN_GDOCS_DEFAULT_FOLDER")
    before = page.snapshot()
    result = run_command("rename", TARGET, "--title", NEW)
    assert (result.state, target.title) == ("renamed", NEW) and result.out["warnings"], result
    assert page.snapshot() == before


def test_the_mcp_tool_changes_links_too(target, page, run_mcp_tool) -> None:
    arguments = {"doc_id_or_url": TARGET, "title": NEW, "expect_title": OLD}
    assert run_mcp_tool("gdocs_rename", **arguments, dry_run=True)["output_state"] == "would_rename" and target.title == OLD
    out = run_mcp_tool("gdocs_rename", **arguments)
    assert out["output_state"] == "renamed" and changed_docs(out) == [(PAGE, "a page", address(PAGE), 1)], out
    assert f"See [{NEW}]({URL})." in page.view()


# rename --changes.


def write_list(folder: Path, changes: object, name: str = "renames.json") -> str:
    path = folder / name
    path.write_text(json.dumps(changes))
    return str(path)


def test_changes_renames_the_others_when_one_is_refused(google, add, target, link, run_command, monkeypatch) -> None:
    second, third = add(SECOND, "second__page"), add(THIRD, "third__page")
    links = [link(), google.text(", "), link("second__page", address(SECOND)), google.text(", "), link("third__page", address(THIRD))]
    page = add(PAGE, "a page", *links, google.text("\n"))
    changes = [
        {"doc": TARGET, "title": NEW, "expect_title": OLD},
        {"doc": SECOND, "title": "refused__page", "expect_title": "another title"},
        {"doc": address(THIRD), "title": "fresh__page"},
    ]
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(changes).encode())))
    result = run_command("rename", "--changes", "-")
    assert (result.state, result.exit_code, result.out["changed"]) == ("unfinished", 1, True), result
    renames = [(r["output_state"], r["changed"], r["document_id"]) for r in result.out["renames"]]
    assert renames == [("renamed", True, TARGET), ("refused", False, SECOND), ("renamed", True, THIRD)]
    assert result.out["renames"][1]["reasons"]
    assert [target.title, second.title, third.title] == [NEW, "second__page", "fresh__page"]
    assert page.view() == f"[{NEW}]({URL}), [second__page]({address(SECOND)}), [fresh__page]({address(THIRD)})\n"
    assert changed_docs(result.out) == [(PAGE, "a page", address(PAGE), 2)]
    assert google.writes_received == 3  # two titles, and one write for both links


@pytest.mark.parametrize(("failure", "state", "exit_code"), [(None, "refused", 1), (403, "error", 2)])
def test_the_state_of_changes_when_a_rename_is_refused_or_fails(google, target, run_command, tmp_path, failure, state, exit_code) -> None:
    if failure:
        google.write_failure = failure
    change = {"doc": TARGET, "title": NEW} | ({} if failure else {"expect_title": "another title"})
    result = run_command("rename", "--changes", write_list(tmp_path, [change]))
    assert (result.state, result.exit_code, result.out["changed"], target.title) == (state, exit_code, False, OLD), result


@pytest.mark.parametrize(("others", "state"), [([], "refused"), ([{"doc": TARGET, "title": NEW}], "unfinished")], ids=["alone", "beside_another"])
def test_the_state_of_changes_when_a_doc_is_not_there(target, run_command, tmp_path, others, state) -> None:
    result = run_command("rename", "--changes", write_list(tmp_path, [{"doc": SECOND, "title": "fresh__page"}, *others]))
    assert (result.state, result.exit_code, result.out["changed"]) == (state, 1, bool(others)), result
    missing, *done = result.out["renames"]
    assert (missing["output_state"], missing["changed"], missing["document_id"]) == ("not_found", False, SECOND) and missing["reasons"]
    assert [r["output_state"] for r in done] == ["renamed" for _ in others] and target.title == (NEW if others else OLD)


def test_changes_finishes_the_links_of_the_others_when_a_rename_ends_in_an_error(google, add, target, page, run_command, tmp_path) -> None:
    second = add(SECOND, "second__page")
    google.drive_failures[SECOND, "file"] = httpx.ReadTimeout
    changes = [{"doc": TARGET, "title": NEW}, {"doc": SECOND, "title": "fresh__page"}]
    result = run_command("rename", "--changes", write_list(tmp_path, changes))
    assert (result.state, result.exit_code, result.out["changed"]) == ("error", 2, True), result
    assert [r["output_state"] for r in result.out["renames"]] == ["renamed", "error"], result
    assert [target.title, second.title] == [NEW, "second__page"] and f"See [{NEW}]({URL})." in page.view()


@pytest.mark.parametrize(
    "changes",
    [
        [{"doc": TARGET, "title": NEW}, {"doc": URL, "title": "third__page"}],
        [{"doc": TARGET, "title": NEW}, {"doc": SECOND}],
        [{"doc": TARGET, "title": NEW}, {"doc": SECOND, "title": ""}],
        [],
        {"doc": TARGET, "title": NEW},
    ],
    ids=["a_doc_twice", "no_title", "an_empty_title", "empty", "not_a_list"],
)
def test_a_wrong_list_renames_nothing(google, add, target, run_command, tmp_path, changes) -> None:
    add(SECOND, "second__page")
    result = run_command("rename", "--changes", write_list(tmp_path, changes))
    assert (result.state, result.exit_code) == ("error", 2) and google.writes_received == 0, result


@pytest.mark.parametrize("argv", [[TARGET], [TARGET, "--changes", "-"], ["--changes", "-", "--title", NEW], ["--changes", "-", "--expect-title", OLD]])
def test_wrong_usage(run_command, argv) -> None:
    with pytest.raises(SystemExit) as stopped:
        run_command("rename", *argv)
    assert stopped.value.code == 2
