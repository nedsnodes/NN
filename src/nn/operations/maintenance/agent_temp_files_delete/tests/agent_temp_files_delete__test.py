from __future__ import annotations

import json
import os
import resource
import shutil
import subprocess
import tarfile
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from nn.operations.maintenance.agent_temp_files_delete.agent_temp_files_delete import AgentTempFilesPaths, run_agent_temp_files_delete_cli
from nn.operations.maintenance.tests.command_output__common import read_command_output
from nn.operations.maintenance.tests.file_open_hook__common import when_file_opened

SAVED = "RSYNC Snapshot saved successfully (12s)"
NO_SESSION = [
    "can't find session: one",
    "no server running on /tmp/tmux-1000/default",
    "error connecting to /tmp/tmux-1000/default (No such file or directory)",
]
OUTPUT_FIELDS = {"output_state", "dry_run", "changed", "newest_snapshot_start", "deleted", "kept", "expired", "waiting", "running"}


def _fingerprint(top: Path) -> dict[str, tuple[int, object]]:
    """The mode and content of everything in a folder, without following links."""
    paths = [top, *top.rglob("*")]
    return {str(path): (path.lstat().st_mode, os.readlink(path) if path.is_symlink() else path.read_bytes() if path.is_file() else None) for path in paths}


def _set_changed(top: Path, when: datetime) -> None:
    for path in [*top.rglob("*"), top]:
        os.utime(path, (when.timestamp(), when.timestamp()), follow_symlinks=False)


class NedBox:
    """A temporary home folder and snapshot logs, a clock, and a fake for tmux.

    Times are in minutes from self.base, when the agents' folders last changed. It is hours after the real time, because the
    status-change times of the test's files are real and can't be set. So only modification times decide, except where a test says so.
    """

    def __init__(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.capsys = capsys
        self.home = tmp_path / "home"
        self.logs = tmp_path / "timeshift"
        self.outside = tmp_path / "outside"
        self.claude_tmp = self.home / ".local/state/nn-agents/claude_tmp"
        self.state_file = self.home / ".local/state/nn-agents/maintenance_manager/agent-temp-files-closed.json"
        self.kept = self.home / ".local/state/nn-agents/agent_temp_files_kept"
        self.claude_tmp.mkdir(parents=True)
        self.logs.mkdir()
        self.base = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=10)
        self.sessions: set[str] = set()
        self.tmux_failures: dict[str, tuple[int, str] | Exception] = {}
        self.no_session = NO_SESSION[0]
        self.when_tmux_is_asked_after: tuple[Path, Callable[[], object]] | None = None  # once this file exists, do this once
        self.other_commands: list[list[str]] = []  # that the contract doesn't name
        self.stderr = ""

    def at(self, minutes: float) -> datetime:
        return self.base + timedelta(minutes=minutes)

    def folder(self, name: str, changed: float = 0) -> Path:
        folder = self.claude_tmp / name
        (folder / "work").mkdir(parents=True)
        (folder / "work/file").write_text("x")
        _set_changed(folder, self.at(changed))
        return folder

    def snapshot(self, start: float, log_name: str | None = None, saved: str = SAVED, control: str = "Created control file: ", minutes: float = 0.1) -> Path:
        """Write the log of a snapshot. Its name is the time when the log was begun, a little after the snapshot's start."""
        form = "%Y-%m-%d_%H-%M-%S"
        folder = f"/run/timeshift/1234/backup/timeshift/snapshots/{self.at(start).astimezone().strftime(form)}"
        log = self.logs / (log_name or f"{self.at(start + minutes).astimezone().strftime(form)}_backup.log")
        log.write_text(f"[10:00:01] Creating new snapshot...(RSYNC)\n[10:00:02] {control}{folder}/info.json\n[10:00:14] {saved}\n")
        return log

    def closed(self, *names: str, since: float = 0) -> None:
        """An earlier run found these sessions closed."""
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.state_file.write_text(json.dumps(dict.fromkeys(names, self.at(since).isoformat())))

    def due(self, *names: str) -> None:
        """Give each of these agents a folder that is due at minute 100."""
        for name in names:
            self.folder(name)
        self.closed(*names)
        self.snapshot(30)

    def _run(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        if command[:3] == ["tmux", "has-session", "-t"] and len(command) == 4 and command[3].startswith("="):
            name = command[3][1:]
            if self.when_tmux_is_asked_after and self.when_tmux_is_asked_after[0].exists():
                (_, change), self.when_tmux_is_asked_after = self.when_tmux_is_asked_after, None
                change()
            failure = self.tmux_failures.get(name, (0, "") if name in self.sessions else (1, self.no_session))
            if isinstance(failure, Exception):
                raise failure
            return subprocess.CompletedProcess(command, failure[0], "", failure[1])
        self.other_commands.append(command)
        raise FileNotFoundError(command[0])

    def _paths(self) -> set[str]:
        return {os.path.join(folder, name) for top in (self.claude_tmp, self.kept) for folder, inner, files in os.walk(top) for name in inner + files}

    def _folder_modes(self) -> dict[str, int]:
        """The permissions of each folder in claude_tmp that can be reached."""
        return {folder: os.lstat(folder).st_mode for folder in self._paths() if os.path.isdir(folder) and not os.path.islink(folder)}

    def tar_files(self) -> set[str]:
        return {str(path) for path in self.kept.rglob("*") if path.is_file()}

    def old_tar_file(self, name: str, minutes: float) -> Path:
        """A tar file that a run at this minute kept."""
        path = self.tar_file(name, minutes)
        path.parent.mkdir(parents=True, exist_ok=True)
        with tarfile.open(path, "w:gz"):
            pass
        return path

    def tar_file(self, name: str, minutes: float) -> Path:
        """Where a run at this minute keeps the files of this agent."""
        return self.kept / name / f"{self.at(minutes).astimezone(UTC):%Y-%m-%dT%H%M%SZ}.tar.gz"

    def unpack(self, tar_file: Path) -> dict[str, tuple[int, bytes]]:
        """The modification time and content of each file in a tar file. Anything in it but files and folders fails the test."""
        files: dict[str, tuple[int, bytes]] = {}
        with tarfile.open(tar_file, "r:gz") as archive:
            for member in archive:
                if not member.isdir():
                    content = archive.extractfile(member) if member.isreg() else None
                    assert content, f"{member.name} isn't a file"
                    files[os.path.normpath(member.name)] = (int(member.mtime), content.read())
        return files

    def closed_since(self) -> dict[str, datetime]:
        return {name: datetime.fromisoformat(at) for name, at in json.loads(self.state_file.read_text()).items()}

    def check(self, minutes: float, *arguments: str) -> tuple[int, dict[str, Any]]:
        """Run the command at this minute, and return its exit code and its JSON. After a real run, changed must be true to the facts."""
        paths = AgentTempFilesPaths(home=self.home, timeshift_logs=self.logs)
        files, tar_files, state = self._paths(), self.tar_files(), self.state_file.read_bytes() if self.state_file.exists() else None
        modes = self._folder_modes()
        code = run_agent_temp_files_delete_cli(list(arguments), paths=paths, run=self._run, now=lambda: self.at(minutes))
        printed = self.capsys.readouterr()
        self.stderr = printed.err
        output = read_command_output("agent_temp_files_delete", code, *printed)
        if set(output) != {"output_state", "reasons"}:
            assert set(output) >= OUTPUT_FIELDS and output["dry_run"] is ("--dry-run" in arguments)
            if not arguments:
                state_changed = state != (self.state_file.read_bytes() if self.state_file.exists() else None)
                opened = any(modes.get(folder, mode) != mode for folder, mode in self._folder_modes().items())
                assert output["changed"] is (bool(files - self._paths()) or state_changed or opened or bool(self.tar_files() - tar_files))
                new = self.tar_files() - tar_files
                packs = {path for path in new if path.endswith(".tar.zst")}
                assert sorted(output["kept"]) == sorted(new - packs)
                expired = [Path(path) for path in output["expired"]]  # tar files, and folders of sessions
                packed = {str(path) for path in map(Path, tar_files - self.tar_files()) if any(Path(pack).parent == path.parent for pack in packs)}
                assert {path for path in tar_files if any(Path(path).is_relative_to(top) for top in expired)} == tar_files - self.tar_files() - packed
                assert not any(path.exists() for path in expired)
            else:
                assert output["kept"] == []
        return code, output

    def deleted(self, minutes: float) -> list[str]:
        """Run the command without an error, and return the agents whose folders were deleted, sorted. A dry run first says the same."""
        before = _fingerprint(self.home)
        dry_code, dry = self.check(minutes, "--dry-run")
        assert _fingerprint(self.home) == before
        code, output = self.check(minutes)
        assert (code, output["output_state"]) == (0, "deleted" if output["deleted"] else "nothing_due")
        same = ("output_state", "changed", "deleted")
        assert (dry_code, [dry[field] for field in same]) == (code, [output[field] for field in same])
        assert all(reason and isinstance(reason, str) for reason in output["waiting"].values())
        return sorted(output["deleted"])

    def assert_error(self, code: int, output: dict[str, Any], *named: str) -> None:
        assert (code, output["output_state"]) == (2, "error")
        assert output["reasons"] and all(isinstance(reason, str) for reason in output["reasons"])
        assert all(name in " ".join(output["reasons"]) for name in named)
        assert self.stderr and all(line.startswith("agent_temp_files_delete") for line in self.stderr.splitlines())

    def left(self) -> list[str]:
        return sorted(path.name for path in self.claude_tmp.iterdir())


@pytest.fixture
def box(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Iterator[NedBox]:
    box = NedBox(tmp_path, capsys)
    yield box
    assert box.other_commands == []


# When a closed session's folder is due


def test_closed_session_is_deleted_and_the_others_are_kept(box: NedBox) -> None:
    box.due("done", "Busy-1", "fresh_2")
    _set_changed(box.claude_tmp / "fresh_2", box.at(50))
    box.sessions = {"Busy-1"}
    code, output = box.check(100)
    assert (code, output["output_state"], output["dry_run"]) == (0, "deleted", False)
    assert output["changed"] is True
    assert (output["deleted"], list(output["waiting"]), output["running"]) == (["done"], ["fresh_2"], ["Busy-1"])
    assert output["kept"] == [str(box.tar_file("done", 100))]
    assert box.left() == ["Busy-1", "fresh_2"]
    assert (box.claude_tmp / "Busy-1/work/file").exists() and (box.claude_tmp / "fresh_2/work/file").exists()


def test_90_minutes_count_from_the_run_that_first_found_the_session_closed(box: NedBox) -> None:
    box.folder("one", changed=-300)
    box.snapshot(-60)
    assert box.deleted(0) == []
    assert box.closed_since() == {"one": box.base}
    assert box.deleted(45) == box.deleted(89.99) == []
    _, output = box.check(89.99)
    assert list(output["waiting"]) == ["one"]
    assert box.deleted(90) == ["one"]


def test_90_minutes_start_again_when_a_session_that_ran_again_closes(box: NedBox) -> None:
    box.due("one")
    box.sessions = {"one"}
    assert box.deleted(100) == []
    box.sessions = set()
    assert box.deleted(110) == box.deleted(199.99) == []
    assert box.deleted(200) == ["one"]


@pytest.mark.parametrize("changed", ["one", "one/work/file"])
def test_90_minutes_count_from_the_last_change_of_anything_in_the_folder(box: NedBox, changed: str) -> None:
    folder = box.folder("one")
    _set_changed(folder, box.at(-300))
    os.utime(box.claude_tmp / changed, (box.at(0).timestamp(),) * 2, follow_symlinks=False)
    box.closed("one", since=-200)
    box.snapshot(30)
    assert box.deleted(89.99) == []
    assert box.deleted(90) == ["one"]


def test_status_change_counts_as_a_change(box: NedBox) -> None:
    folder = box.folder("one", changed=-6000)  # setting that is itself a status change, at the real time
    changed = max(path.lstat().st_ctime for path in [folder, *folder.rglob("*")]) / 60 - box.base.timestamp() / 60
    box.closed("one", since=-3000)
    box.snapshot(changed + 30)
    assert box.deleted(changed + 89.99) == []
    assert box.deleted(changed + 90.01) == ["one"]


def test_empty_folder_is_never_due(box: NedBox) -> None:
    (box.claude_tmp / "one").mkdir()
    _set_changed(box.claude_tmp / "one", box.at(-6000))
    box.closed("one", since=-6000)
    box.snapshot(30)
    assert box.deleted(100) == []
    assert box.left() == ["one"]


# Snapshots


@pytest.mark.parametrize(("start", "deleted"), [(0, []), (1 / 60, ["one"])])
def test_snapshot_must_have_started_after_the_last_change(box: NedBox, start: float, deleted: list[str]) -> None:
    box.folder("one")
    box.closed("one")
    box.snapshot(start, minutes=20)  # its log is always begun after the change
    assert box.deleted(200) == deleted
    assert box.left() == ([] if deleted else ["one"])


UNFINISHED = {
    "not-saved": {"saved": "RSYNC Snapshot failed"},
    "no-control-file": {"control": "Didn't create control file: "},
}


@pytest.mark.parametrize("missing", UNFINISHED.values(), ids=UNFINISHED)
def test_unfinished_snapshot_does_not_count(box: NedBox, missing: dict[str, str]) -> None:
    box.folder("one")
    box.closed("one")
    box.snapshot(-10)
    box.snapshot(60, **missing)
    code, output = box.check(100)
    assert (code, output["deleted"], list(output["waiting"])) == (0, [], ["one"])
    assert datetime.fromisoformat(output["newest_snapshot_start"]).astimezone() == box.at(-10)
    assert box.left() == ["one"]


def test_other_files_beside_the_logs_do_not_count(box: NedBox) -> None:
    box.folder("one")
    box.closed("one")
    box.snapshot(-10)
    box.snapshot(60, log_name="2199-01-01_00-00-00_restore.log")
    assert box.deleted(100) == []


def test_newest_log_is_the_last_by_name(box: NedBox) -> None:
    box.folder("one")
    newest = box.snapshot(60)
    oldest = box.snapshot(-60)
    os.utime(newest, (1, 1))
    os.utime(oldest, (2, 2))
    _, output = box.check(100)
    assert datetime.fromisoformat(output["newest_snapshot_start"]).astimezone() == box.at(60)


def test_snapshot_start_is_in_local_time(box: NedBox, monkeypatch: pytest.MonkeyPatch) -> None:
    with monkeypatch.context() as patch:
        patch.setenv("TZ", "XXX-5:30")  # 5 and a half hours ahead of UTC
        time.tzset()
        box.due("one", "two")
        _set_changed(box.claude_tmp / "two", box.at(31))
        _, output = box.check(130)
        start = datetime.fromisoformat(output["newest_snapshot_start"]).astimezone()
    time.tzset()
    assert start == box.at(30)
    assert (output["deleted"], list(output["waiting"])) == (["one"], ["two"])


def test_snapshot_of_12_hours_ago_is_new_enough(box: NedBox) -> None:
    box.due("one", "busy")
    box.sessions = {"busy"}
    assert box.deleted(30 + 12 * 60) == ["one"]
    assert box.left() == ["busy"]


@pytest.mark.parametrize("logs", ["old", "none"])
def test_nothing_is_deleted_if_the_backups_have_stopped(box: NedBox, logs: str) -> None:
    box.due("one", "busy")
    box.sessions = {"busy"}
    if logs == "none":
        shutil.rmtree(box.logs)
        box.logs.mkdir()
    before = _fingerprint(box.claude_tmp)
    code, output = box.check(30 + 12 * 60 + 1 / 60)
    box.assert_error(code, output)
    assert (_fingerprint(box.claude_tmp), output["deleted"]) == (before, [])
    assert (output["newest_snapshot_start"] is None) == (logs == "none")


@pytest.mark.parametrize("claude_tmp", ["missing", "empty"])
def test_no_folders(box: NedBox, claude_tmp: str) -> None:
    if claude_tmp == "missing":
        box.claude_tmp.rmdir()
    code, output = box.check(100)  # without a snapshot, which is no error here
    assert (code, output["output_state"], output["newest_snapshot_start"]) == (0, "nothing_due", None)
    assert (output["changed"], output["deleted"], output["waiting"], output["running"]) == (False, [], {}, [])


# Whether a session is closed


@pytest.mark.parametrize("answer", NO_SESSION)
def test_each_answer_of_tmux_that_means_no_session(box: NedBox, answer: str) -> None:
    box.due("one")
    box.no_session = answer
    assert box.deleted(100) == ["one"]


@pytest.mark.parametrize(
    "failure",
    [
        (1, "error connecting to /tmp/tmux-1000/default (Permission denied)"),
        subprocess.TimeoutExpired("tmux", 1),
    ],
    ids=["not-allowed", "timeout"],
)
def test_folder_is_left_alone_if_tmux_cannot_tell(box: NedBox, failure: tuple[int, str] | Exception) -> None:
    box.due("one", "two", "unclear")
    box.tmux_failures = {"unclear": failure}
    before = _fingerprint(box.claude_tmp / "unclear")
    code, output = box.check(100)
    box.assert_error(code, output, "unclear")
    assert sorted(output["deleted"]) == ["one", "two"]  # the others are still handled
    assert box.left() == ["unclear"]
    assert _fingerprint(box.claude_tmp / "unclear") == before


@pytest.mark.parametrize(
    ("event", "due_again"),
    [
        ("the session starts again", 200),  # it closes before the run at minute 110
        ("a file is added", 190),
        ("tmux can't tell", 110),
    ],
)
def test_folder_is_left_alone_if_its_agent_comes_back_while_its_files_are_saved(box: NedBox, event: str, due_again: int) -> None:
    box.due("one")
    folder = box.claude_tmp / "one"
    (folder / "work/being saved").write_text("x")
    _set_changed(folder, box.at(0))

    def happens() -> None:
        if event == "the session starts again":
            box.sessions = {"one"}
        elif event == "a file is added":
            (folder / "work/new").write_text("new")
            os.utime(folder / "work/new", (box.at(100).timestamp(),) * 2)
        else:
            box.tmux_failures = {"one": (1, "error connecting to /tmp/tmux-1000/default (Permission denied)")}

    with when_file_opened("being saved", happens):
        code, output = box.check(100)
    if event == "tmux can't tell":
        box.assert_error(code, output, "one")
    else:
        assert (code, output["output_state"]) == (0, "nothing_due")
        assert (output["running"], list(output["waiting"])) == ((["one"], []) if box.sessions else ([], ["one"]))
    assert output["deleted"] == []
    assert output["kept"] == [str(box.tar_file("one", 100))]
    assert (folder / "work/file").exists() and (folder / "work/being saved").exists()
    assert (folder / "work/new").exists() is (event == "a file is added")

    box.sessions, box.tmux_failures = set(), {}
    box.snapshot(105)
    assert box.deleted(110) == (["one"] if due_again == 110 else [])
    if due_again > 110:
        assert box.deleted(due_again - 0.01) == []
        assert box.deleted(due_again) == ["one"]


@pytest.mark.parametrize("moment", ["while a file is saved", "between the finished tar file and the deletion"])
def test_second_run_changes_nothing_while_the_first_is_at_work(box: NedBox, moment: str) -> None:
    box.due("one", "two")
    folder = box.claude_tmp / "one"
    (folder / "work/being saved").write_text("y")
    _set_changed(folder, box.at(0))
    second: list[bool] = []

    def run_again() -> None:
        before = _fingerprint(box.home)
        assert (folder / "work/being saved").exists()  # so the first run has not deleted the folder yet
        code, output = box.check(101)
        box.assert_error(code, output)
        second.append(_fingerprint(box.home) == before)

    if moment == "while a file is saved":
        with when_file_opened("being saved", run_again):
            code, output = box.check(100)
    else:
        box.when_tmux_is_asked_after = (box.tar_file("one", 100), run_again)
        code, output = box.check(100)
    assert second == [True]
    assert (code, sorted(output["deleted"]), box.left()) == (0, ["one", "two"], [])
    assert box.tar_files() == {str(box.tar_file(name, 100)) for name in ("one", "two")}
    files = box.unpack(box.tar_file("one", 100))
    assert {name: content for name, (_, content) in files.items()} == {"work/file": b"x", "work/being saved": b"y"}


# What is deleted with a folder, and what never is


def test_links_are_deleted_and_never_followed(box: NedBox) -> None:
    (box.outside / "inner").mkdir(parents=True)
    (box.outside / "inner/file").write_text("keep")
    _set_changed(box.outside, box.at(99))  # since the snapshot, but it isn't in the folder
    before = _fingerprint(box.outside)
    folder = box.folder("one")
    for name, target in {"to-folder": box.outside, "to-file": box.outside / "inner/file", "to-nothing": Path("nowhere")}.items():
        (folder / "work" / name).symlink_to(target)
    _set_changed(folder, box.at(0))
    box.closed("one")
    box.snapshot(30)
    assert box.deleted(100) == ["one"]
    assert box.left() == []
    assert _fingerprint(box.outside) == before


OTHER_NAMES = [".hidden", "_one", "a b"]


def test_folder_with_another_kind_of_name_is_left_alone(box: NedBox) -> None:
    box.due("two", *OTHER_NAMES)
    assert box.deleted(100) == ["two"]
    assert box.left() == sorted(OTHER_NAMES)
    assert all((box.claude_tmp / name / "work/file").exists() for name in OTHER_NAMES)


# The files that are kept, and for how long


def test_files_of_a_deleted_folder_are_kept(box: NedBox) -> None:
    secret = box.outside / "secret"
    secret.parent.mkdir()
    secret.write_text("not in the folder")
    folder = box.folder("one")
    kept = {
        "top": b"top",
        "work/file": b"x",
        "work/empty": b"",
        "work/just small enough": os.urandom(10_000_000),
        """work/it's a "log" $HOME;\n1""": b"odd",
        "-dash/.hidden": b"hidden",
        # Names that are only like those left out
        "node_modules_notes/a": b"kept",
        "work/.git": b"a file, as in a Git worktree",
        "keys/my_auth.json": b"kept",
        "keys/a.pem.txt": b"kept",
        # Folders with only a part of what tells one that can be made again
        ".venv/notes": b"without pyvenv.cfg",
        "half-git/HEAD": b"kept",
        "half-git/objects/a": b"kept",
        "project/pyproject.toml": b"kept",
        "project/src/other/a.py": b"kept",
        "part/src/nn/a.py": b"kept",
    }
    large = os.urandom(10_000_001)
    left_out = {
        "work/large": large,
        **{
            f"{folder}/deep/er/a": b"no"
            for folder in (
                "repo/.git",
                "repo/node_modules",
                "__pycache__",
                "work/.cache",
                "work/.pytest_cache",
                "work/.ruff_cache",
                "work/pytest-of-nedlern",
                "work/environment",
                "work/bare",
                "work/copy",
            )
        },
        "work/environment/pyvenv.cfg": b"no",
        "work/bare/HEAD": b"no",
        "work/bare/objects/a": b"no",
        "work/bare/refs/a": b"no",
        "work/copy/pyproject.toml": b"no",
        "work/copy/src/nn/a.py": b"no",
        **{
            f"keys/{name}": b"secret"
            for name in (".credentials.json", "auth.json", "claude.json", "claude.json.backup", ".claude.json", ".claude.json.backup", "a.pem", "a.key")
        },
    }
    for name, content in {**kept, **left_out}.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(content)
    (folder / "work/link").symlink_to(secret)
    (folder / "work/folder-link").symlink_to(secret.parent)
    _set_changed(folder, box.at(0))
    (box.folder("nothing-kept") / "work/file").write_bytes(large)
    _set_changed(box.claude_tmp / "nothing-kept", box.at(0))
    box.closed("one", "nothing-kept")
    box.snapshot(30)

    before = os.umask(0o022)
    try:
        assert box.deleted(100) == ["nothing-kept", "one"]
    finally:
        os.umask(before)
    tar_file = box.tar_file("one", 100)
    assert box.tar_files() == {str(tar_file)}
    assert box.unpack(tar_file) == {name: (int(box.base.timestamp()), content) for name, content in kept.items()}
    assert tar_file.stat().st_mode & 0o077 == 0


def test_tar_file_that_cannot_be_written_is_an_error_and_the_folder_is_still_deleted(box: NedBox) -> None:
    box.due("one", "two")
    for number in range(5):
        (box.claude_tmp / f"two/work/{number}").write_bytes(os.urandom(150_000))
    _set_changed(box.claude_tmp / "two", box.at(0))
    limits = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (300_000, limits[1]))  # a larger file fails partway, as on a full disk
    try:
        code, output = box.check(100)
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, limits)
    box.assert_error(code, output, "two")
    assert (sorted(output["deleted"]), box.left()) == (["one", "two"], [])
    assert box.tar_files() == {str(box.tar_file("one", 100))}


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read any file")
def test_file_that_cannot_be_read_is_named_and_the_others_are_kept(box: NedBox) -> None:
    box.due("one")
    (box.claude_tmp / "one/a unreadable").write_text("no")
    (box.claude_tmp / "one/a unreadable").chmod(0)
    _set_changed(box.claude_tmp / "one", box.at(0))
    box.assert_error(*box.check(100, "--dry-run"), "a unreadable")
    code, output = box.check(100)
    box.assert_error(code, output, "a unreadable")
    assert (output["deleted"], box.left()) == (["one"], [])
    assert box.unpack(box.tar_file("one", 100)).keys() == {"work/file"}


@pytest.mark.parametrize("backups", ["running", "stopped"])
def test_kept_files_are_deleted_after_90_days(box: NedBox, backups: str) -> None:
    old, fresh = box.old_tar_file("files_outside_claude_tmp", -1 / 60), box.old_tar_file("one", 0)
    os.utime(fresh, (1, 1))  # only the time in the name counts
    box.folder("one", changed=90 * 24 * 60 - 10)
    if backups == "running":
        box.snapshot(90 * 24 * 60 - 60)
    before = _fingerprint(box.home)
    dry_code, dry = box.check(90 * 24 * 60, "--dry-run")
    assert _fingerprint(box.home) == before
    code, output = box.check(90 * 24 * 60)
    if backups == "running":
        assert (code, output["output_state"]) == (0, "deleted")
    else:
        box.assert_error(code, output)
    assert (dry_code, dry["output_state"], dry["changed"]) == (code, output["output_state"], True)
    assert (output["deleted"], output["expired"], dry["expired"]) == ([], [str(old)], [str(old)])
    time = fresh.name.removesuffix(".tar.gz")
    assert box.tar_files() == {str(fresh.with_name(f"{time}_to_{time}.tar.zst"))}  # packed by the same run
    assert box.left() == ["one"]


def test_sessions_folder_is_deleted_only_as_a_whole_90_days_after_its_last_moment(box: NedBox) -> None:
    for name, last_moment in (("session_old", -1 / 60), ("session_fresh", 0)):
        for minutes in (-5000, last_moment):
            box.old_tar_file(name, minutes)
        for file in ("temp_paths.json", "moments.jsonl"):
            (box.kept / name / file).write_text("{}\n")
        os.utime(box.kept / name / "moments.jsonl", (box.at(last_moment).timestamp(),) * 2)
    before = _fingerprint(box.home)
    _, dry = box.check(90 * 24 * 60, "--dry-run")
    assert _fingerprint(box.home) == before
    code, output = box.check(90 * 24 * 60)
    assert (code, output["output_state"]) == (0, "deleted")
    assert output["expired"] == dry["expired"] == [str(box.kept / "session_old")]
    assert [path.name for path in box.kept.iterdir()] == ["session_fresh"]
    first, last = (box.tar_file("session_fresh", minutes).name.removesuffix(".tar.gz") for minutes in (-5000, 0))
    assert {path.name for path in (box.kept / "session_fresh").iterdir()} == {f"{first}_to_{last}.tar.zst", "temp_paths.json", "moments.jsonl"}


@pytest.mark.parametrize("backups", ["running", "stopped"])
def test_a_days_requests_of_mini_agents_are_deleted_90_days_after_the_day_ended(box: NedBox, backups: str) -> None:
    requests = box.kept / "mini_agent_requests"
    day = box.base.date()
    old, fresh, *others = [requests / name for name in (f"{day}", f"{day + timedelta(days=1)}", "2020-01-01_copy", "notes")]
    for folder in (old, fresh, *others):
        (folder / "texts").mkdir(parents=True)
        (folder / "texts/a").write_text("a request")
        (folder / "runs.jsonl").write_text("{}\n")
        os.utime(folder, (1, 1))  # only the day in the name counts
    midnight = datetime(day.year, day.month, day.day, tzinfo=UTC) + timedelta(days=1)
    limit = (midnight - box.base) / timedelta(minutes=1) + 90 * 24 * 60
    box.folder("one", changed=limit - 10)
    if backups == "running":
        box.snapshot(limit - 60)
    before = _fingerprint(box.home)
    assert box.check(limit, "--dry-run")[1]["expired"] == []
    _, dry = box.check(limit + 1, "--dry-run")
    assert _fingerprint(box.home) == before
    kept = [_fingerprint(folder) for folder in (fresh, *others)]
    code, output = box.check(limit + 1)
    if backups == "running":
        assert (code, output["output_state"]) == (0, "deleted")
    else:
        box.assert_error(code, output)
    assert output["expired"] == dry["expired"] == [str(old)]
    assert any(str(day) in action for action in dry["planned_actions"])
    assert not old.exists() and [_fingerprint(folder) for folder in (fresh, *others)] == kept


# Deletions that fail, and the next session


def test_next_session_gets_the_full_90_minutes(box: NedBox) -> None:
    box.folder("one", changed=-30)
    box.snapshot(-10)
    assert box.deleted(0) == []
    assert box.deleted(120) == ["one"]
    assert box.closed_since() == {}
    box.folder("one", changed=126)  # of a session that no run sees, from minute 125 to 178
    box.snapshot(170)
    assert box.deleted(180) == []
    assert box.closed_since() == {"one": box.at(180)}
    assert box.deleted(269.99) == []
    assert box.deleted(270) == ["one"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write to any folder")
def test_folder_that_cannot_be_deleted_is_an_error_and_the_next_run_tries_again(box: NedBox) -> None:
    box.due("one", "two", "three")
    work = box.claude_tmp / "two/work"
    # Only now, because the run opens the folders that were closed when it started.
    box.when_tmux_is_asked_after = (box.tar_file("two", 100), lambda: work.chmod(0o500))
    try:
        code, output = box.check(100)
    finally:
        work.chmod(0o700)
    box.assert_error(code, output, "two")
    assert (sorted(output["deleted"]), box.left()) == (["one", "three"], ["two"])
    assert box.check(160)[0] == 0
    assert box.left() == []
    # What the first run kept stays, whatever the second one adds.
    assert "work/file" in box.unpack(box.tar_file("two", 100))


@pytest.mark.skipif(os.geteuid() == 0, reason="root can enter any folder")
def test_closed_folders_of_a_closed_session_are_opened_and_later_deleted(box: NedBox) -> None:
    modes = {"listable/inner": 0, "listable": 0o600, "nothing": 0, "read-only": 0o500, "pytest-of-nedlern/read-only": 0o500}  # the inner one first
    for name in ("one", "busy"):
        for closed in modes:
            (box.claude_tmp / name / closed).mkdir(parents=True, exist_ok=True)
            (box.claude_tmp / name / closed / "file").write_text(closed)
        (box.claude_tmp / name / "listable/auth.json").write_text("secret")
    box.outside.mkdir()
    (box.outside / "file").write_text("keep")
    (box.claude_tmp / "one/link").symlink_to(box.outside)
    for name in ("one", "busy"):
        _set_changed(box.claude_tmp / name, box.at(-6000))
        for closed, mode in modes.items():
            (box.claude_tmp / name / closed).chmod(mode)
    box.outside.chmod(0o500)
    box.sessions = {"busy"}
    box.closed("one", since=-3000)

    def minute(seconds: float) -> float:
        return (seconds - box.base.timestamp()) / 60

    try:
        # A snapshot after the last change, so only the opening, at the real time after it, keeps the folder from being due.
        snapshot = int(time.time()) + 1
        time.sleep(snapshot + 0.05 - time.time())
        box.snapshot(minute(snapshot) + 0.001)
        code, output = box.check(minute(snapshot) + 100, "--dry-run")
        assert (code, output["output_state"], output["changed"], output["deleted"], list(output["waiting"])) == (0, "nothing_due", True, [], ["one"])
        planned = "\n".join(output["planned_actions"])
        assert all(f"one/{closed}" in planned for closed in ("listable", "nothing", "read-only", "pytest-of-nedlern/read-only"))
        assert "listable/inner" not in planned and "busy/" not in planned
        assert [(box.claude_tmp / "one" / closed).stat().st_mode & 0o777 for closed in ("listable", "nothing", "read-only")] == [0o600, 0, 0o500]

        code, output = box.check(minute(snapshot) + 100)  # changed is true only for the opening
        assert (code, output["output_state"], output["changed"], output["deleted"], list(output["waiting"])) == (0, "nothing_due", True, [], ["one"])
        assert all((box.claude_tmp / "one" / closed).stat().st_mode & 0o700 == 0o700 for closed in reversed(modes))

        folder = box.claude_tmp / "one"
        opened = minute(max(path.lstat().st_ctime for path in [folder, *folder.rglob("*")]))
        box.snapshot(opened + 30)
        for minutes, deleted in ((opened + 89.99, []), (opened + 90.01, ["one"])):
            code, output = box.check(minutes)
            assert (code, output["deleted"]) == (0, deleted)
        assert box.left() == ["busy"]
        assert box.unpack(box.tar_file("one", opened + 90.01)).keys() == {"listable/inner/file", "listable/file", "nothing/file", "read-only/file"}
        for closed in reversed(modes):  # the outer one first, opened to reach the inner one
            assert (box.claude_tmp / "busy" / closed).stat().st_mode & 0o777 == modes[closed]
            (box.claude_tmp / "busy" / closed).chmod(0o700)
        assert (box.outside.stat().st_mode & 0o777, (box.outside / "file").read_text()) == (0o500, "keep")
    finally:  # so that pytest can delete them
        for top in (box.outside, *(box.claude_tmp / name / closed for name in ("one", "busy") for closed in reversed(modes))):
            if top.exists():
                top.chmod(0o700)


# --dry-run and usage


def test_dry_run_deletes_and_writes_nothing(box: NedBox) -> None:
    box.due("one", "busy")
    box.folder("new", changed=80)
    box.sessions = {"busy"}
    before = _fingerprint(box.home)
    code, output = box.check(100, "--dry-run")
    assert (code, output["output_state"], output["changed"]) == (0, "deleted", True)
    assert (output["deleted"], list(output["waiting"]), output["running"]) == (["one"], ["new"], ["busy"])
    assert output["planned_actions"] and all(isinstance(action, str) for action in output["planned_actions"])
    assert _fingerprint(box.home) == before


@pytest.mark.parametrize(("arguments", "exit_code"), [(["--help"], 0), (["--unknown"], 2), (["--dry"], 2)])
def test_help_and_usage_errors(box: NedBox, arguments: list[str], exit_code: int) -> None:
    box.due("one")
    before = _fingerprint(box.home)
    with pytest.raises(SystemExit) as exit_info:
        box.check(100, *arguments)
    printed = box.capsys.readouterr()
    assert exit_info.value.code == exit_code
    if exit_code:
        assert printed.out == "" and "usage" in printed.err.lower()
    else:
        assert "--dry-run" in printed.out
    assert _fingerprint(box.home) == before
