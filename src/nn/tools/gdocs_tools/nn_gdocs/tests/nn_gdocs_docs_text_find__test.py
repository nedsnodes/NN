"""tools__contract, section 8: docs_text_find."""

from __future__ import annotations

import copy
import json
import os
import threading
import time
from pathlib import Path

import httpx
import pytest

HEADER = "Owner: x · #edit\n"
SUGGEST_HEADER = "Owner: x · #suggest\n"
USER = "The user"
MODES = pytest.mark.parametrize(
    ("header", "mode", "write_mode"),
    [(HEADER, [], "EDIT"), (HEADER, ["--mode", "edit"], "EDIT"), (SUGGEST_HEADER, [], "SUGGEST"), (SUGGEST_HEADER, ["--mode", "edit"], "EDIT")],
    ids=["edit_doc", "edit_doc_mode_edit", "suggest_doc", "suggest_doc_mode_edit"],
)


@pytest.fixture(autouse=True)
def nn_folder(google, monkeypatch) -> None:
    monkeypatch.setenv("NN_GDOCS_DEFAULT_FOLDER", google.nn_folder_id)


@pytest.fixture
def find(google, run_command):
    """Run docs_text_find, check that it wrote nothing, and give its result."""

    def run(*argv: str, state: str = "found"):
        before = {doc_id: doc.snapshot() for doc_id, doc in google.docs.items()}
        google.writes_received = 0
        result = run_command("docs_text_find", *argv)
        assert (result.state, result.exit_code) == (state, {"found": 0, "not_found": 1, "error": 2}[state]), result
        assert google.writes_received == 0 and {doc_id: doc.snapshot() for doc_id, doc in google.docs.items()} == before
        return result.out

    return run


# The place that a hit names, checked by a change of the hit's text with its occurrence (cases 1 to 3 of the test plan).


Char = tuple[str, bool, bool]


def _chars(doc, tab: int) -> list[Char]:
    """Each character of a tab, those of pending suggestions too, and whether it is a pending deletion and a pending insertion."""
    return [(token["unit"], bool(token["deleted_by"]), bool(token["inserted_by"])) for token in doc.tabs[tab].tokens if token["kind"] == "char"]


def _words(chars: list[Char]) -> str:
    return "".join(unit for unit, _, _ in chars)


def _changed_place(before: list[Char], after: list[Char], text: str) -> int:
    """Where the text stood that § now replaces, directly or as a suggestion. Everything else must be as before."""
    mark = _words(after).index("§")
    rest = after[:mark] + after[mark + 1 :]
    if _words(rest) == _words(before):
        deleted = [i for i, (old, new) in enumerate(zip(before, rest, strict=True)) if old != new]
        assert deleted == list(range(deleted[0], deleted[0] + len(text))), deleted
        return deleted[0]
    assert rest == before[:mark] + before[mark + len(text) :]
    return mark


def _place_in_paragraph(chars: list[Char], place: int) -> list[tuple[str, int]]:
    """The paragraph and the place in it. The paragraph may leave out pending text, so these are all readings."""
    words = _words(chars)
    start, end = words.rfind("\n", 0, place) + 1, words.index("\n", place)
    readings = []
    for left_out in ([], [1], [2], [1, 2]):  # nothing, pending deletions, pending insertions, or both
        kept = [not any(char[i] for i in left_out) for char in chars]
        readings.append((_words([chars[i] for i in range(start, end) if kept[i]]), sum(kept[start:place])))
    return readings


@pytest.fixture
def apply_hit(google, run_command, tmp_path):
    """Give doc_change_list_apply a change of a hit's text on a new copy of the doc. Returns its status, the doc before it and the doc after it."""

    def run(make_doc, hit: dict, mode: list[str], write_mode: str):
        before, doc = make_doc(), make_doc()  # the second takes the place of the first in the fake Google
        path = tmp_path / "changes.json"
        path.write_text(json.dumps([{"op": "replace", "find": hit["text"], "text": "§", "occurrence": hit["occurrence"]}]))
        out = run_command("doc_change_list_apply", google.doc_id, "--changes", str(path), "--tab", hit["tab_id"], *mode).out
        assert out["write_mode"] == write_mode, out
        return out["changes"][0]["status"], before, doc

    return run


@pytest.fixture
def check_hits(apply_hit):
    """Check that the change of each hit is made exactly at the place that the hit names. Returns all these places, as (tab, place)."""

    def run(make_doc, hits: list[dict], mode: list[str], write_mode: str) -> list[tuple[int, int]]:
        places = []
        for hit in hits:
            status, before, doc = apply_hit(make_doc, hit, mode, write_mode)
            assert status == "applied", hit
            tab = next(number for number, tab in enumerate(before.tabs) if tab.tab_id == hit["tab_id"])
            place = _changed_place(_chars(before, tab), _chars(doc, tab), hit["text"])
            assert (hit["paragraph"], hit["start_in_paragraph"]) in _place_in_paragraph(_chars(before, tab), place), (hit, place)
            assert all(_chars(before, other) == _chars(doc, other) for other in range(len(before.tabs)) if other != tab), hit
            places.append((tab, place))
        return places

    return run


def _every_match(doc, text: str) -> list[tuple[int, int]]:
    """Each place of the text in any letter case, overlapping ones too, in all tabs."""
    found = []
    for tab in range(len(doc.tabs)):
        words = _words(_chars(doc, tab)).lower()
        found += [(tab, place) for place in range(len(words)) if words.startswith(text.lower(), place)]
    return found


@pytest.fixture
def make_doc_of_many_kinds(google):
    def make(header: str):
        doc = google.add(
            google.text(header + "BETA stands first.\nThen beta and Beta and beta in one line.\n"),
            google.text("A beta heading\n", style="HEADING_2"),
            google.text("item Beta beta\n", bullet=True),
            google.table(["Key", "Value"], ["a beta", "BETA cell beta"]),
            google.text("Aaa and aaaa.\nThe last BETA.\n"),
        )
        google.add_tab(doc, google.text("Second tab: Beta, beta, BETA, beta.\n"), tab_id="t.b", title="Second")
        google.add_tab(doc, google.text("Third tab: beta BETA beta.\n"), tab_id="t.c", title="Third", parent="t.b")
        doc.drive = {"parents": [google.nn_folder_id]}
        return doc

    return make


@MODES
@pytest.mark.parametrize("text", ["beta", "aa"])
def test_each_hits_occurrence_names_its_place_for_a_change_list(google, find, make_doc_of_many_kinds, check_hits, text, header, mode, write_mode) -> None:
    doc = make_doc_of_many_kinds(header)
    (found,) = find(text, *mode)["docs"]
    assert (found["document_id"], found["write_mode"]) == (google.doc_id, write_mode)
    assert not [hit for hit in found["hits"] if hit["overlaps_pending_suggestion"]]
    places = check_hits(lambda: make_doc_of_many_kinds(header), found["hits"], mode, write_mode)
    assert sorted(places) == _every_match(doc, text)


@MODES
def test_a_pending_suggestion_before_a_match_counts_as_the_change_does(google, find, check_hits, apply_hit, header, mode, write_mode) -> None:
    def make_doc():
        doc = google.add(
            google.text(header + "Gone: "),
            google.text("beta ", deleted_by="suggest.gone"),
            google.text("was here.\nNew: "),
            google.text("beta ", inserted_by="suggest.new"),
            google.text("is here.\nThen beta.\nAnd "),
            google.text("a beta or ", inserted_by="suggest.new"),
            google.text("one more beta.\n"),
        )
        for name in ("gone", "new"):
            doc.add_thread("suggestion", f"suggest.{name}", USER)
        doc.drive = {"parents": [google.nn_folder_id]}
        return doc

    make_doc()
    (found,) = find("beta", *mode)["docs"]
    hits = [hit for hit in found["hits"] if not hit["paragraph"].startswith("Gone")]
    only_suggested = [hit for hit in hits if hit["overlaps_pending_suggestion"]]
    others = [hit for hit in hits if not hit["overlaps_pending_suggestion"]]
    assert found["write_mode"] == write_mode and len(only_suggested) == 2
    assert [hit["occurrence"] for hit in others] == ([2, 4] if write_mode == "SUGGEST" else [1, 2])
    assert len(check_hits(make_doc, others, mode, write_mode)) == 2
    assert [hit["occurrence"] for hit in only_suggested] == ([1, 3] if write_mode == "SUGGEST" else [None, None])
    if write_mode == "SUGGEST":
        for hit in only_suggested:
            assert apply_hit(make_doc, hit, mode, write_mode)[0] == "overlaps_pending_suggestion", hit


@MODES
@pytest.mark.parametrize("what", ["one_letter_inserted", "insertion_beside_it", "suggested_link"])
def test_a_hit_says_whether_it_touches_a_pending_suggestion(google, find, check_hits, apply_hit, what, header, mode, write_mode) -> None:
    def make_doc():
        parts = {
            "one_letter_inserted": [google.text("be"), google.text("t", inserted_by="suggest.a"), google.text("a")],
            "insertion_beside_it": [google.text("beta and "), google.text("more", inserted_by="suggest.a")],
            "suggested_link": [google.text("beta")],
        }[what]
        doc = google.add(google.text(header + "A beta first.\nOne "), *parts, google.text(" here.\n"))
        if what == "suggested_link":
            for token in doc.tokens[slice(*doc.find("beta here"))][:4]:
                token["style_changes"] = {"suggest.a": {"link": {"url": "https://example.com/"}}}
        doc.add_thread("suggestion", "suggest.a", USER)
        doc.drive = {"parents": [google.nn_folder_id]}
        return doc

    make_doc()
    (found,) = find("beta", *mode)["docs"]
    first, hit = found["hits"]
    touches = what == "one_letter_inserted"
    assert (first["occurrence"], first["overlaps_pending_suggestion"], hit["overlaps_pending_suggestion"]) == (1, False, touches), found
    if not touches:
        assert hit["occurrence"] == 2 and len(check_hits(make_doc, [first, hit], mode, write_mode)) == 2
    elif write_mode == "EDIT":
        assert hit["occurrence"] is None, hit
    else:
        assert hit["occurrence"] == 2 and apply_hit(make_doc, hit, mode, write_mode)[0] == "overlaps_pending_suggestion", hit


@MODES
def test_the_numbers_after_a_pending_deletion_or_a_picture_are_right(google, find, check_hits, header, mode, write_mode) -> None:
    def make_doc():
        doc = google.add(
            google.text(header + "Whole: "),
            google.text("beta", deleted_by="suggest.a"),
            google.text(".\nMiddle: be"),
            google.text("t", deleted_by="suggest.a"),
            google.text("a.\nWithout: be"),
            google.text("x", deleted_by="suggest.a"),
            google.text("ta.\nPicture: be"),
            google.picture(),
            google.text("ta.\nThen beta.\nAnd beta, beta.\n"),
        )
        doc.add_thread("suggestion", "suggest.a", USER)
        doc.drive = {"parents": [google.nn_folder_id]}
        return doc

    make_doc()
    (found,) = find("beta", *mode)["docs"]
    by_line = {name: [hit for hit in found["hits"] if hit["paragraph"].startswith(name)] for name in ("Whole", "Middle", "Picture", "Then", "And")}
    for name, overlaps in (("Whole", True), ("Middle", True), ("Picture", False)):
        assert [(hit["occurrence"], hit["overlaps_pending_suggestion"]) for hit in by_line[name]] == [(None, overlaps)], (name, found)
    after = [*by_line["Then"], *by_line["And"]]
    assert len(check_hits(make_doc, after, mode, write_mode)) == 3


# What is found, and in which docs (cases 4 to 15).


@pytest.fixture
def add_doc(google):
    """Add a doc to the NN folder, or to another one."""

    def add(name: str, *parts, title: str | None = None, folder: str | None = None, **drive):
        tokens = [google.text(part) if isinstance(part, str) else part for part in parts]
        doc = google.add(google.text(HEADER), *tokens, doc_id=f"{name}_0123456789_abcdefghijklmnopqrstuv", title=title or f"Page {name}")
        doc.drive = {"parents": [folder or google.nn_folder_id], **drive}
        return doc

    return add


def _names(out: dict, key: str = "docs") -> list[str]:
    return sorted(doc["document_id"].split("_0123")[0] for doc in out[key])


def test_a_hit_has_its_words_its_paragraph_and_its_link(google, find, add_doc) -> None:
    url, holding = "https://example.com/", "https://example.com/beta"
    links = [google.text("BETA", link=url), " and ", google.text("some words", link=holding), " and ", google.text("Beta page", link=holding)]
    doc = add_doc("One", "👩‍👩‍👧 🎉 a bEta here.\n", *links, ".\n", title="The Beta page")
    (found,) = find("beta", "PAGE", "absent")["docs"]
    assert (found["document_id"], found["title"], sorted(found["title_matches"])) == (doc.doc_id, "The Beta page", ["PAGE", "beta"])
    assert doc.doc_id in found["url"]
    for hit in found["hits"]:
        assert hit["paragraph"][hit["start_in_paragraph"] :].startswith(hit["text"]) and hit["tab_id"] == "t.0", hit
    assert [(hit["text"], hit["link"]) for hit in found["hits"]] == [("bEta", None), ("BETA", url), ("Beta", holding), ("page", holding)]
    assert [hit["holds_link"] for hit in found["hits"]] == [False, True, True, True]
    assert found["hits"][0]["paragraph"] == "👩‍👩‍👧 🎉 a bEta here."
    assert [(link["tab_id"], link["words"], link["address"]) for link in found["link_hits"]] == [("t.0", "some words", holding), ("t.0", "Beta page", holding)]


def _bold(google, words: str) -> list:
    return [token | {"text_style": {"bold": True}} for token in google.text(words)]


@pytest.mark.parametrize(
    ("make", "text", "in_second_tab"),
    [
        (lambda google: [google.text("some "), _bold(google, "wo"), google.text("rds")], "some words", False),
        (lambda google: [google.text("some wo"), google.text("rds", link="https://example.com/")], "some words", True),
        (lambda google: [google.text("some "), [t | {"text_style": google.code_style} for t in google.text("words")]], "some words", False),
        (lambda google: [google.text('R&D <b> "quoted"')], 'r&d <B> "QUOTED"', True),
        (lambda google: [google.text("it's two  spaces")], "it's two  spaces", False),
        (lambda google: [google.text("ÄRGER über Öl")], "ärger ÜBER öl", True),
        (lambda google: [google.text("tools—and “more”")], "tools—and “more”", False),
    ],
    ids=["bold", "link", "green", "signs", "two_spaces", "umlauts", "dash_and_quotes"],
)
def test_no_text_is_missed_by_the_search_of_the_exports(google, find, add_doc, make, text, in_second_tab) -> None:
    parts = [google.text("Here: "), *make(google), google.text(".\n")]
    doc = add_doc("One", *([] if in_second_tab else parts))
    if in_second_tab:
        google.add_tab(doc, *parts)
    (found,) = find(text)["docs"]
    assert [(hit["text"].lower(), hit["tab_id"]) for hit in found["hits"]] == [(text.lower(), "t.second" if in_second_tab else "t.0")]


def test_several_texts_in_one_call(find, add_doc) -> None:
    add_doc("Long", "See NN Nodes and NN.\n")
    add_doc("Short", "Only NN here.\n")
    add_doc("None", "Nothing.\n")
    out = find("NN", "nn", "NN Nodes", "absent")
    hits = {doc["title"]: sorted((hit["text"], hit["start_in_paragraph"]) for hit in doc["hits"]) for doc in out["docs"]}
    assert hits == {"Page Long": [("NN", 4), ("NN", 17), ("NN Nodes", 4)], "Page Short": [("NN", 5)]}


def test_only_the_text_of_nn_docs_is_searched(google, find, add_doc) -> None:
    google.folders |= {"below": [google.nn_folder_id], "old": [google.nn_folder_id], "older": ["old"], "elsewhere": ["root"]}
    google.folder_names["old"] = "archived"
    config = Path(os.environ["HOME"]) / ".config/nn-agents/nn-agents.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    add_doc("Here", "beta\n")
    add_doc("Below", "beta\n", folder="below")
    config.write_text(json.dumps({"scratchpad_id": add_doc("Scratchpad", "beta\n").doc_id}))
    add_doc("Archived", "beta\n", folder="old")
    add_doc("Archived_below", "beta\n", folder="older")
    add_doc("Elsewhere", "beta\n", folder="elsewhere")
    add_doc("Trashed", "beta\n", trashed=True)
    add_doc("Sheet", "beta\n", mimeType="application/vnd.google-apps.spreadsheet")
    add_doc("Commented", "Text.\n").add_thread("comment", "comment.a", USER, "beta")
    for segment in ("headers", "footers", "footnotes"):
        add_doc(segment, "Text.\n").tabs[0].segments = {segment: "beta\n"}
    assert _names(find("beta")) == ["Below", "Here"]


def test_a_doc_is_found_by_its_title_alone_but_not_by_suggested_text_alone(google, find, add_doc) -> None:
    titled = add_doc("Titled", "Text.\n", title="NN Beta")
    add_doc("Suggested", google.text("beta", inserted_by="suggest.a"), "\n").add_thread("suggestion", "suggest.a", USER)
    (found,) = find("beta")["docs"]
    assert (found["title"], found["title_matches"], found["hits"], found["link_hits"]) == ("NN Beta", ["beta"], [], [])
    assert found["revision_id"] == titled.revision_id, found
    google.docs.pop(found["document_id"])
    assert find("beta", state="not_found")["docs"] == []


@pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER], ids=["edit_doc", "suggest_doc"])
@pytest.mark.parametrize("deleted", ["beta", "t"], ids=["wholly", "in_the_middle"])
def test_a_match_that_is_pending_deletion_is_found_when_it_is_the_only_one(google, find, header, deleted) -> None:
    first, last = "beta".split(deleted)
    doc = google.add(google.text(header + first), google.text(deleted, deleted_by="suggest.a"), google.text(last + "\n"))
    doc.add_thread("suggestion", "suggest.a", USER)
    doc.drive = {"parents": [google.nn_folder_id]}
    (found,) = find("beta")["docs"]
    assert [(hit["occurrence"], hit["overlaps_pending_suggestion"]) for hit in found["hits"]] == [(None, True)], found


def test_wrong_calls(google, run_command, add_doc, monkeypatch, capsys) -> None:
    add_doc("One", "beta\n")
    for argv in ([], [""], ["beta", ""], ["be\nta"], ["be\rta"], ["be\vta"], ["beta\f"], ["beta\u2028"]):
        with pytest.raises(SystemExit) as wrong_usage:
            run_command("docs_text_find", *argv)
        assert wrong_usage.value.code == 2 and capsys.readouterr().out == "", argv
    monkeypatch.delenv("NN_GDOCS_ACCOUNT")
    with pytest.raises(SystemExit) as wrong_usage:  # it is reported although there is no account
        run_command("docs_text_find", "", account=None)
    assert wrong_usage.value.code == 2 and capsys.readouterr().out == ""
    monkeypatch.delenv("NN_GDOCS_DEFAULT_FOLDER")
    result = run_command("docs_text_find", "beta")
    assert (result.state, result.exit_code) == ("error", 2), result


@pytest.mark.parametrize("failure", [403, httpx.ReadTimeout], ids=["403", "timeout"])
def test_a_doc_that_drive_does_not_export_is_read(google, find, add_doc, failure) -> None:
    google.drive_failures[add_doc("Large", "beta\n").doc_id, "export"] = failure
    google.drive_failures[add_doc("Large_without", "Text.\n").doc_id, "export"] = 403
    add_doc("Small", "beta\n")
    out = find("beta")
    assert _names(out) == ["Large", "Small"] and not out.get("docs_failed"), out


def test_an_export_that_drive_refuses_is_logged_unless_the_doc_is_too_large(google, find, add_doc, monkeypatch) -> None:
    for name, reason in (("Refused", "insufficientFilePermissions"), ("Large", "exportSizeLimitExceeded")):
        answer = {"code": 403, "message": "Something about the export.", "errors": [{"domain": "global", "reason": reason, "message": "Something."}]}
        google.drive_failures[add_doc(name, "beta\n").doc_id, "export"] = json.dumps({"error": answer}).encode()
    monkeypatch.delenv("PYTEST_VERSION", raising=False)  # with it, nothing is logged
    out = find("beta")
    assert _names(out) == ["Large", "Refused"] and not out.get("docs_failed"), out
    log = Path(os.environ["HOME"]) / ".local/state/NN_logs/tools/unusual_events"
    (event,) = [json.loads(line) for file in log.glob("*") for line in file.read_text().splitlines()]
    assert (event["kind"], event["values"]) == ("outside_service_failed", {"status": "403", "reason": "insufficientFilePermissions"}), event
    assert all(event[name].startswith("src/nn/tools/gdocs_tools/nn_gdocs/") for name in ("file", "error_at")), event


@pytest.mark.parametrize("is_exported", [False, True], ids=["not_exported", "exported"])
def test_a_doc_that_can_not_be_read_is_named_and_the_others_are_searched(google, find, add_doc, is_exported) -> None:
    broken = add_doc("Broken", "beta\n")
    google.doc_failures[broken.doc_id] = httpx.ReadTimeout if is_exported else 403
    if not is_exported:
        google.drive_failures[broken.doc_id, "export"] = 403
    add_doc("Good", "beta\n")
    out = find("beta", state="error")
    (failed,) = out["docs_failed"]
    assert (failed["document_id"], failed["title"]) == (broken.doc_id, "Page Broken") and broken.doc_id in failed["url"] and failed["why"], failed
    assert _names(out) == ["Good"], out


def test_only_docs_that_may_hold_the_text_are_read_and_two_at_once_at_most(google, find, add_doc) -> None:
    for number in range(6):
        add_doc(f"With{number}", "beta\n")
        add_doc(f"Without{number}", "Text.\n")
    google.drive_failures[add_doc("Large", "Text.\n").doc_id, "export"] = 403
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
    assert _names(find("beta")) == [f"With{number}" for number in range(6)]
    assert {doc_id.split("_0123")[0] for doc_id in google.docs_read} == {"Large", *(f"With{number}" for number in range(6))}
    assert 1 <= most[0] <= 2


@MODES
def test_both_spellings_of_a_name_with_a_pending_replacement_are_found(google, find, header, mode, write_mode) -> None:
    doc = google.add(
        google.text(header + "See tool_"), google.text("old", deleted_by="suggest.a"), google.text("new", inserted_by="suggest.a"), google.text("_name.\n")
    )
    doc.add_thread("suggestion", "suggest.a", USER)
    doc.drive = {"parents": [google.nn_folder_id]}
    (found,) = find("tool_old_name", "tool_new_name", *mode)["docs"]
    hits = {hit["text"]: hit for hit in found["hits"]}
    assert "tool__name" not in {hit["text"] for hit in find("tool_old_name", "tool__name", *mode)["docs"][0]["hits"]}
    assert set(hits) == {"tool_old_name", "tool_new_name"} and all(hit["overlaps_pending_suggestion"] for hit in hits.values()), found
    assert hits["tool_old_name"]["occurrence"] is None and (write_mode == "SUGGEST" or hits["tool_new_name"]["occurrence"] is None), found


def test_a_link_is_found_by_its_address_alone(google, find, add_doc) -> None:
    url = "https://example.com/some%20beta"
    add_doc("One", "See ", google.text("this", link=url), ".\n")
    (found,) = find("some%20beta")["docs"]
    assert (found["title_matches"], found["hits"]) == ([], []), found
    assert [(link["words"], link["address"]) for link in found["link_hits"]] == [("this", url)], found


@MODES
def test_a_link_with_a_pending_suggestion_is_found(google, find, header, mode, write_mode) -> None:
    url = "https://example.com/beta"

    def link_hits(*parts) -> list[str]:
        doc = google.add(google.text(header + "See "), *parts, google.text(".\n"))
        doc.add_thread("suggestion", "suggest.a", USER)
        doc.drive = {"parents": [google.nn_folder_id]}
        (found,) = find("beta", *mode)["docs"]
        return [link["words"] for link in found["link_hits"]]

    assert link_hits(google.text("old", link=url, deleted_by="suggest.a")) == ["old"]
    # Drive's export leaves out a link that is only suggested, so here the doc is read for another match.
    assert link_hits(google.text("new", link=url, inserted_by="suggest.a"), google.text(" and beta")) == ["new"]


def test_the_mark_of_a_comment_in_the_export_hides_no_text(find, add_doc) -> None:
    doc = add_doc("One", "See NN Nodes.\n")
    doc.comment_on("NN", "comment.a", USER)
    assert "NN<sup>" in doc.as_html()
    assert [hit["text"] for hit in find("nn nodes")["docs"][0]["hits"]] == ["NN Nodes"]


def test_a_folder_that_can_not_be_listed_is_an_error(google, find, add_doc) -> None:
    add_doc("One", "beta\n")
    google.list_failure = 404
    assert find("beta", state="error")["reasons"]


def test_nothing_found_is_said_in_one_line(run_command, add_doc) -> None:
    add_doc("One", "Text.\n")
    result = run_command("docs_text_find", "beta")
    assert (result.state, len(result.out["reasons"])) == ("not_found", 1), result
    assert result.stderr.strip().splitlines() == [f"nn-gdocs: {result.reasons}"], result


@pytest.mark.parametrize(
    ("first", "second", "mode", "write_modes"),
    [
        (HEADER, SUGGEST_HEADER, [], ["EDIT", "SUGGEST"]),
        (HEADER, SUGGEST_HEADER, ["--mode", "edit"], ["EDIT", "EDIT"]),
        (SUGGEST_HEADER, HEADER, [], ["SUGGEST", "SUGGEST"]),
    ],
    ids=["second_tab_suggest", "second_tab_suggest_mode_edit", "first_tab_suggest"],
)
def test_each_hit_has_the_write_mode_of_its_tab(google, find, check_hits, first, second, mode, write_modes) -> None:
    def make_doc():
        parts = [google.text("New: "), google.text("beta ", inserted_by="suggest.a"), google.text("is here.\nThen beta.\n")]
        doc = google.add(google.text(first), *copy.deepcopy(parts))
        google.add_tab(doc, google.text(second), *copy.deepcopy(parts))
        doc.add_thread("suggestion", "suggest.a", USER)
        doc.drive = {"parents": [google.nn_folder_id]}
        return doc

    make_doc()
    (found,) = find("beta", *mode)["docs"]
    assert found["write_mode"] == write_modes[0]
    for number, (tab_id, write_mode) in enumerate(zip(["t.0", "t.second"], write_modes, strict=True)):
        hits = [hit for hit in found["hits"] if hit["tab_id"] == tab_id]
        assert hits and all(hit["write_mode"] == write_mode for hit in hits), found
        settled = [hit for hit in hits if not hit["overlaps_pending_suggestion"]]
        assert [hit["occurrence"] for hit in settled] == [2 if write_mode == "SUGGEST" else 1], found
        assert [tab for tab, _ in check_hits(make_doc, settled, mode, write_mode)] == [number]


@MODES
def test_text_that_stands_in_no_reading_of_the_doc_is_no_hit(google, find, check_hits, header, mode, write_mode) -> None:
    def make_doc():
        doc = google.add(
            google.text(header + "Mixed: be"),
            google.text("t", deleted_by="suggest.a"),
            google.text("a", inserted_by="suggest.a"),
            google.text(".\nThen beta.\nAnd beta.\n"),
        )
        doc.add_thread("suggestion", "suggest.a", USER)
        doc.drive = {"parents": [google.nn_folder_id]}
        return doc

    make_doc()
    (found,) = find("beta", *mode)["docs"]
    assert [hit["paragraph"] for hit in found["hits"]] == ["Then beta.", "And beta."], found
    assert len(check_hits(make_doc, found["hits"], mode, write_mode)) == 2


def test_a_match_that_is_only_partly_a_link_has_no_link(google, find, add_doc) -> None:
    url = "https://example.com/"
    add_doc("One", "See some ", google.text("beta", link=url), " here.\n")
    (found,) = find("some beta", "beta")["docs"]
    assert {hit["text"]: (hit["link"], hit["holds_link"]) for hit in found["hits"]} == {"some beta": (None, True), "beta": (url, True)}


@MODES
def test_the_occurrence_of_a_link_names_it_for_edit_link(google, find, run_command, header, mode, write_mode) -> None:
    old, new = "https://example.com/beta", "https://example.com/new"

    def make_doc():
        doc = google.add(
            google.text(header + "See "),
            google.text("page", link=old, deleted_by="suggest.a"),
            google.text(". New "),
            google.text("page", inserted_by="suggest.a"),
            google.text(". Then page. And "),
            google.text("page", link=old),
            google.text(", "),
            google.text("page", link=old),
            google.text(".\n"),
        )
        doc.add_thread("suggestion", "suggest.a", USER)
        doc.drive = {"parents": [google.nn_folder_id]}
        return doc

    make_doc()
    link_hits = find("beta", *mode)["docs"][0]["link_hits"]
    assert [(link["words"], link["address"], link["tab_id"]) for link in link_hits] == [("page", old, "t.0")] * 3, link_hits
    assert link_hits[0]["occurrence"] is None and all(link["occurrence"] for link in link_hits[1:]), link_hits
    for link, both in zip(link_hits[1:], [(new, old), (old, new)], strict=True):
        doc = make_doc()
        result = run_command("edit-link", google.doc_id, "--text", "page", "--url", new, "--occurrence", str(link["occurrence"]), *mode)
        assert (result.state, result.out["write_mode"]) == ("ok", write_mode), result
        assert doc.view() == f"{header}See . New page. Then page. And [page]({both[0]}), [page]({both[1]}).\n", doc.view()


def test_the_occurrence_of_a_typed_number_does_not_name_the_real_item_above_it(google, find, run_command, tmp_path) -> None:
    url, changes = "https://example.com/", tmp_path / "changes.json"
    for command, after in (("doc_change_list_apply", "NEW"), ("edit-link", f"[3. x]({url})")):
        doc = google.add(google.text(HEADER), google.text("one\ntwo\nx\n", bullet="number"), google.text("3. x\nEnd.\n"), title="Page")
        doc.drive = {"parents": [google.nn_folder_id]}
        (found,) = find("3. x")["docs"]
        (occurrence,) = [hit["occurrence"] for hit in found["hits"] if hit["paragraph"].rstrip("\n") == "3. x"]
        changes.write_text(json.dumps([{"op": "replace", "find": "3. x", "text": "NEW", "occurrence": occurrence}]))
        link = ["--text", "3. x", "--url", url, "--occurrence", str(occurrence)]
        result = run_command(command, google.doc_id, *(link if command == "edit-link" else ["--changes", str(changes)]))
        assert result.exit_code == 0 and doc.view() == f"{HEADER}one\ntwo\nx\n{after}\nEnd.\n", (result, doc.view())


@pytest.mark.parametrize("header", [HEADER, SUGGEST_HEADER], ids=["edit_doc", "suggest_doc"])
def test_a_link_that_is_only_suggested_on_words_of_the_doc_has_no_occurrence(google, find, header) -> None:
    url = "https://example.com/beta"
    doc = google.add(google.text(header + "See this and beta.\n"))
    for token in doc.tokens[slice(*doc.find("this"))]:
        token["style_changes"] = {"suggest.a": {"link": {"url": url}}}
    doc.add_thread("suggestion", "suggest.a", USER)
    doc.drive = {"parents": [google.nn_folder_id]}
    (found,) = find("beta")["docs"]
    assert [(link["words"], link["address"], link["occurrence"]) for link in found["link_hits"]] == [("this", url, None)], found


@pytest.mark.parametrize(
    "target", [{"heading": {"id": "h.a", "tabId": "t.0"}}, {"bookmark": {"id": "b.a", "tabId": "t.0"}}, {"tabId": "t.1"}], ids=["heading", "bookmark", "tab"]
)
def test_a_link_to_a_place_in_the_same_doc_is_a_link_without_an_address(google, find, target) -> None:
    doc = google.add(google.text(HEADER + "See beta here.\n"))
    for token in doc.tokens[slice(*doc.find("beta"))]:
        token["text_style"] = {"link": target}
    doc.drive = {"parents": [google.nn_folder_id]}
    (found,) = find("beta")["docs"]
    assert [(hit["link"], hit["holds_link"]) for hit in found["hits"]] == [(None, True)], found


def test_a_hit_with_a_suggested_link_or_beside_a_suggestion_waits_for_it(google, find) -> None:
    doc = google.add(google.text(HEADER + "The beta, then beta"), google.text("_manager", deleted_by="suggest.b"), google.text(" and beta.\n"))
    for token in doc.tokens[slice(*doc.find("beta"))]:
        token["style_changes"] = {"suggest.a": {"link": {"url": "https://example.com/"}}}
    for suggestion in ("suggest.a", "suggest.b"):
        doc.add_thread("suggestion", suggestion, USER)
    doc.drive = {"parents": [google.nn_folder_id]}
    (found,) = find("beta")["docs"]
    assert [hit["beside_suggestion"] for hit in found["hits"]] == [True, True, False], found


def test_a_link_of_which_some_words_are_pending_deletion_is_one_link(google, find, add_doc) -> None:
    url = "https://example.com/beta"
    parts = [google.text("old 🎉 ", link=url, deleted_by="suggest.a"), google.text("page 🎈", link=url)]
    add_doc("One", "See ", *parts, ".\n").add_thread("suggestion", "suggest.a", USER)
    (link,) = find("beta")["docs"][0]["link_hits"]
    assert link["address"] == url and "page 🎈" in link["words"], link


def test_a_match_in_a_row_that_is_only_suggested_touches_a_suggestion(google, find, add_doc) -> None:
    table = google.table(["beta", "x"], ["Beta", "y"])
    [token for token in table if token["kind"] == "row"][1]["inserted_by"] = ["suggest.a"]
    add_doc("One", table).add_thread("suggestion", "suggest.a", USER)
    (found,) = find("beta")["docs"]
    assert {hit["text"]: hit["overlaps_pending_suggestion"] for hit in found["hits"]} == {"beta": False, "Beta": True}, found


def test_a_hit_in_the_header_has_the_mode_of_the_text_below_it(google, find, apply_hit) -> None:
    def make_doc():
        doc = google.add(google.text("Owner: some_name · #suggest\nText.\n"))
        doc.drive = {"parents": [google.nn_folder_id]}
        return doc

    make_doc()
    (hit,) = find("some_name")["docs"][0]["hits"]
    assert hit["write_mode"] == "SUGGEST"
    status, _, doc = apply_hit(make_doc, hit, [], "EDIT")  # the change of a header line is direct
    assert status == "applied" and doc.text() == "Owner: § · #suggest\nText.\n" and not doc.suggestions


def test_chips_tables_of_contents_and_tab_titles_are_not_searched(google, find, add_doc) -> None:
    url = "https://example.com/beta"
    chips = [google.chip(kind, "beta chip") for kind in ("person", "email", "richLink", "dropdown", "dateElement")]
    chips[2][0]["element"]["richLink"]["richLinkProperties"]["uri"] = url
    contents = google.table_of_contents(google.text("A beta heading", link=url), google.text("\n"))
    doc = add_doc("One", contents, "Chips: ", *chips, ".\nThe beta.\n")
    google.add_tab(doc, google.text("Other.\n"), title="A beta tab")
    (found,) = find("beta")["docs"]
    assert ([hit["paragraph"] for hit in found["hits"]], found["link_hits"]) == (["The beta."], []), found
