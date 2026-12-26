from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from nn.operations.maintenance.agent_temp_files_delete.agent_temp_files_delete import AgentTempFilesPaths, run_agent_temp_files_delete_cli

SAVED = "RSYNC Snapshot saved successfully (12s)"
NO_SESSION = [
    "can't find session: one",
    "no server running on /tmp/tmux-1000/default",
    "error connecting to /tmp/tmux-1000/default (No such file or directory)",
]
OUTPUT_FIELDS = {"output_state", "dry_run", "changed", "newest_snapshot_start", "deleted", "waiting", "running"}

# Python tells an audit hook of each deletion just before it happens. A hook can't be removed, so one hook serves every test.
_at_deletion: list[Callable[[str], None]] = []
_hooks_added: list[bool] = []


def _audit(event: str, arguments: tuple[Any, ...]) -> None:
    if _at_deletion and event in ("os.remove", "os.rmdir"):
        _at_deletion[0](os.path.basename(os.fsdecode(arguments[0])))


@pytest.fixture
def at_deletion() -> Iterator[list[Callable[[str], None]]]:
    """Put a function in this list, and it is called with the name of each file or folder that is about to be deleted."""
    if not _hooks_added:
        sys.addaudithook(_audit)
        _hooks_added.append(True)
    yield _at_deletion
    _at_deletion.clear()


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
        self.claude_tmp.mkdir(parents=True)
        self.logs.mkdir()
        self.base = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=10)
        self.sessions: set[str] = set()
        self.tmux_failures: dict[str, tuple[int, str] | Exception] = {}
        self.no_session = NO_SESSION[0]
        self.after_tmux: Callable[[str], None] = lambda name: None  # called when tmux has made up its answer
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
            failure = self.tmux_failures.get(name, (0, "") if name in self.sessions else (1, self.no_session))
            self.after_tmux(name)
            if isinstance(failure, Exception):
                raise failure
            return subprocess.CompletedProcess(command, failure[0], "", failure[1])
        self.other_commands.append(command)
        raise FileNotFoundError(command[0])

    def _paths(self) -> set[str]:
        return {os.path.join(folder, name) for folder, inner, files in os.walk(self.claude_tmp) for name in inner + files}

    def closed_since(self) -> dict[str, datetime]:
        return {name: datetime.fromisoformat(at) for name, at in json.loads(self.state_file.read_text()).items()}

    def check(self, minutes: float, *arguments: str) -> tuple[int, dict[str, Any]]:
        """Run the command at this minute, and return its exit code and its JSON. After a real run, changed must be true to the facts."""
        paths = AgentTempFilesPaths(home=self.home, timeshift_logs=self.logs)
        files, state = self._paths(), self.state_file.read_bytes() if self.state_file.exists() else None
        code = run_agent_temp_files_delete_cli(list(arguments), paths=paths, run=self._run, now=lambda: self.at(minutes))
        printed = self.capsys.readouterr()
        self.stderr = printed.err
        output = json.loads(printed.out)
        if set(output) != {"output_state", "reasons"}:
            assert set(output) >= OUTPUT_FIELDS and output["dry_run"] is ("--dry-run" in arguments)
            if not arguments:
                state_changed = state != (self.state_file.read_bytes() if self.state_file.exists() else None)
                assert output["changed"] is (bool(files - self._paths()) or state_changed)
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
        assert not any((self.claude_tmp / f".deleting-{name}").exists() for name in output["deleted"])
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
    # Pytest can't delete a folder that its owner may not read. The command may have renamed it, so look everywhere.
    for folder, inner, _ in os.walk(tmp_path):
        for name in inner:
            if not (Path(folder) / name).is_symlink():
                (Path(folder) / name).chmod(0o700)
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


def test_run_that_could_not_tell_did_not_find_the_session_closed(box: NedBox) -> None:
    box.folder("one", changed=-300)
    box.snapshot(-60)
    box.tmux_failures = {"one": (1, "Permission denied")}
    box.check(0)
    box.tmux_failures = {}
    assert box.deleted(60) == box.deleted(149.99) == []
    assert box.deleted(150) == ["one"]


@pytest.mark.parametrize("changed", ["one", "one/work", "one/work/file", "one/work/link"])
def test_90_minutes_count_from_the_last_change_of_anything_in_the_folder(box: NedBox, changed: str) -> None:
    folder = box.folder("one")
    (folder / "work/link").symlink_to("file")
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


def test_last_reading_is_not_a_change(box: NedBox) -> None:
    box.due("one")
    os.utime(box.claude_tmp / "one/work/file", (box.at(99).timestamp(), box.at(0).timestamp()))
    assert box.deleted(100) == ["one"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read any folder")
@pytest.mark.parametrize("mode", [0o000, 0o300, 0o600], ids=["closed", "unlistable", "unsearchable"])
@pytest.mark.parametrize("unread", ["one", "one/work"])
def test_folder_that_cannot_be_read_is_left_alone(box: NedBox, unread: str, mode: int) -> None:
    box.due("one", "two")
    os.utime(box.claude_tmp / "one/work/file", (box.at(99).timestamp(),) * 2)  # nobody can see that it changed after the snapshot
    (box.claude_tmp / unread).chmod(mode)
    try:
        code, output = box.check(100)
    finally:
        if (box.claude_tmp / unread).exists():
            (box.claude_tmp / unread).chmod(0o700)
    box.assert_error(code, output, "one")
    assert (output["deleted"], box.left()) == (["two"], ["one"])
    assert (box.claude_tmp / "one/work/file").exists()


def test_empty_folder_is_never_due(box: NedBox) -> None:
    (box.claude_tmp / "one").mkdir()
    _set_changed(box.claude_tmp / "one", box.at(-6000))
    box.closed("one", since=-6000)
    box.snapshot(30)
    assert box.deleted(100) == []
    assert box.left() == ["one"]


# Snapshots


@pytest.mark.parametrize(("start", "deleted"), [(-10, []), (0, []), (1 / 60, ["one"])])
def test_snapshot_must_have_started_after_the_last_change(box: NedBox, start: float, deleted: list[str]) -> None:
    box.folder("one")
    box.closed("one")
    box.snapshot(start, minutes=20)  # its log is always begun after the change
    assert box.deleted(200) == deleted
    assert box.left() == ([] if deleted else ["one"])


UNFINISHED = {
    "not-saved": {"saved": "RSYNC Snapshot failed"},
    "no-control-file": {"control": "Didn't create control file: "},
    "neither": {"saved": "", "control": ""},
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


@pytest.mark.parametrize("name", ["2199-01-01_00-00-00_restore.log", "2199-01-01_00-00-00_backup.log.1", "2199-01-01_00-00-00_backup.txt"])
def test_other_files_beside_the_logs_do_not_count(box: NedBox, name: str) -> None:
    box.folder("one")
    box.closed("one")
    box.snapshot(-10)
    box.snapshot(60, log_name=name)
    assert box.deleted(100) == []


def test_newest_log_is_the_last_by_name(box: NedBox) -> None:
    box.folder("one")
    newest = box.snapshot(60)
    oldest = box.snapshot(-60)
    os.utime(newest, (1, 1))
    os.utime(oldest, (2, 2))
    _, output = box.check(100)
    assert datetime.fromisoformat(output["newest_snapshot_start"]).astimezone() == box.at(60)


@pytest.fixture
def set_zone(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[str], None]]:
    def set_zone(zone: str) -> None:
        monkeypatch.setenv("TZ", zone)
        time.tzset()

    yield set_zone
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize("zone", ["XXX+8", "XXX-5:30"])  # 8 hours behind UTC, and 5 and a half ahead of it
def test_snapshot_start_is_in_local_time(box: NedBox, set_zone: Callable[[str], None], zone: str) -> None:
    set_zone(zone)
    box.due("one", "two")
    _set_changed(box.claude_tmp / "two", box.at(31))
    _, output = box.check(130)
    assert datetime.fromisoformat(output["newest_snapshot_start"]).astimezone() == box.at(30)
    assert (output["deleted"], list(output["waiting"])) == (["one"], ["two"])


def _add_leftover_and_running(box: NedBox) -> None:
    box.due("one", "busy")
    box.folder(".deleting-old")
    box.sessions = {"busy"}


def test_snapshot_of_6_hours_ago_is_new_enough(box: NedBox) -> None:
    _add_leftover_and_running(box)
    assert box.deleted(30 + 360) == ["old", "one"]
    assert box.left() == ["busy"]


@pytest.mark.parametrize("logs", ["old", "unfinished", "none", "no-folder"])
def test_nothing_is_deleted_if_the_backups_have_stopped(box: NedBox, logs: str) -> None:
    _add_leftover_and_running(box)
    if logs != "old":
        shutil.rmtree(box.logs)
    if logs in ("unfinished", "none"):
        box.logs.mkdir()
    if logs == "unfinished":
        box.snapshot(380, saved="")
    before = _fingerprint(box.claude_tmp)
    code, output = box.check(30 + 360 + 1 / 60)
    box.assert_error(code, output)
    assert (_fingerprint(box.claude_tmp), output["deleted"]) == (before, [])
    assert (output["newest_snapshot_start"] is None) == (logs != "old")


@pytest.mark.parametrize("claude_tmp", ["missing", "empty", "only-a-file"])
@pytest.mark.parametrize("has_snapshot", [True, False])
def test_no_folders(box: NedBox, claude_tmp: str, has_snapshot: bool) -> None:
    if claude_tmp == "missing":
        box.claude_tmp.rmdir()
    if claude_tmp == "only-a-file":
        (box.claude_tmp / "one").write_text("x")
    if has_snapshot:
        box.snapshot(30)
    code, output = box.check(100)
    assert (code, output["output_state"], output["newest_snapshot_start"]) == (0, "nothing_due", None)
    assert (output["changed"], output["deleted"], output["waiting"], output["running"]) == (False, [], {}, [])
    if claude_tmp == "only-a-file":
        assert box.left() == ["one"]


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
        (1, ""),
        (127, "tmux: not found"),
        FileNotFoundError("tmux"),
        subprocess.TimeoutExpired("tmux", 1),
    ],
    ids=["not-allowed", "silent", "exit-127", "missing", "timeout"],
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


# A session that starts during a run


def test_file_that_a_new_session_writes_just_after_the_check_is_kept(box: NedBox) -> None:
    box.due("one")

    def start(name: str) -> None:
        box.sessions.add(name)
        (box.claude_tmp / "one/new").write_text("x")
        for path in (box.claude_tmp / "one/new", box.claude_tmp / "one"):
            os.utime(path, (box.at(100).timestamp(),) * 2)

    box.after_tmux = start
    box.check(100)
    assert (box.claude_tmp / "one/new").exists()


def test_session_that_starts_during_the_deletion_keeps_its_new_folder(box: NedBox, at_deletion: list[Callable[[str], None]]) -> None:
    box.due("one")

    def start(_: str) -> None:
        if (box.claude_tmp / ".deleting-one").exists() and not (box.claude_tmp / "one").exists():
            (box.claude_tmp / "one").mkdir()
            (box.claude_tmp / "one/new").write_text("x")

    at_deletion.append(start)
    code, output = box.check(100)
    at_deletion.clear()
    assert (code, output["deleted"], box.left()) == (0, ["one"], ["one"])
    assert [path.name for path in (box.claude_tmp / "one").iterdir()] == ["new"]


def test_session_that_starts_while_another_folder_is_deleted_keeps_its_files(box: NedBox, at_deletion: list[Callable[[str], None]]) -> None:
    box.due("one", "two")
    started: list[Path] = []

    def start(_: str) -> None:
        if started or not any((box.claude_tmp / f".deleting-{name}").exists() for name in ("one", "two")):
            return
        name = "two" if (box.claude_tmp / ".deleting-one").exists() else "one"
        box.sessions.add(name)
        started.append(box.claude_tmp / name / "new")
        started[0].parent.mkdir(exist_ok=True)
        started[0].write_text("x")
        for path in (started[0], started[0].parent):
            os.utime(path, (box.at(100).timestamp(),) * 2)

    at_deletion.append(start)
    box.check(100)
    at_deletion.clear()
    assert started and started[0].exists()


# What is deleted with a folder, and what never is


@pytest.mark.parametrize("top_is_read_only", [False, True])
def test_folder_is_deleted_with_everything_in_it(box: NedBox, top_is_read_only: bool) -> None:
    folder = box.folder("one")
    (folder / "work/.hidden").write_text("x")
    (folder / "work/two\nlines").write_text("x")
    (folder / "work" / os.fsdecode(b"not-utf8-\xff")).write_text("x")
    os.mkfifo(folder / "work/pipe")
    for name in ("read-only", "read-only/inner"):
        (folder / name).mkdir()
        (folder / name / "file").write_text("x")
        (folder / name / "file").chmod(0o400)
    _set_changed(folder, box.at(0))
    for name in ("read-only/inner", "read-only", *(["."] if top_is_read_only else [])):
        (folder / name).chmod(0o500)
    box.closed("one")
    box.snapshot(30)
    assert box.deleted(100) == ["one"]
    assert box.left() == []


def _make_outside(box: NedBox) -> dict[str, tuple[int, object]]:
    (box.outside / "inner").mkdir(parents=True)
    (box.outside / "inner/file").write_text("keep")
    (box.outside / "file").write_text("keep")
    (box.outside / "file").chmod(0o400)
    _set_changed(box.outside, box.at(99))
    (box.outside / "inner").chmod(0o500)
    return _fingerprint(box.outside)


@pytest.mark.parametrize("read_only", [[], ["work"], ["work", "."]], ids=["none", "work", "both"])
def test_links_are_deleted_and_never_followed(box: NedBox, read_only: list[str]) -> None:
    before = _make_outside(box)
    folder = box.folder("one")
    targets = {
        "to-folder": box.outside,
        "to-read-only": box.outside / "inner",
        "to-file": box.outside / "file",
        "to-nothing": Path("nowhere"),
        "up": Path(".."),
    }
    for name, target in targets.items():
        (folder / "work" / name).symlink_to(target)
        (folder / name).symlink_to(target)
    _set_changed(folder, box.at(0))
    for name in read_only:
        (folder / name).chmod(0o500)
    box.closed("one")
    box.snapshot(30)
    # What the links point to has changed since the snapshot, but isn't in the folder.
    assert box.deleted(100) == ["one"]
    assert box.left() == []
    assert _fingerprint(box.outside) == before


@pytest.mark.parametrize("name", ["one", ".deleting-one"])
def test_link_or_file_directly_in_claude_tmp_is_left_alone(box: NedBox, name: str) -> None:
    before = _make_outside(box)
    box.due("two")
    (box.claude_tmp / name).symlink_to(box.outside)
    (box.claude_tmp / f"{name}-file").write_text("x")
    os.utime(box.claude_tmp / name, (box.at(0).timestamp(),) * 2, follow_symlinks=False)
    os.utime(box.claude_tmp / f"{name}-file", (box.at(0).timestamp(),) * 2)
    box.closed("two", name, f"{name}-file")
    assert box.deleted(100) == ["two"]
    assert box.left() == [name, f"{name}-file"]
    assert (box.claude_tmp / name).is_symlink()
    assert _fingerprint(box.outside) == before


@pytest.mark.parametrize("target", ["folder", "nothing"])
def test_folder_is_kept_if_the_name_for_its_deletion_is_a_link(box: NedBox, target: str) -> None:
    outside = _make_outside(box)
    box.due("one", "two")
    link = box.claude_tmp / ".deleting-one"
    link.symlink_to(box.outside if target == "folder" else box.outside / "missing")
    before = _fingerprint(box.claude_tmp / "one")
    code, output = box.check(100)
    box.assert_error(code, output, "one")
    assert (output["deleted"], box.left()) == (["two"], [".deleting-one", "one"])
    assert link.is_symlink() and _fingerprint(box.claude_tmp / "one") == before
    assert _fingerprint(box.outside) == outside


@pytest.mark.parametrize("arguments", [[], ["--dry-run"]])
def test_nothing_is_deleted_if_claude_tmp_is_a_link(box: NedBox, arguments: list[str]) -> None:
    _add_leftover_and_running(box)
    box.claude_tmp.rename(box.outside)
    box.claude_tmp.symlink_to(box.outside)
    before = _fingerprint(box.outside)
    code, output = box.check(100, *arguments)
    box.assert_error(code, output, "claude_tmp")
    assert _fingerprint(box.outside) == before


OTHER_NAMES = [".hidden", "_one", "-one", "a b", "a.b", "one\n", ".deleting-", ".deleting-a b", ".deleting-.one"]


def test_folder_with_another_kind_of_name_is_left_alone(box: NedBox) -> None:
    box.due("two", *OTHER_NAMES)
    assert box.deleted(100) == ["two"]
    assert box.left() == sorted(OTHER_NAMES)
    assert all((box.claude_tmp / name / "work/file").exists() for name in OTHER_NAMES)


# Deletions that fail or were left unfinished


@pytest.mark.parametrize("folder_of_one", ["none", "due", "waiting", "running"])
def test_folder_left_from_an_unfinished_run_is_deleted(box: NedBox, folder_of_one: str) -> None:
    box.snapshot(60)
    folder = box.folder(".deleting-one", changed=99)  # neither its age nor the snapshot's matters
    (folder / "work").chmod(0o500)
    if folder_of_one != "none":
        box.folder("one", changed=50 if folder_of_one == "waiting" else 0)
        box.closed("one")
    box.sessions = {"one"} if folder_of_one == "running" else set()
    assert box.deleted(100) == ["one"]  # once, also if both folders were deleted
    assert box.left() == (["one"] if folder_of_one in ("waiting", "running") else [])
    if folder_of_one == "waiting":
        assert box.closed_since() == {"one": box.base}
        assert box.deleted(140) == ["one"]


@pytest.mark.parametrize("first_deletion_fails", [False, True])
def test_next_session_gets_the_full_90_minutes(box: NedBox, at_deletion: list[Callable[[str], None]], first_deletion_fails: bool) -> None:
    def refuse(_: str) -> None:
        if (box.claude_tmp / ".deleting-one").exists():
            raise PermissionError(1, "Operation not permitted")

    box.folder("one", changed=-30)
    box.snapshot(-10)
    assert box.deleted(0) == []
    if first_deletion_fails:
        at_deletion.append(refuse)
        box.assert_error(*box.check(120), "one")
        at_deletion.clear()
        assert box.left() == [".deleting-one"]
    else:
        assert box.deleted(120) == ["one"]
        assert box.closed_since() == {}
    box.folder("one", changed=126)  # of a session that no run sees, from minute 125 to 178
    box.snapshot(170)
    assert box.deleted(180) == (["one"] if first_deletion_fails else [])
    assert box.closed_since() == {"one": box.at(180)}
    assert box.deleted(240) == box.deleted(269.99) == []
    assert (box.claude_tmp / "one/work/file").exists()
    assert box.deleted(270) == ["one"]


def test_folder_that_cannot_be_deleted_is_an_error_and_the_next_run_tries_again(box: NedBox, at_deletion: list[Callable[[str], None]]) -> None:
    box.due("one", "two", "three")
    (box.claude_tmp / "two/work/stuck").write_text("x")
    _set_changed(box.claude_tmp / "two", box.at(0))

    def refuse(name: str) -> None:
        if name == "stuck":
            raise PermissionError(1, "Operation not permitted", name)

    at_deletion.append(refuse)
    code, output = box.check(100)
    at_deletion.clear()
    box.assert_error(code, output, "two")
    assert sorted(output["deleted"]) == ["one", "three"]
    assert box.left() in (["two"], [".deleting-two"])
    code, output = box.check(160)
    assert (code, box.left()) == (0, [])


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write to any folder")
def test_claude_tmp_that_cannot_be_written(box: NedBox) -> None:
    box.due("one")
    box.claude_tmp.chmod(0o500)
    try:
        code, output = box.check(100)
    finally:
        box.claude_tmp.chmod(0o700)
    box.assert_error(code, output, "one")
    assert output["deleted"] == []
    box.check(160)
    assert box.left() == []


# Running sessions


def test_folder_of_a_running_session_is_left_alone(box: NedBox) -> None:
    box.due("busy", "done", "Busy-2")
    for path in (box.claude_tmp / "busy").rglob("*"):
        os.utime(path, (1, 1))
    box.sessions = {"busy", "Busy-2", "without-a-folder"}
    before = _fingerprint(box.claude_tmp / "busy")
    code, output = box.check(100)
    assert (code, output["deleted"], sorted(output["running"])) == (0, ["done"], ["Busy-2", "busy"])
    assert box.left() == ["Busy-2", "busy"]
    assert _fingerprint(box.claude_tmp / "busy") == before


# The file of closed sessions


@pytest.mark.parametrize(
    "state",
    [b"", b"{", b"\xff", b"[]", b"null", b'{"one": 5}', b'{"one": null}', b'{"one": "yesterday"}'],
    ids=["empty", "cut", "not-text", "list", "null", "number", "null-time", "not-a-time"],
)
@pytest.mark.parametrize("arguments", [[], ["--dry-run"]])
def test_unusable_file_stops_the_run(box: NedBox, state: bytes, arguments: list[str]) -> None:
    _add_leftover_and_running(box)
    box.state_file.write_bytes(state)
    before = _fingerprint(box.home)
    code, output = box.check(100, *arguments)
    box.assert_error(code, output, str(box.state_file))
    assert set(output) == {"output_state", "reasons"}
    assert _fingerprint(box.home) == before
    box.state_file.unlink()
    assert box.deleted(110) == ["old"]  # the 90 minutes of "one" start again
    assert box.deleted(200) == ["one"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write to any folder")
def test_file_that_cannot_be_written(box: NedBox) -> None:
    box.folder("one")
    box.snapshot(30)
    box.state_file.parent.mkdir(parents=True)
    box.state_file.parent.chmod(0o500)
    try:
        code, output = box.check(100)
    finally:
        box.state_file.parent.chmod(0o700)
    box.assert_error(code, output)
    assert box.left() == ["one"]


# --dry-run and usage


def test_dry_run_deletes_and_writes_nothing(box: NedBox) -> None:
    _add_leftover_and_running(box)
    box.folder("new", changed=80)
    before = _fingerprint(box.home)
    code, output = box.check(100, "--dry-run")
    assert (code, output["output_state"], output["changed"]) == (0, "deleted", True)
    assert (sorted(output["deleted"]), list(output["waiting"]), output["running"]) == (["old", "one"], ["new"], ["busy"])
    assert output["planned_actions"] and all(isinstance(action, str) for action in output["planned_actions"])
    assert _fingerprint(box.home) == before
    assert box.deleted(100) == ["old", "one"]


def test_dry_run_creates_no_file(box: NedBox) -> None:
    box.folder("one")
    box.snapshot(30)
    before = _fingerprint(box.home)
    assert box.check(100, "--dry-run")[0] == 0
    assert _fingerprint(box.home) == before


@pytest.mark.parametrize(("arguments", "exit_code"), [(["--help"], 0), (["--unknown"], 2), (["--dry"], 2), (["--dry-run=yes"], 2), (["one"], 2)])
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
