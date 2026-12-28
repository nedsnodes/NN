"""Keep every normal test (*__test.py) away from the machine it runs on.

This runs before pytest imports any test module, or a conftest.py in a folder below this one, so paths that a module builds from the home folder
are covered too:
- HOME is a new empty folder, and only the variables in KEPT_VARIABLES stay, so no login, token or socket path is left.
- The programs in BLOCKED_PROGRAMS are stand-ins that fail with a message. Git reaches only local repositories.
- Git starts no background maintenance, unless a test gives it an environment without GIT_CONFIG_SYSTEM and the GIT_CONFIG_COUNT variables.
- Connecting to another machine raises an error. Loopback and Unix sockets still work.

A program that a test starts inherits everything but the connection check. This catches mistakes and isn't a sandbox:
code that names a real path in full still reaches it.

A test that needs the real machine is an outside_dependency_test: a run given only *__outside_dependency_test.py files is left unprotected.
"""

from __future__ import annotations

import atexit
import os
import shutil
import signal
import socket
import tempfile
from pathlib import Path

import pytest

KEPT_VARIABLES = frozenset({"PATH", "LANG", "TERM", "TMPDIR", "TZ", "USER", "LOGNAME", "SHELL", "CI", "COLUMNS", "NO_COLOR", "VIRTUAL_ENV"})
KEPT_PREFIXES = ("LC_", "PYTEST_", "PYTHON", "UV_")
BLOCKED_PROGRAMS = (
    "afplay",
    "agy",
    "claude",
    "codex",
    "curl",
    "gh",
    "nn-gdocs",
    "notify-send",
    "osascript",
    "ssh",
    "sudo",
    "system_profiler",
    "systemctl",
    "tmux",
)
STAND_IN = """#!/bin/sh
echo "$(basename "$0") is blocked in normal tests: pass in a fake, or write an outside_dependency_test (src/nn/conftest.py)" >&2
exit 97
"""


def pytest_addoption(pluginmanager: pytest.PytestPluginManager) -> None:
    """Not pytest_configure, which pytest calls only after it has imported the conftest.py files of the folders named on the command line."""
    if not is_outside_dependency_test_run(command_line_paths(pluginmanager)):
        protect_machine()


def command_line_paths(pluginmanager: pytest.PytestPluginManager) -> list[str]:
    return pluginmanager.get_plugin("pytestconfig").known_args_namespace.file_or_dir


def is_outside_dependency_test_run(args: list[str]) -> bool:
    return bool(args) and all(arg.split("::")[0].endswith("__outside_dependency_test.py") for arg in args)


def protect_machine() -> None:
    folder = Path(tempfile.mkdtemp(prefix="nn-tests-", dir=os.environ.get("PYTEST_DEBUG_TEMPROOT")))
    atexit.register(shutil.rmtree, folder, ignore_errors=True)
    delete_when_stopped(folder)
    home, programs = folder / "home", folder / "programs"
    home.mkdir()
    programs.mkdir()
    for name in BLOCKED_PROGRAMS:
        stand_in = programs / name
        stand_in.write_text(STAND_IN, encoding="utf-8")
        stand_in.chmod(0o755)
    for name in list(os.environ):
        if name not in KEPT_VARIABLES and not name.startswith(KEPT_PREFIXES):
            del os.environ[name]
    os.environ.setdefault("UV_PYTHON_INSTALL_DIR", str(Path.home() / ".local" / "share" / "uv" / "python"))  # a test runs an older Python from it
    os.environ["HOME"] = str(home)
    os.environ["PATH"] = f"{programs}{os.pathsep}{os.environ.get('PATH', os.defpath)}"
    os.environ["GIT_ALLOW_PROTOCOL"] = "file"
    # Otherwise git commit, merge, fetch and push start a background process that writes to the test's repository at any moment.
    # The variables outrank a repository's own setting. git push removes them for the receiving side, which still reads the file.
    system_config = folder / "gitconfig"
    system_config.write_text("[maintenance]\n\tauto = false\n", encoding="utf-8")
    os.environ.update(GIT_CONFIG_SYSTEM=str(system_config), GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="maintenance.auto", GIT_CONFIG_VALUE_0="false")
    socket.socket.connect = local_only(socket.socket.connect)
    socket.socket.connect_ex = local_only(socket.socket.connect_ex)


def delete_when_stopped(folder: Path) -> None:
    """Delete folder also when SIGTERM ends pytest, as timeout does, because atexit doesn't run then."""

    def stop(*_: object) -> None:
        shutil.rmtree(folder, ignore_errors=True)
        signal.signal(signal.SIGTERM, signal.SIG_DFL)  # not sys.exit: in a test, pytest would count that as a failure and go on
        os.kill(os.getpid(), signal.SIGTERM)

    signal.signal(signal.SIGTERM, stop)


def local_only(connect):
    def connect_if_local(self, address):
        if self.family != socket.AF_UNIX and address[0] not in ("127.0.0.1", "::1", "localhost"):
            raise RuntimeError(f"a normal test tried to connect to {address}: pass in a fake, or write an outside_dependency_test (src/nn/conftest.py)")
        return connect(self, address)

    return connect_if_local
