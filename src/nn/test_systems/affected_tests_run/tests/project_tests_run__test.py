"""Tests of affected_tests_run in a project other than NN, written from the last part of section 7 of test_systems__contract.

git is real, on a temporary repository. The project's commands are fake, or small shell commands that really run.
The tests of the real command, with SIGTERM and with a merge that tests, are in affected_tests_run__test.py.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from nn.common.project_settings__common import environment_without_nn_python
from nn.test_systems.affected_tests_run.affected_tests_run import main
from nn.test_systems.affected_tests_run.project_tests_run import run_project_command

SETTINGS_FILE = "project_settings.json"
COMMANDS = [["", "zoo test"], ["inner", "zoo test --more"], ["", "zoo last"]]


def _settings(tests: list[list[str]], **others: object) -> str:
    settings = {"main_branch": "main", "worktrees": "../zoo", "setup": [["", "zoo setup"]], "checks": [["", "zoo check"]], "tests": tests}
    return json.dumps(settings | {"required_test": tests[0][1], "test_selection": "all"} | others)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A repository without a commit or a remote: this part of the contract asks for neither."""
    top = tmp_path / "project"
    (top / "inner").mkdir(parents=True)
    subprocess.run(["git", "init", "--quiet", str(top)], check=True)
    (top / SETTINGS_FILE).write_text(_settings(COMMANDS), encoding="utf-8")
    return top


class FakeCommands:
    """Stands in for run_project_command, and is main's turn too. outcomes has what each command does: an exit code, None or an exception."""

    def __init__(self, *outcomes: int | None | Exception):
        self.outcomes = list(outcomes)
        self.calls: list[tuple] = []
        self.turns = 0
        self.is_inside = False

    @contextlib.contextmanager
    def turn(self):
        self.turns += 1
        self.is_inside = True
        try:
            yield
        finally:
            self.is_inside = False

    def __call__(self, command, folder, environment, limit_s):
        assert self.is_inside, "a command starts only in a turn"
        self.calls.append((command, folder, environment, limit_s))
        outcome = self.outcomes[len(self.calls) - 1]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _start(capfd, folder: Path, *arguments: str, fake: FakeCommands | None = None) -> tuple[int, dict]:
    given = {"turn": fake.turn, "run_command": fake} if fake else {}
    exit_code = main(list(arguments), folder=folder, **given)
    return exit_code, json.loads(capfd.readouterr().out)


@pytest.mark.parametrize(
    ("outcomes", "state", "results"),
    [
        ((0, 0, 0), "passed", ("passed", "passed", "passed")),
        ((1, 0, 2), "failed", ("failed", "passed", "failed")),
        ((0, -9, 0), "failed", ("passed", "failed", "passed")),
        ((0, 126, 1), "error", ("passed", "error", "failed")),
        ((1, 127, 0), "error", ("failed", "error", "passed")),
        ((0, None, 0), "error", ("passed", "error", "passed")),
        ((0, FileNotFoundError("inner"), 0), "error", ("passed", "error", "passed")),
    ],
    ids=["passed", "failed", "ended by a signal", "can't be run", "not found", "too slow", "can't be started"],
)
def test_every_command_runs_once_and_its_result_is_told(project, capfd, monkeypatch, outcomes, state, results):
    monkeypatch.setenv("VIRTUAL_ENV", "/zoo/.venv")
    monkeypatch.setenv("PATH", f"/zoo/.venv/bin:{os.environ['PATH']}")
    fake = FakeCommands(*outcomes)
    exit_code, out = _start(capfd, project / "inner", fake=fake)
    environment = environment_without_nn_python(os.environ)
    assert "/zoo/.venv/bin" not in environment["PATH"]
    assert fake.calls == [(command, project / folder, environment, 1200) for folder, command in COMMANDS]
    assert fake.turns == 1
    assert (exit_code, out["output_state"], out["dry_run"]) == ({"passed": 0, "failed": 1, "error": 2}[state], state, False)
    assert out["results"] == [{"folder": folder, "command": command, "result": result} for (folder, command), result in zip(COMMANDS, results, strict=True)]
    assert isinstance(out["warnings"], list)
    if state == "error":
        assert "zoo test --more" in str(out["reasons"]) and "inner" in str(out["reasons"])
        assert "zoo last" not in str(out["reasons"])
    else:
        assert out["reasons"] == []


def test_a_dry_run_only_names_the_commands(project, capfd):
    fake = FakeCommands()
    exit_code, out = _start(capfd, project, "--dry-run", fake=fake)
    assert (exit_code, fake.calls, fake.turns) == (0, [], 0)
    would_run = [{"folder": folder, "command": command} for folder, command in COMMANDS]
    assert out == {"output_state": "planned", "dry_run": True, "reasons": [], "would_run": would_run}


@pytest.mark.parametrize("arguments", [["--base", "HEAD"], ["--passed_too"], ["--then-others"], ["--", "-x"], ["--dry-run", "--then-others"]])
def test_an_option_that_only_nn_has_is_refused(project, capfd, arguments):
    fake = FakeCommands()
    exit_code, out = _start(capfd, project, *arguments, fake=fake)
    assert (exit_code, out["output_state"], fake.calls) == (2, "error", [])
    assert "--dry-run" in str(out["reasons"])


@pytest.mark.parametrize(("text", "named"), [(None, ""), (_settings(COMMANDS, setup=5), "setup")], ids=["missing", "a wrong setting"])
def test_without_good_settings_no_command_runs(project, capfd, text, named):
    (project / SETTINGS_FILE).unlink()
    if text is not None:
        (project / SETTINGS_FILE).write_text(text, encoding="utf-8")
    fake = FakeCommands()
    exit_code, out = _start(capfd, project, fake=fake)
    assert (exit_code, out["output_state"], fake.calls) == (2, "error", [])
    assert SETTINGS_FILE in str(out["reasons"]) and named in str(out["reasons"])


def test_real_commands_have_no_input_and_leave_the_output_to_the_result(project, capfd, monkeypatch):
    monkeypatch.setenv("VIRTUAL_ENV", "/zoo/.venv")
    tests = [["inner", '[ -z "$VIRTUAL_ENV" ] && [ -z "$(cat)" ] && echo "ZOO-OUTPUT in $(basename "$PWD")"'], ["zoo_missing", "true"], ["", "zoo_no_program"]]
    (project / SETTINGS_FILE).write_text(_settings(tests), encoding="utf-8")
    exit_code = main([], folder=project)
    captured = capfd.readouterr()
    out = json.loads(captured.out)
    assert "ZOO-OUTPUT in inner" in captured.err
    assert (exit_code, [one["result"] for one in out["results"]]) == (2, ["passed", "error", "error"])
    assert all(name in str(out["reasons"]) for name in ("zoo_missing", "zoo_no_program"))


def _ends_soon(process: int) -> bool:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        done = subprocess.run(["ps", "-o", "stat=", "-p", str(process)], capture_output=True, text=True, check=False)
        if not done.stdout.strip() or done.stdout.strip().startswith("Z"):
            return True
        time.sleep(0.05)
    return False


@pytest.mark.parametrize(
    ("command", "limit_s", "exit_code"),
    [("exit 3", 60, 3), ("kill -9 $$", 60, -9), ("wait", 1, None)],
    ids=["ends", "ended by a signal", "too slow"],
)
def test_what_a_command_leaves_running_is_ended_with_it(tmp_path, command, limit_s, exit_code):
    began = time.monotonic()
    assert run_project_command(f"sleep 60 & echo $! > left; {command}", tmp_path, dict(os.environ), limit_s) == exit_code
    assert time.monotonic() - began < 30
    assert _ends_soon(int((tmp_path / "left").read_text()))


def test_a_folder_that_does_not_exist_raises_os_error(tmp_path):
    with pytest.raises(OSError):
        run_project_command("true", tmp_path / "zoo_missing", dict(os.environ), 60)
