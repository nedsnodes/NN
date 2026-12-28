from __future__ import annotations

import math
import os
import resource
import sys
import tarfile
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from nn.operations.maintenance.agent_file_versions_keep.agent_file_versions_keep import run_agent_file_versions_keep_cli
from nn.operations.maintenance.tests.command_output__common import read_command_output

Files = dict[str, tuple[int, bytes]]
PACIFIC = timezone(timedelta(hours=-8))
_when_opened: dict[str, Callable[[], object]] = {}


def _audit(event: str, arguments: tuple[Any, ...]) -> None:
    if event == "open" and _when_opened and isinstance(arguments[0], str | os.PathLike):
        change = _when_opened.pop(os.path.basename(os.fspath(arguments[0])), None)
        if change:
            change()


sys.addaudithook(_audit)  # Python can't remove it again. It does nothing while _when_opened is empty.


class State:
    """A temporary home folder with files in STATE, and a clock."""

    def __init__(self, home: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.home = home
        self.capsys = capsys
        self.top = home / ".local/state/nn-agents"
        self.changed_files = self.top / "agent_temp_files_kept/files_outside_claude_tmp"
        self.all_files = self.top / "agent_temp_files_kept/files_outside_claude_tmp_all"
        self.clock = datetime.now(PACIFIC).replace(microsecond=0)

    def write(self, name: str, content: bytes) -> Path:
        path = self.top / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def files(self, *names: str) -> Files:
        """What a tar file should hold of these files."""
        return {name: (int((self.top / name).stat().st_mtime), (self.top / name).read_bytes()) for name in names}

    def tar_file(self, folder: Path) -> Path:
        """Where a run at this time saves files."""
        return folder / f"{self.clock.astimezone(UTC):%Y-%m-%dT%H%M%SZ}.tar.gz"

    def saved(self, folder: Path) -> Files:
        """The files in the tar file of a run at this time."""
        files: Files = {}
        with tarfile.open(self.tar_file(folder), "r:gz") as archive:
            for member in archive:
                if not member.isdir():
                    content = archive.extractfile(member)
                    assert content, f"{member.name} has no content"
                    files[os.path.normpath(member.name)] = (int(member.mtime), content.read())
        return files

    def run(self, *arguments: str) -> tuple[int, dict[str, Any]]:
        """Run the command, and check its output against what it wrote."""
        before = set(self.home.rglob("*"))
        code = run_agent_file_versions_keep_cli(list(arguments), home=self.home, now=lambda: self.clock)
        output = read_command_output("agent_file_versions_keep", code, *self.capsys.readouterr())
        new = {path for path in set(self.home.rglob("*")) - before if not path.is_dir()}
        if set(output) == {"output_state", "reasons"}:  # an error that stopped the run
            assert (code, output["output_state"], new) == (2, "error", set()) and output["reasons"]
            return code, output
        assert output["dry_run"] is ("--dry-run" in arguments)
        if arguments:
            assert set(self.home.rglob("*")) == before
            assert output["kept"] is None
        else:
            assert new == ({Path(output["kept"])} if output["kept"] else set())
            assert output["kept"] in (None, str(self.tar_file(self.changed_files)), str(self.tar_file(self.all_files)))
        return code, output

    def keep(self, folder: Path) -> Files:
        """Run the command without an error, and return what it saved, which may only be in this folder. A dry run first says the same."""
        dry_code, dry = self.run("--dry-run")
        code, output = self.run()
        saved = self.saved(folder) if output["kept"] else {}
        assert (code, output["output_state"]) == (0, "kept" if saved else "nothing_changed")
        assert (output["changed"], output["file_count"]) == (bool(saved), len(saved))
        assert dry_code == code and all(dry[field] == output[field] for field in ("changed", "file_count"))
        assert bool(dry["planned_actions"]) is bool(saved)
        return saved


@pytest.fixture
def state(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> State:
    return State(tmp_path, capsys)


def test_first_run_saves_every_file_except_those_left_out(state: State) -> None:
    kept = ["top.jsonl", "one/just small enough", "one/claude_tmp/a", "mac-state-notes/a", """one/it's a "log" $HOME;\n1"""]
    for name in kept:
        state.write(name, name.encode())
    state.write("one/just small enough", os.urandom(1_000_000))
    os.utime(state.top / "top.jsonl", (1_000_000_000, 1_000_000_000))
    os.link(state.top / "top.jsonl", state.top / "one/second name")
    for folder in ("claude_tmp", "agent_temp_files_kept", "mac-transcripts", "mac-codex-sessions", "mac-state", "github-app"):
        state.write(f"{folder}/deep/a", b"no")
    for name in ("one/auth.json", "claude.json.backup", "one/a.key", "one/.git/config", "one/venv/pyvenv.cfg", "one/venv/lib/a.py"):
        state.write(name, b"no")
    state.write("one/too large", os.urandom(1_000_001))
    secret = state.home / "secret"
    secret.mkdir()
    (secret / "a").write_bytes(b"not in STATE")
    (state.top / "one/link").symlink_to(secret / "a")
    (state.top / "one/folder-link").symlink_to(secret)
    before = os.umask(0o022)
    try:
        assert state.keep(state.all_files) == state.files(*kept, "one/second name")
    finally:
        os.umask(before)
    assert state.tar_file(state.all_files).stat().st_mode & 0o077 == 0


def test_later_run_saves_only_what_changed_since_the_newest_tar_file(state: State) -> None:
    for name in ("same", "changed", "rights", "renamed", "deleted"):
        state.write(f"one/{name}", name.encode())
    cut = math.ceil(time.time() + 0.05)
    state.clock = datetime.fromtimestamp(cut, PACIFIC)
    first = state.keep(state.all_files)
    first_tar_file = state.tar_file(state.all_files)
    assert len(first) == 5
    older = state.write("agent_temp_files_kept/files_outside_claude_tmp/2020-01-01T000000Z.tar.gz", b"older by its name, but written later")

    time.sleep(max(0, cut + 0.05 - time.time()))
    top = state.top / "one"
    state.write("one/changed", b"longer than before")
    os.utime(state.write("one/new", b"new"), (0, 0))  # as a file that is moved in with its old time
    (top / "rights").chmod(0o600)
    (top / "renamed").rename(top / "renamed-now")
    (top / "deleted").unlink()
    state.clock += timedelta(hours=1)
    assert state.keep(state.changed_files) == state.files("one/changed", "one/new", "one/rights", "one/renamed-now")

    state.clock += timedelta(hours=1)
    assert state.keep(state.changed_files) == {}
    assert first_tar_file.exists() and older.exists()


def test_all_files_are_saved_again_after_7_days(state: State) -> None:
    state.write("one/unchanged", b"x")
    state.clock += timedelta(minutes=1)  # so that every file here is older than each tar file
    first = state.clock
    everything = state.files("one/unchanged")
    assert state.keep(state.all_files) == everything
    state.clock = first + timedelta(days=7) - timedelta(minutes=30)
    assert state.keep(state.changed_files) == {}
    state.clock = first + timedelta(days=7, seconds=1)
    assert state.keep(state.all_files) == everything
    state.clock += timedelta(hours=1)
    assert state.keep(state.changed_files) == {}


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read any file")
def test_file_that_cannot_be_read_is_named_and_saved_once_it_can_be_read(state: State) -> None:
    state.write("one/a", b"a")
    unreadable = state.write("one/a unreadable", b"kept back")
    unreadable.chmod(0)
    for arguments in (["--dry-run"], []):
        code, output = state.run(*arguments)
        assert (code, output["output_state"], output["file_count"]) == (2, "error", 1)
        assert "a unreadable" in " ".join(output["reasons"])
    assert state.saved(state.all_files).keys() == {"one/a"}
    unreadable.chmod(0o600)
    state.clock += timedelta(hours=1)
    assert state.keep(state.changed_files)["one/a unreadable"][1] == b"kept back"


def test_tar_file_that_cannot_be_written_leaves_nothing_and_the_next_run_saves_its_files(state: State) -> None:
    names = [f"one/{number}" for number in range(5)]
    for name in names:
        state.write(name, os.urandom(150_000))
    limits = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (300_000, limits[1]))  # a larger file fails partway, as on a full disk
    try:
        code, output = state.run()
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, limits)
    assert (code, output["output_state"], output.get("kept")) == (2, "error", None)
    assert output["reasons"] and not [path for path in (state.top / "agent_temp_files_kept").rglob("*") if path.is_file()]
    state.clock += timedelta(hours=1)
    assert state.keep(state.all_files) == state.files(*names)


def test_file_that_vanishes_during_the_run_is_no_error(state: State) -> None:
    for name in ("one/a", "one/vanishing", "one/z"):
        state.write(name, b"x")
    _when_opened["vanishing"] = (state.top / "one/vanishing").unlink  # just before the command can read it
    try:
        code, output = state.run()
    finally:
        _when_opened.clear()
    assert not (state.top / "one/vanishing").exists(), "the command never opened the file"
    assert state.saved(state.all_files) == state.files("one/a", "one/z")
    assert (code, output["output_state"], output["file_count"]) == (0, "kept", 2)


@pytest.mark.parametrize("now_holds", [b"longer than it was" * 50_000, b""], ids=["grows", "is cut short"])
def test_file_that_changes_while_it_is_read_is_no_error_and_is_saved_whole_by_the_next_run(state: State, now_holds: bytes) -> None:
    for name in ("one/a", "one/changing", "one/z"):
        state.write(name, b"start" * 10_000)
    others = state.files("one/a", "one/z")
    _when_opened["changing"] = lambda: (state.top / "one/changing").write_bytes(now_holds)
    try:
        code, output = state.run()
    finally:
        _when_opened.clear()
    assert (code, output["output_state"]) == (0, "kept")
    saved = state.saved(state.all_files)
    assert {name: saved[name] for name in others} == others
    state.clock += timedelta(hours=1)
    assert state.keep(state.changed_files)["one/changing"] == state.files("one/changing")["one/changing"]
