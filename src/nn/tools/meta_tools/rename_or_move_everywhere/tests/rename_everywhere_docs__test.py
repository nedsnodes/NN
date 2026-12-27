"""rename_or_move_everywhere in Google Docs: which docs and places change, what a stopped run leaves, and what undo takes back."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest

from nn.tools.meta_tools.rename_or_move_everywhere.tests.rename_trial__common import AGENT, AGENTS_DOC, FOLDER_ID, NAME, RenameTrial, put

# nn-gdocs fails at this write, before or after it has made the change. Writes 1 and 2 are titles, and the later ones texts.
STOPS = [(1, False), (2, True), (3, True), (5, False)]
DRIVE_FOLDER = {"id": "drive_folder", "old": "red_car", "new": "blue_van"}


@pytest.fixture
def docs(trial: RenameTrial) -> RenameTrial:
    """Three #edit docs with red_car in titles, texts, links and a second tab, a #suggest doc, the AGENTS doc, and a Drive folder."""
    trial.write_names([NAME, AGENT], drive_folders=[DRIVE_FOLDER])
    address = "https://docs.google.com/document/d/design/edit"
    trial.add_doc("design", "red_car__HLD", "The folder red_car holds it.\nred_car and red_car_manager work with red_car.", "Tab two names red_car.")
    trial.add_doc("other", "other__AA", "See red_car__HLD for red_car.", links=[("red_car__HLD", address)])
    trial.add_doc("third", "third__AA", "Only red_car here.")
    trial.add_doc("rules", "rules__AA", "A rule on red_car and on\nred_car_manager.", suggest=True)
    trial.add_doc(AGENTS_DOC, "AGENTS (red_car)", "Look in red_car.")
    trial.change_docs(folders={"drive_folder": {"title": "red_car"}})
    return trial


def test_titles_and_texts_change_in_every_tab(docs: RenameTrial) -> None:
    assert docs.titles()["output_state"] == "applied"
    assert docs.title("design") == "blue_van__HLD"
    assert docs.title("drive_folder") == "blue_van"
    assert docs.written == {"design", "drive_folder"}
    result = docs.texts()
    assert result["output_state"] == "applied"
    assert docs.text("design") == "The folder blue_van holds it.\nblue_van and blue_van_manager work with blue_van."
    assert docs.text("design", "t.1") == "Tab two names blue_van."
    assert docs.text("other") == "See blue_van__HLD for blue_van."
    assert docs.text("rules") == "A rule on {red_car>blue_van} and on\n{red_car_manager>blue_van_manager}."


def test_a_second_run_changes_nothing(docs: RenameTrial) -> None:
    docs.titles()
    docs.texts()
    before = docs.contents(), len(docs.docs["writes"])
    assert docs.titles()["changed"] is False
    assert docs.texts(exit_code=None)["changed"] is False
    assert (docs.contents(), len(docs.docs["writes"])) == before


@pytest.mark.parametrize("action", ["titles", "texts"])
def test_only_the_docs_named_are_changed(docs: RenameTrial, action: str) -> None:
    before = docs.contents()
    getattr(docs, action)("design", exit_code=None)
    assert docs.written == {"design"}
    after = docs.contents()
    assert {doc for doc in before["docs"] if before["docs"][doc] != after["docs"][doc]} == {"design"}


@pytest.mark.parametrize(("action", "field"), [("titles", "left"), ("texts", "warnings")])
def test_docs_may_have_spaces_and_an_unknown_id_is_named(docs: RenameTrial, action: str, field: str) -> None:
    docs.add_doc("fourth", "red_car__AA", "On red_car.")
    result = getattr(docs, action)("design, fourth, no_such_doc", exit_code=None)
    assert docs.written == {"design", "fourth"}
    assert "no_such_doc" in str(result[field])


@pytest.mark.parametrize("action", ["titles", "texts"])
def test_a_kept_doc_is_never_changed(docs: RenameTrial, action: str) -> None:
    docs.write_names([NAME, AGENT], keep={"doc:red_car__*": "a record", "doc:third__AA": "a record"}, drive_folders=[DRIVE_FOLDER])
    getattr(docs, action)(exit_code=None)
    assert docs.written
    assert not docs.written & {"design", "third"}


def test_the_agents_doc_needs_its_own_id(docs: RenameTrial) -> None:
    docs.titles()
    result = docs.texts()
    assert AGENTS_DOC not in docs.written
    assert "AGENTS (red_car)" in str(result["kept"])
    docs.titles(AGENTS_DOC, exit_code=None)
    docs.texts(AGENTS_DOC)
    assert docs.text(AGENTS_DOC) == "Look in blue_van."


@pytest.mark.parametrize("action", ["titles", "texts"])
def test_without_a_known_agents_doc_nothing_is_written(docs: RenameTrial, action: str) -> None:
    docs.write_export_config({"design": "src/design.md"})
    assert getattr(docs, action)(exit_code=2)["output_state"] == "error"
    assert docs.written == set()


def test_a_dry_run_writes_nothing(docs: RenameTrial) -> None:
    before = docs.contents()
    assert docs.titles("all", "--dry-run")["output_state"] == "would_apply"
    result = docs.texts("all", "--dry-run")
    assert (result["output_state"], result["dry_run"]) == ("would_apply", True)
    assert result["planned"]
    assert (docs.contents(), docs.written) == (before, set())


def test_a_suggest_doc_is_edited_directly_only_when_asked(docs: RenameTrial) -> None:
    docs.texts("rules", "--suggest_docs", "edit")
    assert docs.text("rules") == "A rule on blue_van and on\nblue_van_manager."


def test_names_and_sentences_can_be_changed_apart(docs: RenameTrial) -> None:
    docs.add_doc("prose", "prose__AA", "Each Red_Car uses red_car.")
    docs.write_names([NAME], decisions=[{"find": "Each Red_Car uses", "new": "Each van uses", "why": "a sentence", "path": "prose__AA"}])
    docs.texts("prose", "--what", "sentences", exit_code=None)
    assert docs.text("prose") == "Each van uses red_car."
    docs.texts("prose", "--what", "names", exit_code=None)
    assert docs.text("prose") == "Each van uses blue_van."


def test_places_that_cannot_be_changed_are_listed_and_stay(docs: RenameTrial) -> None:
    pending = ["Pending: ", {"id": "suggest.x", "old": "red_car", "new": "a bus"}, " and red_car."]
    docs.add_doc("pending", "pending__AA", pending)
    docs.add_doc("linked", "linked__AA", "A page.", links=[("page", "https://example.com/red_car")])
    docs.add_doc("unsure", "unsure__AA", "This my_red_car_2 is another name.")
    result = docs.texts("pending,linked,unsure", exit_code=1)
    assert result["output_state"] == "partly_applied"
    assert docs.text("pending") == "Pending: {red_car>a bus} and blue_van."
    assert docs.text("unsure") == "This my_red_car_2 is another name."
    assert all(title in str(result["left"]) for title in ("pending__AA", "linked__AA", "unsure__AA"))


def test_the_journal_has_each_write_before_it_is_made(docs: RenameTrial) -> None:
    docs.titles()
    docs.texts()
    writes = docs.docs["writes"]
    assert writes
    for write in writes:
        for old, new in write["words"]:
            assert old in write["journal"]
            assert new in write["journal"]
    assert stat.S_IMODE(docs.journal.stat().st_mode) == 0o600


# A run that stopped halfway


@pytest.mark.parametrize(("number", "after_the_change"), STOPS)
def test_the_next_run_finishes_a_stopped_one(docs: RenameTrial, tmp_path: Path, number: int, *, after_the_change: bool) -> None:
    longer = {"old": "red_car", "new": "red_car_van", "kind": "name"}
    docs.write_names([longer, AGENT], drive_folders=[DRIVE_FOLDER | {"new": "red_car_van"}])
    docs.change_docs(fail_at=number, fail_after_the_change=after_the_change)
    stopped = [docs.titles(exit_code=None), docs.texts(exit_code=None)]
    assert {r["output_state"] for r in stopped} & {"error", "partly_applied"}
    docs.titles(exit_code=None)
    docs.texts(exit_code=None)
    assert docs.title("design") == "red_car_van__HLD"
    assert docs.title("drive_folder") == "red_car_van"
    assert docs.text("design") == "The folder red_car_van holds it.\nred_car_van and blue_van_manager work with red_car_van."
    assert docs.text("design", "t.1") == "Tab two names red_car_van."
    assert docs.text("other") == "See red_car_van__HLD for red_car_van."
    assert docs.text("third") == "Only red_car_van here."
    assert docs.text("rules") == "A rule on {red_car>red_car_van} and on\n{red_car_manager>blue_van_manager}."


@pytest.mark.parametrize(("number", "after_the_change"), STOPS)
def test_undo_takes_back_a_stopped_run(docs: RenameTrial, number: int, *, after_the_change: bool) -> None:
    before = docs.contents()
    docs.change_docs(fail_at=number, fail_after_the_change=after_the_change)
    docs.titles(exit_code=None)
    docs.texts(exit_code=None)
    docs.run("undo", exit_code=None)
    assert docs.contents() == before


@pytest.mark.parametrize("action", ["titles", "texts"])
def test_undo_takes_back_a_stopped_run_and_the_next_one(docs: RenameTrial, action: str) -> None:
    before = docs.contents()
    docs.change_docs(fail_at=1, fail_after_the_change=True)
    getattr(docs, action)(exit_code=None)
    getattr(docs, action)(exit_code=None)
    docs.run("undo", exit_code=None)
    assert docs.contents() == before


# Undo


def test_undo_takes_back_titles_texts_and_suggestions(docs: RenameTrial) -> None:
    before = docs.contents()
    docs.titles()
    docs.texts()
    result = docs.run("undo")
    assert (result["output_state"], result["changed"], result["left"]) == ("undone", True, [])
    assert docs.contents() == before
    writes = len(docs.docs["writes"])
    assert docs.run("undo", exit_code=None)["changed"] is False
    assert len(docs.docs["writes"]) == writes


def test_undo_leaves_what_someone_changed_afterwards(docs: RenameTrial) -> None:
    docs.titles()
    docs.texts()
    state = docs.docs
    state["docs"]["design"]["title"] = "vans__HLD"
    docs.save_docs(state)
    docs.set_text("third", "Now only a bicycle here.")
    result = docs.run("undo", exit_code=1)
    assert result["output_state"] == "partly_undone"
    assert docs.title("design") == "vans__HLD"
    assert docs.text("third") == "Now only a bicycle here."
    assert "vans__HLD" in str(result["left"]) or "design" in str(result["left"])
    assert "third__AA" in str(result["left"])
    assert docs.text("rules") == "A rule on red_car and on\nred_car_manager."
    assert docs.title("drive_folder") == "red_car"


def test_undo_leaves_the_new_name_where_someone_else_typed_it(docs: RenameTrial) -> None:
    docs.texts("third")
    docs.set_text("third", "A blue_van came first.\nOnly blue_van here.\nThe blue_van is new.")
    docs.run("undo", exit_code=None)
    assert docs.text("third") == "A blue_van came first.\nOnly red_car here.\nThe blue_van is new."


def test_undo_leaves_other_suggestions(docs: RenameTrial) -> None:
    docs.texts("rules")
    state = docs.docs
    state["docs"]["rules"]["tabs"]["t.0"] += [" More.", {"id": "suggest.user", "old": "", "new": " And blue_van."}]
    docs.save_docs(state)
    docs.run("undo", exit_code=None)
    assert docs.text("rules") == "A rule on red_car and on\nred_car_manager. More.{> And blue_van.}"


@pytest.mark.parametrize(
    ("failure", "after_the_change"), [("conflict", False), ("error", False), ("error", True)], ids=["conflict", "error", "error_after_the_change"]
)
def test_undo_tries_again_what_it_could_not_take_back(docs: RenameTrial, failure: str, *, after_the_change: bool) -> None:
    before = docs.contents()
    docs.texts()
    docs.change_docs(fail_at=len(docs.docs["writes"]) + 2, fail_as=failure, fail_after_the_change=after_the_change)
    result = docs.run("undo", exit_code=1 if failure == "conflict" else None)
    assert result["output_state"] in (["partly_undone"] if failure == "conflict" else ["partly_undone", "error"])
    if failure == "conflict":
        assert result["left"]
        assert docs.contents() != before
    assert docs.run("undo")["output_state"] == "undone"
    assert docs.contents() == before


def test_undo_deletes_a_suggestion_whose_answer_was_lost(docs: RenameTrial) -> None:
    before = docs.contents()
    docs.change_docs(fail_at=1, fail_after_the_change=True)
    docs.texts("rules", exit_code=None)
    assert docs.contents() != before
    docs.run("undo")
    assert docs.contents() == before


@pytest.mark.parametrize("now", ["blue_van", "red_car"], ids=["accepted", "rejected"])
def test_undo_names_a_suggestion_that_somebody_settled_only_once(docs: RenameTrial, now: str) -> None:
    docs.texts("rules")
    docs.set_text("rules", f"A rule on {now} and on\nred_car_manager.")  # the first of the two suggestions; the other is rejected
    settled = docs.contents()
    result = docs.run("undo", exit_code=1)
    assert result["output_state"] == "partly_undone"
    assert "rules__AA" in str(result["left"])
    again = docs.run("undo")
    assert (again["output_state"], again["left"]) == ("undone", [])
    assert docs.contents() == settled


def test_undo_leaves_a_paragraph_until_a_suggestion_in_it_is_settled(docs: RenameTrial) -> None:
    before = docs.contents()["docs"]["third"]
    docs.set_text("third", "The red_car is a red_car here.")
    docs.texts("third")
    state = docs.docs
    state["docs"]["third"]["tabs"]["t.0"] = ["The blue_van is a ", {"id": "suggest.user", "old": "blue_van", "new": "bus"}, " here."]
    docs.save_docs(state)
    result = docs.run("undo", exit_code=1)
    assert result["output_state"] == "partly_undone"
    assert "third__AA" in str(result["left"])
    assert docs.text("third") == "The blue_van is a {blue_van>bus} here."
    docs.set_text("third", "The blue_van is a blue_van here.")  # the user rejects the suggestion
    assert docs.run("undo")["output_state"] == "undone"
    assert docs.text("third") == "The red_car is a red_car here."
    assert docs.contents()["docs"]["third"][0] == before[0]


def test_undo_takes_back_names_and_sentences_that_were_changed_apart(docs: RenameTrial) -> None:
    docs.add_doc("prose", "prose__AA", "Each Red_Car uses red_car.")
    docs.write_names([NAME], decisions=[{"find": "Each Red_Car uses", "new": "Each van uses", "why": "a sentence", "path": "prose__AA"}])
    docs.texts("prose", "--what", "sentences", exit_code=None)
    docs.texts("prose", "--what", "names", exit_code=None)
    assert docs.text("prose") == "Each van uses blue_van."
    docs.run("undo")
    assert docs.text("prose") == "Each Red_Car uses red_car."


@pytest.mark.parametrize("joined", [False, True], ids=["apart", "joined"])
def test_undo_keeps_a_suggestion_that_was_there_before(docs: RenameTrial, *, joined: bool) -> None:
    pending = {"id": "suggest.user", "old": "good", "new": "better"}
    docs.add_doc("shared", "shared__AA", ["A ", pending, " word on red_car."], suggest=True)
    docs.change_docs(joins="suggest.user" if joined else "")
    result = docs.texts("shared", exit_code=1 if joined else 0)
    assert ("shared__AA" in str(result["left"])) is joined
    docs.run("undo", exit_code=None)
    assert "{good>better}" in docs.text("shared")
    if not joined:
        assert docs.text("shared") == "A {good>better} word on red_car."


def test_another_drive_file_is_left_to_a_person(docs: RenameTrial) -> None:
    docs.add_doc("sheet", "red_car costs", "")
    state = docs.docs
    state["docs"]["sheet"]["mime_type"] = "application/vnd.google-apps.spreadsheet"
    docs.save_docs(state)
    result = docs.titles(exit_code=1)
    assert "red_car costs" in str(result["left"])
    assert docs.title("sheet") == "red_car costs"


@pytest.mark.parametrize(
    ("action", "options"),
    [
        ("apply_titles", ["--docs", "all", "--folder", FOLDER_ID]),
        ("apply_text", ["--docs", "all"]),
        ("apply_export_config", []),
        ("apply_machine", []),
        ("undo", []),
        ("apply_titles", ["--journal", "JOURNAL", "--docs", "all"]),
        ("apply_titles", ["--journal", "JOURNAL", "--folder", FOLDER_ID]),
        ("apply_text", ["--journal", "JOURNAL"]),
        ("undo", ["--journal", "JOURNAL", "--dry-run"]),
        ("apply_machine", ["--journal", "JOURNAL", "--dry-run"]),
        ("apply_repo", ["--dry-run"]),
        ("plan", []),
        ("check", []),
    ],
)
def test_wrong_usage_changes_nothing(docs: RenameTrial, action: str, options: list[str]) -> None:
    before = docs.contents()
    given = [str(docs.journal) if option == "JOURNAL" else option for option in options]
    trial_folders = ["--home", str(docs.home), "--repo", str(docs.repo)]
    done = docs.raw_command(action, str(docs.names_file), *given, *trial_folders, home=docs.real_home)
    assert (done.returncode, done.stdout) == (2, "")
    assert "usage" in done.stderr
    assert docs.contents() == before
    assert not docs.journal.exists()


@pytest.mark.parametrize(
    "names",
    [
        {"names": []},
        {"names": [NAME | {"old": ""}]},
        {"names": [NAME | {"new": ""}]},
        {"names": [NAME | {"kind": "color"}]},
        {"names": [NAME], "extra": 1},
        {"names": [NAME, NAME | {"new": "green_bus"}]},
    ],
    ids=["no_names", "empty_old", "empty_new", "unknown_kind", "unknown_field", "same_old_twice"],
)
def test_a_names_file_that_cannot_be_used(docs: RenameTrial, names: dict[str, object]) -> None:
    put(docs.names_file, names)
    result = docs.texts(exit_code=2)
    assert (result["output_state"], docs.written) == ("error", set())
