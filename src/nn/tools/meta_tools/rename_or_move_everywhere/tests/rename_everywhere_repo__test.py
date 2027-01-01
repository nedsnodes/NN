"""rename_or_move_everywhere in the checkout: what counts as an old name, moves, refusals, plan and check."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from nn.tools.meta_tools.rename_or_move_everywhere.tests.rename_trial__common import NAME, Json, RenameTrial, git, put, snapshot

MANIFEST = "src/nn/pinfo/docs_system/docs_export/docs_export_manifest.json"
PLAIN_TEXT_MASTER = ".agents/skills/merge/SKILL.md"
MANAGER = {"old": "red_car_manager", "new": "chief", "kind": "name"}


def _files(trial: RenameTrial) -> dict[str, str]:
    """Every file of the checkout, with its text."""
    return {str(p.relative_to(trial.repo)): p.read_text() for p in trial.repo.rglob("*") if p.is_file() and ".git" not in p.relative_to(trial.repo).parts}


def _changed_text(trial: RenameTrial, text: str) -> str:
    """The text after apply_repo. A place that needs a decision stays, and is listed under left."""
    trial.commit({"notes.txt": text, MANIFEST: '{"files": {}}'})
    result = trial.run("apply_repo", exit_code=None)
    left = result["output_state"] == "partly_applied"
    assert (left, bool(result["left"])) in ((True, True), (False, False))
    return _files(trial)["notes.txt"] + (" (left)" if left else "")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("red_car and red_car_manager", "blue_van and chief"),
        ("red_car__HLD, src/red_car/x.py and `red_car`.", "blue_van__HLD, src/blue_van/x.py and `blue_van`."),
        ("Red_Car RED_CAR red-car RedCar redcar", "Red_Car RED_CAR red-car RedCar redcar (left)"),
        ("my_red_car red_cars red_car_2", "my_red_car red_cars red_car_2 (left)"),
        ("a red car", "a red car"),
        ('TEXT = "Folders:\\nred_car"', 'TEXT = "Folders:\\nblue_van"'),
    ],
    ids=["longest_wins", "exact_name", "other_spellings", "in_longer_names", "words", "after_an_escape"],
)
def test_only_the_exact_name_changes_without_a_decision(trial: RenameTrial, text: str, expected: str) -> None:
    trial.write_names([NAME, MANAGER])
    assert _changed_text(trial, text) == expected


@pytest.mark.parametrize("by_decision", [False, True], ids=["name", "decision"])
def test_new_text_that_holds_the_old_name_is_not_changed_again(trial: RenameTrial, *, by_decision: bool) -> None:
    if by_decision:
        decision = {"find": "A Red_Car", "new": "A Red_Car van", "why": "a sentence", "path": "src/red_car/notes.txt"}
        trial.write_names([NAME], decisions=[decision])
        text, new_file, expected = "A Red_Car.\n", "src/blue_van/notes.txt", "A Red_Car van.\n"
    else:
        trial.write_names([NAME | {"new": "red_car__common"}])
        text, new_file, expected = "In src/red_car, red_car.\n", "src/red_car__common/notes.txt", "In src/red_car__common, red_car__common.\n"
    trial.commit({"src/red_car/notes.txt": text, MANIFEST: '{"files": {}}\n'})
    trial.run("apply_repo")
    after = {new_file: expected, MANIFEST: '{"files": {}}\n'}
    assert _files(trial) == after
    assert trial.run("apply_repo")["changed"] is False
    assert _files(trial) == after
    git(trial.repo, "add", "--all")
    assert _plan(trial, "check", exit_code=0)[0]["output_state"] == "nothing_left"


@pytest.mark.parametrize(("old", "new"), [("red-car", "red_car"), ("RedCar", "Redcar"), ("red-car", "red_car_tool")])
def test_a_new_name_that_is_another_spelling_of_the_old_one_is_no_old_name(trial: RenameTrial, old: str, new: str) -> None:
    trial.write_names([{"old": old, "new": new, "kind": "name"}])
    trial.commit({f"src/{old}/{old}.txt": f"In src/{old}, {old}.\n", MANIFEST: '{"files": {}}'})
    trial.run("apply_repo")
    after = _files(trial)
    assert after[f"src/{new}/{new}.txt"] == f"In src/{new}, {new}.\n"
    assert trial.run("apply_repo")["changed"] is False
    assert _files(trial) == after
    git(trial.repo, "add", "--all")
    assert _plan(trial, "check", exit_code=0)[0]["output_state"] == "nothing_left"


@pytest.mark.parametrize(
    ("name", "text", "expected"),
    [
        ("notes.txt", "red__car RED_CAR_FILE RedCar\n", "red_car RED_CAR_FILE RedCar\n"),
        ("page.md", "red\\_\\_car RED\\_CAR\\_FILE\n", "red\\_car RED\\_CAR\\_FILE\n"),
    ],
    ids=["plain", "escaped"],
)
def test_a_spelling_that_would_stay_the_same_needs_no_decision(trial: RenameTrial, name: str, text: str, expected: str) -> None:
    trial.write_names([{"old": "red__car", "new": "red_car", "kind": "name"}])
    trial.commit({name: text, MANIFEST: '{"files": {}}'})
    assert _plan(trial, "plan", exit_code=0)[1]["undecided"] == []
    result = trial.run("apply_repo")
    assert (result["output_state"], result["left"]) == ("applied", [])
    assert _files(trial)[name] == expected
    assert _plan(trial, "check", exit_code=0)[0]["output_state"] == "nothing_left"


@pytest.mark.parametrize(
    ("old", "new", "kind", "text"),
    [
        ("red car", "red_car", "word", "a red-car"),
        ("red car", "red_car", "word", "Red Car"),
        ("NN-car", "NN_car", "name", "nn-car"),
        ("red__car", "red_car", "name", "RED__CAR"),
    ],
    ids=["hyphen_for_a_space", "space_and_capitals", "hyphen_and_small_letters", "double_underscore_and_capitals"],
)
def test_a_spelling_with_a_joint_that_the_rename_takes_out_needs_a_decision(trial: RenameTrial, old: str, new: str, kind: str, text: str) -> None:
    trial.write_names([{"old": old, "new": new, "kind": kind}])
    trial.commit({"notes.txt": f"{text}\n", MANIFEST: '{"files": {}}'})
    result, plan = _plan(trial, "plan", exit_code=1)
    assert result["output_state"] == "needs_decisions"
    assert [place["path"] for place in plan["undecided"]] == ["notes.txt"]
    assert _plan(trial, "check", exit_code=1)[0]["output_state"] == "names_left"


def test_the_exact_old_name_in_a_longer_one_needs_a_decision_when_only_joints_change(trial: RenameTrial) -> None:
    trial.write_names([{"old": "red-car", "new": "red_car", "kind": "name"}])
    trial.commit({"notes.txt": "my-red-car-2\n", MANIFEST: '{"files": {}}'})
    result, plan = _plan(trial, "plan", exit_code=1)
    assert result["output_state"] == "needs_decisions"
    assert [(place["path"], place["unsure"]) for place in plan["undecided"]] == [("notes.txt", "in_longer_name")]


def test_a_new_name_that_extends_the_old_one_stands_beside_a_longer_name(trial: RenameTrial) -> None:
    trial.write_names([NAME | {"new": "red_car_tool"}, GREEN_BUS | {"old": "red_car_toolbox"}])
    expected = "red_car_tool and yellow_tram"
    assert _changed_text(trial, "red_car and red_car_toolbox") == expected
    assert trial.run("apply_repo")["changed"] is False
    assert _files(trial)["notes.txt"] == expected
    assert _plan(trial, "check", exit_code=0)[0]["output_state"] == "nothing_left"


def test_an_escaped_name_in_markdown_is_changed_once(trial: RenameTrial) -> None:
    trial.write_names([NAME | {"new": "red_car__common"}])
    trial.commit({"notes.md": "See red\\_car.\n", MANIFEST: '{"files": {}}'})
    trial.run("apply_repo")
    after = _files(trial)
    assert after["notes.md"].replace("\\", "") == "See red_car__common.\n"
    assert trial.run("apply_repo")["changed"] is False
    assert _files(trial) == after
    assert _plan(trial, "check", exit_code=0)[0]["output_state"] == "nothing_left"


GREEN_BUS = {"old": "green_bus", "new": "yellow_tram", "kind": "name"}

# Names files that can't be used, each with a word that the reason must have, and the action that is tried.
WRONG_NAMES: dict[str, tuple[str, Json, str]] = {
    "swap": ("plan", {"names": [NAME, {"old": "blue_van", "new": "red_car", "kind": "name"}]}, "blue_van"),
    "keep_without_a_reason": ("check", {"names": [NAME], "keep": {"old/*": ""}}, "old/*"),
    "new_name_holds_another_old_one": ("apply_repo", {"names": [NAME, GREEN_BUS | {"new": "red_car__bus"}]}, "red_car__bus"),
    "unknown_field": ("plan", {"names": [NAME | {"color": "red"}]}, "color"),
    "unknown_kind": ("check", {"names": [NAME | {"kind": "vehicle"}]}, "vehicle"),
    "empty_old": ("plan", {"names": [NAME | {"old": ""}]}, "old"),
    "empty_new": ("apply_repo", {"names": [NAME | {"new": ""}]}, "new"),
    "one_name_of_three_kinds": ("apply_repo", {"names": [NAME, NAME | {"kind": "word"}, NAME | {"kind": "agent"}]}, "red_car"),
    "no_names": ("plan", {"names": []}, "names"),
    "same_old_twice": ("check", {"names": [NAME, NAME | {"new": "yellow_tram"}]}, "red_car"),
    "two_agents_get_one_name": ("apply_repo", {"names": [NAME | {"kind": "agent"}, GREEN_BUS | {"kind": "agent", "new": "blue_van"}]}, "blue_van"),
}


@pytest.mark.parametrize("wrong", WRONG_NAMES)
def test_a_names_file_that_cannot_be_used_changes_nothing(checkout: RenameTrial, wrong: str) -> None:
    action, names, named = WRONG_NAMES[wrong]
    put(checkout.names_file, names)
    before = snapshot(checkout.folder)
    result = checkout.run(action, exit_code=2)
    assert (result["output_state"], result["changed"]) == ("error", False)
    assert named in " ".join(result["reasons"])
    assert snapshot(checkout.folder) == before


def test_a_decision_for_a_folder_holds_after_the_folder_was_renamed(trial: RenameTrial) -> None:
    trial.write_names([NAME], decisions=[{"find": "RED_CAR", "new": None, "why": "a color code", "path": "src/red_car/*"}])
    trial.commit({"src/red_car/notes.txt": "RED_CAR\n", MANIFEST: '{"files": {}}'})
    trial.run("apply_repo")
    assert _files(trial)["src/blue_van/notes.txt"] == "RED_CAR\n"
    again = trial.run("apply_repo")
    assert (again["output_state"], again["changed"], again["left"]) == ("applied", False, [])
    git(trial.repo, "add", "--all")
    assert _plan(trial, "check", exit_code=0)[0]["output_state"] == "nothing_left"


def test_decisions_change_or_keep_the_other_places(trial: RenameTrial) -> None:
    decisions = [
        {"find": "my_red_car", "new": "my_blue_van", "why": "the same car", "path": "notes.txt"},
        {"find": "RED_CAR", "new": None, "why": "a color code", "path": "notes.txt"},
        {"find": "RedCar", "new": "BlueVan", "why": "a class", "path": "elsewhere.txt"},
    ]
    trial.write_names([NAME], decisions=decisions)
    trial.commit({"elsewhere.txt": "RedCar", "notes.txt": "my_red_car RED_CAR RedCar", MANIFEST: '{"files": {}}'})
    assert "RedCar" in str(trial.run("apply_repo", exit_code=1)["left"])
    assert _files(trial)["notes.txt"] == "my_blue_van RED_CAR RedCar"
    assert _files(trial)["elsewhere.txt"] == "BlueVan"


@pytest.mark.parametrize(
    ("find", "new", "expected"),
    [
        ("red_car then", None, "a red_car then, a blue_van now"),
        ("red_car then", "Blue van then", "a Blue van then, a blue_van now"),
        ("red_car", "a bus", "a blue_van then, a blue_van now"),
    ],
    ids=["kept", "worded", "only_the_name"],
)
def test_a_decision_on_a_sentence_goes_before_the_exact_name(trial: RenameTrial, find: str, new: str | None, expected: str) -> None:
    trial.write_names([NAME], decisions=[{"find": find, "new": new, "why": "a sentence", "path": "notes.txt"}])
    assert _changed_text(trial, "a red_car then, a red_car now") == expected
    assert _plan(trial, "check", exit_code=0)[0]["output_state"] == "nothing_left"


def _decision(find: str, new: str | None) -> Json:
    return {"find": find, "new": new, "why": "a sentence", "path": "notes.txt"}


CLASHES = {
    "cuts_a_name": ("red_car zebra red_car", [_decision("red_car zebra red", "two vans, blue")]),
    "cuts_an_undecided_name": ("red_car zebra Red_Car", [_decision("red_car zebra Red", "two vans, blue")]),
    "around_what_another_keeps": (
        "red_car zebra green_bus",
        [_decision("red_car zebra", None), _decision("red_car zebra green_bus", "blue_van, later yellow_tram")],
    ),
    "keeps_words_that_an_earlier_one_changes": ("Red_Car was red_car zebra", [_decision("Red_Car", "Blue_Van"), _decision("Red_Car was red_car zebra", None)]),
    "two_that_overlap": (
        "old my_red_cars zebra my_red_cars end",
        [_decision("old my_red_cars zebra", "old vans"), _decision("zebra my_red_cars end", "vans end")],
    ),
}


@pytest.mark.parametrize("action", ["plan", "apply_repo"])
@pytest.mark.parametrize("clash", CLASHES)
def test_a_decision_that_clashes_with_a_name_or_another_decision_is_an_error(trial: RenameTrial, action: str, clash: str) -> None:
    text, decisions = CLASHES[clash]
    trial.write_names([NAME, GREEN_BUS], decisions=decisions)
    trial.commit({"a.txt": "red_car\n", "notes.txt": "One line.\n" * 6 + text, MANIFEST: '{"files": {}}'})
    before = snapshot(trial.repo)
    done = trial.command(action)
    result = json.loads(done.stdout)
    assert (done.returncode, result["output_state"], result["changed"]) == (2, "error", False)
    reasons = " ".join(result["reasons"])
    assert "red_car" in reasons.lower()
    assert "notes.txt" in reasons
    assert re.search(r"\b7\b", reasons)
    assert "zebra" not in done.stdout + done.stderr
    assert snapshot(trial.repo) == before


def test_a_sentence_that_is_kept_first_stays_whole(trial: RenameTrial) -> None:
    trial.write_names([NAME], decisions=[_decision("Red_Car was red_car then", None), _decision("Red_Car", "Blue_Van")])
    assert _changed_text(trial, "Red_Car was red_car then. Red_Car.") == "Red_Car was red_car then. Blue_Van."
    assert trial.run("apply_repo")["changed"] is False
    assert _plan(trial, "check", exit_code=0)[0]["output_state"] == "nothing_left"


@pytest.mark.parametrize("text", ["ABCar", "CarList", "cars", "car2"])
def test_a_longer_name_of_a_single_word_needs_a_decision(trial: RenameTrial, text: str) -> None:
    trial.write_names([{"old": "car", "new": "van", "kind": "name"}])
    assert _changed_text(trial, f"car and {text}") == f"van and {text} (left)"


def test_words_with_a_nonbreaking_space_between_them_are_found(trial: RenameTrial) -> None:
    trial.write_names([{"old": "red car", "new": "blue van", "kind": "word"}])
    text = "A red\u00a0car."
    trial.commit({"notes.txt": text, MANIFEST: '{"files": {}}'})
    _, plan = _plan(trial, "plan", exit_code=1)
    assert [place["path"] for place in plan["undecided"]] == ["notes.txt"]
    trial.write_names([{"old": "red car", "new": "blue van", "kind": "word"}], decisions=[_decision(text, "A blue van.")])
    trial.run("apply_repo")
    assert _files(trial)["notes.txt"] == "A blue van."


def test_a_name_joined_to_others_with_hyphens_needs_a_decision(trial: RenameTrial) -> None:
    trial.write_names([{"old": "merge", "new": "landing", "kind": "name"}])
    assert _changed_text(trial, "nn-merge-gate and merge") == "nn-merge-gate and landing (left)"


def test_a_spelling_that_is_a_name_of_its_own_needs_no_decision(trial: RenameTrial) -> None:
    trial.write_names([NAME, {"old": "RedCar", "new": "GreenBus", "kind": "name"}])
    assert _changed_text(trial, "red_car and RedCar") == "blue_van and GreenBus"


@pytest.mark.parametrize("longer_first", [False, True])
def test_a_name_that_starts_like_another_gets_its_own_new_name(trial: RenameTrial, *, longer_first: bool) -> None:
    names = [NAME, {"old": "redcars", "new": "green_buses", "kind": "name"}]
    trial.write_names(names[::-1] if longer_first else names)
    assert _changed_text(trial, "red_car and redcars") == "blue_van and green_buses"


def test_a_wording_that_mentions_the_old_name_is_done(trial: RenameTrial) -> None:
    decisions = [
        {"find": "A red_car", "new": "A blue_van, once red_car", "why": "says what it was", "path": "notes.txt"},
        {"find": "The Red_Car", "new": "The van (Red_Car)", "why": "says what it was", "path": "notes.txt"},
    ]
    trial.write_names([NAME], decisions=decisions)
    expected = "A blue_van, once red_car. The van (Red_Car)."
    assert _changed_text(trial, "A red_car. The Red_Car.") == expected
    assert trial.run("apply_repo")["changed"] is False
    assert _files(trial)["notes.txt"] == expected
    assert _plan(trial, "check", exit_code=0)[0]["output_state"] == "nothing_left"


def test_left_gives_the_path_after_the_move(trial: RenameTrial) -> None:
    trial.commit({"src/red_car/notes.txt": "The Red_Car.\n", MANIFEST: '{"files": {}}'})
    left = str(trial.run("apply_repo", exit_code=1)["left"])
    assert "src/blue_van/notes.txt" in left
    assert "src/red_car/notes.txt" not in left


@pytest.mark.parametrize(("title", "path"), [("some_page__AA", "docs/some_page__AA.md"), ("merge_skill__instructions", PLAIN_TEXT_MASTER)])
@pytest.mark.parametrize("by", ["decision", "keep"])
def test_what_is_kept_in_a_doc_is_kept_in_its_copy(trial: RenameTrial, title: str, path: str, by: str) -> None:
    trial.commit({path: "The Red_Car and the Red\\_Car.\n", MANIFEST: json.dumps({"files": {"docs/some_page__AA.md": {}}})})
    assert _plan(trial, "check", exit_code=1)[0]["output_state"] == "names_left"
    if by == "keep":
        trial.write_names([NAME], keep={f"doc:{title}": "a record"})
    else:
        trial.write_names([NAME], decisions=[{"find": "Red_Car", "new": None, "why": "a title", "path": title}])
    assert _plan(trial, "check", exit_code=0)[0]["output_state"] == "nothing_left"


def test_decisions_for_a_file_hold_after_it_was_renamed_by_one(trial: RenameTrial) -> None:
    rename = {"find": "my_red_car", "new": "my_blue_van", "why": "the same car", "path": "my_red_car.txt"}
    keep = {"find": "Red_Car", "new": None, "why": "a title", "path": "my_red_car.txt"}
    trial.write_names([NAME], decisions=[rename, keep])
    trial.commit({"my_red_car.txt": "The Red_Car.\n", MANIFEST: '{"files": {}}'})
    trial.run("apply_repo")
    assert _files(trial)["my_blue_van.txt"] == "The Red_Car.\n"
    assert trial.run("apply_repo")["changed"] is False
    git(trial.repo, "add", "--all")
    assert _plan(trial, "check", exit_code=0)[0]["output_state"] == "nothing_left"


CHECKOUT = {
    "AGENTS.md": "Rules for red_car.\n",
    "src/red_car/main.py": 'NAME = "red_car"\n',
    "src/red_car/docs/red_car__HLD.md": "Exported from red_car.\n",
    "src/red_car/deep/red_car.txt": "red_car\n",
    "src/other.py": "import red_car\n",
    "old/record.txt": "red_car then\n",
    PLAIN_TEXT_MASTER: "Exported as plain text: red_car.\n",
    MANIFEST: json.dumps({"files": {"AGENTS.md": {}, "src/red_car/docs/red_car__HLD.md": {}}}) + "\n",
}


@pytest.fixture
def checkout(trial: RenameTrial) -> RenameTrial:
    trial.write_names([NAME], keep={"old/*": "a record"})
    trial.commit(CHECKOUT)
    return trial


@pytest.mark.parametrize("folder", [".", "old"], ids=["top", "folder_inside"])
def test_files_and_folders_move_and_exports_keep_their_text(checkout: RenameTrial, folder: str) -> None:
    top = checkout.repo
    checkout.repo = top / folder  # what --repo names
    result = checkout.run("apply_repo")
    checkout.repo = top
    assert (result["output_state"], result["changed"], bool(result["links"])) == ("applied", True, False)
    files = _files(checkout)
    del files[MANIFEST]
    assert files == {
        "AGENTS.md": "Rules for red_car.\n",
        "src/blue_van/main.py": 'NAME = "blue_van"\n',
        "src/blue_van/docs/blue_van__HLD.md": "Exported from red_car.\n",
        "src/blue_van/deep/blue_van.txt": "blue_van\n",
        "src/other.py": "import blue_van\n",
        "old/record.txt": "red_car then\n",
        PLAIN_TEXT_MASTER: "Exported as plain text: red_car.\n",
    }
    assert not (checkout.repo / "src/red_car").exists()
    before = snapshot(checkout.repo)
    assert checkout.run("apply_repo")["changed"] is False
    assert snapshot(checkout.repo) == before


def test_agents_md_keeps_its_name(checkout: RenameTrial) -> None:
    checkout.write_names([{"old": "AGENTS", "new": "RULES", "kind": "name"}])
    _, plan = _plan(checkout, "plan", exit_code=None)
    assert [move for move in plan["moves"] if "AGENTS.md" in move["old"]] == []
    assert "AGENTS.md" in str(plan["for_the_user"])
    result = checkout.run("apply_repo", exit_code=1)
    assert result["output_state"] == "partly_applied"
    assert "AGENTS.md" in str(result["left"])
    assert _files(checkout)["AGENTS.md"] == CHECKOUT["AGENTS.md"]


@pytest.mark.parametrize("why", ["tracked", "untracked", "two_get_the_same_path"])
def test_a_move_that_would_lose_a_file_is_refused(checkout: RenameTrial, why: str) -> None:
    if why == "tracked":
        checkout.commit({"src/blue_van/main.py": "another file\n"})
    elif why == "untracked":
        put(checkout.repo / "src/blue_van/main.py", "another file\n")
    else:
        checkout.write_names([NAME, {"old": "green_bus", "new": "blue_van", "kind": "name"}])
        checkout.commit({"src/green_bus/main.py": "another file\n"})
    before = snapshot(checkout.repo)
    result = checkout.run("apply_repo", exit_code=1)
    assert (result["output_state"], result["changed"]) == ("refused", False)
    assert "main.py" in " ".join(result["reasons"])
    assert snapshot(checkout.repo) == before


@pytest.mark.parametrize(
    ("name", "text", "staged"),
    [("test.yml", "run: red_car\n", "test.yml"), ("red_car.yml", "run: red_car\n", "blue_van.yml"), ("red_car.yml", "run: tests\n", "blue_van.yml")],
    ids=["text", "text_and_name", "name"],
)
def test_a_changed_workflow_is_staged(checkout: RenameTrial, name: str, text: str, staged: str) -> None:
    checkout.commit({f".github/workflows/{name}": text})
    result = checkout.run("apply_repo")
    workflows = {path: text for path, text in _files(checkout).items() if path.startswith(".github/")}
    assert workflows == {f".github/workflows/{name}": text, f".github/workflows-staged/{staged}": text.replace("red_car", "blue_van")}
    assert "workflows-staged" in str(result["warnings"])
    before = snapshot(checkout.repo)
    assert checkout.run("apply_repo")["changed"] is False
    assert snapshot(checkout.repo) == before


@pytest.mark.parametrize(
    "other", ["workflows-staged/blue_van.yml", "workflows/blue_van.yml", "workflows/green_bus.yml"], ids=["staged", "live", "same_new_name"]
)
def test_a_workflow_does_not_take_the_name_of_another(checkout: RenameTrial, other: str) -> None:
    checkout.write_names([NAME, {"old": "green_bus", "new": "blue_van", "kind": "name"}])
    checkout.commit({".github/workflows/red_car.yml": "run: red_car\n", f".github/{other}": "run: something else\n"})
    before = snapshot(checkout.repo)
    result = checkout.run("apply_repo", exit_code=1)
    assert (result["output_state"], result["changed"]) == ("refused", False)
    assert "blue_van.yml" in " ".join(result["reasons"])
    assert snapshot(checkout.repo) == before


def test_a_staged_workflow_with_an_old_file_name_is_left(checkout: RenameTrial) -> None:
    path = ".github/workflows-staged/red_car.yml"
    checkout.commit({path: "run: tests\n"})
    result = checkout.run("apply_repo", exit_code=1)
    assert result["output_state"] == "partly_applied"
    assert path in str(result["left"])
    assert {name for name in _files(checkout) if name.startswith(".github/")} == {path}


def test_a_workflow_is_staged_only_when_all_its_places_are_decided(checkout: RenameTrial) -> None:
    path = ".github/workflows/test.yml"
    checkout.commit({path: "run: red_car Red_Car\n"})
    assert checkout.run("apply_repo", exit_code=1)["output_state"] == "partly_applied"
    assert {name for name in _files(checkout) if name.startswith(".github/")} == {path}
    checkout.write_names([NAME], keep={"old/*": "a record"}, decisions=[{"find": "Red_Car", "new": "Blue_Van", "why": "a title", "path": path}])
    assert checkout.run("apply_repo")["output_state"] == "applied"
    assert _files(checkout)[".github/workflows-staged/test.yml"] == "run: blue_van Blue_Van\n"


# In the file docs/index.md, with the files old/red_car.txt, old/red_car/results.txt, red_car/record.txt and docs/red_car.md kept: its text, and what must become of it.
KEPT_PATHS = {
    "path": ("old/red_car.txt says so.", "old/red_car.txt says so."),
    "relative_link": ("[Record](../old/red_car.txt)", "[Record](../old/red_car.txt)"),
    "link_to_a_file_beside_it": ("[Notes](red_car.md)", "[Notes](red_car.md)"),
    "behind_other_folders": ("https://example.com/main/old/red_car.txt", "https://example.com/main/old/red_car.txt"),
    "escaped": ("old/red\\_car.txt", "old/red\\_car.txt"),
    "folder_with_the_name": ("red_car/record.txt and red_car/part.txt", "red_car/record.txt and blue_van/part.txt"),
    "folder_of_only_kept_files": ("old/red_car/ and [all](../old/red_car)", "old/red_car/ and [all](../old/red_car)"),
    "beside_typographic_marks": (
        "“old/red_car.txt”, old/red_car.txt—so, old/red_car.txt… old/red_car.txt! old/red_car.txt’s",
        "“old/red_car.txt”, old/red_car.txt—so, old/red_car.txt… old/red_car.txt! old/red_car.txt’s",
    ),
    "another_file": ("new/red_car.txt, red_car and old/red_car.txt", "new/blue_van.txt, blue_van and old/red_car.txt"),
}


@pytest.mark.parametrize("case", KEPT_PATHS)
def test_the_path_of_a_kept_file_stays_in_texts_and_links_elsewhere(trial: RenameTrial, case: str) -> None:
    text, expected = KEPT_PATHS[case]
    trial.write_names([NAME], keep=dict.fromkeys(["old/*", "red_car/record.txt", "docs/red_car.md"], "a record"))
    link = trial.repo / "record"
    link.symlink_to("old/red_car.txt")
    kept = {"old/red_car.txt": "red_car then\n", "old/red_car/results.txt": "x\n", "red_car/record.txt": "red_car then\n", "docs/red_car.md": "red_car then\n"}
    trial.commit({**kept, "new/red_car.txt": "x\n", "red_car/part.txt": "x\n", "docs/index.md": text + "\n", MANIFEST: '{"files": {}}'})
    assert _plan(trial, "plan", exit_code=0)[1]["undecided"] == []
    result = trial.run("apply_repo")
    after = _files(trial)
    assert (result["left"], after["docs/index.md"], link.readlink()) == ([], expected + "\n", Path("old/red_car.txt"))
    assert {name: after[name] for name in kept} == kept
    assert {"new/blue_van.txt", "blue_van/part.txt"} <= after.keys()
    git(trial.repo, "add", "--all")
    assert trial.run("apply_repo")["changed"] is False
    assert _plan(trial, "check", exit_code=0)[0]["output_state"] == "nothing_left"


def test_the_path_of_a_kept_file_stays_beside_an_escape_in_code(trial: RenameTrial) -> None:
    trial.write_names([NAME], keep={"old/*": "a record"})
    code = 'print("Read old/red_car.txt\\n")\nprint("Records:\\nold/red_car.txt")\n'
    notebook = json.dumps({"source": ["open('old/red_car.txt')\n", "\told/red_car.txt\n"]})
    trial.commit({"old/red_car.txt": "red_car then\n", "show.py": code, "show.ipynb": notebook, MANIFEST: '{"files": {}}'})
    trial.run("apply_repo")
    after = _files(trial)
    assert (after["show.py"], after["show.ipynb"]) == (code, notebook)


def test_a_decided_wording_for_a_text_with_the_path_of_a_kept_file_is_carried_out(trial: RenameTrial) -> None:
    decision = {"find": "Start from old/red_car.txt", "new": "Start from new/blue_van.txt", "why": "the record is no example", "path": "notes.txt"}
    trial.write_names([NAME], keep={"old/*": "a record"}, decisions=[decision])
    trial.commit({"old/red_car.txt": "x\n", "new/red_car.txt": "x\n"})
    assert _changed_text(trial, "Start from old/red_car.txt. See old/red_car.txt.") == "Start from new/blue_van.txt. See old/red_car.txt."


def test_the_path_of_a_stand_in_gets_the_new_name_elsewhere(trial: RenameTrial) -> None:
    trial.write_names([NAME], keep={"src/red_car/run.sh": "a stand-in until all callers use the new path"})
    stand_in = "exec src/red_car/run.sh\n"
    files = {"src/red_car/run.sh": stand_in, "src/blue_van/run.sh": "echo\n", "docs/index.md": "src/red_car/run.sh [a](../src/red_car/run.sh)\n"}
    trial.commit({**files, MANIFEST: '{"files": {}}'})
    trial.run("apply_repo")
    after = _files(trial)
    assert after["docs/index.md"] == "src/blue_van/run.sh [a](../src/blue_van/run.sh)\n"
    assert after["src/red_car/run.sh"] == stand_in


@pytest.mark.parametrize("stopped", [False, True], ids=["complete", "stopped"])
def test_exports_later_leaves_links_at_the_old_folders(checkout: RenameTrial, *, stopped: bool) -> None:
    link = checkout.repo / "design.md"
    link.symlink_to("src/red_car/docs/red_car__HLD.md")
    checkout.commit({"lib/red_car/part.txt": "red_car\n"})
    if stopped:
        lock = put(checkout.repo / ".git/index.lock", "")  # git mv fails while it is there
        assert checkout.run("apply_repo", "--exports_later", exit_code=2)["output_state"] == "error"
        lock.unlink()
    result = checkout.run("apply_repo", "--exports_later")
    assert result["output_state"] == "applied"
    for folder in ("src/red_car", "lib/red_car"):
        assert (checkout.repo / folder).is_symlink()
        assert stopped or folder in str(result["links"])
    assert (checkout.repo / "lib/red_car/part.txt").read_text() == "blue_van\n"
    assert link.is_symlink()
    assert link.read_text() == "Exported from red_car.\n"
    assert (checkout.repo / "src/red_car/main.py").read_text() == 'NAME = "blue_van"\n'
    assert (checkout.repo / "src/blue_van/docs/red_car__HLD.md").read_text() == "Exported from red_car.\n"
    manifest = json.loads((checkout.repo / MANIFEST).read_text())
    assert set(manifest["files"]) == {"AGENTS.md", "src/blue_van/docs/red_car__HLD.md"}
    assert "src/red_car" not in git(checkout.repo, "ls-files").splitlines()


def test_exports_later_changes_a_workflow_that_names_an_exported_file_once(checkout: RenameTrial) -> None:
    checkout.commit({".github/workflows/test.yml": "run: cat src/red_car/docs/red_car__HLD.md\n"})
    checkout.run("apply_repo", "--exports_later")
    assert _files(checkout)[".github/workflows-staged/test.yml"] == "run: cat src/blue_van/docs/red_car__HLD.md\n"
    before = snapshot(checkout.repo)
    assert checkout.run("apply_repo", "--exports_later")["changed"] is False
    assert snapshot(checkout.repo) == before


@pytest.mark.parametrize("exports_later", [True, False], ids=["exports_later", "without"])
def test_a_later_run_keeps_the_links_at_the_old_folders(checkout: RenameTrial, *, exports_later: bool) -> None:
    checkout.run("apply_repo", "--exports_later")
    checkout.commit({"src/more/red_car.txt": "red_car\n"})
    result = checkout.run("apply_repo", *(["--exports_later"] if exports_later else []), exit_code=0 if exports_later else 1)
    assert _files(checkout)["src/more/blue_van.txt"] == "blue_van\n"
    assert (checkout.repo / "src/red_car").is_symlink()
    assert (checkout.repo / "src/red_car/main.py").read_text() == 'NAME = "blue_van"\n'
    assert ("src/red_car" in str(result["left"])) is not exports_later
    git(checkout.repo, "add", "--all")
    checked, plan = _plan(checkout, "check", exit_code=1)
    assert checked["output_state"] == "names_left"
    assert ("repo_name", "src/red_car") in {(place["group"], place["path"]) for place in plan["places"]}


def test_exports_later_counts_the_manifest_as_a_changed_file(trial: RenameTrial) -> None:
    exported = "src/red_car/docs/some_page.md"
    trial.commit({exported: "A page.\n", MANIFEST: json.dumps({"files": {exported: {}}})})
    assert trial.run("apply_repo", "--exports_later")["files_changed"] == 1
    assert trial.run("apply_repo", "--exports_later")["files_changed"] == 0


def test_exports_later_leaves_the_path_of_a_doc_that_is_kept(trial: RenameTrial) -> None:
    exported = "docs/red_car__HLD.md"
    trial.write_names([NAME], keep={"doc:red_car__HLD": "a record"})
    manifest = {"files": {exported: {}}}
    trial.commit({exported: "Exported from red_car.\n", "docs/red_car/part.txt": "nothing\n", MANIFEST: json.dumps(manifest)})
    assert trial.run("apply_repo", "--exports_later")["output_state"] == "applied"
    assert _files(trial)["docs/blue_van/part.txt"] == "nothing\n"
    assert _files(trial)[exported] == "Exported from red_car.\n"
    assert json.loads(_files(trial)[MANIFEST]) == manifest


@pytest.mark.parametrize("rest", ["ignored", "kept"])
def test_exports_later_is_refused_when_an_old_folder_would_stay(checkout: RenameTrial, rest: str) -> None:
    if rest == "ignored":
        checkout.commit({".gitignore": "*.pyc\n"})
        put(checkout.repo / "src/red_car/cache/main.pyc", "x")
    else:
        checkout.write_names([NAME], keep={"src/red_car/main.py": "stays"})
    before = snapshot(checkout.repo)
    result = checkout.run("apply_repo", "--exports_later", exit_code=1)
    assert (result["output_state"], result["changed"]) == ("refused", False)
    assert "src/red_car" in " ".join(result["reasons"])
    assert snapshot(checkout.repo) == before


def test_exports_later_is_an_error_for_a_move_to_another_depth(checkout: RenameTrial) -> None:
    checkout.write_names([{"old": "src/red_car", "new": "src/cars/blue_van", "kind": "name"}])
    before = snapshot(checkout.repo)
    result = checkout.run("apply_repo", "--exports_later", exit_code=2)
    assert (result["output_state"], result["changed"]) == ("error", False)
    assert "src/red_car" in " ".join(result["reasons"])
    assert snapshot(checkout.repo) == before


def test_a_renamed_workflow_leaves_its_old_file_to_nn_leader(checkout: RenameTrial) -> None:
    checkout.commit({".github/workflows/red_car.yml": "run: tests\n"})
    assert "nn-leader" in str(checkout.run("apply_repo")["warnings"])


def test_a_stopped_run_says_how_to_go_on(checkout: RenameTrial) -> None:
    lock = put(checkout.repo / ".git/index.lock", "")  # git mv fails while it is there
    reasons = " ".join(checkout.run("apply_repo", exit_code=2)["reasons"])
    assert "git status" in reasons
    lock.unlink()
    assert checkout.run("apply_repo")["output_state"] == "applied"
    assert _files(checkout)["src/blue_van/main.py"] == 'NAME = "blue_van"\n'


def test_exports_later_belongs_to_apply_repo(checkout: RenameTrial) -> None:
    done = checkout.command("plan", "--exports_later")
    assert (done.returncode, done.stdout) == (2, "")
    assert "--exports_later" in done.stderr


# plan and check


def _plan(trial: RenameTrial, action: str, *options: str, exit_code: int) -> tuple[Json, Json]:
    before = snapshot(trial.repo, trial.home)
    result = trial.run(action, *options, exit_code=exit_code)
    assert snapshot(trial.repo, trial.home) == before
    assert trial.written == set()
    plan: Json = json.loads(trial.plan_file.read_text())
    return result, plan


def test_plan_lists_moves_and_places(checkout: RenameTrial) -> None:
    put(checkout.home / ".claude/CLAUDE.md", "See red_car.\n")
    put(checkout.home / ".claude/settings.json", {"folder": "src/red_car"})
    put(checkout.docs_file, [{"name": "red_car__HLD", "folder": "NN/red_car", "text": "On red_car.", "hrefs": ["https://example.com/red_car"]}])
    result, plan = _plan(checkout, "plan", "--docs_file", str(checkout.docs_file), exit_code=0)
    assert result["output_state"] == "planned"
    assert {"old": "src/red_car/main.py", "new": "src/blue_van/main.py"}.items() <= {
        k: v for move in plan["moves"] if move["old"] == "src/red_car/main.py" for k, v in move.items()
    }.items()
    places = {(place["group"], place["path"]) for place in plan["places"]}
    assert ("repo", "src/other.py") in places
    assert ("exported", "src/red_car/docs/red_car__HLD.md") in places
    assert ("AGENTS.md", "AGENTS.md") in places
    assert ("doc", "red_car__HLD") in places
    assert ("doc_title", "red_car__HLD") in places
    assert ("machine_exported", "~/.claude/CLAUDE.md") in places
    assert ("machine", "~/.claude/settings.json") in places
    assert {"doc_link", "doc_folder"} <= {group for group, _ in places}
    assert "old/record.txt" not in {path for _, path in places}
    line = next(place for place in plan["places"] if place["path"] == "src/other.py")
    assert (line["line"], line["old"], line["new"]) == (1, "red_car", "blue_van")


UNDECIDED = {
    "other_spelling": ("notes.txt", "A Red_Car.\n", "other_spelling"),
    "in_longer_name": ("notes.txt", "my_red_car\n", "in_longer_name"),
    "file_name": ("src/my_red_car.txt", "nothing\n", "in_longer_name"),
}


@pytest.mark.parametrize("case", UNDECIDED)
def test_plan_asks_for_decisions_and_check_finds_the_rest(trial: RenameTrial, case: str) -> None:
    name, text, unsure = UNDECIDED[case]
    trial.commit({name: text, MANIFEST: '{"files": {}}'})
    result, plan = _plan(trial, "plan", exit_code=1)
    assert result["output_state"] == "needs_decisions"
    assert [(place["path"], place["unsure"]) for place in plan["undecided"]] == [(name, unsure)]
    assert _plan(trial, "check", exit_code=1)[0]["output_state"] == "names_left"


@pytest.mark.parametrize("folder", ["workflows", "workflows-staged"])
def test_a_workflow_with_an_old_file_name_is_a_place_and_no_move(trial: RenameTrial, folder: str) -> None:
    path = f".github/{folder}/red_car.yml"
    trial.commit({path: "run: tests\n", MANIFEST: '{"files": {}}'})
    _, plan = _plan(trial, "plan", exit_code=0)
    assert [(place["group"], place["path"]) for place in plan["places"]] == [("repo_name", path)]
    assert plan["moves"] == []
    assert _plan(trial, "check", exit_code=1)[0]["output_state"] == "names_left"


def test_plan_asks_about_the_target_of_a_link(trial: RenameTrial) -> None:
    trial.commit({MANIFEST: '{"files": {}}'})
    (trial.repo / "link").symlink_to("my_red_car/file")
    git(trial.repo, "add", "link")
    result, plan = _plan(trial, "plan", exit_code=1)
    assert result["output_state"] == "needs_decisions"
    assert [(place["group"], place["path"]) for place in plan["undecided"]] == [("repo_link", "link")]


def test_plan_asks_about_a_file_name_on_the_machine(trial: RenameTrial) -> None:
    trial.commit({MANIFEST: '{"files": {}}'})
    put(trial.home / ".config/systemd/user/nn-red-car.service", "[Service]\n")
    _, plan = _plan(trial, "plan", exit_code=1)
    assert [(place["group"], place["path"]) for place in plan["undecided"]] == [("machine_name", "~/.config/systemd/user/nn-red-car.service")]


@pytest.mark.parametrize(("piece", "is_id"), [("1aB3x9car7yZ91kLmN45pQ67", True), ("1aB3x9car7yZ91kLmN45pQ6", False)], ids=["24", "23"])
def test_letters_in_an_id_are_no_name(trial: RenameTrial, piece: str, *, is_id: bool) -> None:
    trial.write_names([{"old": "car", "new": "van", "kind": "word"}])
    trial.commit({"notes.txt": f"doc {piece} and scarf\n", MANIFEST: '{"files": {}}'})
    assert _plan(trial, "check", exit_code=0 if is_id else 1)[0]["output_state"] == ("nothing_left" if is_id else "names_left")


def test_a_word_needs_a_decision_everywhere(trial: RenameTrial) -> None:
    trial.write_names([{"old": "car", "new": "van", "kind": "word"}])
    trial.commit({"car/a.txt": "The car is here, and a scarf.\n", MANIFEST: '{"files": {}}'})
    _, plan = _plan(trial, "plan", exit_code=1)
    assert {place["path"] for place in plan["undecided"]} == {"car/a.txt"}
    assert len([p for p in plan["undecided"] if p["group"] == "repo"]) == 1
    trial.run("apply_repo", exit_code=1)
    assert _files(trial)["car/a.txt"] == "The car is here, and a scarf.\n"


def test_two_words_in_a_sentence_need_a_decision_in_files_and_docs(trial: RenameTrial) -> None:
    trial.write_names([{"old": "red car", "new": "blue van", "kind": "word"}])
    trial.commit({"notes.md": "Take the red car home.\n", MANIFEST: '{"files": {}}'})
    put(trial.docs_file, [{"name": "some_page__AA", "folder": "NN", "text": "Then the red car stops.", "hrefs": []}])
    result, plan = _plan(trial, "plan", "--docs_file", str(trial.docs_file), exit_code=1)
    assert result["output_state"] == "needs_decisions"
    assert {(place["group"], place["path"], place["old"]) for place in plan["undecided"]} == {
        ("repo", "notes.md", "red car"),
        ("doc", "some_page__AA", "red car"),
    }


def test_a_word_that_is_a_name_too_changes_where_it_stands_as_a_name(trial: RenameTrial) -> None:
    trial.write_names([{"old": "car", "new": "van", "kind": "word"}, {"old": "car", "new": "van", "kind": "name"}])
    trial.commit({"car/a.py": 'x = "car"\ny = "nn/car/b"\n# the car here\nz = "car__HLD"\n', MANIFEST: '{"files": {}}'})
    trial.run("apply_repo", exit_code=1)
    assert _files(trial)["van/a.py"] == 'x = "van"\ny = "nn/van/b"\n# the car here\nz = "van__HLD"\n'


def test_check_finds_nothing_after_a_rename(checkout: RenameTrial) -> None:
    checkout.commit({"AGENTS.md": "Rules.\n", "src/red_car/docs/red_car__HLD.md": "Exported.\n", PLAIN_TEXT_MASTER: "Exported.\n"})
    put(checkout.docs_file, [{"name": "red_car__AA", "folder": "NN", "text": "Of old.", "hrefs": []}])
    checkout.write_names([NAME], keep={"old/*": "a record", "doc:red_car__AA": "a record"})
    assert _plan(checkout, "check", exit_code=1)[0]["output_state"] == "names_left"
    checkout.run("apply_repo")
    git(checkout.repo, "add", "--all")
    result, _ = _plan(checkout, "check", "--docs_file", str(checkout.docs_file), exit_code=0)
    assert result["output_state"] == "nothing_left"


def test_a_doc_that_could_not_be_read_is_named(checkout: RenameTrial) -> None:
    put(checkout.docs_file, [{"name": "lost__AA", "folder": "NN", "error": "no access"}])
    result, plan = _plan(checkout, "plan", "--docs_file", str(checkout.docs_file), exit_code=0)
    assert "lost__AA" in str(result["warnings"])
    assert "lost__AA" in str(plan["not_searched"])


def test_what_could_not_be_searched_does_not_count_as_nothing_left(trial: RenameTrial) -> None:
    trial.write_names([NAME], keep={"doc:kept__AA": "a record"})
    trial.commit({"notes.txt": "nothing\n", MANIFEST: '{"files": {}}'})
    (trial.home / ".local/bin").mkdir(parents=True)
    (trial.home / ".local/bin/program").write_bytes(b"\x7fELF\0" * 500_000)
    put(trial.docs_file, [{"name": "kept__AA", "folder": "NN", "error": "no access"}])
    assert _plan(trial, "check", "--docs_file", str(trial.docs_file), exit_code=0)[0]["output_state"] == "nothing_left"

    put(trial.docs_file, [{"name": "lost__AA", "folder": "NN", "error": "no access"}])
    result, _ = _plan(trial, "check", "--docs_file", str(trial.docs_file), exit_code=2)
    assert result["output_state"] == "not_all_searched"
    assert "lost__AA" in " ".join(result["reasons"])
    assert _plan(trial, "check", exit_code=0)[0]["output_state"] == "nothing_left"

    put(trial.home / ".config/nn-agents/long.txt", "a line\n" * 300_000)
    result, _ = _plan(trial, "check", exit_code=2)
    assert result["output_state"] == "not_all_searched"
    assert "long.txt" in " ".join(result["reasons"])


def test_open_pull_requests_that_the_rename_touches_are_listed(checkout: RenameTrial) -> None:
    (checkout.repo / "link").symlink_to("src/red_car/main.py")
    git(checkout.repo, "add", "link")
    checkout.commit({".github/workflows/ci.yml": "run: red_car\n", ".github/workflows/other.yml": "run: tests\n"})
    staged = ".github/workflows-staged/"
    files = {41: "src/red_car/main.py", 42: "README.md", 43: "link", 44: "src/blue_van/main.py", 45: staged + "ci.yml", 46: staged + "other.yml"}
    files[47] = "src/red_car/added.py"  # only in that pull request
    entry = {"title": "A change", "headRefName": "someone/work"}
    put(checkout.pull_requests, [entry | {"number": number, "files": [{"path": path}]} for number, path in files.items()])
    result, plan = _plan(checkout, "plan", exit_code=0)
    assert result["pull_requests"] == [41, 43, 44, 45, 47]
    assert [(p["number"], p["branch"]) for p in plan["pull_requests"]] == [(number, "someone/work") for number in (41, 43, 44, 45, 47)]


@pytest.mark.parametrize("action", ["plan", "check"])
def test_an_error_of_gh_is_an_error_with_its_cause(checkout: RenameTrial, action: str) -> None:
    put(checkout.programs / "gh", "#!/bin/sh\necho 'gh: the token has expired' >&2\nexit 1\n")
    before = snapshot(checkout.repo, checkout.home)
    result = checkout.run(action, exit_code=2)
    assert (result["output_state"], result["changed"]) == ("error", False)
    assert "the token has expired" in " ".join(result["reasons"])
    assert snapshot(checkout.repo, checkout.home) == before


def test_plan_warns_about_a_pull_request_with_more_files_than_gh_gives(checkout: RenameTrial) -> None:
    entry = {"title": "A change", "headRefName": "someone/work"}
    sizes = {5099: 99, 5100: 100}
    put(checkout.pull_requests, [entry | {"number": n, "files": [{"path": f"docs/{i}.txt"} for i in range(size)]} for n, size in sizes.items()])
    warnings = str(_plan(checkout, "plan", exit_code=0)[0]["warnings"])
    assert "5100" in warnings
    assert "5099" not in warnings


def test_an_error_shows_nothing_else_of_a_line_of_settings(checkout: RenameTrial) -> None:
    path = "~/.claude/settings.json"
    put(checkout.home / ".claude/settings.json", '{"KEY": "hush-hush", "folder": "red_car and Red_Car"}\n')
    checkout.write_names([NAME], decisions=[{"find": "red_car and Red", "new": "two vans, blue", "why": "a sentence", "path": path}])
    done = checkout.command("plan")
    assert done.returncode == 2
    assert path in str(json.loads(done.stdout)["reasons"])
    assert "hush-hush" not in done.stdout + done.stderr


def test_plan_keeps_what_stands_beside_a_name_on_the_machine_to_itself(checkout: RenameTrial) -> None:
    put(checkout.home / ".claude/settings.json", '{"KEY": "sk-secret", "folder": "src/red_car"}\n')
    _, plan = _plan(checkout, "plan", exit_code=0)
    assert ("machine", "~/.claude/settings.json") in {(place["group"], place["path"]) for place in plan["places"]}
    assert "sk-secret" not in checkout.plan_file.read_text()


def test_plan_copies_no_token(checkout: RenameTrial) -> None:
    token = "gh" + "p_" + "b1C" * 12  # in parts, so that the secret check lets this file be committed
    checkout.commit({"notes.txt": f"red_car {token}\nhttps://red_car:{token}@example.com\n"})
    put(checkout.home / ".config/nn-agents/notes.txt", f"my_red_car{token}\n")
    put(checkout.docs_file, [{"name": "some_page__AA", "folder": "NN", "text": f"red_car {token}", "hrefs": [f"https://example.com/red_car?key={token}"]}])
    _, plan = _plan(checkout, "plan", "--docs_file", str(checkout.docs_file), exit_code=None)
    assert {"repo", "machine", "doc", "doc_link"} <= {place["group"] for place in plan["places"]}
    assert token not in checkout.plan_file.read_text()


INSTRUCTIONS = {
    "car_helper__instructions": ".config/nn-agents/car_helper__instructions.md",
    "ned_box_claude__instructions": ".claude/CLAUDE.md",
    "codex__instructions": ".codex/AGENTS.md",
}


@pytest.mark.parametrize("title", INSTRUCTIONS)
@pytest.mark.parametrize("by", ["decision", "keep"])
def test_what_is_kept_in_a_doc_is_kept_in_its_copy_on_the_machine(trial: RenameTrial, title: str, by: str) -> None:
    trial.commit({MANIFEST: '{"files": {}}'})
    put(trial.home / INSTRUCTIONS[title], "The Red_Car.\n")
    assert _plan(trial, "check", exit_code=1)[0]["output_state"] == "names_left"
    if by == "keep":
        trial.write_names([NAME], keep={f"doc:{title}": "a record"})
    else:
        trial.write_names([NAME], decisions=[{"find": "Red_Car", "new": None, "why": "a title", "path": title}])
    assert _plan(trial, "check", exit_code=0)[0]["output_state"] == "nothing_left"


def test_an_exported_copy_whose_new_wording_has_the_old_name_is_done(trial: RenameTrial) -> None:
    path = "docs/some_page__AA.md"
    trial.write_names([NAME], decisions=[{"find": "The Red_Car", "new": "The van (Red_Car)", "why": "says what it was", "path": "some_page__AA"}])
    trial.commit({path: "The Red_Car.\n", MANIFEST: json.dumps({"files": {path: {}}})})
    assert _plan(trial, "check", exit_code=1)[0]["output_state"] == "names_left"
    trial.commit({path: "The van (Red\\_Car).\n"})
    assert _plan(trial, "check", exit_code=0)[0]["output_state"] == "nothing_left"


@pytest.mark.parametrize("old", ["red_car_manager", "red-car"])
def test_plan_lists_the_files_of_a_renamed_agent_and_of_no_other(trial: RenameTrial, old: str) -> None:
    trial.commit({MANIFEST: '{"files": {}}'})
    trial.write_names([{"old": old, "new": "blue_van", "kind": "agent"}])
    trial.add_agents(old, f"{old}_2")
    _, plan = _plan(trial, "plan", exit_code=1)  # the other agent's name, in the text of files, needs a decision
    moves = {move["old"]: move["new"] for move in plan["machine_moves"]}
    folders = [".local/state/nn-agents", ".config/nn-agents", "NN-worktrees"]
    for place in (f"{folders[0]}/{{}}_sessions.jsonl", f"{folders[0]}/{{}}", f"{folders[1]}/{{}}__instructions.md", f"{folders[2]}/{{}}"):
        assert moves[f"~/{place.format(old)}"] == f"~/{place.format('blue_van')}"
    assert not [path for path in moves if f"{old}_2" in path]


def test_plan_asks_the_user_to_rename_a_github_app(checkout: RenameTrial) -> None:
    checkout.write_names([NAME, {"old": "nn-lorry", "new": "nn-tram", "kind": "github_app"}], keep={"old/*": "a record"})
    _, plan = _plan(checkout, "plan", exit_code=0)
    assert "nn-tram" in str(plan["for_the_user"])


@pytest.mark.parametrize("kept", [False, True])
def test_the_user_is_asked_about_a_new_file_name_for_agents_md_unless_it_is_kept(trial: RenameTrial, *, kept: bool) -> None:
    trial.write_names([{"old": "AGENTS", "new": "RULES", "kind": "name"}], keep={"AGENTS.md": "its name"} if kept else {})
    trial.commit({"AGENTS.md": "Rules.\n", MANIFEST: '{"files": {}}'})
    _, plan = _plan(trial, "plan", exit_code=None)
    assert bool(plan["for_the_user"]) is not kept


def test_the_user_is_asked_nothing_about_new_text_in_agents_md(trial: RenameTrial) -> None:
    trial.write_names([NAME])
    trial.commit({"AGENTS.md": "Rules for red_car.\n", MANIFEST: '{"files": {}}'})
    result, plan = _plan(trial, "plan", exit_code=0)
    assert result["counts"]["AGENTS.md"]["places"] == 1
    assert plan["for_the_user"] == []


@pytest.mark.parametrize("text", ["See blue_van.", "See blue\\_van."], ids=["plain", "escaped"])
def test_plan_says_when_a_new_name_is_there_already(checkout: RenameTrial, text: str) -> None:
    assert _plan(checkout, "plan", exit_code=0)[1]["already_there"] in ([], {})
    checkout.commit({"notes.md": f"{text}\n"})
    assert "blue_van" in str(_plan(checkout, "plan", exit_code=0)[1]["already_there"])


def test_plan_reads_no_file_of_nedsnodes_but_the_export_settings(checkout: RenameTrial) -> None:
    checkout.write_export_config({"doc_1": "src/red_car/docs/red_car__HLD.md"}, retired_files=["src/red_car/retired.md"])
    folder = checkout.home / ".config/nedsnodes"
    put(folder / "token.json", {"token": "red_car"})
    put(folder / "locked.json", {"token": "red_car"}).chmod(0)  # reading it would be an error
    checkout.run("plan")
    plan = json.loads(checkout.plan_file.read_text())
    places = [place for place in plan["places"] if place["path"].startswith("~/.config/nedsnodes/")]
    assert {place["path"] for place in places} == {"~/.config/nedsnodes/docs-export.json"}
    assert "retired.md" not in str(places)


@pytest.mark.parametrize("option", ["names", "docs"])
def test_a_dash_reads_the_names_or_the_docs_from_stdin(checkout: RenameTrial, option: str) -> None:
    docs = put(checkout.docs_file, [{"name": "red_car__HLD", "folder": "NN", "text": "On red_car.", "hrefs": []}])
    names_file, docs_file = ("-", str(docs)) if option == "names" else (str(checkout.names_file), "-")
    stdin = (checkout.names_file if option == "names" else docs).read_text()
    options = ["--docs_file", docs_file, "--plan_file", str(checkout.plan_file), "--home", str(checkout.home), "--repo", str(checkout.repo)]
    done = checkout.raw_command("plan", names_file, *options, home=checkout.real_home, stdin=stdin, new_python=True)  # stdin is then a pipe
    assert done.returncode == 0
    groups = {place["group"] for place in json.loads(checkout.plan_file.read_text())["places"]}
    assert {"repo", "doc", "doc_title"} <= groups


@pytest.mark.parametrize("where", ["checkout", "machine"])
@pytest.mark.parametrize("action", ["plan", "check"])
def test_a_file_that_cannot_be_read_is_an_error(checkout: RenameTrial, action: str, where: str) -> None:
    file = checkout.repo / "src/other.py" if where == "checkout" else put(checkout.home / ".config/nn-agents/locked.txt", "red_car\n")
    file.chmod(0)
    result = checkout.run(action, exit_code=2)
    assert result["output_state"] == "error"
    assert file.name in " ".join(result["reasons"])


def _link_on_the_machine(trial: RenameTrial, target: str) -> None:
    link = trial.home / ".local/bin/ask_the_car"
    link.parent.mkdir(parents=True)
    link.symlink_to(target)


def test_plan_finds_a_link_on_the_machine_that_leads_to_an_old_name(checkout: RenameTrial) -> None:
    _link_on_the_machine(checkout, str(checkout.home / "NN/src/red_car/main.py"))
    _, plan = _plan(checkout, "plan", exit_code=0)
    [place] = [place for place in plan["places"] if place["path"].startswith("~/.local/bin/ask_the_car")]
    assert (place["group"], place["old"], place["new"]) == ("machine", "red_car", "blue_van")
    assert _plan(checkout, "check", exit_code=1)[0]["output_state"] == "names_left"


def test_a_link_on_the_machine_can_keep_its_target(trial: RenameTrial) -> None:
    trial.commit({MANIFEST: '{"files": {}}'})
    _link_on_the_machine(trial, str(trial.home / "NN/src/my_red_car/main.py"))
    assert _plan(trial, "plan", exit_code=1)[0]["output_state"] == "needs_decisions"
    trial.write_names([NAME], keep={"~/.local/bin/ask_the_car": "stays"})
    assert _plan(trial, "check", exit_code=0)[0]["output_state"] == "nothing_left"


def test_records_on_the_machine_keep_old_names(trial: RenameTrial) -> None:
    trial.commit({"notes.txt": "nothing\n", MANIFEST: '{"files": {}}'})
    for name in ("runs.log", "runs.jsonl", "settings.json.bak", "my_red_car.bak"):
        put(trial.state_folder / name, "red_car and my_red_car\n")
    _, plan = _plan(trial, "plan", exit_code=0)
    assert (plan["places"], plan["undecided"]) == ([], [])
    assert _plan(trial, "check", exit_code=0)[0]["output_state"] == "nothing_left"


@pytest.mark.parametrize("by", ["keep", "decision"])
def test_what_is_kept_on_the_machine_is_not_left(trial: RenameTrial, by: str) -> None:
    trial.commit({"notes.txt": "nothing\n", MANIFEST: '{"files": {}}'})
    put(trial.home / ".claude/settings.json", {"note": "my_red_car"})
    assert _plan(trial, "check", exit_code=1)[0]["output_state"] == "names_left"
    path = "~/.claude/settings.json"
    if by == "keep":
        trial.write_names([NAME], keep={path: "a record"})
    else:
        trial.write_names([NAME], decisions=[{"find": "my_red_car", "new": None, "why": "another car", "path": path}])
    result, plan = _plan(trial, "check", exit_code=0)
    assert result["output_state"] == "nothing_left"
    if by == "decision":
        assert [place["decided"] for place in plan["places"]] == ["keep: another car"]


def test_a_place_has_the_whole_name_that_it_stands_in(trial: RenameTrial) -> None:
    trial.write_names([NAME], decisions=[_decision("my_red_car", "my_blue_van")])
    trial.commit({"notes.txt": "one\ntake my_red_car home\n", MANIFEST: '{"files": {}}'})
    [place] = _plan(trial, "plan", exit_code=0)[1]["places"]
    assert (place["line"], place["longer_name"], place["decided"]) == (2, "my_red_car", "change")
    assert "take my_red_car home" in place["context"]


@pytest.mark.parametrize("name", ["my-red-car", "nn-my-red-car-2"])
def test_a_place_has_the_whole_name_when_hyphens_join_it(trial: RenameTrial, name: str) -> None:
    trial.write_names([{"old": "red-car", "new": "blue-van", "kind": "name"}])
    trial.commit({"notes.txt": f"take {name} home\n", MANIFEST: '{"files": {}}'})
    [place] = _plan(trial, "plan", exit_code=1)[1]["undecided"]
    assert place["longer_name"] == name


def test_plan_names_two_files_that_would_get_one_path(checkout: RenameTrial) -> None:
    checkout.commit({"src/blue_van/main.py": "another file\n"})
    _, plan = _plan(checkout, "plan", exit_code=None)
    assert "src/blue_van/main.py" in str(plan["collisions"])


def test_files_that_git_does_not_track_are_not_searched(trial: RenameTrial) -> None:
    trial.commit({"notes.txt": "nothing\n", MANIFEST: '{"files": {}}'})
    loose = put(trial.repo / "loose/red_car.txt", "red_car\n")
    assert _plan(trial, "check", exit_code=0)[0]["output_state"] == "nothing_left"
    assert trial.run("apply_repo")["changed"] is False
    assert loose.read_text() == "red_car\n"


def test_apply_repo_keeps_what_is_no_name(trial: RenameTrial) -> None:
    """Line ends, bytes that are no text, the right to run a file, and a last line without a line break."""
    trial.commit({MANIFEST: '{"files": {}}'})
    folder = trial.repo / "src/red_car"
    folder.mkdir(parents=True)
    (folder / "windows.txt").write_bytes(b"red_car\r\nand red_car")
    (folder / "picture.png").write_bytes(b"\x89PNG\0red_car\xff")
    put(folder / "run.sh", "#!/bin/sh\necho red_car\n").chmod(0o755)
    (trial.repo / "link").symlink_to("src/red_car/run.sh")
    trial.commit({})
    result = trial.run("apply_repo")
    assert (result["output_state"], result["files_moved"]) == ("applied", 3)
    new = trial.repo / "src/blue_van"
    assert (new / "windows.txt").read_bytes() == b"blue_van\r\nand blue_van"
    assert (new / "picture.png").read_bytes() == b"\x89PNG\0red_car\xff"
    assert (new / "run.sh").read_text() == "#!/bin/sh\necho blue_van\n"
    assert (new / "run.sh").stat().st_mode & 0o111 == 0o111
    assert str((trial.repo / "link").readlink()) == "src/blue_van/run.sh"


def test_the_current_folder_is_the_checkout_without_repo(checkout: RenameTrial) -> None:
    done = checkout.raw_command("apply_repo", str(checkout.names_file), "--home", str(checkout.home), home=checkout.real_home, new_python=True)
    assert json.loads(done.stdout)["output_state"] == "applied"
    assert _files(checkout)["src/other.py"] == "import blue_van\n"


@pytest.mark.parametrize("wrong", [["plan", "NAMES"], ["check", "NAMES"], ["plan", "-", "--plan_file", "PLAN", "--docs_file", "-"]])
def test_wrong_usage_of_plan_and_check(checkout: RenameTrial, wrong: list[str]) -> None:
    given = {"NAMES": str(checkout.names_file), "PLAN": str(checkout.plan_file)}
    folders = ["--home", str(checkout.home), "--repo", str(checkout.repo)]
    done = checkout.raw_command(*(given.get(word, word) for word in wrong), *folders, home=checkout.real_home, stdin="{}")
    assert (done.returncode, done.stdout) == (2, "")
    assert "usage" in done.stderr
    assert not checkout.plan_file.exists()
