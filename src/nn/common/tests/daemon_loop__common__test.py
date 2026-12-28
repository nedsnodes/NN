"""What a daemon uses in its loop: the sign of life for systemd, and noticing that its own code has changed."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from nn.common import daemon_loop__common
from nn.common.daemon_loop__common import LoadedCode, build_replacement, list_loaded_files, tell_systemd_alive, with_sign_of_life

START = 1_800_000_000.0
LOOK = 60


@pytest.mark.parametrize("abstract", [False, pytest.param(True, marks=pytest.mark.skipif(sys.platform != "linux", reason="only Linux has abstract sockets"))])
def test_systemd_gets_the_sign_of_life(abstract: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)  # a socket's path may have only about 100 characters
    name = f"@nn-test-{os.getpid()}" if abstract else "notify"
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as systemd:
        systemd.bind(name.replace("@", "\0"))
        systemd.settimeout(5)
        monkeypatch.setenv("NOTIFY_SOCKET", name)
        tell_systemd_alive()
        assert systemd.recv(100).strip() == b"WATCHDOG=1"


def test_a_daemon_goes_on_when_systemd_cannot_be_told(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.delenv("NOTIFY_SOCKET", raising=False)
    tell_systemd_alive()
    assert capsys.readouterr() == ("", "")
    monkeypatch.setenv("NOTIFY_SOCKET", str(tmp_path / "missing"))
    tell_systemd_alive()
    printed = capsys.readouterr()
    assert printed.out == "" and len(printed.err.splitlines()) == 1


def test_a_sign_of_life_comes_before_and_after_the_function() -> None:
    events: list[object] = []

    def work(number: int, *, fail: bool) -> str:
        events.append((number, fail))
        if fail:
            raise KeyError(number)
        return "done"

    watched = with_sign_of_life(work, tell_alive=lambda: events.append("alive"))
    assert events == []
    assert watched(1, fail=False) == "done"
    with pytest.raises(KeyError):
        watched(2, fail=True)
    assert events == ["alive", (1, False), "alive", "alive", (2, True), "alive"]


def test_the_loaded_files_are_those_of_this_checkout() -> None:
    files = {Path(file).resolve() for file in list_loaded_files()}
    source = Path(daemon_loop__common.__file__).resolve()
    assert source in files
    assert all(file.is_relative_to(source.parents[2]) and file.is_file() for file in files)


class Daemon:
    """A made-up daemon with a clock and two loaded files, which were last changed long before it started."""

    def __init__(self, folder: Path, changed: float = START - 9999) -> None:
        self.time = START
        self.files = [folder / "a.py", folder / "b.py"]
        for file in self.files:
            self.change(file, START - 9999)
        self.change(self.files[0], changed)
        self.code = LoadedCode(list_files=lambda: list(self.files), now=lambda: self.time)

    def change(self, file: Path, when: float | None = None) -> None:
        file.write_text("x = 1\n")
        os.utime(file, (when or self.time,) * 2)

    def look(self, seconds: float = LOOK) -> bool:
        """Let this time pass, and ask."""
        self.time += seconds
        return self.code.is_new_code_ready()


def test_a_change_is_reported_at_the_look_after_the_one_that_found_it(tmp_path: Path) -> None:
    daemon = Daemon(tmp_path)
    assert [daemon.look() for _ in range(3)] == [False] * 3
    daemon.change(daemon.files[1])
    assert not daemon.look()
    assert not daemon.look(LOOK - 1)  # too soon for a look
    assert daemon.look(1)
    assert not daemon.look(1)
    assert daemon.look(LOOK - 1)


def test_the_first_look_comes_60_seconds_after_the_start(tmp_path: Path) -> None:
    daemon = Daemon(tmp_path)
    daemon.change(daemon.files[0], START + 1)
    assert not daemon.look(LOOK - 1)
    assert not daemon.look(1)  # finds the change
    assert daemon.look()


def test_new_code_is_not_ready_while_files_still_change(tmp_path: Path) -> None:
    daemon = Daemon(tmp_path)
    for file in (daemon.files[0], daemon.files[1], daemon.files[0]):
        daemon.change(file)
        assert not daemon.look()
    daemon.files[1].unlink()
    assert not daemon.look()
    assert daemon.look()


@pytest.mark.parametrize("deleted", [True, False])
def test_a_deleted_file_and_an_older_time_are_changes(tmp_path: Path, deleted: bool) -> None:
    daemon = Daemon(tmp_path)
    if deleted:
        daemon.files[0].unlink()
    else:
        daemon.change(daemon.files[0], START - 99_999)
    assert [daemon.look(), daemon.look()] == [False, True]


@pytest.mark.parametrize(("changed", "ready"), [(START - 19, True), (START - 21, False), (START + 500, False)], ids=["just-before", "earlier", "future"])
def test_a_file_changed_just_before_the_start_may_have_been_loaded_too_early(tmp_path: Path, changed: float, ready: bool) -> None:
    daemon = Daemon(tmp_path, changed)
    assert [daemon.look(), daemon.look(), daemon.look()] == [False, ready, ready]


def test_a_file_loaded_later_is_watched_from_the_next_look_on(tmp_path: Path) -> None:
    daemon = Daemon(tmp_path)
    late = tmp_path / "late.py"
    daemon.change(late, START - 5000)
    daemon.files.append(late)
    assert [daemon.look(), daemon.look()] == [False, False]
    daemon.change(late)
    assert [daemon.look(), daemon.look()] == [False, True]


def test_the_replacement_runs_the_same_command_with_this_python() -> None:
    environment = {"PATH": "/bin", "NN_PROGRAM_RUN": "7", "NOTIFY_SOCKET": "/run/x"}
    command, new_environment = build_replacement(["python", "-m", "nn.a_daemon", "--option", "a b"], environment)
    assert list(command) == [sys.executable, "-m", "nn.a_daemon", "--option", "a b"]
    assert new_environment == {"PATH": "/bin", "NOTIFY_SOCKET": "/run/x"}
    assert environment["NN_PROGRAM_RUN"] == "7"


SMALL_DAEMON = """
import fcntl, json, os, sys
from pathlib import Path

second_life = Path("replaced").exists()
Path("replaced").touch()
print(json.dumps([os.getpid(), sys.argv[1:], "NN_PROGRAM_RUN" in os.environ]), flush=True)
lock = open("lock", "w")
fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # fails if the first life still holds it
if not second_life:
    from nn.common.daemon_loop__common import replace_this_program
    try:
        replace_this_program("small_daemon")
    finally:
        print("a finally block ran", flush=True)
"""


def test_a_program_replaces_itself_and_can_take_its_lock_again(tmp_path: Path) -> None:
    (tmp_path / "small_daemon.py").write_text(SMALL_DAEMON)
    command = [sys.executable, "-m", "small_daemon", "--option", "a b"]
    with subprocess.Popen(
        command, cwd=tmp_path, env={**os.environ, "NN_PROGRAM_RUN": "7"}, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    ) as daemon:
        try:
            out, err = daemon.communicate(timeout=30)
        finally:
            daemon.kill()
    assert daemon.returncode == 0, err
    assert [json.loads(line) for line in out.splitlines()] == [[daemon.pid, ["--option", "a b"], had_run] for had_run in (True, False)]
    assert err.splitlines() == ["small_daemon: its code changed, so it starts afresh"]
