"""src/nn/conftest.py keeps this very run away from the machine, and leaves outside_dependency_test runs alone."""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

import nn.conftest
from nn.conftest import BLOCKED_PROGRAMS, KEPT_PREFIXES, KEPT_VARIABLES, is_outside_dependency_test_run

HOME_AT_IMPORT = Path.home()


def test_home_is_temporary_even_for_paths_built_at_import() -> None:
    assert HOME_AT_IMPORT == Path.home() and HOME_AT_IMPORT.is_relative_to(tempfile.gettempdir())


def test_only_kept_variables_reach_a_test() -> None:
    allowed = KEPT_VARIABLES | {"HOME", "GIT_ALLOW_PROTOCOL"}
    assert [name for name in os.environ if name not in allowed and not name.startswith((*KEPT_PREFIXES, "GIT_CONFIG_"))] == []


@pytest.mark.parametrize("program", BLOCKED_PROGRAMS)
def test_a_blocked_program_fails_and_says_why(program) -> None:
    completed = subprocess.run([program, "--version"], check=False, capture_output=True, text=True)
    assert completed.returncode == 97 and f"{program} is blocked in normal tests" in completed.stderr


def test_git_refuses_a_remote_repository() -> None:
    completed = subprocess.run(["git", "ls-remote", "https://example.invalid/x.git"], check=False, capture_output=True, text=True)
    assert completed.returncode != 0 and "not allowed" in completed.stderr


@pytest.mark.parametrize("method", ["connect", "connect_ex"])
def test_connecting_to_another_machine_raises(method) -> None:
    with socket.socket() as client, pytest.raises(RuntimeError, match="192.0.2.1"):
        getattr(client, method)(("192.0.2.1", 443))


def test_loopback_still_works() -> None:
    with socket.create_server(("127.0.0.1", 0)) as server, socket.create_connection(server.getsockname()):
        pass


@pytest.mark.parametrize(
    ("args", "outside_dependency_test"),
    [
        (["a/x__outside_dependency_test.py", "b/y__outside_dependency_test.py::test_z"], True),
        (["a/x__outside_dependency_test.py", "b/y__test.py"], False),
        (["src"], False),
        ([], False),
    ],
)
def test_only_a_run_of_nothing_but_outside_dependency_test_files_is_unprotected(args, outside_dependency_test) -> None:
    assert is_outside_dependency_test_run(args) is outside_dependency_test


# --- Whole pytest runs, on a copy of conftest.py in a temporary src/nn/

REPORT = """
import json, os
from pathlib import Path
AT_IMPORT = str(Path.home())
def test_report():
    seen = {"home": str(Path.home()), "at_import": AT_IMPORT, "empty": not any(Path.home().iterdir()), "names": sorted(os.environ),
            "outside_git_config": [name for name, value in os.environ.items() if name.startswith("GIT_CONFIG_") and "outside" in value]}
    Path(__file__).with_suffix(".json").write_text(json.dumps(seen))
"""
NORMAL, OUTSIDE = "a__test.py", "b__outside_dependency_test.py"


def _pytest_run(tmp_path: Path, *arguments: str) -> dict[str, dict]:
    """Run pytest on two reporting test files and return what each one saw."""
    folder = tmp_path / "src" / "nn"
    folder.mkdir(parents=True)
    shutil.copy(nn.conftest.__file__, folder / "conftest.py")
    (tmp_path / "pytest.ini").write_text("[pytest]\npython_files = *__test.py *__outside_dependency_test.py\n", encoding="utf-8")
    for name in (NORMAL, OUTSIDE):
        (folder / name).write_text(REPORT, encoding="utf-8")
    home = tmp_path / "real_home"
    home.mkdir()
    environment = {
        **{name: value for name, value in os.environ.items() if not name.startswith("PYTEST_")},
        "HOME": str(home),
        "SECRET_TOKEN": "x",
        "LC_TEST": "kept",
        "GIT_CONFIG_GLOBAL": str(tmp_path / "outside.gitconfig"),
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "user.name",
        "GIT_CONFIG_VALUE_0": "outside",
    }
    command = [sys.executable, "-m", "pytest", "-q", "--import-mode=importlib", *arguments]
    done = subprocess.run(command, cwd=folder, env=environment, check=False, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stdout[-500:]
    return {name: json.loads((folder / name).with_suffix(".json").read_text()) for name in (NORMAL, OUTSIDE) if (folder / name).with_suffix(".json").exists()}


@pytest.mark.parametrize(
    ("arguments", "ran"),
    [([], {NORMAL, OUTSIDE}), ([NORMAL], {NORMAL}), ([NORMAL, OUTSIDE], {NORMAL, OUTSIDE}), ([OUTSIDE, "."], {NORMAL, OUTSIDE})],
    ids=["no path", "a normal file", "both kinds", "an outside file and a folder"],
)
def test_a_run_with_any_other_path_is_protected(tmp_path, arguments, ran) -> None:
    seen = _pytest_run(tmp_path, *arguments)
    assert set(seen) == ran
    for report in seen.values():
        assert report["home"] == report["at_import"] != str(tmp_path / "real_home") and report["empty"]
        assert "SECRET_TOKEN" not in report["names"] and "LC_TEST" in report["names"]
        assert report["outside_git_config"] == [], "only the protection sets git's configuration"
        assert not Path(report["home"]).exists(), "the temporary home must be removed afterwards"


@pytest.mark.parametrize("arguments", [[OUTSIDE], [f"{OUTSIDE}::test_report"], ["-k", "report", OUTSIDE]], ids=["a file", "a test in it", "with an option"])
def test_a_run_of_outside_dependency_tests_only_is_not_protected(tmp_path, arguments) -> None:
    seen = _pytest_run(tmp_path, *arguments)
    assert seen[OUTSIDE]["home"] == str(tmp_path / "real_home") and "SECRET_TOKEN" in seen[OUTSIDE]["names"]


@pytest.mark.parametrize(
    "command",
    [["sh", "-c", "gh --version"], [sys.executable, "-c", "import subprocess, sys; sys.exit(subprocess.run(['gh']).returncode)"]],
    ids=["a shell", "another Python program"],
)
def test_a_program_started_by_another_program_is_blocked_too(command) -> None:
    done = subprocess.run(command, check=False, capture_output=True, text=True)
    assert done.returncode == 97 and "blocked" in done.stderr


def test_every_promised_program_is_blocked() -> None:
    promised = ["agy", "claude", "codex", "curl", "gh", "nn-gdocs", "notify-send", "osascript", "ssh", "sudo", "systemctl", "tmux"]
    assert [
        name
        for name in promised
        if subprocess.run([name, "--version"], check=False, capture_output=True, stdin=subprocess.DEVNULL, timeout=10).returncode != 97
    ] == []


def test_git_works_with_a_local_folder(tmp_path) -> None:
    subprocess.run(["git", "init", "-q", "--bare", str(tmp_path / "origin")], check=True)
    subprocess.run(["git", "clone", "-q", str(tmp_path / "origin"), str(tmp_path / "clone")], check=True, capture_output=True)


def _git(folder: Path, *arguments: str, **variables: str) -> str:
    command = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *arguments]
    return subprocess.run(command, cwd=folder, env={**os.environ, **variables}, check=True, capture_output=True, text=True).stdout.strip()


@pytest.mark.parametrize("own_setting", [None, "true"], ids=["a new repository", "one that turns it on"])
def test_git_maintenance_is_off_in_any_repository(tmp_path, own_setting) -> None:
    _git(tmp_path, "init", "-q")
    if own_setting:
        _git(tmp_path, "config", "--local", "maintenance.auto", own_setting)
    assert _git(tmp_path, "config", "maintenance.auto") == "false"


def _clone(tmp_path: Path) -> Path:
    """A clone, on a new branch main, of a new empty repository."""
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(tmp_path / "origin"))
    _git(tmp_path, "clone", "-q", str(tmp_path / "origin"), str(tmp_path / "clone"))
    _git(tmp_path / "clone", "switch", "-q", "-c", "main")
    return tmp_path / "clone"


def _maintenance_started(trace: Path) -> list[str]:
    """Git's own trace names every program that it starts."""
    return [line for line in trace.read_text(encoding="utf-8").splitlines() if "maintenance run" in line or "gc --auto" in line]


def _clone(tmp_path: Path) -> Path:
    """A clone, on a new branch main, of a new empty repository."""
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(tmp_path / "origin"))
    _git(tmp_path, "clone", "-q", str(tmp_path / "origin"), str(tmp_path / "clone"))
    _git(tmp_path / "clone", "switch", "-q", "-c", "main")
    return tmp_path / "clone"


def _maintenance_started(trace: Path) -> list[str]:
    """Git's own trace names every program that it starts."""
    return [line for line in trace.read_text(encoding="utf-8").splitlines() if "maintenance run" in line or "gc --auto" in line]


def test_no_git_command_starts_maintenance(tmp_path) -> None:
    clone, trace = _clone(tmp_path), tmp_path / "trace"
    for arguments in (
        ["commit", "-q", "--allow-empty", "-m", "one"],
        ["fetch", "-q", "origin"],
        ["switch", "-q", "-c", "other"],
        ["commit", "-q", "--allow-empty", "-m", "two"],
        ["switch", "-q", "main"],
        ["merge", "-q", "--no-ff", "-m", "three", "other"],
        ["rebase", "-q", "--force-rebase", "HEAD~1"],
    ):
        _git(clone, *arguments, GIT_TRACE=str(trace))
    assert _maintenance_started(trace) == []


def test_a_push_starts_no_maintenance_in_the_repository_it_goes_to(tmp_path) -> None:
    clone, trace = _clone(tmp_path), tmp_path / "trace"
    _git(clone, "commit", "-q", "--allow-empty", "-m", "one")
    _git(clone, "push", "-q", "origin", "main", GIT_TRACE=str(trace))
    assert "receive-pack" in trace.read_text(encoding="utf-8"), "the trace must cover the repository that the push goes to"
    assert _maintenance_started(trace) == []
