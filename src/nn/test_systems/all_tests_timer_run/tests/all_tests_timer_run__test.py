"""Tests of all_tests_timer_run, written from section 9 of test_systems__contract. git is real; pytest, GitHub and the sender are fakes."""

from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from nn.test_systems.all_tests_timer_run.all_tests_timer_run import AllTestsTimerPaths, main

MANAGER = "test_systems_manager"
GDOCS = "src/nn/tools/gdocs_tools/nn_gdocs/"
ONE, TWO, THREE = (f"src/nn/zoo/tests/{name}__test.py" for name in ("one", "two", "three"))
IN_GDOCS = GDOCS + "tests/four__test.py"
RANDOM = [f"src/nn/zoo/tests/random_input_{name}__test.py" for name in ("one", "two", "three")]
RANDOM_IN_GDOCS = GDOCS + "tests/random_input_four__test.py"
BROKEN = "broken.txt"  # At each commit, the names of the tests that fail there. The fake pytest reads it.
HOUR = 3600
NOT_SENT = "zoo: its session has ended"


class World:
    """The origin repository with its merges, the job's own checkout, the time, and everything the command sends.

    A test file holds the names of its tests. If broken.txt names the file itself, it can't be imported.
    If it names a tests folder, that folder's conftest.py can't be loaded.
    """

    def __init__(self, folder: Path, capsys):
        self.origin, self.capsys = folder / "origin", capsys
        self.paths = AllTestsTimerPaths(checkout=folder / "checkout", state=folder / "new/state.json", results=folder / "new/all_tests.jsonl")
        self.now = 1_000_000
        self.pytest_seconds = 30
        self.branches: dict[str, str | None] = {}
        self.github_error: Exception | None = None
        self.fails_everywhere: set[str] = set()
        self.fails_once: set[str] = set()
        self.no_verdict: dict[str, object] = {}
        self.deaf: dict[str, int] = {}
        self.messages: list[tuple[str, str]] = []
        self.pytest_runs: list[tuple[str, list[str]]] = []
        self.surprises: list[str] = []
        self.long_seconds: dict[str, int] = {}
        self.long_ends: dict[str, list] = {}  # How the long runs of a file end, one after the other: an exit code or an exception. After these, they pass.
        self.long_runs: list[str] = []

    def git(self, *arguments: str) -> str:
        command = ["git", "-c", "user.name=zoo", "-c", "user.email=zoo@example.com", *arguments]
        return subprocess.run(command, cwd=self.origin, check=True, capture_output=True, text=True).stdout.strip()

    def merge(self, *broken: str, files: dict[str, str] | None = None, branch: str | None = "zoo_coder/task") -> str:
        """A new commit on main, at which exactly the tests in broken fail."""
        number = len(self.branches) + 1
        for name, text in {**(files or {}), BROKEN: "\n".join(broken), "number.txt": str(number)}.items():
            path = self.origin / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        self.git("add", "--all")
        self.git("commit", "--quiet", "--message", f"Zoo change {number} (#{900 + number})")
        sha = self.git("rev-parse", "HEAD")
        self.branches[sha] = branch
        return sha

    def fetch(self, path: str):
        found = re.fullmatch(r"/commits/([0-9a-f]{40})/pulls", path)
        if not found:
            self.surprises.append(path)
        if self.github_error:
            raise self.github_error
        sha = found[1]
        number, branch = list(self.branches).index(sha) + 1, self.branches[sha]
        pull = {"number": 900 + number, "title": f"Zoo change {number}", "head": {"ref": branch}, "base": {"ref": "main"}}
        return [{**pull, "merge_commit_sha": sha, "merged_at": "2026-12-26T00:00:00Z", "state": "closed"}] if branch else []

    def run(self, command, **kwargs):
        command = [str(part) for part in command]
        if "nn.agent_systems.named_agents.send_named_agent_message" in command:
            return self._send(command, kwargs["input"])
        if command[0] == "git":
            if self.no_verdict.get("git") in command:
                return subprocess.CompletedProcess(command, 128, "", "fatal: zoo")
            if "clone" in command:
                assert "github.com" in command[-2] and command[-1] == str(self.paths.checkout), command
                command = ["git", "clone", "--quiet", str(self.origin), str(self.paths.checkout)]
            elif Path(command[command.index("-C") + 1] if "-C" in command else kwargs.get("cwd") or ".") != self.paths.checkout:
                self.surprises.append(f"{command} outside the job's own checkout")
            return subprocess.run(command, check=kwargs.pop("check", False), **kwargs)
        if command[:4] == ["uv", "run", "--frozen", "pytest"]:
            if "PYTEST_RANDOM_INPUT" in (kwargs.get("env") or {}):
                return self._long_run(command, **kwargs)
            return self._pytest(command, Path(kwargs["cwd"]), kwargs["timeout"])
        self.surprises.append(str(command))
        raise OSError(f"zoo: {command}")

    def _send(self, command: list[str], text: str) -> subprocess.CompletedProcess:
        name = command[command.index("--to") + 1]
        problem = self.deaf.get(name, 0)
        if not problem:
            self.messages.append((name, text))
        sent = {"output_state": "not_sent", "sent": [], "refused": {name: NOT_SENT}, "unknown": {}}
        if not problem:
            sent = {"output_state": "sent", "sent": [name], "refused": {}, "unknown": {}}
        return subprocess.CompletedProcess(command, problem, json.dumps(sent), "")

    def _long_run(self, command: list[str], *, cwd, env, stdout, timeout, **_) -> subprocess.CompletedProcess:
        """One run of one file with random input. It writes what the real pytest would: the smallest input that fails."""
        top, file = self.paths.checkout, Path(cwd) / command[-1]
        name = str(file.relative_to(top))
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=top, check=True, capture_output=True, text=True).stdout.strip()
        right_folder = top / GDOCS if name.startswith(GDOCS) else top
        if (
            (Path(cwd), env["PYTEST_RANDOM_INPUT"], timeout, head) != (right_folder, "long", 7200, self.git("rev-parse", "main"))
            or not file.is_file()
            or "--tb=no" in command
        ):
            self.surprises.append(f"{command} in {cwd} at {head}")
        self.long_runs.append(name)
        self.now += self.long_seconds.get(name, 600)
        end = self.long_ends[name].pop(0) if self.long_ends.get(name) else 0
        os.write(stdout.fileno(), f"smallest input of {file.stem}: {end!r}\n".encode())
        if isinstance(end, Exception):
            raise end
        return subprocess.CompletedProcess(command, end, None, None)

    def _pytest(self, command: list[str], folder: Path, timeout: float) -> subprocess.CompletedProcess:
        """Like the real pytest: a path that doesn't exist gives exit 4 and runs nothing, and lastfailed is written only when it changes.

        A folder whose conftest.py can't be loaded is one failure of a run of everything. A run that is given one of its files gives exit 4.
        """
        top = self.paths.checkout
        if folder not in (top, top / GDOCS) or timeout != 7200 or not {"-q", "--tb=no", "--continue-on-collection-errors"} <= set(command):
            self.surprises.append(f"{command} in {folder}")
        part = "nn" if folder == top else "nn_gdocs"
        prefix = "" if folder == top else GDOCS
        named = [argument for argument in command if argument.endswith(("__test.py", "/tests"))]
        assert command[len(command) - len(named) :] == named
        self.pytest_runs.append((part, [prefix + name for name in named]))
        self.now += self.pytest_seconds
        cache = Path(next(argument for argument in command if argument.startswith("cache_dir=")).removeprefix("cache_dir="))
        lastfailed = folder / cache / "v/cache/lastfailed"
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=top, check=True, capture_output=True, text=True).stdout.strip()
        outcome = self.no_verdict.get(part) or (self.no_verdict.get("older commits") if head != self.git("rev-parse", "main") else None)
        if isinstance(outcome, Exception):
            raise outcome
        broken = {*(top / BROKEN).read_text(encoding="utf-8").split(), *self.fails_everywhere, *self.fails_once}
        if outcome or not all((folder / name).is_file() and str(Path(prefix + name).parent) not in broken for name in named):
            return subprocess.CompletedProcess(command, outcome or 4, "", "")

        files = [folder / name for name in named] or [path for path in folder.rglob("*__test.py") if part == "nn_gdocs" or not path.is_relative_to(top / GDOCS)]
        tests = []
        for path in files:
            name, tests_folder = str(path.relative_to(folder)), str(path.parent.relative_to(folder))
            if prefix + tests_folder in broken:
                tests.append(tests_folder)
                continue
            tests += [name] if prefix + name in broken else [f"{name}::{test}" for test in path.read_text(encoding="utf-8").split()]
        failed = {test for test in tests if prefix + test in broken}
        self.fails_once -= {prefix + test for test in tests}
        before = json.loads(lastfailed.read_text(encoding="utf-8")) if lastfailed.exists() else {}
        after = {test: True for test in before if test not in tests} | dict.fromkeys(sorted(failed), True)
        if after != before:
            lastfailed.parent.mkdir(parents=True, exist_ok=True)
            lastfailed.write_text(json.dumps(after), encoding="utf-8")
        return subprocess.CompletedProcess(command, 1 if failed else 0 if tests else 5, "", "")

    def start(self, *arguments: str) -> dict:
        """One start of the command. It checks what every output promises, and the line that a run with a verdict adds."""
        before, started_at, runs_before, long_before = self.kept(), self.now, len(self.pytest_runs), len(self.long_runs)
        exit_code = main(list(arguments), self.paths, self.run, self.fetch, lambda: self.now)
        captured = self.capsys.readouterr()
        out = json.loads(captured.out)
        assert self.surprises == []
        assert exit_code == (2 if out["output_state"] == "error" else 0), out
        assert len(captured.err.strip().splitlines()) == (exit_code == 2), captured.err
        if out["output_state"] in ("not_due", "due", "random_input_due"):
            assert self.kept() == before
            assert len(self.pytest_runs) == runs_before
        if out["output_state"] != "random_input_tested":
            assert out["output_state"] == "error" or len(self.long_runs) == long_before
        else:
            assert (self.lines(), len(self.pytest_runs)) == (before[1], runs_before)
        if out["output_state"] in ("passed", "failed"):
            assert (out["main_sha"], out["dry_run"], out["seconds"]) == (self.git("rev-parse", "main"), False, self.now - started_at)
            assert self.lines()[:-1] == before[1]
            line = self.lines()[-1]
            assert line.pop("started_at")
            assert line == out
        return out

    def later(self, seconds: int = 1000 * HOUR) -> dict:
        """A start so much later that every new commit is due."""
        self.now += seconds
        return self.start()

    def lines(self) -> list[dict]:
        text = self.paths.results.read_text(encoding="utf-8") if self.paths.results.exists() else ""
        return [json.loads(line) for line in text.splitlines()]

    def kept(self) -> tuple[bytes | None, list[dict], int]:
        state = self.paths.state
        return state.read_bytes() if state.exists() else None, self.lines(), len(self.messages)

    def breaks(self) -> list[tuple]:
        """The breaks of the last run with a verdict: the merge, its failing tests and who was told."""
        return [(found["sha"], sorted(found["tests"]), sorted(found["sent_to"])) for found in self.lines()[-1]["breaks"]]

    def text_for(self, name: str) -> str:
        (text,) = [text for recipient, text in self.messages if recipient == name]
        return text


@pytest.fixture(scope="session")
def first_folder(tmp_path_factory) -> Path:
    """An origin whose only commit has four test files, one of them in nn_gdocs, and the job's checkout of it."""
    world = World(tmp_path_factory.mktemp("first"), None)
    world.origin.mkdir()
    world.git("init", "--quiet", "--initial-branch=main")
    world.merge(files={ONE: "test_a test_b", TWO: "test_c", IN_GDOCS: "test_d", GDOCS + "pyproject.toml": ""})
    return world.origin.parent


@pytest.fixture
def new_world(first_folder: Path, tmp_path: Path, capsys) -> World:
    """The job has never run, and its checkout isn't there."""
    shutil.copytree(first_folder / "origin", tmp_path / "origin")
    world = World(tmp_path, capsys)
    world.branches[world.git("rev-parse", "main")] = "zoo_coder/first"
    return world


@pytest.fixture
def world(new_world: World) -> World:
    """The first run has passed."""
    assert new_world.start()["output_state"] == "passed"
    new_world.pytest_runs.clear()
    return new_world


A, B, C, D = ONE + "::test_a", ONE + "::test_b", TWO + "::test_c", IN_GDOCS + "::test_d"


# When a run is due.


def test_the_first_run_clones_the_checkout_and_tests_everything(new_world):
    out = new_world.start()
    assert (out["output_state"], out["failing"], out["chance_failures"], out["breaks"]) == ("passed", [], [], [])
    assert new_world.pytest_runs == [("nn", []), ("nn_gdocs", [])]
    assert new_world.messages == []
    assert new_world.later()["output_state"] == "not_due"  # main has no newer commit.


@pytest.mark.parametrize("how", ["short", "long search", "no verdict"])
def test_the_next_run_waits_3_hours_or_20_times_as_long_as_the_last_one_took(world, how):
    world.merge()
    world.merge(*([A] if how == "long search" else []))
    world.pytest_seconds = 30 if how == "short" else 400
    world.no_verdict = {"nn_gdocs": 3} if how == "no verdict" else {}
    world.now += 1000 * HOUR
    started_at = world.now
    world.start()
    took = world.now - started_at
    assert took > 800 or how != "long search"
    world.merge()
    world.no_verdict = {}
    due_at = started_at + max(3 * HOUR, 20 * took)
    world.now = due_at - 1
    assert world.start()["output_state"] == "not_due"
    planned = world.start("--dry-run")
    assert (planned["output_state"], planned["changed"], planned["planned_actions"]) == ("not_due", False, [])
    world.now = due_at
    planned = world.start("--dry-run")
    assert (planned["output_state"], planned["changed"], len(planned["planned_actions"])) == ("due", True, 1)
    assert world.start()["output_state"] in ("passed", "failed")


# Which failures are reported, and which merge is at fault.


def test_failures_of_the_first_run_have_no_merge_and_are_reported_once(new_world):
    new_world.merge(A)
    out = new_world.start()
    assert (out["output_state"], out["failing"]) == ("failed", [A])
    assert new_world.breaks() == [(None, [A], [MANAGER])]
    assert A in new_world.text_for(MANAGER)
    new_world.merge(A)
    assert new_world.later()["output_state"] == "failed"
    assert (new_world.breaks(), len(new_world.messages)) == ([], 1)


def test_a_test_that_fails_by_chance_is_reported_as_such_and_not_searched_for(world):
    world.merge()
    world.merge()
    world.fails_once = {A}
    out = world.later()
    assert (out["output_state"], out["failing"], out["chance_failures"], out["breaks"]) == ("passed", [], [A], [])
    assert sorted(world.pytest_runs) == [("nn", []), ("nn", [ONE]), ("nn_gdocs", [])]
    assert [name for name, _ in world.messages] == [MANAGER]
    assert A in world.text_for(MANAGER)


@pytest.mark.parametrize(("fault", "test"), [(0, A), (2, A), (4, A), (2, D)], ids=["first", "third", "last", "nn_gdocs"])
def test_the_merge_at_fault_is_found_among_five(world, fault, test):
    merges = [world.merge(*([test] if number >= fault else [])) for number in range(5)]
    out = world.later()
    assert (out["output_state"], out["failing"], out["breaks"][0]["branch"]) == ("failed", [test], "zoo_coder/task")
    assert world.breaks() == [(merges[fault], [test], [MANAGER, "zoo_coder"])]
    assert sorted(name for name, _ in world.messages) == [MANAGER, "zoo_coder"]
    file = test.split("::")[0]
    assert [files for _, files in world.pytest_runs if files not in ([], [file])] == []


def test_merges_that_broke_different_tests_are_reported_each_to_its_author(world):
    world.merge()
    first = world.merge(A, C, branch="zoo_one/task")
    world.merge(A, C)
    second = world.merge(A, B, C, branch="zoo_two/task")
    world.merge(A, B, C)
    out = world.later()
    assert sorted(out["failing"]) == [A, B, C]
    assert sorted(world.breaks()) == sorted([(first, [A, C], [MANAGER, "zoo_one"]), (second, [B], [MANAGER, "zoo_two"])])
    assert A in world.text_for("zoo_one") and B not in world.text_for("zoo_one")
    assert B in world.text_for("zoo_two") and A not in world.text_for("zoo_two")


def test_a_new_test_file_that_cannot_be_imported_is_the_fault_of_the_merge_that_added_it(world):
    old_fault = world.merge(A, branch="zoo_one/task")
    world.merge(A)
    new_fault = world.merge(A, THREE, files={THREE: "test_e"}, branch="zoo_two/task")
    world.merge(A, THREE)
    world.later()
    assert sorted(world.breaks()) == sorted([(old_fault, [A], [MANAGER, "zoo_one"]), (new_fault, [THREE], [MANAGER, "zoo_two"])])


def test_a_broken_conftest_is_the_fault_of_its_merge_and_hides_no_other_failure(world):
    folder = "src/nn/yak/tests"
    world.merge(files={f"{folder}/five__test.py": "test_f"})
    folder_fault = world.merge(folder, branch="zoo_one/task")
    world.merge(folder)
    test_fault = world.merge(folder, A, branch="zoo_two/task")
    world.merge(folder, A)
    out = world.later()
    assert (out["output_state"], sorted(out["failing"]), out["chance_failures"]) == ("failed", sorted([A, folder]), [])
    assert sorted(world.breaks()) == sorted([(folder_fault, [folder], [MANAGER, "zoo_one"]), (test_fault, [A], [MANAGER, "zoo_two"])])
    assert folder in world.text_for("zoo_one") and A in world.text_for("zoo_two")
    commands = [line for line in world.text_for("zoo_one").splitlines() if "pytest" in line and "--tb=no" in line]
    assert commands and folder not in str(commands)  # Given that folder, pytest would run nothing.


def test_a_known_failure_is_silent_until_the_test_has_passed_again(world):
    first = world.merge(A)
    world.later()
    assert world.breaks() == [(first, [A], [MANAGER, "zoo_coder"])]
    second = world.merge(A, C)
    out = world.later()
    assert sorted(out["failing"]) == [A, C]
    assert world.breaks() == [(second, [C], [MANAGER, "zoo_coder"])]
    world.merge()
    assert world.later()["output_state"] == "passed"
    again = world.merge(A)
    world.later()
    assert world.breaks() == [(again, [A], [MANAGER, "zoo_coder"])]


def test_a_test_that_now_fails_on_the_last_tested_commit_too_has_no_merge(world):
    world.merge()
    fault = world.merge(C)
    world.merge(C)
    world.fails_everywhere = {A}
    world.later()
    assert sorted(world.breaks(), key=str) == sorted([(None, [A], [MANAGER]), (fault, [C], [MANAGER, "zoo_coder"])], key=str)


# Who gets the report, and what it says. Its wording isn't promised, so these tests look only for what an agent needs to act.


def test_the_report_names_the_merge_the_tests_and_what_to_do(world):
    tests = [f"test_{number:02}" for number in range(12)]
    names = [f"{THREE}::{test}" for test in tests]
    fault = world.merge(*names, files={THREE: " ".join(tests)})
    world.later()
    assert world.breaks() == [(fault, names, [MANAGER, "zoo_coder"])]
    for name in (MANAGER, "zoo_coder"):
        text = world.text_for(name)
        assert "zoo_coder/task" in text and "Zoo change 2" in text and "new pull request" in text
        assert [test in text for test in names] == [True] * 10 + [False] * 2
        assert re.search(r"\b2 more\b|\bmore: 2\b", text), text
        assert any("pytest" in line and THREE in line and "--tb=no" in line for line in text.splitlines()), text
        assert re.search(rf"git revert\b.*\b{fault}\b|gh pr revert\b.*\b902\b", text), text
        assert f"tells {MANAGER}" in text or f"tell {MANAGER}" in text, text


@pytest.mark.parametrize("why", ["no pull request", "no answer from GitHub", "an answer that is cut off"])
def test_without_an_author_only_the_manager_gets_the_report(world, why):
    fault = world.merge(A, branch=None if why == "no pull request" else "zoo_coder/task")
    errors = {"no answer from GitHub": OSError("zoo: no answer"), "an answer that is cut off": http.client.IncompleteRead(b"[")}
    world.github_error = errors.get(why)
    assert world.later()["output_state"] == "failed"
    assert world.breaks() == [(fault, [A], [MANAGER])]
    assert [name for name, _ in world.messages] == [MANAGER]
    assert f"tells {MANAGER}" not in world.text_for(MANAGER)


def test_an_author_without_the_message_is_named_to_the_manager(world):
    fault = world.merge(A)
    world.deaf = {"zoo_coder": 1}
    out = world.later()
    assert (out["output_state"], world.breaks()) == ("failed", [(fault, [A], [MANAGER])])
    assert "zoo_coder" in str(out["warnings"])
    assert f"tells {MANAGER}" not in world.text_for(MANAGER)


def test_a_new_failure_that_reached_nobody_is_reported_by_the_next_run(world):
    world.merge()
    fault = world.merge(A)
    world.deaf = {"zoo_coder": 1, MANAGER: 1}
    out = world.later()
    assert (out["output_state"], out["main_sha"]) == ("error", world.git("rev-parse", "main"))
    assert NOT_SENT in str(out["reasons"])
    world.deaf = {}
    world.merge(A)
    assert world.later()["output_state"] == "failed"
    assert world.breaks() == [(fault, [A], [MANAGER, "zoo_coder"])]


def test_a_report_on_chance_failures_that_reaches_nobody_is_an_error_but_the_commit_counts_as_tested(world):
    world.merge()
    world.fails_once, world.deaf = {A}, {MANAGER: 1}
    out = world.later()
    assert out["output_state"] == "error"
    assert A in str(out["reasons"]) and NOT_SENT in str(out["reasons"])
    assert world.later()["output_state"] == "not_due"


# No verdict.


@pytest.mark.parametrize(
    "no_verdict",
    [{"nn": 3}, {"nn": subprocess.TimeoutExpired("pytest", 7200)}, {"git": "fetch"}, {"older commits": 3}],
    ids=["pytest", "over 2 hours", "git", "in the search"],
)
def test_a_run_without_a_verdict_is_an_error_and_loses_no_failure(world, no_verdict):
    world.merge()
    fault = world.merge(A)
    world.merge(A)
    world.no_verdict = no_verdict
    lines = world.lines()
    out = world.later()
    assert out["output_state"] == "error" and out["reasons"]
    assert (world.lines(), world.messages) == (lines, [])
    world.no_verdict = {}
    world.merge(A)
    assert world.later()["output_state"] == "failed"
    assert world.breaks() == [(fault, [A], [MANAGER, "zoo_coder"])]


# Long runs with random input.


def test_long_runs_share_an_hour_and_leave_the_runs_of_all_tests_as_they_were(world):
    started_at = world.now - 2 * world.pytest_seconds  # The run of all tests in the fixture.
    world.merge()
    fault = world.merge(A, files={RANDOM[0]: "test_r", RANDOM_IN_GDOCS: "test_s"})
    world.merge(A)
    world.long_seconds = {RANDOM[0]: 700, RANDOM_IN_GDOCS: 1800}
    world.now = started_at + HOUR
    planned = world.start("--dry-run")
    assert planned["output_state"] == "random_input_due"
    assert all(Path(file).name in str(planned["planned_actions"]) for file in (RANDOM[0], RANDOM_IN_GDOCS))
    out = world.start()
    assert out["output_state"] == "random_input_tested"
    assert sorted(out["random_input"], key=lambda found: found["runs"]) == [
        {"file": RANDOM_IN_GDOCS, "runs": 1, "seconds": 1800, "output_state": "passed"},
        {"file": RANDOM[0], "runs": 3, "seconds": 2100, "output_state": "passed"},
    ]
    assert sorted(world.long_runs) == sorted([RANDOM[0]] * 3 + [RANDOM_IN_GDOCS])
    assert world.messages == []
    world.now = started_at + 3 * HOUR - 1
    assert world.start()["output_state"] == "not_due"
    world.now += 1
    assert world.start()["output_state"] == "failed"
    assert world.breaks() == [(fault, [A], [MANAGER, "zoo_coder"])]


@pytest.mark.parametrize(("sent", "exit_code"), [(True, 4), (False, 1)], ids=["sent", "not sent"])
def test_files_that_fail_with_random_input_are_reported_together_to_the_manager_alone(world, sent, exit_code):
    world.merge(files={name: "test_r" for name in RANDOM})
    world.later()
    world.long_ends = {RANDOM[0]: [0, exit_code], RANDOM[1]: [subprocess.TimeoutExpired("pytest", 7200)]}
    world.deaf = {} if sent else {MANAGER: 1}
    out = world.start()
    assert [world.long_runs.count(name) for name in RANDOM] == [2, 1, 2]  # Each has 20 minutes, and a run takes 10.
    folder = world.paths.results.parent / "random_input"
    outputs = []
    for name, end in ((RANDOM[0], str(exit_code)), (RANDOM[1], "TimeoutExpired")):
        (output,) = folder.glob(f"*_{Path(name).stem}.txt")
        assert f"smallest input of {Path(name).stem}: {end}" in output.read_text(encoding="utf-8")
        outputs.append(output.name)
    if sent:
        assert out["output_state"] == "random_input_tested"
        assert {found["file"]: found["output_state"] for found in out["random_input"]} == dict(zip(RANDOM, ("failed", "failed", "passed"), strict=True))
        assert [name for name, _ in world.messages] == [MANAGER]
        text = world.text_for(MANAGER)
        assert "test_manager" in text.replace(MANAGER, "") and "smallest input of" not in text
    else:
        assert out["output_state"] == "error"
        text = str(out["reasons"])
        assert NOT_SENT in text
    assert all(Path(name).name in text for name in RANDOM[:2]) and all(name in text for name in outputs)
    assert Path(RANDOM[2]).name not in text
    assert world.start()["output_state"] == "not_due"  # The day is used up.
    world.deaf = {}
    world.merge()
    assert world.later()["output_state"] == "passed"
    assert world.breaks() == []


def test_long_runs_begin_once_a_day_from_4_in_the_morning_after_a_due_run_of_all_tests(world):
    world.merge(files={RANDOM[0]: "test_r"})
    noon = datetime.fromtimestamp(world.now + 1000 * HOUR).replace(hour=12, minute=0, second=0, microsecond=0)
    four = noon.replace(hour=4) + timedelta(days=1)
    world.now = int(noon.timestamp())
    assert world.start()["output_state"] == "passed"  # The run of all tests goes first.
    assert world.start()["output_state"] == "random_input_tested"
    for moment, state in ((four - timedelta(seconds=1), "not_due"), (four, "random_input_tested"), (four + timedelta(hours=19), "not_due")):
        world.now = int(moment.timestamp())
        assert world.start()["output_state"] == state
