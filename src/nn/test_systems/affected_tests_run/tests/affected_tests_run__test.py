"""Tests of affected_tests_run, written from section 7 of test_systems__contract. git is real, and pytest is always a fake.

The files of the temporary repository have made-up names, because a real file that is named here counts as tested by this file.
"""

from __future__ import annotations

import contextlib
import importlib
import json
import os
import pwd
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Self

import pytest

import nn
from nn.test_systems.affected_tests_run.affected_tests_run import main

CODE = "src/nn/test_systems/affected_tests_run/affected_tests_run.py"
ZOO = "src/nn/zoo/"
TESTS = "src/nn/zoo/tests/"
FAR = "src/nn/zoo_far/"
START = "src/nn/zoo_start/"
GDOCS = "src/nn/tools/gdocs_tools/nn_gdocs/"
BOTH = GDOCS + "zoo_gdocs.py"  # NN's named__test.py names it, so a change to it starts both pytest runs.
SKILL = ".agents/skills/zoo/SKILL.md"  # zoo_reader.py, which prompt__test.py imports, holds this whole path.

TEST_FILES = {
    TESTS + "whole__test.py": "import nn.zoo.zoo_whole\n",
    TESTS + "from_package__test.py": "from nn.zoo import (\n    zoo_first,  # the old one (see notes)\n    zoo_from_package as other,\n)\n",
    TESTS + "from_module__test.py": "from nn.zoo.zoo_from_module import x\n",
    TESTS + "inside__test.py": "def test_x():\n    from nn.zoo import zoo_inside\n",
    TESTS + "backslash__test.py": "from nn.zoo import \\\n    zoo_backslash\n",
    TESTS + "relative__test.py": "from nn.zoo import zoo_relative\n",
    TESTS + "started__test.py": 'COMMAND = "python -m nn.zoo_program.zoo_started --now"\n',
    TESTS
    + "named__test.py": 'NAMES = "zoo_table.json zoo_script.py zoo_notes.md zoo_gdocs.py zoo_linked.service zoo_linked.timer __init__.py __main__.py conftest.py README.md SKILL.md"\n',
    TESTS + "accent__test.py": 'NAME = "zoo_café.json"\n',
    TESTS + "space__test.py": 'NAME = "zoo list.json"\n',
    TESTS + "index__test.py": 'NAMES = "zoo_index.json zoo_list.json"\n',
    TESTS + "catalog__test.py": 'NAME = "zoo_catalog.toml"\n',
    TESTS + "prompt__test.py": "from nn.zoo import zoo_reader\n",
    TESTS + "circle__test.py": "from nn.zoo import zoo_left\n",
    TESTS + "brace__test.py": 'def test_x():\n    name = f"nn.zoo_start.zoo_pre_{1}"\n',
    TESTS + "dot__test.py": "from nn.zoo.tests import zoo_helper\n",
    TESTS + "outside__test.py": "from nn.zoo import zoo_outside\n",
    START + "tests/other__test.py": "def test_x():\n    pass\n",
    "src/nn/zoo_den/tests/den__test.py": "def test_x():\n    pass\n",
}


def _settings(tests: list[list[str]], selection: str) -> str:
    settings = {"main_branch": "main", "worktrees": "../zoo", "setup": [], "checks": [], "tests": tests, "required_test": tests[0][1]}
    return json.dumps(settings | {"test_selection": selection})


SETTINGS_FILE = "project_settings.json"
NN_SETTINGS = _settings([["", "zoo test"]], "NN_tests_by_links")
OTHER_FILES = {
    SETTINGS_FILE: NN_SETTINGS,
    "pyproject.toml": "",
    "uv.lock": "",
    ".python-version": "3.12\n",
    ".github/workflows/zoo.yml": "",
    ".gitignore": "zoo_ignored/\n",
    "src/nn/__init__.py": "",
    "src/conftest.py": "",
    "src/nn/conftest.py": "",
    CODE: "",
    ZOO + "__init__.py": "",
    ZOO + "zoo_whole.py": "x = 1\n",
    ZOO + "zoo_first.py": "",
    ZOO + "zoo_from_package.py": "",
    ZOO + "zoo_outside.py": 'START = "nn.zoo_start."\n',  # Not in a tests/ directory, so this start of a name is no link.
    TESTS + "zoo_helper.py": 'START = "nn.zoo_start."\n',
    START + "zoo_pre_one.py": "",
    START + "zoo_two.py": "",
    START + "zoo_sub/zoo_pre_three.py": "",
    ZOO + "zoo_from_module.py": "x = 1\n",
    ZOO + "zoo_inside.py": "",
    ZOO + "zoo_backslash.py": "",
    ZOO + "zoo_relative.py": "from . import zoo_sibling\nfrom .zoo_cousin import x\n",
    ZOO + "zoo_sibling.py": "",
    ZOO + "zoo_cousin.py": "x = 1\n",
    ZOO + "zoo_reader.py": 'PROMPT = "zoo_rules__prompt.md"\nPAGES = "README.md SKILL.md"\n' + f'PATH = "{SKILL}"\n',
    ZOO + "zoo_left.py": "import nn.zoo.zoo_right\n",
    ZOO + "zoo_right.py": "import nn.zoo.zoo_left\n",
    ZOO + "zoo_fixture.py": "",
    ZOO + "zoo_unlinked.py": "",
    "src/nn/zoo_program/__init__.py": "",
    "src/nn/zoo_program/__main__.py": "",
    "src/nn/zoo_program/zoo_started.py": "",
    "src/nn/zoo_den/conftest.py": "from nn.zoo import zoo_fixture\n",
    FAR + "zoo_table.json": '{"zoo": "a table that is long enough for git to see a rename"}\n',
    FAR + "zoo_script.py": "",
    FAR + "zoo_notes.md": "",
    FAR + "zoo_café.json": "",
    FAR + "zoo list.json": "",
    FAR + "zoo_rules__prompt.md": "",
    FAR + "zoo_alone__prompt.md": "",
    FAR + "zoo_alone.md": "",
    FAR + "README.md": "",
    FAR + "SKILL.md": "",
    SKILL: "",
    FAR + "zoo_alone__outside_dependency_test.py": "",
    FAR + "zoo_linked.service": "",
    FAR + "zoo_linked.timer": "",
    FAR + "zoo_alone.service": "",
    "zoo_deploy/zoo_alone.timer": "",
    "zoo_deploy/zoo_deploy.sh": "",
    "experiments/zoo_trial.py": "",
    BOTH: "",
    GDOCS + "pyproject.toml": "",
    GDOCS + "tests/zoo_gdocs__test.py": "",
}


def _names(*names: str) -> list[str]:
    return sorted(f"{TESTS}{name}__test.py" for name in names)


class Repo:
    def __init__(self, top: Path):
        self.top = top

    def git(self, *arguments: str) -> str:
        command = ["git", "-c", "user.name=zoo", "-c", "user.email=zoo@example.com", *arguments]
        return subprocess.run(command, cwd=self.top, check=True, capture_output=True, text=True).stdout.strip()

    def write(self, name: str, text: str = "# changed\n") -> None:
        path = self.top / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def commit(self) -> str:
        self.git("add", "--all")
        self.git("commit", "--quiet", "--message", "zoo")
        return self.git("rev-parse", "HEAD")

    def commit_on_main(self, files: dict[str, str]) -> None:
        for name, text in files.items():
            self.write(name, text)
        self.git("update-ref", "refs/remotes/origin/main", self.commit())

    def contents(self) -> dict[str, bytes]:
        files = (path for path in self.top.rglob("*") if path.is_file())
        return {str(path): path.read_bytes() for path in files if ".git" not in path.relative_to(self.top).parts}


class FakeRun:
    """Passes git on to the real one. nn, gdocs and others are what each pytest run does: an exit code, or an exception to raise.

    others is the run of NN's tests that leaves some out with --ignore. failing has the names that each pytest run records as failed.
    commands leaves out -o cache_dir=FOLDER, which is checked here for every pytest run.
    """

    def __init__(self, nn: int | Exception = 0, gdocs: int | Exception = 0, others: int | Exception = 0, failing: dict[str, list[str]] | None = None):
        self.failing = failing or {}
        self.outcomes = {"nn": nn, "gdocs": gdocs, "others": others}
        self.started: list[str] = []
        self.commands: dict[str, list[str]] = {}
        self.folders: dict[str, Path] = {}
        self.temporary: dict[str, Path] = {}

    @staticmethod
    def which(command: list[str]) -> str:
        if command[0] == "uv":
            return "gdocs"
        return "others" if any(part.startswith("--ignore") for part in command) else "nn"

    def __call__(self, command, **kwargs):
        command = [str(part) for part in command]
        if Path(command[0]).name == "git":
            assert "fetch" not in command
            return subprocess.run(command, check=False, **kwargs)
        assert "pytest" in command, command
        which = self.which(command)
        self.started.append(which)
        after_pytest = command.index("pytest") + 1
        option, cache = command[after_pytest : after_pytest + 2]
        assert option == "-o" and cache.startswith("cache_dir="), command
        self.commands[which] = command[:after_pytest] + command[after_pytest + 2 :]
        self.folders[which] = Path(kwargs["cwd"])
        self.temporary[which] = Path(kwargs["env"]["PYTEST_DEBUG_TEMPROOT"])
        assert self.temporary[which].is_dir()
        cache_folder = Path(cache.removeprefix("cache_dir="))
        assert cache_folder.is_relative_to(self.temporary[which])
        if which in self.failing:
            record = cache_folder / "v" / "cache" / "lastfailed"
            record.parent.mkdir(parents=True)
            record.write_text(json.dumps(dict.fromkeys(self.failing[which], True)), encoding="utf-8")
        (self.temporary[which] / "left_behind").write_text("x", encoding="utf-8")
        assert kwargs["timeout"] == 20 * 60
        outcome = self.outcomes[which]
        if isinstance(outcome, Exception):
            raise outcome
        return subprocess.CompletedProcess(command, outcome)


class SlowRun(FakeRun):
    """A FakeRun with a clock of its own: each pytest run takes the seconds given for it, and each git command 1000."""

    def __init__(self, seconds: dict[str, float], **outcomes: int | Exception):
        super().__init__(**outcomes)
        self.seconds = seconds
        self.now = 5000.0

    def __call__(self, command, **kwargs):
        if "pytest" in command:
            self.now += self.seconds[self.which(command)]
        else:
            self.now += 1000
        return super().__call__(command, **kwargs)


@pytest.fixture(scope="session")
def first_repo(tmp_path_factory) -> Path:
    repo = Repo(tmp_path_factory.mktemp("first") / "repo")
    for name, text in {**TEST_FILES, **OTHER_FILES}.items():
        repo.write(name, text)
    repo.git("init", "--quiet", "--initial-branch=zoo_branch")
    repo.commit()
    repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
    return repo.top


@pytest.fixture
def repo(first_repo: Path, tmp_path: Path) -> Repo:
    shutil.copytree(first_repo, tmp_path / "repo")
    return Repo(tmp_path / "repo")


@pytest.fixture
def start(repo: Repo, capsys):
    def _start(*arguments: str, fake: FakeRun | None = None, folder: Path | None = None, code: Path | None = None, **turn) -> tuple[int, dict]:
        exit_code = main(list(arguments), folder=folder or repo.top, code=code or repo.top / CODE, run=fake or FakeRun(), **turn)
        captured = capsys.readouterr()
        out = json.loads(captured.out)
        assert all((field in out) == ("results" in out) for field in ("warnings", "failed_test_count", "failed_tests")), out
        if out["output_state"] == "passed":
            assert (out["failed_test_count"], out["failed_tests"]) == (0, [])
        states = {"passed": 0, "nothing_to_run": 0, "planned": 0, "failed": 1, "error": 2}
        assert exit_code == states[out["output_state"]], out
        if exit_code:
            assert len(captured.err.strip().splitlines()) == 1 and "Traceback" not in captured.err, captured.err
        if exit_code == 2:
            assert out["reasons"]
        else:
            assert bool(out["reasons"]) == out["all_tests"], out
            assert out["dry_run"] == ("--dry-run" in arguments)
        return exit_code, out

    return _start


@pytest.fixture
def plan(start):
    """Starts a dry run, checks that it starts no pytest, and returns its output."""

    def _plan(*arguments: str, **kwargs) -> dict:
        fake = FakeRun()
        _, out = start(*arguments, "--dry-run", fake=fake, **kwargs)
        assert not fake.started
        assert "results" not in out
        something = out["test_files"] or out["nn_gdocs_tests"]
        assert out["output_state"] == ("planned" if something else "nothing_to_run"), out
        if something:
            assert out["would_run"] == [*out["test_files"], *(["nn_gdocs"] if out["nn_gdocs_tests"] else [])]
        return out

    return _plan


# Which changes count.


def test_no_change_runs_nothing(repo, start):
    fake = FakeRun()
    _, out = start(fake=fake)
    assert (out["output_state"], out["changed_file_count"], out["test_files"], out["all_tests"]) == ("nothing_to_run", 0, [], False)
    assert out["base_sha"] == repo.git("rev-parse", "HEAD")
    assert out["nn_test_file_count"] == len(TEST_FILES)
    assert not fake.started


@pytest.mark.parametrize("how", ["edited", "staged", "committed", "deleted", "deleted and committed"])
def test_each_way_to_change_a_file_counts(repo, plan, how):
    if "deleted" in how:
        (repo.top / ZOO / "zoo_whole.py").unlink()
    else:
        repo.write(ZOO + "zoo_whole.py")
    if how == "staged":
        repo.git("add", "--all")
    if "committed" in how:
        repo.commit()
    out = plan()
    assert (out["test_files"], out["all_tests"], out["changed_file_count"]) == (_names("whole"), False, 1)


def test_new_files_count_from_any_folder_unless_ignored(repo, plan):
    repo.write("src/nn/zoo_new/new__test.py")
    repo.write("zoo_ignored/zoo_new.py")
    out = plan(folder=repo.top / TESTS)
    assert (out["test_files"], out["changed_file_count"]) == (["src/nn/zoo_new/new__test.py"], 1)


def test_a_renamed_file_counts_under_both_names(repo, plan):
    repo.git("mv", FAR + "zoo_table.json", ZOO + "zoo list.json")
    repo.commit()
    out = plan()
    assert (out["test_files"], out["all_tests"], out["changed_file_count"]) == (_names("named", "space"), False, 2)


def test_only_the_branchs_own_changes_count(repo, plan):
    left_main = repo.git("rev-parse", "HEAD")
    repo.write("pyproject.toml")
    repo.git("update-ref", "refs/remotes/origin/main", repo.commit())
    repo.git("reset", "--quiet", "--hard", left_main)
    repo.write(ZOO + "zoo_whole.py")
    first = repo.commit()
    repo.write(ZOO + "zoo_inside.py")
    repo.commit()
    out = plan()
    assert (out["test_files"], out["base_sha"]) == (_names("whole", "inside"), left_main)
    out = plan("--base", "HEAD~1")
    assert (out["test_files"], out["base_sha"]) == (_names("inside"), first)


# Which test files run.


@pytest.mark.parametrize(
    ("changed", "tests"),
    [
        (ZOO + "zoo_from_package.py", _names("from_package")),
        (ZOO + "zoo_from_module.py", _names("from_module")),
        (ZOO + "zoo_inside.py", _names("inside")),
        (ZOO + "zoo_backslash.py", _names("backslash")),
        (ZOO + "zoo_sibling.py", _names("relative")),
        (ZOO + "zoo_cousin.py", _names("relative")),
        ("src/nn/zoo_program/zoo_started.py", _names("started")),
        ("src/nn/zoo_program/__init__.py", _names("started")),
        ("src/nn/zoo_program/__main__.py", _names("started")),
        (FAR + "zoo_table.json", _names("named")),
        (FAR + "zoo_script.py", _names("named")),
        (FAR + "zoo_notes.md", _names("named")),
        (FAR + "zoo_linked.service", _names("named")),
        (FAR + "zoo_linked.timer", _names("named")),
        (FAR + "zoo_café.json", _names("accent")),
        (FAR + "zoo list.json", _names("space")),
        (FAR + "zoo_rules__prompt.md", _names("prompt")),
        (ZOO + "zoo_right.py", _names("circle")),
        ("src/nn/zoo_den/conftest.py", ["src/nn/zoo_den/tests/den__test.py"]),
        (ZOO + "zoo_fixture.py", ["src/nn/zoo_den/tests/den__test.py"]),
        (TESTS + "whole__test.py", _names("whole")),
        (START + "zoo_pre_one.py", _names("brace", "dot")),
        (START + "zoo_two.py", _names("dot")),
        (START + "zoo_sub/zoo_pre_three.py", _names("dot")),
        (START + "tests/other__test.py", [START + "tests/other__test.py"]),
    ],
)
def test_a_link_leads_to_exactly_the_right_tests(repo, plan, changed, tests):
    repo.write(changed)
    out = plan()
    assert (out["test_files"], out["all_tests"], out["nn_gdocs_tests"]) == (tests, False, False)


def test_new_files_with_an_accent_or_a_space_are_linked(repo, plan):
    repo.write(ZOO + "zoo_café.json")
    repo.write(ZOO + "zoo list.json")
    assert plan()["test_files"] == _names("accent", "space")


def test_a_deleted_test_file_is_not_run(repo, plan):
    (repo.top / TESTS / "whole__test.py").unlink()
    out = plan()
    assert (out["test_files"], out["all_tests"], out["nn_test_file_count"]) == ([], False, len(TEST_FILES) - 1)


@pytest.mark.parametrize(
    "changed",
    [
        ["pyproject.toml"],
        ["uv.lock"],
        [".python-version"],
        ["src/conftest.py"],
        ["src/nn/conftest.py"],
        [".github/workflows/zoo.yml"],
        [FAR + "zoo_alone__prompt.md"],
        [ZOO + "zoo_unlinked.py", "zoo_deploy/zoo_deploy.sh"],
        ["src/zoo_new.py", "src/nn_zoo/zoo_new.py"],  # New files outside src/nn/.
    ],
)
def test_all_tests_run_and_reasons_name_each_cause(repo, plan, changed):
    repo.write(ZOO + "zoo_whole.py")  # This one has a test, so it isn't a cause.
    for name in changed:
        repo.write(name)
    out = plan()
    assert out["all_tests"] and out["test_files"] == sorted(TEST_FILES)
    assert all(name in str(out["reasons"]) for name in changed)
    assert "zoo_whole" not in str(out["reasons"])


@pytest.mark.parametrize(
    "changed",
    [
        FAR + "zoo_alone.md",
        FAR + "README.md",  # A test and a module that a test leads to name it, and SKILL.md too.
        FAR + "SKILL.md",
        SKILL,
        FAR + "zoo_alone__outside_dependency_test.py",
        "experiments/zoo_trial.py",
        FAR + "zoo_alone.service",
        "zoo_deploy/zoo_alone.timer",
    ],
)
def test_a_file_that_needs_no_test_runs_nothing(repo, plan, changed):
    repo.write(changed)
    out = plan()
    assert (out["output_state"], out["changed_file_count"]) == ("nothing_to_run", 1)


# Added and deleted files.

PROMPT = FAR + "zoo_alone__prompt.md"
ADDED = FAR + "zoo_né.json"


def _delete(repo: Repo, name: str) -> None:
    (repo.top / name).unlink()


def _add_and_edit_later(repo: Repo) -> None:
    repo.write(ADDED)
    repo.commit()
    repo.write(ADDED, "# changed again\n")


@pytest.mark.parametrize(
    "change",
    [
        lambda repo: _delete(repo, PROMPT),
        lambda repo: _delete(repo, ZOO + "zoo_unlinked.py"),
        lambda repo: _delete(repo, FAR + "SKILL.md"),
        lambda repo: repo.write("src/nn/zoo_new/zoo_newer.py"),
        _add_and_edit_later,
    ],
    ids=["prompt deleted", "module deleted", "page deleted that no file names by its whole path", "module added", "added, and edited in a later commit"],
)
def test_an_added_or_deleted_file_without_a_test_runs_nothing(repo, plan, change):
    change(repo)
    out = plan()
    assert (out["output_state"], out["changed_file_count"]) == ("nothing_to_run", 1)


@pytest.mark.parametrize("name", ["zoo_deploy/zoo_deploy.sh", "src/nn/conftest.py"], ids=["outside src/nn/", "always runs all"])
def test_a_deleted_file_that_still_runs_all(repo, plan, name):
    _delete(repo, name)
    out = plan()
    assert out["all_tests"] and out["test_files"] == sorted(TEST_FILES)
    assert name in str(out["reasons"])


def test_a_file_deleted_and_made_again_with_other_text_counts_as_edited(repo, plan):
    repo.commit_on_main({PROMPT: "old\n", FAR + "zoo_index.json": "zoo_alone__prompt.md"})
    _delete(repo, PROMPT)
    repo.commit()
    repo.write(PROMPT, "new\n")
    out = plan()
    assert out["all_tests"] and "zoo_alone__prompt.md" in str(out["reasons"]) and "zoo_index" not in str(out["reasons"])


@pytest.mark.parametrize(
    "change",
    [
        lambda repo: _delete(repo, PROMPT),
        lambda repo: repo.git("mv", PROMPT, FAR + "zoo_other__prompt.md"),
        lambda repo: repo.write(ADDED),
        lambda repo: repo.git("mv", PROMPT, ADDED),
        _add_and_edit_later,
        lambda repo: repo.write(FAR + "zoo_new/README.md"),
    ],
    ids=[
        "deleted",
        "renamed from the name",
        "added",
        "renamed to the name",
        "added, and edited in a later commit",
        "page added that is named by its whole path",
    ],
)
def test_an_unchanged_file_that_names_an_added_or_deleted_one_leads_to_its_tests(repo, plan, change):
    (repo.top / FAR / "zoo_picture.png").write_bytes(b"\x89PNG\xff\xfe\x00")  # Not text, so it can't be read as text.
    repo.commit_on_main(
        {
            PROMPT: "a prompt that is long enough for git to see a rename\n",
            FAR + "zoo_index.json": f'["zoo_alone__prompt.md", "zoo_né.json", "{FAR}zoo_new/README.md"]',
            # It names a file that only counts as changed, and the others without their endings.
            FAR + "zoo_catalog.toml": 'names = "zoo_index.json zoo_alone__prompt zoo_né"\n',
        }
    )
    change(repo)
    out = plan()
    assert (out["test_files"], out["all_tests"], out["nn_gdocs_tests"]) == (_names("index"), False, False)
    assert out["changed_file_count"] == (2 if repo.git("status", "--porcelain").startswith("R") else 1)


@pytest.mark.parametrize(("deleted", "tests"), [(PROMPT, _names("index", "straight")), (SKILL, _names("prompt"))])
def test_a_deleted_file_runs_its_own_tests_and_those_of_the_file_that_names_it(repo, plan, deleted, tests):
    repo.commit_on_main({TESTS + "straight__test.py": 'NAME = "zoo_alone__prompt.md"\n', FAR + "zoo_index.json": "zoo_alone__prompt.md"})
    _delete(repo, deleted)
    out = plan()
    assert (out["test_files"], out["all_tests"]) == (tests, False)


@pytest.mark.parametrize("naming", [FAR + "zoo_orphan.json", FAR + "zoo_orphan__prompt.md", ".github/workflows/zoo.yml"])
def test_a_naming_file_never_makes_all_tests_run_and_is_not_counted(repo, plan, naming):
    repo.commit_on_main({naming: "zoo_alone__prompt.md\n"})
    _delete(repo, PROMPT)
    out = plan()
    assert (out["output_state"], out["changed_file_count"]) == ("nothing_to_run", 1)


@pytest.mark.parametrize(
    "naming",
    [FAR + "zoo_notes.md", FAR + "zoo_linked.service", FAR + "zoo_linked.timer", "experiments/zoo_list.json", GDOCS + "zoo_list.json"],
)
def test_a_naming_file_of_a_kind_that_needs_no_test_does_not_count(repo, plan, naming):
    repo.commit_on_main({naming: "zoo_alone__prompt.md\n"})  # A test leads to each of these files.
    _delete(repo, PROMPT)
    out = plan()
    assert (out["output_state"], out["nn_gdocs_tests"]) == ("nothing_to_run", False)


@pytest.mark.parametrize("name", ["__init__.py", "__main__.py", "conftest.py", "README.md", "SKILL.md"])
def test_names_that_many_directories_have_lead_to_no_naming_file(repo, plan, name):
    repo.commit_on_main({FAR + "zoo_index.json": name, f"src/nn/zoo_old/{name}": ""})
    _delete(repo, f"src/nn/zoo_old/{name}")
    repo.write(f"src/nn/zoo_new/{name}")
    out = plan()
    assert (out["output_state"], out["test_files"], out["changed_file_count"]) == ("nothing_to_run", [], 2)


def test_a_file_that_names_an_edited_one_does_not_count(repo, plan):
    repo.commit_on_main({FAR + "zoo_index.json": "zoo_whole.py"})
    repo.write(ZOO + "zoo_whole.py")
    assert plan()["test_files"] == _names("whole")


# Running the tests.


def test_how_both_pytests_are_started(repo, start):
    repo.write(BOTH)
    repo.write(ZOO + "zoo_whole.py")
    before = repo.contents()
    status = repo.git("status", "--porcelain")
    fake = FakeRun()
    _, out = start("--", "--tb=line", "-x", fake=fake, folder=repo.top / TESTS)
    assert (out["output_state"], out["test_files"], out["nn_gdocs_tests"]) == ("passed", _names("named", "whole"), True)
    assert out["results"] == {"nn": "passed", "nn_gdocs": "passed"}
    assert fake.started == ["nn", "gdocs"]
    assert fake.commands["nn"] == [sys.executable, "-m", "pytest", "-q", "-n", "2", *_names("named", "whole"), "--tb=line", "-x"]
    assert fake.commands["gdocs"] == ["uv", "run", "--frozen", "pytest", "-q", "src", "tests", "--tb=line", "-x"]
    assert fake.folders == {"nn": repo.top, "gdocs": repo.top / GDOCS}
    assert fake.temporary["nn"] != fake.temporary["gdocs"]
    assert not any(path.exists() for path in fake.temporary.values())
    assert (repo.contents(), repo.git("status", "--porcelain")) == (before, status)


@pytest.mark.parametrize("free", [9 * 1024**3, 0], ids=["enough space", "none"])
def test_the_temporary_folders_are_in_memory_when_it_has_space(repo, start, tmp_path, monkeypatch, free):
    memory, usual = Path("/dev/shm"), tmp_path / "usual"
    if free and not os.access(memory, os.W_OK):
        pytest.skip("there is no /dev/shm here")
    usual.mkdir()
    repo.write(ZOO + "zoo_whole.py")
    fake = FakeRun()
    with monkeypatch.context() as patch:
        # This test's own run may have its temporary folder in memory already.
        patch.setenv("TMPDIR", str(usual))
        patch.setattr(tempfile, "tempdir", str(usual))
        patch.setattr(os, "statvfs", lambda path: SimpleNamespace(f_frsize=1, f_bsize=1, f_blocks=10**12, f_bfree=free, f_bavail=free, f_flag=0))
        start("--then-others", fake=fake)
    assert set(fake.temporary) == {"nn", "others", "gdocs"}
    for folder in fake.temporary.values():
        assert folder.is_relative_to(memory if free else usual) and folder.is_relative_to(usual) == (not free)
        assert not folder.exists()


SLOW_TEST = """
import os, time
from pathlib import Path
def test_slow(tmp_path):
    part = Path(__file__).with_name("part")
    part.write_text("\\n".join([os.environ["PYTEST_DEBUG_TEMPROOT"], str(Path.home()), str(tmp_path)]))
    part.rename(part.with_name("started"))
    time.sleep(60)
"""
# Python runs a sitecustomize.py on PYTHONPATH at its start. With no space in memory, every folder is made in the usual one.
FULL_DISK = """
import os
from types import SimpleNamespace
from typing import Self
os.statvfs = lambda path: SimpleNamespace(f_frsize=1, f_bsize=1, f_blocks=10**12, f_bfree=0, f_bavail=0, f_flag=0)
"""


def _copy_own_code(repo: Repo) -> None:
    """Copy this command, the NN modules that are imported in this run, which include all that it needs, and both conftest.py files."""
    source = Path(nn.__file__).parents[1]
    for name in ("test_run_turn", "project_tests_run"):  # main may import these only when it needs them
        importlib.import_module(f"nn.test_systems.affected_tests_run.{name}")
    imported = [Path(module.__file__) for name, module in list(sys.modules.items()) if name.split(".")[0] == "nn" and getattr(module, "__file__", None)]
    own = [source / "conftest.py", source / "nn" / "conftest.py", (source.parent / CODE).with_name("__main__.py")]
    for path in {*imported, *own}:
        if path.is_relative_to(source) and "tests" not in path.parts[len(source.parts) :]:
            repo.write(f"src/{path.relative_to(source)}", path.read_text(encoding="utf-8"))


def _unix_user() -> str | None:
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except KeyError:  # as in a container without this user
        return None


class RealCommand:
    """The real command and the real pytest, in a repository that holds a copy of the command's code. For the command, the merge gate always tests.

    With settings of another project, the command runs that project's test commands in place of pytest.
    """

    def __init__(self, folder: Path, settings: str = NN_SETTINGS, **environment: str):
        self.repo, start, self.usual = Repo(folder / "repo"), folder / "start", folder / "usual"
        _copy_own_code(self.repo)
        self.repo.write(SETTINGS_FILE, settings)
        self.repo.git("init", "--quiet", "--initial-branch=zoo_branch")
        self.repo.commit()
        self.repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.repo.write(TESTS + "whole__test.py", SLOW_TEST)
        start.mkdir()
        self.usual.mkdir()
        (start / "sitecustomize.py").write_text(FULL_DISK, encoding="utf-8")
        (start / "pgrep").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        (start / "pgrep").chmod(0o755)
        kept = {name: value for name, value in os.environ.items() if not name.startswith("PYTEST_")}
        paths = {"TMPDIR": str(self.usual), "PYTHONPATH": f"{start}:{self.repo.top / 'src'}", "PATH": f"{start}:{os.environ['PATH']}"}
        self.out, self.err = folder / "out", folder / "err"
        command = [sys.executable, "-m", "nn.test_systems.affected_tests_run"]
        with self.out.open("w") as out, self.err.open("w") as err:
            self.run = subprocess.Popen(command, cwd=self.repo.top, env=kept | paths | environment, stdout=out, stderr=err, start_new_session=True)
        self.test_started = self.repo.top / TESTS / "started"

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(self.run.pid, signal.SIGKILL)
        self.run.wait()

    def wait_until(self, happened: Callable[[], bool]) -> None:
        deadline = time.monotonic() + 30
        while not happened():
            assert self.run.poll() is None and time.monotonic() < deadline, self.err.read_text()[-300:]
            time.sleep(0.05)


@pytest.mark.parametrize("whole_group", [True, False], ids=["every process", "the command alone"])
def test_sigterm_leaves_no_temporary_folder_and_exits_2_without_a_result(tmp_path, whole_group):
    # A run that a test starts, as this one, doesn't wait for the merge gate.
    with RealCommand(tmp_path, PYTEST_CURRENT_TEST="zoo") as real:
        real.wait_until(real.test_started.exists)
        folder, home, test_folder = map(Path, real.test_started.read_text().splitlines())
        assert folder.is_dir() and folder.is_relative_to(real.usual)
        assert home.is_relative_to(folder) and test_folder.is_relative_to(folder)
        os.killpg(real.run.pid, signal.SIGTERM) if whole_group else real.run.terminate()
        assert real.run.wait(timeout=10) == 2
        assert list(real.usual.iterdir()) == []
        assert real.out.read_text() == ""


def _is_running(process: int) -> bool:
    """Whether the process still runs. One that has ended may stay as a zombie until its parent looks at it."""
    done = subprocess.run(["ps", "-o", "stat=", "-p", str(process)], capture_output=True, text=True, check=False)
    return bool(done.stdout.strip()) and not done.stdout.strip().startswith("Z")


# The command writes its own process ID and that of a program that it started, and goes on.
OTHER_PROJECT = _settings([["", f"cd {TESTS}; sleep 60 & echo $$ $! > part; mv part started; wait"]], "all")


def _stop_many_times(run: subprocess.Popen) -> None:
    """Send SIGTERM until the command has ended. Two signals, as from timeout 60 uv run ..., seldom meet the moment that did harm: many at once do."""
    deadline = time.monotonic() + 5
    while run.poll() is None and time.monotonic() < deadline:
        for _ in range(200):
            run.terminate()
        time.sleep(0.0001)


@pytest.mark.parametrize("stop", [subprocess.Popen.terminate, _stop_many_times], ids=["once", "many times"])
def test_sigterm_ends_the_programs_of_another_project_and_exits_2_without_a_result(tmp_path, stop):
    with RealCommand(tmp_path, OTHER_PROJECT, PYTEST_CURRENT_TEST="zoo") as real:
        real.wait_until(real.test_started.exists)
        processes = [int(number) for number in real.test_started.read_text().split()]
        try:
            assert all(_is_running(process) for process in processes)
            stop(real.run)
            assert real.run.wait(timeout=10) == 2
            deadline = time.monotonic() + 5
            while any(_is_running(process) for process in processes):
                assert time.monotonic() < deadline, "a program of the project still runs"
                time.sleep(0.05)
            assert real.out.read_text() == ""
        finally:
            for process in processes:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(process, signal.SIGKILL)


@pytest.mark.skipif(_unix_user() == "nn-merge-test", reason="the merge gate's own runs don't wait")
@pytest.mark.parametrize("settings", [NN_SETTINGS, OTHER_PROJECT], ids=["NN", "another project"])
def test_the_real_command_waits_for_the_merge_gate(tmp_path, settings):
    with RealCommand(tmp_path, settings) as real:
        real.wait_until(lambda: bool(real.err.read_text()))
        time.sleep(0.2)
        assert real.run.poll() is None and not real.test_started.exists(), real.err.read_text()[-300:]
        assert "20 minutes" in real.err.read_text()


class Turn:
    """What a caller gives main as turn. at_start is called when the run may test."""

    def __init__(self, at_start: Callable[[], object] = lambda: None):
        self.at_start = at_start
        self.turns = 0
        self.is_inside = False

    @contextlib.contextmanager
    def __call__(self):
        self.turns += 1
        self.at_start()
        self.is_inside = True
        try:
            yield
        finally:
            self.is_inside = False


class FakeRunInTurn(FakeRun):
    def __init__(self, turn: Turn, **outcomes: int | Exception):
        super().__init__(**outcomes)
        self.turn = turn

    def __call__(self, command, **kwargs):
        assert self.turn.is_inside or "pytest" not in command, "pytest starts only in a turn"
        return super().__call__(command, **kwargs)


@pytest.mark.parametrize("outcomes", [{}, {"nn": 1}, {"nn": subprocess.TimeoutExpired("pytest", 1200)}], ids=["passed", "failed", "too slow"])
def test_all_pytest_runs_are_in_one_turn(repo, start, outcomes):
    repo.write(BOTH)
    turn = Turn()
    fake = FakeRunInTurn(turn, **outcomes)
    start("--then-others", fake=fake, turn=turn)
    assert "nn" in fake.started and (turn.turns, turn.is_inside) == (1, False)


def test_a_run_that_starts_no_pytest_takes_no_turn(repo, start):
    turn = Turn()
    start(turn=turn)
    repo.write(WHOLE)
    start("--dry-run", turn=turn)
    start("--base", "zoo_missing", turn=turn)
    assert turn.turns == 0


def test_all_tests_run_on_at_most_six_processes_even_with_a_path_for_pytest(repo, start):
    repo.write("uv.lock")
    path = TESTS + "whole__test.py"
    fake = FakeRun()
    _, out = start("--", path, fake=fake)
    assert fake.started == ["nn"]
    assert out["results"] == {"nn": "passed"}
    assert fake.commands["nn"] == [sys.executable, "-m", "pytest", "-q", "-n", "6", "src", path]


def test_a_change_in_nn_gdocs_alone_runs_only_its_tests(repo, start):
    repo.write(GDOCS + "pyproject.toml")
    fake = FakeRun()
    _, out = start(fake=fake)
    assert (out["output_state"], out["test_files"], out["all_tests"], out["nn_gdocs_tests"]) == ("passed", [], False, True)
    assert fake.started == ["gdocs"]
    assert out["results"] == {"nn_gdocs": "passed"}


@pytest.mark.parametrize(
    "change",
    [
        lambda repo: repo.write(ZOO + "zoo_whole.py"),
        lambda repo: _delete(repo, ZOO + "zoo_whole.py"),
        lambda repo: repo.git("mv", ZOO + "zoo_whole.py", ZOO + "zoo_moved.py"),
    ],
    ids=["edited", "deleted", "renamed"],
)
def test_a_change_to_a_file_that_a_symlink_in_nn_gdocs_leads_to_runs_its_tests_too(repo, start, change):
    link, target = repo.top / GDOCS / "src/zoo_shared.py", repo.top / ZOO / "zoo_whole.py"
    link.parent.mkdir()
    link.symlink_to(os.path.relpath(target, link.parent))
    repo.commit_on_main({})
    repo.write(ZOO + "zoo_first.py")
    _, out = start()
    assert (out["test_files"], out["nn_gdocs_tests"]) == (_names("from_package"), False)
    repo.git("checkout", "--quiet", ".")
    change(repo)
    fake = FakeRun()
    _, out = start(fake=fake)
    assert (out["test_files"], out["all_tests"], out["nn_gdocs_tests"]) == (_names("whole"), False, True)
    assert fake.started == ["nn", "gdocs"]


SLOW = subprocess.TimeoutExpired("pytest", 1200)


@pytest.mark.parametrize(
    ("nn", "gdocs", "state", "results"),
    [
        (1, 0, "failed", ("failed", "passed")),
        (0, 1, "failed", ("passed", "failed")),
        (2, 0, "failed", ("failed", "passed")),
        (0, 2, "failed", ("passed", "failed")),
        (5, 0, "error", ("error", "not_run")),
        (SLOW, 0, "error", ("error", "not_run")),
        (FileNotFoundError("zoo"), 0, "error", ("error", "not_run")),
        (-9, 0, "error", ("error", "not_run")),
        (1, 5, "error", ("failed", "error")),
        (0, SLOW, "error", ("passed", "error")),
        (0, FileNotFoundError("uv"), "error", ("passed", "error")),
    ],
)
def test_the_result_of_two_pytest_runs(repo, start, nn, gdocs, state, results):
    repo.write(BOTH)
    fake = FakeRun(nn, gdocs)
    _, out = start(fake=fake)
    assert (out["output_state"], out["results"]) == (state, dict(zip(("nn", "nn_gdocs"), results, strict=True)))
    assert fake.started == (["nn"] if "not_run" in results else ["nn", "gdocs"])
    assert (out["test_files"], out["nn_gdocs_tests"], out["changed_file_count"]) == (_names("named"), True, 1)
    assert not any(path.exists() for path in fake.temporary.values())


FAILED = [TESTS + "whole__test.py::test_b[a b]", TESTS + "whole__test.py::test_a", TESTS + "named__test.py"]  # The last can't be imported.
MANY = [f"tests/zoo__test.py::test_{number}" for number in range(10, 32)]


@pytest.mark.parametrize(
    ("outcomes", "failing", "count", "names"),
    [
        ({"nn": 1, "gdocs": 1}, {"nn": FAILED, "gdocs": MANY[1::-1]}, 5, [*sorted(FAILED), *(GDOCS + name for name in MANY[:2])]),
        ({"nn": 2, "gdocs": 1}, {"nn": FAILED, "gdocs": MANY}, 25, [*sorted(FAILED), *(GDOCS + name for name in MANY[:17])]),
        ({"nn": 1, "gdocs": SLOW}, {"nn": FAILED}, 3, sorted(FAILED)),
        ({"nn": 1, "gdocs": 1}, {"gdocs": MANY[:1]}, 1, [GDOCS + MANY[0]]),
        ({"others": 1}, {"others": FAILED}, 3, sorted(FAILED)),
    ],
    ids=["both", "more than 20", "an error after a failure", "a failure without a record", "one of the others"],
)
def test_the_names_of_the_failed_tests(repo, start, outcomes, failing, count, names):
    repo.write(BOTH)
    _, out = start(*(["--then-others"] if "others" in outcomes else []), fake=FakeRun(**outcomes, failing=failing))
    assert out["output_state"] == ("error" if SLOW in outcomes.values() else "failed")
    assert (out["failed_test_count"], out["failed_tests"]) == (count, names)


def test_after_an_error_reasons_name_the_error_and_then_each_cause(repo, start):
    causes = ["uv.lock", ZOO + "zoo_unlinked.py"]
    for name in causes:
        repo.write(name)
    _, out = start(fake=FakeRun(5))
    assert (out["output_state"], out["all_tests"]) == ("error", True)
    error, *rest = out["reasons"]
    assert not any(name in error for name in causes)
    assert all(name in str(rest) for name in causes)


@pytest.mark.parametrize(
    ("changed", "seconds", "outcomes", "state", "warned"),
    [
        (BOTH, {"nn": 60, "gdocs": 60}, {}, "passed", False),
        (BOTH, {"nn": 60, "gdocs": 60.5}, {}, "passed", True),
        (BOTH, {"nn": 700, "gdocs": 800}, {"nn": 1}, "failed", True),
        (ZOO + "zoo_whole.py", {"nn": 300}, {}, "passed", True),
        (GDOCS + "pyproject.toml", {"gdocs": 300}, {"gdocs": 1}, "failed", True),
        (BOTH, {"nn": 300}, {"nn": 5}, "error", False),
        (BOTH, {"nn": 300, "gdocs": 1200}, {"gdocs": SLOW}, "error", False),
        (ZOO + "zoo_whole.py", {"nn": 40, "others": 40, "gdocs": 40}, {}, "passed", False),
        (ZOO + "zoo_whole.py", {"nn": 50, "others": 50, "gdocs": 50}, {}, "passed", True),
    ],
)
def test_a_warning_only_when_the_pytest_runs_together_took_over_120_seconds(repo, start, monkeypatch, changed, seconds, outcomes, state, warned):
    repo.write(changed)
    options = ["--then-others"] if "others" in seconds else []
    fake = SlowRun(seconds, **outcomes)
    with monkeypatch.context() as patch:
        patch.setattr(time, "monotonic", lambda: fake.now)
        _, out = start(*options, fake=fake)
    assert out["output_state"] == state
    assert len(out["warnings"]) == warned, out
    if warned:
        [warning] = out["warnings"]
        assert "test_systems_manager" in warning
        assert any(abs(float(number) - sum(seconds.values())) <= 1 for number in re.findall(r"\d+(?:\.\d+)?", warning)), warning


def test_pytests_own_output_goes_to_stderr(repo, capfd):
    repo.write(ZOO + "zoo_whole.py")

    def _run(command, **kwargs):
        if "pytest" in command:
            command = [sys.executable, "-c", "print('ZOO-OUTPUT')"]
        return subprocess.run(command, check=False, **kwargs)

    assert main([], folder=repo.top, code=repo.top / CODE, run=_run) == 0
    captured = capfd.readouterr()
    assert json.loads(captured.out)["output_state"] == "passed"
    assert "ZOO-OUTPUT" in captured.err


# With --then-others.


def test_how_the_affected_tests_and_then_the_others_are_started(repo, start):
    repo.write(ZOO + "zoo_whole.py")
    repo.write(ZOO + "zoo_inside.py")
    (repo.top / TESTS / "dot__test.py").unlink()  # It can't run, so it must not be named in a command.
    before = repo.contents()
    affected = _names("inside", "whole")
    fake = FakeRun()
    _, out = start("--then-others", "--", "--tb=line", "-x", fake=fake, folder=repo.top / TESTS)
    assert (out["output_state"], out["test_files"], out["all_tests"]) == ("passed", affected, False)
    assert out["nn_test_file_count"] == len(TEST_FILES) - 1
    assert fake.started == ["nn", "others", "gdocs"]
    pytest_start = [sys.executable, "-m", "pytest", "-q", "-n", "6"]
    assert fake.commands["nn"] == [*pytest_start, *affected, "--tb=line", "-x"]
    assert fake.commands["others"] == [*pytest_start, "src", *(f"--ignore={name}" for name in affected), "--tb=line", "-x"]
    assert fake.commands["gdocs"] == ["uv", "run", "--frozen", "pytest", "-q", "src", "tests", "--tb=line", "-x"]
    assert fake.folders == {"nn": repo.top, "others": repo.top, "gdocs": repo.top / GDOCS}
    assert len(set(fake.temporary.values())) == 3
    assert not any(path.exists() for path in fake.temporary.values())
    assert repo.contents() == before


WHOLE = ZOO + "zoo_whole.py"
IN_GDOCS = GDOCS + "pyproject.toml"


@pytest.mark.parametrize(
    ("changed", "outcomes", "state", "started", "results"),
    [
        # Only NN's tests are affected.
        ([WHOLE], {"nn": 1}, "failed", ["nn"], {"nn": "failed", "nn_others": "not_run", "nn_gdocs": "not_run"}),
        ([WHOLE], {"nn": 5}, "error", ["nn"], {"nn": "error", "nn_others": "not_run", "nn_gdocs": "not_run"}),
        ([WHOLE], {"others": 1}, "failed", ["nn", "others"], {"nn": "passed", "nn_others": "failed", "nn_gdocs": "not_run"}),
        ([WHOLE], {"others": SLOW}, "error", ["nn", "others"], {"nn": "passed", "nn_others": "error", "nn_gdocs": "not_run"}),
        ([WHOLE], {"gdocs": 1}, "failed", ["nn", "others", "gdocs"], {"nn": "passed", "nn_others": "passed", "nn_gdocs": "failed"}),
        ([WHOLE], {"gdocs": 5}, "error", ["nn", "others", "gdocs"], {"nn": "passed", "nn_others": "passed", "nn_gdocs": "error"}),
        # The tests of nn_gdocs are affected too, so they run before the others, and only once.
        ([BOTH], {}, "passed", ["nn", "gdocs", "others"], {"nn": "passed", "nn_gdocs": "passed", "nn_others": "passed"}),
        ([BOTH], {"nn": 1}, "failed", ["nn", "gdocs"], {"nn": "failed", "nn_gdocs": "passed", "nn_others": "not_run"}),
        ([BOTH], {"gdocs": 1}, "failed", ["nn", "gdocs"], {"nn": "passed", "nn_gdocs": "failed", "nn_others": "not_run"}),
        ([BOTH], {"nn": 5}, "error", ["nn"], {"nn": "error", "nn_gdocs": "not_run", "nn_others": "not_run"}),
        ([BOTH], {"gdocs": SLOW}, "error", ["nn", "gdocs"], {"nn": "passed", "nn_gdocs": "error", "nn_others": "not_run"}),
        ([BOTH], {"others": 2}, "failed", ["nn", "gdocs", "others"], {"nn": "passed", "nn_gdocs": "passed", "nn_others": "failed"}),
        ([BOTH], {"others": 5}, "error", ["nn", "gdocs", "others"], {"nn": "passed", "nn_gdocs": "passed", "nn_others": "error"}),
        # All of NN's tests are affected, so there are no others.
        (["uv.lock"], {}, "passed", ["nn", "gdocs"], {"nn": "passed", "nn_gdocs": "passed"}),
        (["uv.lock"], {"nn": 1}, "failed", ["nn"], {"nn": "failed", "nn_gdocs": "not_run"}),
        (["uv.lock", IN_GDOCS], {"nn": 1}, "failed", ["nn", "gdocs"], {"nn": "failed", "nn_gdocs": "passed"}),
    ],
)
def test_the_others_run_only_after_every_affected_test_passed(repo, start, changed, outcomes, state, started, results):
    for name in changed:
        repo.write(name)
    fake = FakeRun(**outcomes)
    _, out = start("--then-others", fake=fake)
    assert (out["output_state"], fake.started, out["results"]) == (state, started, results)
    assert out["nn_gdocs_tests"] == (BOTH in changed or IN_GDOCS in changed)  # Only whether the change affects them.


@pytest.mark.parametrize(
    ("changed", "outcome", "state", "started", "results"),
    [
        (None, 0, "passed", ["nn", "gdocs"], {"nn_others": "passed", "nn_gdocs": "passed"}),
        (FAR + "zoo_alone.md", 1, "failed", ["nn"], {"nn_others": "failed", "nn_gdocs": "not_run"}),
        (IN_GDOCS, 0, "passed", ["gdocs", "nn"], {"nn_gdocs": "passed", "nn_others": "passed"}),
    ],
)
def test_when_no_nn_test_is_affected_all_of_them_are_others(repo, start, changed, outcome, state, started, results):
    if changed:
        repo.write(changed)
    fake = FakeRun(nn=outcome)  # Nothing is left out with --ignore, so the fake calls this run nn.
    _, out = start("--then-others", fake=fake)
    assert (out["output_state"], fake.started, out["results"]) == (state, started, results)
    assert (out["test_files"], out["all_tests"]) == ([], False)
    assert fake.commands["nn"] == [sys.executable, "-m", "pytest", "-q", "-n", "6", "src"]


def test_no_others_when_links_lead_to_every_test_file(repo, start):
    for name, text in TEST_FILES.items():
        repo.write(name, text + "# changed\n")
    fake = FakeRun()
    _, out = start("--then-others", fake=fake)
    assert (out["output_state"], out["all_tests"], out["test_files"]) == ("passed", False, sorted(TEST_FILES))
    assert fake.started == ["nn", "gdocs"]
    assert fake.commands["nn"][4:] == ["-n", "6", *sorted(TEST_FILES)]
    assert out["results"] == {"nn": "passed", "nn_gdocs": "passed"}


@pytest.mark.parametrize(("changed", "tests"), [(None, []), (WHOLE, _names("whole"))])
def test_a_dry_run_with_then_others_is_always_planned(repo, start, changed, tests):
    if changed:
        repo.write(changed)
    fake = FakeRun()
    _, out = start("--then-others", "--dry-run", fake=fake)
    assert (out["output_state"], out["test_files"], out["would_run"]) == ("planned", tests, tests)
    assert "results" not in out and not fake.started


def test_then_others_counts_the_changes_from_the_base(repo, start):
    repo.write(ZOO + "zoo_inside.py")
    base = repo.commit()
    repo.write(WHOLE)
    repo.commit()
    fake = FakeRun()
    _, out = start("--base", "HEAD^", "--then-others", fake=fake)
    assert (out["base_sha"], out["test_files"]) == (base, _names("whole"))
    assert fake.commands["others"][-1] == f"--ignore={TESTS}whole__test.py"


@pytest.mark.parametrize(
    ("changed", "tests"),
    [
        (PROMPT, _names("setup")),
        (ZOO + "zoo_unlinked.py", _names("setup")),
        (FAR + "zoo_script.py", _names("named")),
        (FAR + "zoo_alone.md", []),
        (FAR + "SKILL.md", []),
    ],
    ids=["prompt", "module", "named by another JSON file", "page", "a name that many directories have"],
)
def test_a_mini_agent_setup_file_links_to_the_files_it_names(repo, plan, changed, tests):
    repo.commit_on_main(
        {
            TESTS + "setup__test.py": 'NAMES = "zoo_vet__mini_agent_setup.json zoo_plain.json"\n',
            FAR + "zoo_vet__mini_agent_setup.json": '["zoo_alone__prompt.md", "zoo_unlinked.py", "zoo_alone.md", "SKILL.md"]',
            FAR + "zoo_plain.json": '["zoo_script.py"]',
        }
    )
    repo.write(changed)
    out = plan()
    assert (out["test_files"], out["all_tests"]) == (tests, False)


# The memory of passed tests, which only a linked worktree has.

AFFECTED = sorted([*_names("whole", "inside", "relative", "circle", "prompt"), "src/nn/zoo_den/tests/den__test.py"])
SHORTCUT = "src/nn/zoo_shortcut"  # A symlink to a folder.


class Worktree(Repo):
    def __init__(self, top: Path, start):
        super().__init__(top)
        self.start = start

    def run(self, *arguments: str, fake: FakeRun | None = None) -> tuple[dict, list[str]]:
        """Run the command. Return its output and the NN test files that it started, and check that the output fits them."""
        fake = fake or FakeRun()
        _, out = self.start(*arguments, fake=fake, folder=self.top, code=self.top / CODE)
        ran = [part for part in fake.commands.get("nn", []) if part in out["test_files"]]
        if "src" in fake.commands.get("nn", []):
            ran = out["test_files"]
        if "--dry-run" not in arguments:
            assert out["passed_before_count"] == len(out["test_files"]) - len(ran), out
            assert (out["results"].get("nn") == "passed_before") == (bool(out["test_files"]) and not ran), out
            assert (out["results"].get("nn_gdocs") == "passed_before") == (
                out["nn_gdocs_tests"] and "gdocs" not in fake.started and "not_run" not in out["results"].values()
            ), out
        return out, ran

    def memory(self) -> Path:
        return Path(self.git("rev-parse", "--absolute-git-dir")) / "affected_tests_passed.json"

    def merge_main_with(self, name: str) -> None:
        own = self.commit()
        self.git("checkout", "--quiet", "--detach", "origin/main")
        self.commit_on_main({name: "# changed on main\n"})
        self.git("checkout", "--quiet", "--detach", own)
        self.git("merge", "--quiet", "--no-edit", "origin/main")


def _add_run_and_edit(tree: Worktree) -> None:
    tree.write("src/nn/zoo_new/zoo_new__prompt.md")
    assert tree.run()[1] == AFFECTED
    tree.write("src/nn/zoo_new/zoo_new__prompt.md", "changed again\n")


@pytest.fixture
def worktree(repo, start, tmp_path) -> Worktree:
    repo.git("worktree", "add", "--quiet", "--detach", str(tmp_path / "linked"))
    return Worktree(tmp_path / "linked", start)


@pytest.mark.parametrize(
    ("change", "again"),
    [
        (lambda tree: None, []),
        (lambda tree: tree.commit(), []),
        (lambda tree: tree.write(FAR + "zoo_alone.md"), []),
        (lambda tree: tree.write("zoo_ignored/zoo_new.py"), []),
        (lambda tree: tree.write(WHOLE, "# changed again\n"), _names("whole")),
        (lambda tree: tree.write(TESTS + "whole__test.py", TEST_FILES[TESTS + "whole__test.py"] + "#\n"), _names("whole")),
        (lambda tree: (tree.top / WHOLE).chmod(0o755), _names("whole")),
        (lambda tree: tree.write(ZOO + "zoo_right.py", "import nn.zoo.zoo_left  # changed\n"), _names("circle")),
        (lambda tree: tree.write(FAR + "zoo_rules__prompt.md", "changed again\n"), _names("prompt")),
        (lambda tree: tree.write(ZOO + "zoo_fixture.py"), ["src/nn/zoo_den/tests/den__test.py"]),
        (lambda tree: tree.write("src/nn/zoo_new/zoo_newer.py"), AFFECTED),
        (_add_run_and_edit, AFFECTED),
        (lambda tree: _delete(tree, ZOO + "zoo_unlinked.py"), AFFECTED),
        (lambda tree: tree.git("mv", FAR + "zoo_alone.md", FAR + "zoo_moved.md"), AFFECTED),
        (lambda tree: (tree.top / "src/nn/zoo_new_shortcut").symlink_to("zoo_far"), AFFECTED),
        (lambda tree: (tree.top / SHORTCUT).unlink(), AFFECTED),
        (lambda tree: (tree.top / SHORTCUT).unlink() or (tree.top / SHORTCUT).symlink_to("zoo_start"), AFFECTED),
        (lambda tree: tree.merge_main_with("uv.lock"), AFFECTED),
        (lambda tree: tree.merge_main_with(PROMPT), AFFECTED),
    ],
    ids=[
        "nothing",
        "only a commit",
        "a page",
        "an ignored file",
        "a linked file",
        "only the test file",
        "may be run as a program",
        "the end of a chain",
        "a prompt",
        "a module that a conftest.py imports",
        "a file added",
        "a new file that no test leads to, edited after a pass",
        "a file deleted",
        "a file renamed",
        "a symlink to a folder added",
        "a symlink to a folder deleted",
        "a symlink to a folder pointed elsewhere",
        "uv.lock, by a merge of main",
        "a file that no test leads to, by a merge of main",
    ],
)
def test_a_passed_test_runs_again_only_when_something_it_depends_on_changed(worktree, change, again):
    (worktree.top / SHORTCUT).symlink_to("zoo_far")
    worktree.commit()
    for name in (WHOLE, ZOO + "zoo_inside.py", ZOO + "zoo_sibling.py", FAR + "zoo_rules__prompt.md"):
        worktree.write(name)
    worktree.write(ZOO + "zoo_left.py", "import nn.zoo.zoo_right  # changed\n")
    worktree.write("src/nn/zoo_den/conftest.py", "from nn.zoo import zoo_fixture  # changed\n")
    out, ran = worktree.run()
    assert (out["test_files"], ran) == (AFFECTED, AFFECTED)
    change(worktree)
    out, ran = worktree.run("--", "--tb=no", "-rN", "--disable-warnings")
    assert (out["output_state"], out["test_files"], ran) == ("passed", AFFECTED, again)
    assert worktree.run()[1] == []


WALKERS = {
    TESTS + "walk__test.py": "import os\n\nimport nn\n\n\ndef test_x():\n    assert list(os.walk(os.path.dirname(str(nn.__file__))))\n",
    TESTS
    + "glob__test.py": 'import glob\n\nimport nn\n\n\ndef test_x():\n    assert glob.glob(nn.__file__.replace("__init__.py", "**/*.py"), recursive=True)\n',
    TESTS
    + "rglob__test.py": 'from pathlib import Path\n\nimport nn\n\n\ndef test_x():\n    folder = Path(nn.__file__).parent\n    assert list(folder.rglob("*.py"))\n',
}
NO_WALKERS = {
    TESTS + "only_nn__test.py": "import nn\n\n\ndef test_x():\n    assert nn.__file__\n",
    TESTS + "only_rglob__test.py": 'from pathlib import Path\n\n\ndef test_x():\n    assert not list(Path("/zoo").rglob("*.py"))\n',
    TESTS
    + "apart__test.py": 'from pathlib import Path\n\nimport nn\n\n\ndef test_x():\n    assert nn.__file__\n\n\ndef test_y():\n    assert not list(Path("/zoo").rglob("*.py"))\n',
}


@pytest.mark.parametrize(
    ("change", "tests"),
    [
        (lambda tree: tree.write(ZOO + "zoo_from_module.py"), [*WALKERS, *_names("from_module")]),
        (lambda tree: tree.write("src/nn/zoo_new/zoo_newer.py"), [*WALKERS]),
        (lambda tree: _delete(tree, ZOO + "zoo_unlinked.py"), [*WALKERS]),
        (lambda tree: tree.write(BOTH), [*WALKERS]),
        (lambda tree: tree.write(ZOO + "zoo_unlinked.py"), [*WALKERS, *NO_WALKERS, *TEST_FILES]),
        (lambda tree: tree.write(TESTS + "zoo_helper.py"), _names("dot")),
        (lambda tree: tree.write(FAR + "zoo_alone__outside_dependency_test.py"), []),
        (lambda tree: tree.write(GDOCS + "tests/zoo_gdocs__test.py"), []),
        (lambda tree: tree.write("experiments/zoo_trial.py"), []),
    ],
    ids=[
        "code with a test of its own",
        "code added",
        "code deleted",
        "code of nn_gdocs",
        "code that no other test leads to",
        "a helper of tests",
        "a test that isn't run by default",
        "a test of nn_gdocs",
        "code outside src/nn/",
    ],
)
def test_a_test_that_goes_through_the_whole_code_runs_after_each_change_of_code(worktree, change, tests):
    worktree.commit_on_main(WALKERS | NO_WALKERS)
    worktree.write(FAR + "zoo_table.json")  # So that each case runs a test, named__test.py.
    change(worktree)

    out, ran = worktree.run()

    runs_all = len(tests) > len(TEST_FILES)
    assert out["test_files"] == ran == sorted({*tests, *_names("named")})
    assert (out["all_tests"], "zoo_unlinked.py" in str(out["reasons"])) == (runs_all, runs_all)

    worktree.write(ZOO + "zoo_inside.py")  # The passes of the tests that go through the whole code no longer count.
    assert worktree.run()[1] == sorted([*WALKERS, *_names("inside")])


@pytest.mark.parametrize("outcome", [1, 2, 5, SLOW, FileNotFoundError("zoo")], ids=["failed", "stopped", "no tests", "too slow", "not started"])
def test_a_run_that_did_not_pass_adds_nothing_and_takes_nothing_away(worktree, outcome):
    worktree.write(WHOLE)
    worktree.run()
    worktree.write(ZOO + "zoo_inside.py")
    worktree.write(ZOO + "zoo_sibling.py")
    assert worktree.run(fake=FakeRun(outcome))[1] == _names("inside", "relative")
    worktree.write(ZOO + "zoo_inside.py", "# fixed\n")
    assert worktree.run()[1] == _names("inside", "relative")
    assert worktree.run()[1] == []


def test_a_pass_does_not_count_for_what_changed_while_the_run_waited(worktree, start):
    worktree.write(WHOLE, "# as it was before the wait\n")
    turn = Turn(at_start=lambda: worktree.write(WHOLE, "# edited while the run waited\n"))
    start(folder=worktree.top, code=worktree.top / CODE, fake=FakeRunInTurn(turn), turn=turn)
    worktree.write(WHOLE, "# as it was before the wait\n")
    assert worktree.run()[1] == _names("whole")


@pytest.mark.parametrize("arguments", [["--passed_too"], ["--then-others"], ["--", "-k", "zoo"]])
def test_a_failed_run_of_passed_tests_forgets_their_passes_and_no_others(worktree, arguments):
    worktree.write(WHOLE)
    worktree.commit()
    worktree.write(BOTH)
    worktree.commit()
    worktree.run()
    # Counted from the last commit, whole__test.py isn't affected.
    worktree.run("--base", "HEAD^", *arguments, fake=FakeRun(5))
    assert worktree.run()[1] == []
    worktree.run("--base", "HEAD^", *arguments, fake=FakeRun(1))
    fake = FakeRun()
    assert worktree.run(fake=fake)[1] == _names("named")
    assert fake.started == ["nn"]
    worktree.run("--base", "HEAD^", *arguments, fake=FakeRun(gdocs=1))
    fake = FakeRun()
    worktree.run(fake=fake)
    assert fake.started == ["gdocs"]


@pytest.mark.parametrize(("name", "again"), [(WHOLE, _names("whole")), ("src/nn/zoo_new/zoo_newer.py", _names("inside", "whole"))], ids=["edited", "added"])
def test_a_pass_does_not_count_for_what_changed_while_the_tests_ran(worktree, name, again):
    class _EditingRun(FakeRun):
        def __call__(self, command, **kwargs):
            if "pytest" in command:
                worktree.write(name, "# changed during the run\n")
            return super().__call__(command, **kwargs)

    worktree.write(WHOLE)
    worktree.write(ZOO + "zoo_inside.py")
    worktree.run(fake=_EditingRun())
    assert worktree.run()[1] == again


@pytest.mark.parametrize(
    ("arguments", "remembers"),
    [
        (["--passed_too"], True),
        (["--then-others"], True),
        (["--", "-k", "zoo"], False),
        (["--", "--tb=line", "--lf"], False),
        (["--", TESTS + "inside__test.py"], False),
    ],
)
def test_the_options_that_leave_nothing_out(worktree, arguments, remembers):
    worktree.write(WHOLE)
    worktree.run(*arguments, fake=FakeRun(others=1))  # With --then-others, the affected tests pass and another one fails.
    assert worktree.run()[1] == ([] if remembers else _names("whole"))
    assert worktree.run(*arguments)[1] == _names("whole")


@pytest.mark.parametrize(
    ("change", "started"),
    [
        (lambda tree: tree.write(WHOLE), ["nn"]),
        (lambda tree: tree.write(GDOCS + "zoo_ignored/zoo_new.py"), []),
        (lambda tree: tree.write(IN_GDOCS, "# changed again\n"), ["gdocs"]),
        (lambda tree: tree.write(ZOO + "zoo_first.py", "# changed again\n"), ["nn", "gdocs"]),
        (lambda tree: tree.write(GDOCS + "zoo_new.py"), ["nn", "gdocs"]),
    ],
    ids=["a file elsewhere", "an ignored file", "a file in nn_gdocs", "a file that a symlink leads to", "a new file in nn_gdocs"],
)
def test_the_tests_of_nn_gdocs_are_left_out_all_together(worktree, change, started):
    (worktree.top / GDOCS / "zoo_shared.py").symlink_to(os.path.relpath(worktree.top / ZOO / "zoo_first.py", worktree.top / GDOCS))
    worktree.commit_on_main({})
    worktree.write(IN_GDOCS)
    worktree.write(ZOO + "zoo_first.py")
    out, _ = worktree.run(fake=FakeRun(nn=1))
    assert out["results"] == {"nn": "failed", "nn_gdocs": "passed"}
    fake = FakeRun()
    worktree.run(fake=fake)
    assert fake.started == ["nn"]
    change(worktree)
    fake = FakeRun()
    out, _ = worktree.run(fake=fake)
    assert (out["output_state"], fake.started) == ("passed", started)


def test_only_the_same_linked_worktree_remembers(repo, start, worktree, tmp_path):
    repo.git("worktree", "add", "--quiet", "--detach", str(tmp_path / "second"))
    second, plain = Worktree(tmp_path / "second", start), Worktree(repo.top, start)
    for tree in (worktree, second, plain):
        tree.write(WHOLE)
        assert tree.run()[1] == _names("whole")
    assert [tree.run()[1] for tree in (worktree, second, plain)] == [[], [], _names("whole")]
    assert [tree.memory().exists() for tree in (worktree, second, plain)] == [True, True, False]


def test_a_dry_run_is_planned_and_leaves_the_memory_as_it_was(worktree):
    worktree.write(WHOLE)
    worktree.write(BOTH)
    assert worktree.run("--dry-run")[0]["output_state"] == "planned" and not worktree.memory().exists()
    worktree.run()
    before = worktree.memory().read_bytes()
    every = [*_names("named", "whole"), "nn_gdocs"]
    for arguments, count, would_run in ([], 2, []), (["--passed_too"], 0, every), (["--then-others"], 0, every), (["--", "-k", "zoo"], 0, every):
        out, _ = worktree.run("--dry-run", *arguments)
        assert (out["output_state"], out["test_files"]) == ("planned", _names("named", "whole"))
        assert (out["passed_before_count"], out["would_run"]) == (count, would_run)
    assert worktree.memory().read_bytes() == before
    worktree.write(WHOLE, "# changed again\n")
    out, _ = worktree.run("--dry-run")
    assert (out["passed_before_count"], out["would_run"]) == (1, _names("whole"))
    worktree.memory().unlink()
    assert worktree.run()[1] == _names("named", "whole")


# Errors.


@pytest.mark.parametrize("where", ["beside", "inside"])
def test_code_of_another_checkout_gives_error(repo, start, tmp_path, where):
    repo.write(ZOO + "zoo_whole.py")
    other = tmp_path / "other" if where == "beside" else repo.top / "zoo_ignored" / "other"
    repo.git("worktree", "add", "--quiet", "--detach", str(other))
    fake = FakeRun()
    assert start(fake=fake, code=other / CODE)[0] == 2
    assert not fake.started


def test_the_running_modules_own_file_is_the_default_code(repo, capsys):
    repo.write(ZOO + "zoo_whole.py")
    fake = FakeRun()
    assert main([], folder=repo.top, run=fake) == 2
    assert json.loads(capsys.readouterr().out)["output_state"] == "error"
    assert not fake.started


@pytest.mark.parametrize("base", ["origin/zoo_missing", ""], ids=["missing", "empty"])
def test_a_base_that_does_not_exist_gives_error(repo, start, base):
    repo.write(ZOO + "zoo_whole.py")
    fake = FakeRun()
    assert start("--base", base, fake=fake)[0] == 2
    assert not fake.started


def test_a_folder_outside_git_gives_error(start, tmp_path):
    fake = FakeRun()
    assert start(fake=fake, folder=tmp_path)[0] == 2
    assert not fake.started


@pytest.mark.parametrize("text", [None, "{not json", _settings([["", "zoo test"]], "some")], ids=["missing", "no JSON", "a wrong setting"])
def test_without_good_settings_no_test_runs(repo, start, text):
    repo.write(ZOO + "zoo_whole.py")
    (repo.top / SETTINGS_FILE).unlink()
    if text is not None:
        repo.write(SETTINGS_FILE, text)
    fake = FakeRun()
    _, out = start(fake=fake)
    assert out["output_state"] == "error" and not fake.started
    assert SETTINGS_FILE in str(out["reasons"])
    assert ("test_selection" in str(out["reasons"])) == (text is not None and "some" in text)


def test_git_missing_gives_error(repo, capsys):
    def _run(command, **kwargs):
        raise FileNotFoundError("git")

    assert main([], folder=repo.top, code=repo.top / CODE, run=_run) == 2
    captured = capsys.readouterr()
    assert json.loads(captured.out)["reasons"]
    assert len(captured.err.strip().splitlines()) == 1


@pytest.mark.parametrize(
    ("arguments", "exit_code"),
    [(["--zoo"], 2), ([TESTS + "whole__test.py"], 2), ([TESTS + "whole__test.py", "--", "-x"], 2), (["--help"], 0)],
)
def test_bad_arguments_and_help(repo, capsys, arguments, exit_code):
    with pytest.raises(SystemExit) as stopped:
        main(arguments, folder=repo.top, code=repo.top / CODE, run=FakeRun())
    captured = capsys.readouterr()
    assert stopped.value.code == exit_code
    assert "usage" in (captured.err if exit_code else captured.out)
    assert not (exit_code and captured.out)
