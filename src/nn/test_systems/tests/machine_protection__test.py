"""src/nn/conftest.py keeps this very run away from the machine, and leaves outside_dependency_test runs alone."""

import os
import socket
import subprocess
import tempfile
from pathlib import Path

import pytest

from nn.conftest import BLOCKED_PROGRAMS, KEPT_PREFIXES, KEPT_VARIABLES, is_outside_dependency_test_run

HOME_AT_IMPORT = Path.home()


def test_home_is_temporary_even_for_paths_built_at_import() -> None:
    assert HOME_AT_IMPORT == Path.home() and HOME_AT_IMPORT.is_relative_to(tempfile.gettempdir())


def test_only_kept_variables_reach_a_test() -> None:
    allowed = KEPT_VARIABLES | {"HOME", "GIT_ALLOW_PROTOCOL"}
    assert [name for name in os.environ if name not in allowed and not name.startswith(KEPT_PREFIXES)] == []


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
