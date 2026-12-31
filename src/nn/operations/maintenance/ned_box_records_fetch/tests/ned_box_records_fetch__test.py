from __future__ import annotations

import math
import os
import shutil
import stat
import subprocess
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from nn.operations.maintenance.ned_box_records_fetch.ned_box_records_fetch import run_ned_box_records_fetch_cli
from nn.operations.maintenance.tests.command_output__common import read_command_output

SESSIONS = ".codex/sessions"
AGENTS = ".local/state/nn-agents"
NN_LOGS = ".local/state/NN_logs"
GEMINI = ".gemini/antigravity-cli"
CHANGING = [".claude/projects", SESSIONS, f"{GEMINI}/brain", f"{GEMINI}/conversations", NN_LOGS, AGENTS, "NN-pages", "NN-closed-pages"]
OLD_LOGS = ["nedsnodes-logs", "archive"]
ODD_NAME = """it's a "log" $HOME; 1"""
SECRET = b"secretmarker"
LEFT_OUT = [
    ".claude/projects/deep/er/.credentials.json",
    "nedsnodes-logs/first/deep/.credentials.json",
    f"{AGENTS}/claude_tmp/a",
    f"{AGENTS}/agent_temp_files_kept/one/a",
    f"{AGENTS}/mac-transcripts/a",
    f"{AGENTS}/mac-codex-sessions/a",
    f"{AGENTS}/mac-state/a",
    f"{AGENTS}/github-app/a",
    f"{AGENTS}/claude.json",
    f"{AGENTS}/claude.json.backup",
    f"{NN_LOGS}/agent_systems/session_records/deep/a.jsonl",
    "archive/claude-projects-2026-12-08/a",
]
PACIFIC = timezone(timedelta(hours=-8))
Failure = int | Exception | slice  # a slice: only this part of what ned-box sent arrives, and ssh exits 0
Files = dict[str, tuple[int, int, bytes]]


def _files(top: Path) -> Files:
    """The mode, time and content of every file below top, or of top itself."""
    paths = [top] if top.is_file() else [path for path in top.rglob("*") if path.is_file()]
    return {str(path.relative_to(top)): (path.stat().st_mode, int(path.stat().st_mtime), path.read_bytes()) for path in paths}


def _compressed_archive_name(clock: datetime) -> str:
    return f"{clock.astimezone(UTC):%Y-%m-%dT%H%M%SZ}.tar.zst"


def _names(text: str, folder: str) -> bool:
    """Whether the text names this folder. Every line has "compressed archive" in it, which doesn't name the folder archive."""
    return folder in text.replace("compressed archive", "")


class Records:
    """A temporary home folder for the Mac, and a local folder in place of ned-box's home."""

    def __init__(self, root: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.home = root / "mac"
        self.box = root / "box"
        self.programs = root / "programs"  # first on ned-box's PATH
        self.unpacked = root / "unpacked"
        self.target = self.home / "NN_records_from_ned-box"
        self.capsys = capsys
        self.platform = "darwin"
        self.runs = 0
        self.failing = ""  # a command whose script has this text fails
        self.failure: Failure = 255
        self.meanwhile: Callable[[], object] | None = None  # done once, while a compressed archive of SESSIONS is being fetched
        # The real clock never reaches an hour before this, so a compressed archive of this time is newer than every file here.
        self.clock = datetime.now(PACIFIC) + timedelta(hours=3)
        self.home.mkdir()
        self.programs.mkdir()
        for folder in CHANGING:
            self.write(f"{folder}/a.jsonl", folder)
            self.write(f"{folder}/deep/{ODD_NAME}", "odd")
        for folder in OLD_LOGS:
            self.write(f"{folder}/first/deep/a.log", folder)
            self.write(f"{folder}/second.log", "second")
            self.write(f"{folder}/{ODD_NAME}/{ODD_NAME}", "odd")
        for name in LEFT_OUT:
            self.write(name, SECRET)

    def write(self, name: str, content: str | bytes) -> Path:
        path = self.box / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode() if isinstance(content, str) else content)
        return path

    def set_clock_an_hour_ahead(self) -> int:
        """A compressed archive of this clock counts later changes from the next whole second, which is returned."""
        cut = math.ceil(time.time() + 0.05)  # compressed archives count in whole seconds
        self.clock = datetime.fromtimestamp(cut, PACIFIC) + timedelta(hours=1)
        return cut

    def replace_tar(self, script: str) -> None:
        """Put a shell script before ned-box's tar. In it, TAR is the real one."""
        program = self.programs / "tar"
        program.write_text(f"#!/bin/sh\n{script.replace('TAR', str(shutil.which('tar')))}\n")
        program.chmod(0o755)

    def _run(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
        self.runs += 1
        assert command[0] == "ssh" and command[-2] == "ned-box", "not a command of the form ssh OPTIONS ned-box SCRIPT"
        assert options["stdin"] == subprocess.DEVNULL
        assert options["timeout"] == 6 * 60 * 60
        if self.meanwhile and SESSIONS in command[-1] and hasattr(options.get("stdout"), "fileno"):
            meanwhile, self.meanwhile = self.meanwhile, None
            meanwhile()
        # ned-box's local time isn't UTC.
        environment = {"HOME": str(self.box), "PATH": f"{self.programs}:{os.environ['PATH']}", "TZ": "America/Los_Angeles"}
        on_box: dict[str, Any] = {**options, "cwd": self.box, "env": environment, "timeout": 60}
        is_failing = bool(self.failing) and self.failing in command[-1]
        if is_failing and isinstance(self.failure, slice):
            if hasattr(options.get("stdout"), "fileno"):
                sent = subprocess.run(["bash", "-c", command[-1]], check=False, **{**on_box, "stdout": subprocess.PIPE})
                assert sent.stdout, "ned-box sent nothing that could be cut off"
                os.write(options["stdout"].fileno(), sent.stdout[self.failure])
                return subprocess.CompletedProcess(command, sent.returncode, None, sent.stderr)
        elif is_failing:
            if isinstance(self.failure, Exception):
                raise self.failure
            if hasattr(options.get("stdout"), "fileno"):
                os.write(options["stdout"].fileno(), b"half a compressed archive" * 100_000)
            return subprocess.CompletedProcess(command, self.failure, b"", b"ssh: connection lost")
        return subprocess.run(["bash", "-c", command[-1]], check=False, **on_box)

    def run(self, *argv: str) -> tuple[int, dict[str, Any]]:
        self.runs = 0
        code = run_ned_box_records_fetch_cli(list(argv), home=self.home, run=self._run, now=lambda: self.clock, platform=lambda: self.platform)
        output = read_command_output("ned_box_records_fetch", code, *self.capsys.readouterr())
        assert not list(self.home.rglob("unfinished"))
        if code == 2:
            assert output["output_state"] == "error" and output["reasons"]
        return code, output

    def fetch(self) -> dict[str, Any]:
        code, output = self.run("--apply")
        assert (code, output["output_state"]) == (0, "fetched"), output
        return output

    def plan(self) -> list[str]:
        """The planned actions of a run without --apply, which must write nothing."""
        before = sorted(self.home.rglob("*")), _files(self.home)
        code, output = self.run()
        assert (code, output["output_state"]) == (0, "fetched"), output
        assert (sorted(self.home.rglob("*")), _files(self.home)) == before
        assert output["changed"] is bool(output["planned_actions"])
        return output["planned_actions"]

    def compressed_archives(self, folder: str = "") -> set[str]:
        top = self.target / folder
        return {str(path.relative_to(top)) for path in top.rglob("*.tar.zst")}

    def unpack(self, folder: str, compressed_archive: str, item: str = "") -> Files:
        """The files in a compressed archive, named from the folder, or from the item."""
        shutil.rmtree(self.unpacked, ignore_errors=True)
        self.unpacked.mkdir()
        subprocess.run(["tar", "--zstd", "-xpf", str(self.target / folder / compressed_archive), "-C", str(self.unpacked)], check=True, timeout=60)
        assert not item or [path.name for path in self.unpacked.iterdir()] == [item]
        return _files(self.unpacked / item)

    def on_box(self, name: str) -> Files:
        """The files that a compressed archive of this folder or item should have."""
        return {path: entry for path, entry in _files(self.box / name).items() if entry[2] != SECRET}


@pytest.fixture
def records(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Iterator[Records]:
    before = os.umask(0o022)
    yield Records(tmp_path, capsys)
    os.umask(before)


def test_first_run_saves_everything_and_a_run_without_changes_nothing(records: Records) -> None:
    records.write(f"{SESSIONS}/big.jsonl", os.urandom(3_000_000))
    # The names left out of nn-agents and NN_logs are kept elsewhere, and so is a longer name that begins with one of them.
    records.write(f"{SESSIONS}/mac-state/a", "kept")
    records.write(f"{AGENTS}/mac-state-notes/a", "kept")
    for name in ("agent_systems/a.log", "agent_systems/session_records_notes/a", "session_records/a"):
        records.write(f"{NN_LOGS}/{name}", "kept")
    output = records.fetch()
    assert output["changed"] is True
    assert 2.8 < output["saved_mb"][SESSIONS] < 3.2
    name = _compressed_archive_name(records.clock)
    for folder in CHANGING:
        assert records.compressed_archives(folder) == {name}
        assert records.unpack(folder, name) == records.on_box(folder)
    for folder in OLD_LOGS:
        assert records.compressed_archives(folder) == {"first.tar.zst", "second.log.tar.zst", f"{ODD_NAME}.tar.zst"}
        for item in ("first", "second.log", ODD_NAME):
            assert records.unpack(folder, f"{item}.tar.zst", item) == records.on_box(f"{folder}/{item}")
    for path in [records.target, *records.target.rglob("*")]:
        assert stat.S_IMODE(path.stat().st_mode) & 0o077 == 0, path

    saved = _files(records.target)
    records.clock += timedelta(days=1)
    assert records.fetch()["changed"] is False
    assert _files(records.target) == saved


def test_state_of_every_tool_is_saved_whole_also_when_the_folders_inside_it_have_newer_compressed_archives(records: Records) -> None:
    state = ".local/state"
    records.fetch()
    assert records.compressed_archives(NN_LOGS) and records.compressed_archives(AGENTS)
    kept = ("a_tool/deep/checks.jsonl", "nn-agents-notes/a")
    for name in kept:
        records.write(f"{state}/{name}", "older than the compressed archives of NN_logs and nn-agents")
    records.clock += timedelta(days=1)
    records.fetch()
    assert records.unpack(state, _compressed_archive_name(records.clock)).keys() == set(kept)


def test_later_compressed_archive_has_only_what_changed_since_an_hour_before_the_newest_compressed_archive(records: Records) -> None:
    for name in ("renamed", "rights", "deleted", "folder/inside"):
        records.write(f"{SESSIONS}/{name}", name)
    cut = records.set_clock_an_hour_ahead()
    first = _compressed_archive_name(records.clock)
    records.fetch()
    first_compressed_archive = (records.target / SESSIONS / first).read_bytes()

    time.sleep(max(0, cut + 0.05 - time.time()))
    top = records.box / SESSIONS
    os.utime(records.write(f"{SESSIONS}/new", "new"), (0, 0))  # as a file that is moved in with its old time
    records.write(f"{SESSIONS}/a.jsonl", "longer than before")
    (top / "renamed").rename(top / "renamed-now")
    (top / "rights").chmod(0o600)
    (top / "deleted").unlink()
    (top / "folder").rename(top / "folder-now")
    records.clock += timedelta(days=1)
    second = _compressed_archive_name(records.clock)
    planned = records.plan()
    assert len(planned) == 1 and SESSIONS in planned[0]
    records.fetch()
    assert records.compressed_archives(SESSIONS) == {first, second}
    changed = {name: entry for name, entry in records.on_box(SESSIONS).items() if name in {"new", "a.jsonl", "renamed-now", "rights"}}
    assert records.unpack(SESSIONS, second) == changed
    assert records.compressed_archives(".claude/projects") == {first}
    assert (records.target / SESSIONS / first).read_bytes() == first_compressed_archive
    assert "deleted" in records.unpack(SESSIONS, first)

    records.clock += timedelta(days=1)
    records.fetch()
    assert records.compressed_archives(SESSIONS) == {first, second}


def test_item_of_old_logs_is_saved_once(records: Records) -> None:
    records.fetch()
    saved = _files(records.target)
    records.write("archive/first/deep/a.log", "changed")
    (records.box / "archive/second.log").unlink()
    records.write("archive/new item/a", "new")
    records.clock += timedelta(days=1)
    assert records.fetch()["changed"] is True
    now = _files(records.target)
    assert now.keys() - saved.keys() == {"archive/new item.tar.zst"}
    assert {name: now[name] for name in saved} == saved
    assert records.unpack("archive", "new item.tar.zst", "new item") == records.on_box("archive/new item")


@pytest.mark.parametrize(
    ("failing", "folder", "failure"),
    [
        (SESSIONS, SESSIONS, 255),
        (SESSIONS, SESSIONS, OSError("no ssh")),
        (SESSIONS, SESSIONS, subprocess.TimeoutExpired("ssh", 21600)),
        ("nedsnodes-logs", "nedsnodes-logs", 255),
        ("second.log", "nedsnodes-logs", 255),
        (SESSIONS, SESSIONS, slice(0)),
        ("second.log", "nedsnodes-logs", slice(-1)),
    ],
    ids=["exit", "not started", "too long", "list of old logs", "item of old logs", "nothing arrives", "last byte of an item is missing"],
)
def test_failed_folder_is_named_and_saved_by_the_next_run(records: Records, failing: str, folder: str, failure: Failure) -> None:
    if failing == "second.log":
        (records.box / "archive/second.log").unlink()  # so that only one folder fails
    records.failing, records.failure = failing, failure
    code, output = records.run("--apply")
    assert code == 2
    assert _names(" ".join(output["reasons"]), folder)
    for other in {*CHANGING, *OLD_LOGS} - {folder}:
        assert records.compressed_archives(other), other
        assert other not in " ".join(output["reasons"])
    assert not {"second.log.tar.zst", _compressed_archive_name(records.clock)} & records.compressed_archives(folder)
    assert output["changed"] is True
    assert output["saved_mb"].get(folder, 0) < 0.5  # without the half compressed archive, which is over 1 MB

    records.failing = ""
    records.clock += timedelta(days=1)
    assert records.fetch()["changed"] is True
    if folder in CHANGING:
        assert records.unpack(folder, _compressed_archive_name(records.clock)) == records.on_box(folder)
    else:
        assert records.compressed_archives(folder) == {"first.tar.zst", "second.log.tar.zst", f"{ODD_NAME}.tar.zst"}
        assert records.unpack(folder, "second.log.tar.zst", "second.log") == records.on_box(f"{folder}/second.log")


def test_second_run_at_the_same_time_does_nothing(records: Records) -> None:
    second: list[tuple[int, dict[str, Any]]] = []
    commands: list[list[str]] = []

    def run(command: list[str], **_: Any) -> subprocess.CompletedProcess[bytes]:
        commands.append(command)
        raise OSError("no ssh")

    def run_again() -> None:
        later = records.clock + timedelta(seconds=1)
        before = _files(records.home)
        code = run_ned_box_records_fetch_cli(["--apply"], home=records.home, run=run, now=lambda: later, platform=lambda: "darwin")
        second.append((code, read_command_output("ned_box_records_fetch", code, *records.capsys.readouterr())))
        assert _files(records.home) == before

    records.meanwhile = run_again
    records.fetch()
    ((code, output),) = second
    assert (code, output["output_state"], commands) == (2, "error", []) and output["reasons"]
    name = _compressed_archive_name(records.clock)
    for folder in CHANGING:
        assert records.compressed_archives(folder) == {name}
        assert records.unpack(folder, name) == records.on_box(folder)


def test_later_run_of_the_same_second_leaves_the_compressed_archive_as_it_is(records: Records) -> None:
    records.clock = datetime.now(PACIFIC)  # so every file changed after an hour before TIME, and the later run packs it again
    records.fetch()
    saved = _files(records.target)
    records.write(f"{SESSIONS}/a.jsonl", "longer than before")
    code, output = records.run("--apply")
    assert code == 2 and SESSIONS in " ".join(output["reasons"])
    assert _files(records.target) == saved

    records.clock += timedelta(seconds=1)
    records.fetch()
    assert records.unpack(SESSIONS, _compressed_archive_name(records.clock)) == records.on_box(SESSIONS)


def test_item_of_old_logs_that_cannot_be_packed_does_not_block_the_others(records: Records) -> None:
    unreadable = records.write("archive/a bad item/a.log", "bad")  # the first item by name
    unreadable.chmod(0)
    records.write("archive/first/big.log", os.urandom(3_000_000))
    code, output = records.run("--apply")
    assert code == 2
    assert "a bad item" in " ".join(output["reasons"])
    assert output["changed"] is True
    assert 2.8 < output["saved_mb"]["archive"] < 3.2
    others = {"first.tar.zst", "second.log.tar.zst", f"{ODD_NAME}.tar.zst"}
    assert records.compressed_archives("archive") == records.compressed_archives("nedsnodes-logs") == others
    assert all(records.compressed_archives(folder) for folder in CHANGING)

    unreadable.chmod(0o600)
    records.clock += timedelta(days=1)
    records.fetch()
    assert records.compressed_archives("archive") == {*others, "a bad item.tar.zst"}


def test_compressed_archive_that_tar_could_not_finish_is_an_error(records: Records) -> None:
    records.replace_tar('TAR "$@"; echo "tar: a problem" >&2; exit 2')
    code, output = records.run("--apply")
    assert code == 2
    assert all(_names(" ".join(output["reasons"]), folder) for folder in [*CHANGING, *OLD_LOGS])
    assert records.compressed_archives() == set()
    assert output["changed"] is False
    assert not any(output["saved_mb"].values())


def test_file_that_grows_while_it_is_packed_is_no_error_and_is_whole_in_the_next_compressed_archive(records: Records) -> None:
    start = os.urandom(3_000_000)
    growing = records.write(f"{SESSIONS}/growing.jsonl", start)
    grow = records.programs / "grow"
    grow.write_text(f"#!/bin/sh\nprintf more >>'{growing}'\n")
    grow.chmod(0o755)
    # tar itself runs grow after each 100 records (1 MB), and waits for it, so the file always grows while it is packed.
    records.replace_tar(f"""[ "$PWD" = '{records.box / SESSIONS}' ] || exec TAR "$@"
exec TAR --checkpoint=100 --checkpoint-action='exec={grow}' "$@"
""")
    cut = records.set_clock_an_hour_ahead()
    time.sleep(max(0, cut + 0.05 - time.time()))
    records.fetch()
    saved = records.unpack(SESSIONS, _compressed_archive_name(records.clock))
    assert saved.keys() == records.on_box(SESSIONS).keys()
    assert saved["growing.jsonl"][2] == start
    assert growing.stat().st_size > len(start), "the file didn't grow while tar packed it"

    (records.programs / "tar").unlink()
    records.clock += timedelta(days=1)
    records.fetch()
    assert records.unpack(SESSIONS, _compressed_archive_name(records.clock)) == {"growing.jsonl": _files(growing)["."]}


def test_unreadable_file_in_a_changing_folder_is_named_and_saved_once_it_can_be_read(records: Records) -> None:
    unreadable = records.write(f"{SESSIONS}/deep/unreadable.jsonl", "kept back")
    left_out = [records.box / name for name in LEFT_OUT if name.startswith((".claude/projects/", f"{AGENTS}/"))]
    for path in [unreadable, *left_out]:
        path.chmod(0)
    code, output = records.run("--apply")
    assert code == 2
    reasons = " ".join(output["reasons"])
    assert SESSIONS in reasons and unreadable.name in reasons
    assert records.compressed_archives(SESSIONS) == set()
    for other in {*CHANGING, *OLD_LOGS} - {SESSIONS}:
        assert records.compressed_archives(other), other
        assert not _names(reasons, other)

    for path in [unreadable, *left_out]:
        path.chmod(0o600)
    records.clock += timedelta(days=1)
    records.fetch()
    assert records.unpack(SESSIONS, _compressed_archive_name(records.clock)) == records.on_box(SESSIONS)


def test_folder_without_any_permission_is_left_out_and_other_closed_folders_are_errors(records: Records) -> None:
    without_permission = [records.write(f"{folder}/deep/work/a", "left out").parent for folder in (SESSIONS, AGENTS)]
    empty = records.box / ".local/state/a_tool/work"  # as an overlay mount leaves it
    empty.mkdir(parents=True)
    records.write(".local/state/a_tool/a", "kept")
    without_permission.append(empty)
    expected = {folder: records.on_box(folder) for folder in CHANGING}
    for folder in (SESSIONS, AGENTS):
        del expected[folder]["deep/work/a"]
    for path in without_permission:
        path.chmod(0)
    try:
        assert len(records.plan()) == len(CHANGING) + 1 + 3 * len(OLD_LOGS)  # 1 for .local/state
        closed = {SESSIONS: (0o300, "deep/a"), ".claude/projects": (0o600, "deep/a"), "NN-pages": (0o600, "a")}
        for folder, (mode, name) in closed.items():
            path = records.write(f"{folder}/closed/{name}", "kept back")
            expected[folder] |= {f"closed/{name}": _files(path)["."]}
            (records.box / folder / "closed").chmod(mode)
        code, output = records.run("--apply")
        reasons = " ".join(output["reasons"])
        assert code == 2 and "work" not in reasons
        first = _compressed_archive_name(records.clock)
        for folder in CHANGING:
            assert (_names(reasons, folder), records.compressed_archives(folder)) == ((True, set()) if folder in closed else (False, {first})), folder

        for folder in closed:
            (records.box / folder / "closed").chmod(0o700)
        records.clock += timedelta(days=1)
        records.fetch()
        for folder in CHANGING:
            name = _compressed_archive_name(records.clock) if folder in closed else first
            assert records.unpack(folder, name) == expected[folder], folder
        assert records.unpack(".local/state", first).keys() == {"a_tool/a"}
    finally:
        for path in without_permission:
            path.chmod(0o700)


@pytest.mark.parametrize("argv", [[], ["--apply"]])
def test_missing_folder_is_named_and_the_others_are_done(records: Records, argv: list[str]) -> None:
    missing = {SESSIONS, "archive"}
    for folder in missing:
        shutil.rmtree(records.box / folder)
    code, output = records.run(*argv)
    assert code == 2
    reasons = " ".join(output["reasons"])
    for folder in {*CHANGING, *OLD_LOGS}:
        done = bool(records.compressed_archives(folder)) if argv else any(_names(line, folder) for line in output["planned_actions"])
        assert (_names(reasons, folder), done) == (folder in missing, folder not in missing), folder
    assert argv or list(records.home.iterdir()) == []


def test_file_that_vanishes_before_tar_reads_it_is_no_error(records: Records) -> None:
    vanishing = records.write(f"{SESSIONS}/deep/b vanishing.jsonl", "gone")
    listed = records.programs / "listed"
    # Only in the compressed archive of its own folder, and after find: the list of names that tar is given is kept as proof.
    records.replace_tar(f"""if [ "$PWD" = '{records.box / SESSIONS}' ]; then
    for part; do [ "$before" = -T ] && cat "$part" >'{listed}'; before=$part; done
    rm '{vanishing}'
fi
exec TAR "$@"
""")
    records.fetch()
    assert vanishing.name in listed.read_text()
    assert not vanishing.exists()
    assert records.unpack(SESSIONS, _compressed_archive_name(records.clock)) == records.on_box(SESSIONS)


def test_run_without_apply_lists_each_new_compressed_archive_and_writes_nothing(records: Records) -> None:
    planned = records.plan()
    assert len(planned) == len(CHANGING) + 3 * len(OLD_LOGS)
    assert all(any(_names(line, folder) for line in planned) for folder in CHANGING)
    assert all(any(_names(line, folder) and item in line for line in planned) for folder in OLD_LOGS for item in ("first", "second.log"))

    records.fetch()
    records.clock += timedelta(days=1)
    assert records.plan() == []
    records.write("archive/new item/a", "new")
    planned = records.plan()
    assert len(planned) == 1 and "archive/new item" in planned[0]


@pytest.mark.parametrize("argv", [[], ["--apply"]])
def test_nothing_is_run_or_written_off_the_mac(records: Records, argv: list[str]) -> None:
    records.platform = "linux"
    code, _ = records.run(*argv)
    assert code == 2
    assert records.runs == 0
    assert list(records.home.iterdir()) == []


def test_folder_that_cannot_be_listed_without_apply_is_named_and_the_others_are_listed(records: Records) -> None:
    records.failing = SESSIONS
    code, output = records.run()
    assert code == 2
    assert SESSIONS in " ".join(output["reasons"])
    planned = output["planned_actions"]
    assert all(any(_names(line, folder) for line in planned) for folder in {*CHANGING, *OLD_LOGS} - {SESSIONS})
    assert list(records.home.iterdir()) == []
