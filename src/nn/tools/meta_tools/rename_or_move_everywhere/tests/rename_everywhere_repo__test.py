"""rename_or_move_everywhere in the checkout and docs-export.json: what counts as an old name, moves, refusals, plan and check."""

from __future__ import annotations

import json

import pytest

from nn.tools.meta_tools.rename_or_move_everywhere.tests.rename_trial__common import AGENTS_DOC, NAME, Json, RenameTrial, git, put, snapshot

MANIFEST = "src/nn/PIA/prose_info/docs_export/docs_export_manifest.json"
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


def test_names_that_swap_are_replaced_once(trial: RenameTrial) -> None:
    trial.write_names([{"old": "left", "new": "right", "kind": "name"}, {"old": "right", "new": "left", "kind": "name"}])
    trial.commit({"notes.txt": "src/left/a and src/right/b", MANIFEST: '{"files": {}}'})
    result = trial.run("apply_repo")
    assert _files(trial)["notes.txt"] == "src/right/a and src/left/b"
    assert "once" in str(result["warnings"])  # a second run would swap them back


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


def test_files_and_folders_move_and_exports_keep_their_text(checkout: RenameTrial) -> None:
    result = checkout.run("apply_repo")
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


def test_another_staged_workflow_is_not_overwritten(checkout: RenameTrial) -> None:
    checkout.commit({".github/workflows/red_car.yml": "run: red_car\n", ".github/workflows-staged/blue_van.yml": "run: something else\n"})
    before = snapshot(checkout.repo)
    result = checkout.run("apply_repo", exit_code=1)
    assert (result["output_state"], result["changed"]) == ("refused", False)
    assert "blue_van.yml" in " ".join(result["reasons"])
    assert snapshot(checkout.repo) == before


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


def test_exports_later_belongs_to_apply_repo(checkout: RenameTrial) -> None:
    done = checkout.command("apply_export_config", "--exports_later")
    assert (done.returncode, done.stdout) == (2, "")


# docs-export.json


def test_export_paths_change_and_retired_files_stay(trial: RenameTrial) -> None:
    old = {AGENTS_DOC: "AGENTS.md", "design": "src/red_car/docs/red_car__HLD.md"}
    path = trial.write_export_config(old, retired_files=["src/red_car/gone.md"])
    before = path.read_text()
    result = trial.run("apply_export_config")
    assert (result["output_state"], result["changed"]) == ("applied", True)
    config = json.loads(path.read_text())
    assert config["doc_export_map"] == {AGENTS_DOC: "AGENTS.md", "design": "src/blue_van/docs/blue_van__HLD.md"}
    assert "src/red_car/gone.md" in config["retired_files"]
    assert "src/blue_van/gone.md" not in config["retired_files"]
    assert trial.run("apply_export_config")["changed"] is False
    assert trial.run("undo")["output_state"] == "undone"
    assert json.loads(path.read_text()) == json.loads(before)


@pytest.mark.parametrize("why", ["exported_and_deleted", "undecided", "two_docs_on_one_path"])
def test_an_export_config_that_cannot_be_right_is_refused(trial: RenameTrial, why: str) -> None:
    exported = "src/my_red_car/a.md" if why == "undecided" else "src/red_car/a.md"
    retired = ["src/blue_van/a.md"] if why == "exported_and_deleted" else []
    second = {"b": "src/blue_van/a.md"} if why == "two_docs_on_one_path" else {}
    path = trial.write_export_config({AGENTS_DOC: "AGENTS.md", "a": exported} | second, retired_files=retired)
    before = path.read_text()
    result = trial.run("apply_export_config", exit_code=1)
    assert (result["output_state"], result["changed"]) == ("refused", False)
    assert path.read_text() == before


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


def test_open_pull_requests_that_the_rename_touches_are_listed(checkout: RenameTrial) -> None:
    entry = {"number": 41, "title": "A change", "headRefName": "someone/work", "files": [{"path": "src/red_car/main.py"}]}
    put(checkout.pull_requests, [entry, entry | {"number": 42, "files": [{"path": "README.md"}]}])
    result, plan = _plan(checkout, "plan", exit_code=0)
    assert result["pull_requests"] == [41]
    assert [(p["number"], p["branch"]) for p in plan["pull_requests"]] == [(41, "someone/work")]
