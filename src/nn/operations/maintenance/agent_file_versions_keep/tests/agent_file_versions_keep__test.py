from __future__ import annotations

import math
import os
import resource
import tarfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from nn.operations.maintenance.agent_file_versions_keep.agent_file_versions_keep import run_agent_file_versions_keep_cli
from nn.operations.maintenance.tests.command_output__common import read_command_output
from nn.operations.maintenance.tests.file_open_hook__common import when_file_opened

Files = dict[str, tuple[int, bytes]]
PACIFIC = timezone(timedelta(hours=-8))
FOLDER_NAMES_FILE = "maintenance_manager/agent-file-versions-folders.json"


@contextmanager
def _files_over_300_kB_fail() -> Iterator[None]:
    """A larger file fails partway, as on a full disk."""
    limits = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (300_000, limits[1]))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, limits)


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
            assert new - {self.top / FOLDER_NAMES_FILE} == ({Path(output["kept"])} if output["kept"] else set())
            assert output["kept"] in (None, str(self.tar_file(self.changed_files)), str(self.tar_file(self.all_files)))
        return code, output

    def keep(self, folder: Path) -> Files:
        """Run the command without an error, and return what it saved, which may only be in this folder. A dry run first says the same.

        The file in which the command keeps the names of the folders is left out of the result.
        """
        dry_code, dry = self.run("--dry-run")
        code, output = self.run()
        saved = self.saved(folder) if output["kept"] else {}
        assert (code, output["output_state"]) == (0, "kept" if saved else "nothing_changed")
        assert (output["changed"], output["file_count"]) == (bool(saved), len(saved))
        assert dry_code == code and all(dry[field] == output[field] for field in ("changed", "file_count"))
        assert bool(dry["planned_actions"]) is bool(saved)
        saved.pop(FOLDER_NAMES_FILE, None)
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
    assert not state.tar_file(state.changed_files).exists()  # not even for the names of the folders, which are the same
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
def test_file_or_folder_that_cannot_be_read_is_named_and_saved_once_it_can_be_read(state: State) -> None:
    state.write("one/a", b"a")
    closed = state.write("one/closed folder/b", b"b").parent
    closed.chmod(0o300)
    listable = state.write("one/only listable/c", b"c").parent
    state.write("one/only listable/subfolder/d", b"d")
    listable.chmod(0o600)
    left_by_an_overlay = state.top / "one/overlay/work"
    left_by_an_overlay.mkdir(parents=True)
    left_by_an_overlay.chmod(0)
    unreadable = state.write("one/a unreadable", b"kept back")
    unreadable.chmod(0)
    counts = []
    for arguments in (["--dry-run"], []):
        code, output = state.run(*arguments)
        assert (code, output["output_state"]) == (2, "error")
        assert all(name in " ".join(output["reasons"]) for name in ("a unreadable", "closed folder", "one/only listable"))
        assert sum("only listable" in reason for reason in output["reasons"]) == 1
        assert "only listable/" not in " ".join(output["reasons"])
        assert "overlay" not in " ".join(output["reasons"])
        counts.append(output["file_count"])
    saved = state.saved(state.all_files).keys()
    assert counts == [len(saved)] * 2
    assert saved - {FOLDER_NAMES_FILE} == {"one/a"}
    unreadable.chmod(0o600)
    closed.chmod(0o700)
    listable.chmod(0o700)
    state.write("one/closed folder/b", b"changed")
    state.write("one/only listable/c", b"changed too")
    state.write("one/only listable/subfolder/d", b"changed as well")
    state.clock += timedelta(hours=1)
    later = state.keep(state.changed_files)
    assert (later["one/a unreadable"][1], later["one/closed folder/b"][1]) == (b"kept back", b"changed")
    assert (later["one/only listable/c"][1], later["one/only listable/subfolder/d"][1]) == (b"changed too", b"changed as well")
    left_by_an_overlay.chmod(0o700)  # so that pytest can delete it


def test_second_run_at_the_same_time_leaves_the_tar_file_of_the_first_alone(state: State) -> None:
    for name in ("one/a", "one/b", "one/z"):
        state.write(name, os.urandom(100_000))
    second: list[tuple[int, dict[str, Any]]] = []
    with when_file_opened("b", lambda: second.append(state.run())):
        code, output = state.run()
    assert [(code, output["output_state"]) for code, output in second] == [(2, "error")]
    assert (code, output["output_state"]) == (0, "kept")
    saved = state.saved(state.all_files)
    saved.pop(FOLDER_NAMES_FILE, None)
    assert saved == state.files("one/a", "one/b", "one/z")


def test_tar_file_that_cannot_be_written_leaves_nothing_and_the_next_run_saves_its_files(state: State) -> None:
    names = [f"one/{number}" for number in range(5)]
    for name in names:
        state.write(name, os.urandom(150_000))
    with _files_over_300_kB_fail():
        code, output = state.run()
    assert (code, output["output_state"], output.get("kept")) == (2, "error", None)
    assert output["reasons"] and not [path for path in (state.top / "agent_temp_files_kept").rglob("*") if path.is_file()]
    state.clock += timedelta(hours=1)
    assert state.keep(state.all_files) == state.files(*names)


def test_renamed_folder_is_saved_whole_even_if_the_first_run_after_it_fails(state: State) -> None:
    state.write("one/a", os.urandom(400_000))
    for name in ("one/deep/b", "one/auth.json", "two/c"):
        state.write(name, name.encode())
    state.clock += timedelta(minutes=1)  # so that no file here changes after a tar file's time
    state.keep(state.all_files)
    state.clock += timedelta(hours=1)
    assert state.keep(state.changed_files) == {}

    (state.top / "one").rename(state.top / "renamed")
    (state.home / "outside").mkdir()
    (state.home / "outside/a").write_bytes(b"not in STATE")
    (state.top / "link").symlink_to(state.home / "outside")
    state.clock += timedelta(hours=1)
    with _files_over_300_kB_fail():
        code, output = state.run()
    assert (code, output["output_state"]) == (2, "error")
    state.clock += timedelta(hours=1)
    assert state.keep(state.changed_files) == state.files("renamed/a", "renamed/deep/b")
    state.clock += timedelta(hours=1)
    assert state.keep(state.changed_files) == {}


def test_file_that_vanishes_during_the_run_is_no_error(state: State) -> None:
    for name in ("one/a", "one/vanishing", "one/z"):
        state.write(name, b"x")
    with when_file_opened("vanishing", (state.top / "one/vanishing").unlink):
        code, output = state.run()
    saved = state.saved(state.all_files)
    assert (code, output["output_state"], output["file_count"]) == (0, "kept", len(saved))
    saved.pop(FOLDER_NAMES_FILE, None)
    assert saved == state.files("one/a", "one/z")


def test_file_that_vanishes_just_before_its_access_rights_are_checked_is_no_error(state: State, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("one/a", "one/vanishing", "one/z"):
        state.write(name, b"x")
    vanishing = state.top / "one/vanishing"
    real_access = os.access

    def access(path: Any, *arguments: Any, **options: Any) -> bool:
        if os.path.basename(os.fspath(path)) == vanishing.name:
            vanishing.unlink(missing_ok=True)
        return real_access(path, *arguments, **options)

    monkeypatch.setattr(os, "access", access)
    code, output = state.run()
    assert not vanishing.exists(), "the command never checked the file's access rights"
    saved = state.saved(state.all_files)
    assert (code, output["output_state"], output["file_count"]) == (0, "kept", len(saved))
    saved.pop(FOLDER_NAMES_FILE, None)
    assert saved == state.files("one/a", "one/z")


@pytest.mark.parametrize("now_holds", [b"longer than it was" * 50_000, b""], ids=["grows", "is cut short"])
def test_file_that_changes_while_it_is_read_is_no_error_and_is_saved_whole_by_the_next_run(state: State, now_holds: bytes) -> None:
    for name in ("one/a", "one/changing", "one/z"):
        state.write(name, b"start" * 10_000)
    others = state.files("one/a", "one/z")
    with when_file_opened("changing", lambda: (state.top / "one/changing").write_bytes(now_holds)):
        code, output = state.run()
    assert (code, output["output_state"]) == (0, "kept")
    saved = state.saved(state.all_files)
    assert {name: saved[name] for name in others} == others
    state.clock += timedelta(hours=1)
    assert state.keep(state.changed_files)["one/changing"] == state.files("one/changing")["one/changing"]
