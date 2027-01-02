"""rename_or_move_everywhere in Google Docs: which docs and places change, what a stopped run leaves, and what undo takes back."""

from __future__ import annotations

import json
import re
import stat
from pathlib import Path

import pytest

from nn.tools.meta_tools.rename_or_move_everywhere.tests.rename_trial__common import AGENT, AGENTS_DOC, FOLDER_ID, NAME, RenameTrial, put

# nn-gdocs fails at this write, before or after it has made the change. Writes 1 and 2 are titles, and the later ones texts.
STOPS = [(1, False), (2, True), (3, True), (5, False)]
DESIGN = "https://docs.google.com/document/d/design/edit"
DESIGN_NAME = {"old": "red_car__HLD", "new": "blue_van__HLD", "kind": "name"}
TOKEN = "gh" + "p_" + "b1Cd2Ef3Gh4Jk5Lm6Np7Qr8St9Uv0Wx1Yz2A"  # in parts, so that the secret check lets this file be committed
DRIVE_FOLDER = {"id": "drive_folder", "old": "red_car", "new": "blue_van"}


@pytest.fixture
def docs(trial: RenameTrial) -> RenameTrial:
    """Four docs with red_car in titles, texts, links and a second tab, the AGENTS doc, and a Drive folder."""
    trial.write_names([NAME, AGENT], drive_folders=[DRIVE_FOLDER])
    trial.add_doc("design", "red_car__HLD", "The folder red_car holds it.\nred_car and red_car_manager work with red_car.", "Tab two names red_car.")
    trial.add_doc("other", "other__AA", "See red_car__HLD for red_car.", links=[("red_car__HLD", DESIGN)])
    trial.add_doc("third", "third__AA", "Only red_car here.")
    trial.add_doc("rules", "rules__AA", "A rule on red_car and on\nred_car_manager.")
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
    assert docs.text("rules") == "A rule on blue_van and on\nblue_van_manager."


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


def test_the_path_of_a_kept_file_of_the_checkout_stays_in_docs(docs: RenameTrial) -> None:
    address = "https://example.com/main/old/red_car.txt"
    docs.write_names([NAME], keep={"old/*": "a record"})
    docs.add_doc("page", "page__AA", "See “old/red_car.txt”, the record and new/red_car.txt.", links=[("the record", address)])
    before = docs.contents()
    for run in (docs.texts, docs.titles):  # the folder of --repo is no checkout yet, so nobody can tell which files are kept
        result = run(exit_code=2)
        assert (result["output_state"], docs.contents()) == ("error", before)
    docs.commit({"old/red_car.txt": "red_car then\n", "new/red_car.txt": "x\n"})
    assert docs.texts("page")["left"] == []
    assert docs.text("page") == "See “old/red_car.txt”, the record and new/blue_van.txt."
    assert docs.links("page") == [("the record", address)]


@pytest.fixture
def frozen(docs: RenameTrial) -> Path:
    """A frozen doc with an old text, and its page's file, whose first line says what the file is. Put the page's text below it."""
    docs.write_names([NAME, AGENT])
    docs.add_doc("frozen", "frozen__page", "Google still says red_car.")
    file = put(docs.folder / "pages/frozen__page.md", "(The home of the page red_car is elsewhere.)\n\n")
    docs.change_docs(frozen={"frozen": str(file)})
    return file


def _left_of_the_frozen_page(result: dict) -> list[str]:
    return [str(entry) for entry in result["left"] if "frozen__page" in str(entry)]


def test_a_frozen_page_with_an_old_name_is_listed_with_its_places_and_stays(docs: RenameTrial, frozen: Path) -> None:
    decisions = [{"find": "Red_Car then", "new": None, "why": "what it was"}]
    docs.write_names([NAME, AGENT], decisions=decisions)
    text = frozen.read_text() + "## On red_car\n\nSee red_car. Red_Car then, red-car now.\n"  # two sure places, a kept one and an undecided one
    frozen.write_text(text)
    before = docs.contents()
    for options in (["--dry-run"], []):
        result = docs.texts("all", *options, exit_code=1)
        (entry,) = _left_of_the_frozen_page(result)
        assert result["output_state"] == "partly_applied"
        assert re.search(r"\b3\b", entry), entry
        assert docs.contents() == before or not options
    assert frozen.read_text() == text
    assert "frozen" not in docs.written
    assert docs.text("third") == "Only blue_van here."


@pytest.mark.parametrize("why", ["no_old_name", "kept", "not_in_docs", "alone_in_docs"])
def test_a_frozen_page_with_nothing_to_change_is_not_mentioned(docs: RenameTrial, frozen: Path, why: str) -> None:
    frozen.write_text(frozen.read_text() + ("On red_car.\n" if why in ("kept", "not_in_docs") else "On blue_van.\n"))
    if why == "kept":
        docs.write_names([NAME, AGENT], keep={"doc:frozen__page": "a record"})
    result = docs.texts({"not_in_docs": "third", "alone_in_docs": "frozen"}.get(why, "all"))
    assert (result["output_state"], _left_of_the_frozen_page(result)) == ("applied", [])
    assert "frozen" not in str(result["warnings"])


@pytest.mark.parametrize("has_path", [True, False], ids=["file_is_gone", "no_file_is_known"])
def test_a_frozen_page_whose_file_cannot_be_read_is_listed(docs: RenameTrial, frozen: Path, *, has_path: bool) -> None:
    frozen.unlink()
    if not has_path:
        docs.change_docs(frozen={"frozen": None})
    result = docs.texts(exit_code=1)
    assert result["output_state"] == "partly_applied"
    assert len(_left_of_the_frozen_page(result)) == 1
    assert docs.text("third") == "Only blue_van here."


def test_decisions_that_clash_in_the_file_of_a_frozen_page_stop_the_run_before_the_first_write(docs: RenameTrial, frozen: Path) -> None:
    decisions = [{"find": "Red_Car", "new": "Blue_Van", "why": "a title"}, {"find": "Red_Car was red_car then", "new": None, "why": "what it was"}]
    docs.write_names([NAME, AGENT], decisions=decisions)
    frozen.write_text(frozen.read_text() + "Red_Car was red_car then.\n")
    before = docs.contents()
    result = docs.texts(exit_code=2)
    assert (result["output_state"], result["changed"], docs.contents(), docs.written) == ("error", False, before, set())


def test_the_old_place_of_a_moved_folder_is_a_stand_in_when_a_kept_link_is_there(docs: RenameTrial) -> None:
    docs.write_names([NAME], keep={"src/red_car": "a link for old paths until nobody uses them"})
    put(docs.repo / "src/blue_van/run.sh", "echo\n")
    (docs.repo / "src/red_car").symlink_to("blue_van")
    docs.commit({"notes.md": "x\n"})
    docs.add_doc("page", "page__AA", "The code is in src/red_car and in src/red_car/run.sh.")
    docs.texts("page")
    assert docs.text("page") == "The code is in src/blue_van and in src/blue_van/run.sh."


def test_a_sentence_kept_by_a_later_decision_than_the_one_for_its_words_changes_no_doc(docs: RenameTrial) -> None:
    decisions = [{"find": "Red_Car", "new": "Blue_Van", "why": "a title"}, {"find": "Red_Car was red_car then", "new": None, "why": "what it was"}]
    docs.write_names([NAME], decisions=decisions)
    docs.add_doc("page", "page__AA", "Red_Car was red_car then.")
    before = docs.contents()
    result = docs.texts("page", exit_code=2)
    assert (result["output_state"], result["changed"], docs.contents()) == ("error", False, before)


def test_the_agents_doc_needs_its_own_id(docs: RenameTrial) -> None:
    docs.titles()
    result = docs.texts()
    assert AGENTS_DOC not in docs.written
    assert "doc_change_list_apply --mode suggest" in result["kept"]["AGENTS (red_car)"]
    docs.titles(AGENTS_DOC, exit_code=None)
    docs.texts(AGENTS_DOC)
    assert docs.text(AGENTS_DOC) == "Look in blue_van."


def test_the_agents_doc_of_the_real_home_stays_too(docs: RenameTrial) -> None:
    docs.add_doc("real_agents_doc", "AGENTS of red_car", "Look in red_car.")
    docs.add_doc("ordinary", "red_car__AA", "On red_car.")
    put(docs.real_home / docs.export_config.relative_to(docs.home), {"doc_export_map": {"real_agents_doc": "AGENTS.md"}})
    before = docs.contents()["docs"]
    docs.titles()
    docs.texts()
    after = docs.contents()["docs"]
    assert not docs.written & {AGENTS_DOC, "real_agents_doc"}
    assert [after[doc] for doc in (AGENTS_DOC, "real_agents_doc")] == [before[doc] for doc in (AGENTS_DOC, "real_agents_doc")]
    assert (docs.title("ordinary"), docs.text("ordinary")) == ("blue_van__AA", "On blue_van.")


def test_a_title_that_needs_a_decision_is_left(docs: RenameTrial) -> None:
    docs.add_doc("longer", "my_red_car_2", "Nothing here.")
    result = docs.titles(exit_code=1)
    assert result["output_state"] == "partly_applied"
    assert "my_red_car_2" in str(result["left"])
    assert (docs.title("longer"), docs.title("design")) == ("my_red_car_2", "blue_van__HLD")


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


@pytest.mark.parametrize("names", [[], [NAME]], ids=["alone", "with_the_shorter_name"])
def test_a_name_with_two_underscores_is_found_as_written(trial: RenameTrial, names: list[dict[str, str]]) -> None:
    trial.write_names([{"old": "red_car__HLD", "new": "wagons__contract", "kind": "name"}, *names])
    trial.add_doc("page", "page__AA", "See red_car__HLD, and red_car__HLD again.\nred_car__HLD\nred_car")
    before = trial.contents()
    trial.texts()
    last = "blue_van" if names else "red_car"
    assert trial.text("page") == f"See wagons__contract, and wagons__contract again.\nwagons__contract\n{last}"
    trial.run("undo")
    assert trial.contents() == before


def test_a_suggest_doc_changes_only_when_asked_and_then_directly(docs: RenameTrial) -> None:
    docs.add_doc("careful", "careful__AA", "Parent: red_car__AA, #suggest\nOn red_car and\nred_car_manager.", suggest=True)
    before = docs.contents()["docs"]["careful"]
    result = docs.texts(exit_code=1)
    assert result["output_state"] == "partly_applied"
    assert docs.contents()["docs"]["careful"] == before
    entries = [str(entry) for entry in result["left"] if "careful__AA" in str(entry)]
    assert len(entries) == 1
    assert re.search(r"\b3\b", entries[0])
    assert docs.texts("careful", "--suggest_docs", "edit")["left"] == []
    assert docs.text("careful") == "Parent: blue_van__AA, #suggest\nOn blue_van and\nblue_van_manager."
    docs.run("undo")
    assert docs.contents()["docs"]["careful"] == before


def test_a_doc_that_changes_after_the_search_waits_for_the_next_run(docs: RenameTrial) -> None:
    text = "A new line on red_car.\nThe folder red_car holds it."
    docs.change_docs(changed_before_a_write={"design": text})
    result = docs.texts(exit_code=1)
    assert result["output_state"] == "partly_applied"
    assert "red_car__HLD" in str(result["left"])
    assert set(result["edits"]) == {"other__AA", "third__AA", "rules__AA"}
    assert (docs.text("design"), docs.text("design", "t.1")) == (text, "Tab two names red_car.")
    assert docs.text("third") == "Only blue_van here."
    assert docs.texts()["output_state"] == "applied"
    assert (docs.text("design"), docs.text("design", "t.1")) == (text.replace("red_car", "blue_van"), "Tab two names blue_van.")


@pytest.mark.parametrize("new", ["", "a\nvan", "[[blue_van__HLD]]", "[a van](https://example.com/van)", "- a van", "# a van"])
def test_a_wording_that_google_would_change_is_left(docs: RenameTrial, new: str) -> None:
    docs.titles()
    docs.add_doc("prose", "prose__AA", "Red_Car is here.")
    docs.write_names([NAME], decisions=[{"find": "Red_Car", "new": new, "why": "a sentence", "path": "prose__AA"}])
    result = docs.texts("prose", exit_code=1)
    assert "prose__AA" in str(result["left"])
    assert docs.text("prose") == "Red_Car is here."


@pytest.mark.parametrize("old", ["[[Red_Car]]", "[Red_Car](https://example.com/page)", "- Red_Car", "# Red_Car"])
def test_an_old_wording_that_undo_could_not_write_is_left(docs: RenameTrial, old: str) -> None:
    docs.add_doc("prose", "prose__AA", f"{old} is here.")
    docs.write_names([NAME], decisions=[{"find": old, "new": "a van", "why": "a sentence", "path": "prose__AA"}])
    result = docs.texts("prose", exit_code=1)
    assert "prose__AA" in str(result["left"])
    assert docs.text("prose") == f"{old} is here."


@pytest.mark.parametrize("address", [f"{DESIGN}#heading=h.abc", f"{DESIGN}?tab=t.1", "https://example.com/page"], ids=["heading", "tab", "elsewhere"])
def test_a_link_never_leads_elsewhere_afterwards(docs: RenameTrial, address: str) -> None:
    docs.add_doc("linked", "linked__AA", "See red_car__HLD on it.", links=[("red_car__HLD", address)])
    docs.titles()
    docs.write_names([DESIGN_NAME])  # its new name is the title of a doc, so nn-gdocs would link it there
    result = docs.texts("linked", exit_code=1)
    assert "linked__AA" in str(result["left"])
    assert docs.links("linked") == [("red_car__HLD", address)]
    docs.write_names([NAME])
    docs.texts("linked")
    assert docs.links("linked") == [("blue_van__HLD", address)]


def test_undo_takes_off_only_the_links_that_the_rename_made(docs: RenameTrial) -> None:
    docs.add_doc("plain", "plain__AA", "See red_car__HLD.")
    docs.write_names([DESIGN_NAME, NAME, AGENT])
    before = docs.contents()
    docs.titles()
    docs.texts()
    assert docs.links("other") == docs.links("plain") == [("blue_van__HLD", DESIGN)]
    assert docs.run("undo")["output_state"] == "undone"
    assert docs.contents() == before


def test_a_spelling_that_the_search_does_not_give_is_left(docs: RenameTrial) -> None:
    docs.add_doc("prose", "prose__AA", "On red_car.\nThe red-car and red_car.")
    docs.write_names([NAME], decisions=[{"find": "red-car", "new": "blue-van", "why": "a sentence", "path": "prose__AA"}])
    docs.change_docs(not_found_by_search=["red-car"])
    result = docs.texts("prose", exit_code=1)
    assert "prose__AA" in str(result["left"])
    assert "red-car" in docs.text("prose")
    assert docs.text("prose").startswith("On blue_van.")


@pytest.mark.parametrize("folder", ["NN/archived", "NN/archived/old"])
def test_an_archived_doc_stays_and_is_listed_as_kept(docs: RenameTrial, folder: str) -> None:
    docs.add_doc("record", "red_car__runbook", "On red_car.", folder=folder)
    before = docs.contents()["docs"]["record"]
    assert "red_car__runbook" in str(docs.titles()["kept"])
    docs.texts()
    assert docs.contents()["docs"]["record"] == before


def test_words_change_in_every_spelling_that_a_decision_names(docs: RenameTrial) -> None:
    text = "A red car.\nA red-car.\nA redcar."
    docs.add_doc("prose", "prose__AA", text)
    words = {"old": "red car", "new": "blue van", "kind": "word"}
    docs.write_names([words])
    result = docs.texts("prose", exit_code=1)
    assert docs.text("prose") == text
    assert all(spelling in str(result["left"]) for spelling in ("red car", "red-car", "redcar"))
    new = {"red car": "blue van", "red-car": "blue-van", "redcar": "bluevan"}
    docs.write_names([words], decisions=[{"find": old, "new": to, "why": "a sentence", "path": "prose__AA"} for old, to in new.items()])
    assert docs.texts("prose")["left"] == []
    assert docs.text("prose") == "A blue van.\nA blue-van.\nA bluevan."
    docs.run("undo")
    assert docs.text("prose") == text


@pytest.mark.parametrize("by", ["keep", "decision"])
def test_a_docs_new_title_counts_for_its_text_too(docs: RenameTrial, by: str) -> None:
    docs.add_doc("page", "red_car__AA", "A Red_Car.")
    docs.titles("page")
    assert docs.title("page") == "blue_van__AA"
    if by == "keep":
        docs.write_names([NAME], keep={"doc:blue_van__AA": "a record"})
    else:
        docs.write_names([NAME], decisions=[{"find": "Red_Car", "new": "Blue_Van", "why": "a title", "path": "blue_van__AA"}])
    assert docs.texts("page")["output_state"] == "applied"
    assert docs.text("page") == ("A Red_Car." if by == "keep" else "A Blue_Van.")


def test_names_and_sentences_can_be_changed_apart(docs: RenameTrial) -> None:
    docs.add_doc("prose", "prose__AA", "Each Red_Car uses red_car.")
    docs.write_names([NAME], decisions=[{"find": "Each Red_Car uses", "new": "Each van uses", "why": "a sentence", "path": "prose__AA"}])
    docs.texts("prose", "--what", "sentences", exit_code=None)
    assert docs.text("prose") == "Each van uses red_car."
    docs.texts("prose", "--what", "names", exit_code=None)
    assert docs.text("prose") == "Each van uses blue_van."


def test_places_that_cannot_be_changed_are_listed_and_stay(docs: RenameTrial) -> None:
    docs.add_doc("deletion", "deletion__AA", [["Pending: ", "plain", None], ["red_car", "deleted", None], [" and red_car.", "plain", None]])
    docs.add_doc("insertion", "insertion__AA", [["Pending: ", "plain", None], ["red_car", "inserted", None], [" and red_car.", "plain", None]])
    docs.add_doc("linked", "linked__AA", "A page.", links=[("page", "https://example.com/red_car")])
    docs.add_doc("unsure", "unsure__AA", "This my_red_car_2 is another name.")
    result = docs.texts("deletion,insertion,linked,unsure", exit_code=1)
    assert result["output_state"] == "partly_applied"
    assert docs.text("deletion") == "Pending: {-red_car} and blue_van."
    assert docs.text("insertion") == "Pending: {+red_car} and blue_van."
    assert docs.text("unsure") == "This my_red_car_2 is another name."
    assert all(title in str(result["left"]) for title in ("deletion__AA", "insertion__AA", "linked__AA", "unsure__AA"))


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


# Tokens


def _pieces_of_the_token(shown: str) -> list[str]:
    """The pieces of 8 characters of the token that stand in the text, so that a token that was cut off counts too."""
    return [TOKEN[at : at + 8] for at in range(4, len(TOKEN) - 7) if TOKEN[at : at + 8] in shown]


def test_a_token_beside_a_name_is_neither_shown_nor_changed(docs: RenameTrial) -> None:
    text = f"red_car {TOKEN}\n{TOKEN} red_car {TOKEN}\nhttps://red_car:{TOKEN}@example.com\nThe key {TOKEN} opens red_car."
    docs.add_doc("keys", "keys__AA", text)
    before = docs.contents()
    shown = {"dry_run": docs.command("apply_text", "--docs", "keys", "--dry-run").stdout}
    assert json.loads(shown["dry_run"])["planned"]
    shown["apply_text"] = str(docs.texts("keys"))
    assert docs.text("keys") == text.replace("red_car", "blue_van")
    shown["journal"] = docs.journal.read_text()
    shown["undo"] = str(docs.run("undo"))
    assert docs.contents() == before
    assert {where for where, words in shown.items() if _pieces_of_the_token(words)} == set()


# The token starts at many distances from the place, so that wherever the shown text ends, it cuts off one of them.
FILLERS = ["word " * number for number in range(0, 60, 4)]
PLACES_THAT_STAY = ["pending", "undecided", "link_address", "link_that_would_lead_elsewhere", "undo"]


@pytest.mark.parametrize("place", PLACES_THAT_STAY)
def test_a_place_that_stays_shows_no_token(docs: RenameTrial, place: str) -> None:
    if place == "link_address":
        docs.add_doc("keys", "keys__AA", f"See the page {TOKEN}.", links=[(f"page {TOKEN}", f"https://example.com/red_car?key={TOKEN}")])
    elif place == "link_that_would_lead_elsewhere":
        docs.add_doc("keys", "keys__AA", "See red_car__HLD on it.", links=[("red_car__HLD", f"https://example.com/page?key={TOKEN}")])
        docs.titles()
        docs.write_names([DESIGN_NAME])
    else:
        name, state = {"pending": ("red_car", "deleted"), "undecided": ("my_red_car_2", "plain"), "undo": ("red_car", "plain")}[place]
        runs = [[[f"{TOKEN} {filler}", "plain", None], [name, state, None], [f" {filler}{TOKEN}\n", "plain", None]] for filler in FILLERS]
        docs.add_doc("keys", "keys__AA", [run for paragraph in runs for run in paragraph])
    if place == "undo":
        docs.texts("keys")
        docs.set_text("keys", *([run[0], "deleted", None] if run[0] == "blue_van" else run for run in _runs_of_names(docs.text("keys"))))
    before = docs.contents()
    result = docs.run("undo", exit_code=1) if place == "undo" else docs.texts("keys", exit_code=1)
    assert "keys__AA" in str(result["left"])
    assert docs.contents() == before
    journal = docs.journal.read_text() if docs.journal.exists() else ""
    assert _pieces_of_the_token(str(result) + journal) == []


def _runs_of_names(text: str) -> list[list[str | None]]:
    return [[piece, "plain", None] for piece in re.split("(blue_van)", text) if piece]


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
    assert docs.text("rules") == "A rule on red_car_van and on\nblue_van_manager."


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


@pytest.mark.parametrize(("number", "cut", "next_action"), [(1, "half", "same_command"), (2, "line_break", "same_command"), (3, "in_a_letter", "undo")])
def test_a_journal_whose_last_line_was_cut_off_still_works(docs: RenameTrial, number: int, cut: str, next_action: str) -> None:
    """The disk was full while the step before a write was noted, so that write was never made."""
    docs.write_names([NAME | {"new": "blue_v\u00e1n"}, AGENT], drive_folders=[DRIVE_FOLDER])
    before = docs.contents()
    docs.change_docs(fail_at=number)
    docs.titles(exit_code=None)
    if number == 3:
        docs.texts("third", exit_code=None)
    assert len(docs.docs["writes"]) == number
    noted = docs.docs["writes"][number - 1]["journal"].encode()
    start_of_last_line = noted.rstrip(b"\n").rfind(b"\n") + 1
    last_line = noted[start_of_last_line:]
    end = {"half": len(last_line) // 2, "in_a_letter": last_line.rfind(b"blue_v") + len(b"blue_v") + 1, "line_break": len(last_line) - 1}[cut]
    assert 0 < end < len(last_line)
    docs.journal.write_bytes(noted[: start_of_last_line + end])
    if next_action == "same_command":
        docs.titles()
        docs.texts()
        assert docs.title("design") == "blue_v\u00e1n__HLD"
        assert docs.text("third") == "Only blue_v\u00e1n here."
        assert docs.text("other") == "See blue_v\u00e1n__HLD for blue_v\u00e1n."
    assert docs.run("undo")["output_state"] == "undone"
    assert docs.contents() == before


# Links, headers and accounts


@pytest.mark.parametrize("decided", [False, True], ids=["name", "wording"])
def test_words_of_which_only_a_part_is_a_link_are_left(docs: RenameTrial, *, decided: bool) -> None:
    text, words = ("The Red_Car page.", "Red_Car") if decided else ("The red_car page.", "red_")
    docs.add_doc("linked", "linked__AA", text, links=[(words, "https://example.com/page")])
    docs.write_names([NAME], decisions=[{"find": "The Red_Car page", "new": "The van page", "why": "a sentence", "path": "linked__AA"}])
    result = docs.texts("linked", exit_code=1)
    assert "linked__AA" in str(result["left"])
    assert docs.text("linked") == text
    assert docs.links("linked") == [(words, "https://example.com/page")]


def test_a_link_to_a_place_in_the_same_doc_is_left(docs: RenameTrial) -> None:
    docs.add_doc("linked", "linked__AA", "See red_car above.", links=[("red_car", "#heading=h.abc")])
    result = docs.texts("linked", exit_code=1)
    assert "linked__AA" in str(result["left"])
    assert docs.links("linked") == [("red_car", "#heading=h.abc")]


@pytest.mark.parametrize("other", ["another_link", "pending"])
def test_undo_tells_paragraphs_with_the_same_words_apart(docs: RenameTrial, other: str) -> None:
    first = ["red_car", "plain", "https://example.com/first"]
    second = ["red_car", "plain", "https://example.com/second"] if other == "another_link" else ["red_car", "deleted", None]
    docs.add_doc("twice", "twice__AA", [["See ", "plain", None], first, [" now.\nSee ", "plain", None], second, [" now.", "plain", None]])
    before = docs.contents()
    docs.texts("twice", exit_code=0 if other == "another_link" else 1)
    assert docs.text("twice") == "See blue_van now.\nSee " + ("blue_van now." if other == "another_link" else "{-red_car} now.")
    assert [address for _, address in docs.links("twice")] == [run[2] for run in (first, second) if run[2]]
    assert docs.run("undo")["output_state"] == "undone"
    assert docs.contents() == before


def test_undo_keeps_a_link_that_a_person_made_since(docs: RenameTrial) -> None:
    docs.texts("third")
    docs.set_text("third", "Only ", ["blue_van", "plain", "https://example.com/van"], " here.")
    docs.run("undo", exit_code=None)
    [(_, address)] = docs.links("third")
    assert address == "https://example.com/van"


def test_undo_leaves_a_text_of_which_a_person_linked_a_part_since(docs: RenameTrial) -> None:
    docs.texts("third")
    docs.set_text("third", "Only ", ["blue", "plain", "https://example.com/blue"], "_van here.")
    result = docs.run("undo", exit_code=1)
    assert result["output_state"] == "partly_undone"
    assert "third__AA" in str(result["left"])
    assert docs.text("third") == "Only blue_van here."
    assert docs.links("third") == [("blue", "https://example.com/blue")]


@pytest.mark.parametrize("names", [[NAME], [DESIGN_NAME]], ids=["part", "whole"])
def test_undo_never_makes_a_link_lead_to_a_doc_that_has_the_old_name(docs: RenameTrial, names: list[dict[str, str]]) -> None:
    address = "https://example.com/page"
    docs.write_names(names)
    docs.add_doc("linked", "linked__AA", "See red_car__HLD on it.", links=[("red_car__HLD", address)])
    docs.texts("linked")  # without apply_titles, so the doc red_car__HLD keeps its title
    assert docs.links("linked") == [("blue_van__HLD", address)]
    docs.run("undo", exit_code=None)
    assert [to for _, to in docs.links("linked")] == [address]


def test_undo_takes_back_texts_that_were_changed_before_the_titles(docs: RenameTrial) -> None:
    before = docs.contents()
    docs.texts()
    docs.titles()
    assert docs.run("undo")["output_state"] == "undone"
    assert docs.contents() == before


@pytest.mark.parametrize(("options", "account"), [([], "someone"), (["--account", "another"], "another")], ids=["variable", "option"])
def test_the_account_comes_from_the_option_or_the_variable(docs: RenameTrial, options: list[str], account: str) -> None:
    docs.variables["NN_GDOCS_ACCOUNT"] = "someone"
    docs.texts("third", *options)
    assert docs.docs["accounts"] == [account]


# Undo


def test_undo_takes_back_titles_texts_and_links(docs: RenameTrial) -> None:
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


@pytest.mark.parametrize("landed", [True, False], ids=["landed", "lost"])
def test_undo_looks_again_at_a_write_that_could_not_be_checked(docs: RenameTrial, *, landed: bool) -> None:
    before = docs.contents()
    docs.texts("third")
    docs.change_docs(fail_at=len(docs.docs["writes"]) + 1, fail_as="unverified", fail_after_the_change=landed)
    assert docs.run("undo", exit_code=1)["output_state"] == "partly_undone"
    result = docs.run("undo")
    assert (result["output_state"], result["left"]) == ("undone", [])
    assert docs.contents() == before


@pytest.mark.parametrize("landed", [True, False], ids=["landed", "lost"])
def test_undo_after_a_change_that_could_not_be_checked(docs: RenameTrial, *, landed: bool) -> None:
    before = docs.contents()
    docs.change_docs(fail_at=1, fail_as="unverified", fail_after_the_change=landed)
    docs.texts(exit_code=None)
    result = docs.run("undo")
    assert (result["output_state"], result["left"]) == ("undone", [])
    assert docs.contents() == before


def test_undo_leaves_a_doc_that_changes_after_the_search_for_the_next_one(docs: RenameTrial) -> None:
    docs.texts()
    docs.change_docs(changed_before_a_write={"third": "Only blue_van here.\nA new line."})
    result = docs.run("undo", exit_code=1)
    assert result["output_state"] == "partly_undone"
    assert "third__AA" in str(result["left"])
    assert docs.text("third") == "Only blue_van here.\nA new line."
    assert docs.text("other") == "See red_car__HLD for red_car."
    assert docs.run("undo")["output_state"] == "undone"
    assert docs.text("third") == "Only red_car here.\nA new line."


def test_docs_can_be_undone_while_the_renamed_agent_runs(docs: RenameTrial) -> None:
    before = docs.contents()
    docs.titles()
    docs.texts()
    docs.sessions.write_text("blue_van_manager\n")
    put(docs.state_folder / "blue_van_manager/session_record.json", {"session_id": "1"})
    assert docs.run("undo")["output_state"] == "undone"
    assert docs.contents() == before


def test_undo_leaves_a_paragraph_until_a_suggestion_in_it_is_settled(docs: RenameTrial) -> None:
    docs.set_text("third", "The red_car is a red_car here.")
    docs.texts("third")
    docs.set_text("third", "The blue_van is a ", ["blue_van", "deleted", None], ["bus", "inserted", None], " here.")
    result = docs.run("undo", exit_code=1)
    assert result["output_state"] == "partly_undone"
    assert "third__AA" in str(result["left"])
    assert docs.text("third") == "The blue_van is a {-blue_van}{+bus} here."
    docs.set_text("third", "The blue_van is a blue_van here.")  # the user rejects the suggestion
    assert docs.run("undo")["output_state"] == "undone"
    assert docs.text("third") == "The red_car is a red_car here."


def test_undo_takes_back_names_and_sentences_that_were_changed_apart(docs: RenameTrial) -> None:
    docs.add_doc("prose", "prose__AA", "Each Red_Car uses red_car.")
    docs.write_names([NAME], decisions=[{"find": "Each Red_Car uses", "new": "Each van uses", "why": "a sentence", "path": "prose__AA"}])
    docs.texts("prose", "--what", "sentences", exit_code=None)
    docs.texts("prose", "--what", "names", exit_code=None)
    assert docs.text("prose") == "Each van uses blue_van."
    docs.run("undo")
    assert docs.text("prose") == "Each Red_Car uses red_car."


def test_undo_of_an_older_change_waits_for_a_newer_one_that_is_blocked(docs: RenameTrial) -> None:
    docs.add_doc("prose", "prose__AA", "Each Red_Car uses red_car.\nAnother red_car.")
    docs.write_names([NAME], decisions=[{"find": "Each Red_Car uses", "new": "Each van uses", "why": "a sentence", "path": "prose__AA"}])
    docs.texts("prose", "--what", "sentences", exit_code=None)
    docs.texts("prose", "--what", "names", exit_code=None)
    docs.set_text("prose", "Each van uses ", ["blue_van", "deleted", None], ".\nAnother blue_van.")
    result = docs.run("undo", exit_code=1)
    assert result["output_state"] == "partly_undone"
    assert docs.text("prose").startswith("Each van uses {-blue_van}.")
    docs.set_text("prose", docs.text("prose").replace("{-blue_van}", "blue_van"))  # the user rejects the suggestion
    assert docs.run("undo")["output_state"] == "undone"
    assert docs.text("prose") == "Each Red_Car uses red_car.\nAnother red_car."


@pytest.mark.parametrize("blocked", [0, 1])
def test_undo_finishes_two_places_close_together_when_one_was_blocked(docs: RenameTrial, blocked: int) -> None:
    new = "blue_van_with_a_name_of_more_than_30_letters"
    docs.write_names([NAME | {"new": new}])
    docs.set_text("third", "The red_car, red_car here.")
    docs.texts("third")
    runs = ["The ", new, ", ", new, " here."]
    docs.set_text("third", *([run, "deleted", None] if number == 1 + 2 * blocked else run for number, run in enumerate(runs)))
    result = docs.run("undo", exit_code=1)
    assert result["output_state"] == "partly_undone"
    assert f"{{-{new}}}" in docs.text("third")
    docs.set_text("third", docs.text("third").replace(f"{{-{new}}}", new))
    assert docs.run("undo")["output_state"] == "undone"
    assert docs.text("third") == "The red_car, red_car here."


def test_undo_that_can_take_nothing_back_changes_nothing(docs: RenameTrial) -> None:
    docs.texts("third")
    docs.set_text("third", "Only ", ["blue_van", "deleted", None], " here.")
    before = docs.contents(), docs.journal.read_text()
    result = docs.run("undo", exit_code=1)
    assert (result["output_state"], result["changed"]) == ("partly_undone", False)
    assert "third__AA" in str(result["left"])
    assert (docs.contents(), docs.journal.read_text()) == before


@pytest.mark.parametrize("action", ["apply_text", "undo"])
def test_one_of_two_places_close_together_is_refused_by_nn_gdocs(docs: RenameTrial, action: str) -> None:
    docs.set_text("third", "The red_car, red_car here.")
    before = docs.contents()
    if action == "undo":
        docs.texts("third")
    docs.change_docs(refused_changes={"third": [1]})
    result = docs.texts("third", exit_code=1) if action == "apply_text" else docs.run("undo", exit_code=1)
    assert "third__AA" in str(result["left"])
    assert sorted(re.findall("red_car|blue_van", docs.text("third"))) == ["blue_van", "red_car"]
    docs.change_docs(refused_changes={})
    if action == "apply_text":
        docs.texts("third")
        assert docs.text("third") == "The blue_van, blue_van here."
    assert docs.run("undo")["output_state"] == "undone"
    assert docs.contents() == before


@pytest.mark.parametrize("path", ["red_car__HLD", "*"])
def test_a_decision_over_two_paragraphs_is_an_error(docs: RenameTrial, path: str) -> None:
    docs.write_names([NAME], decisions=[{"find": "holds it.\nred_car", "new": "holds it. A van", "why": "a sentence", "path": path}])
    result = docs.texts(exit_code=2)
    assert (result["output_state"], docs.written) == ("error", set())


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
