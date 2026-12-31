"""agent_temp_files_delete packs old kept tar files together, and deletes them only once the pack is sure to give them back."""

from __future__ import annotations

import gzip
import io
import os
import random
import resource
import shutil
import signal
import subprocess
import sys
import tarfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from nn.operations.maintenance.agent_temp_files_delete.agent_temp_files_delete import AgentTempFilesPaths, run_agent_temp_files_delete_cli
from nn.operations.maintenance.tests.command_output__common import read_command_output
from nn.operations.maintenance.tests.file_open_hook__common import when_file_opened

SECOND = timedelta(seconds=1)
WEEK_END = datetime(2027, 1, 4, tzinfo=UTC)  # of the week from Monday, December 28, to Sunday, January 3
DUE = WEEK_END + timedelta(days=7) + SECOND
# In that week: its first second, one between, and its last second
IN_WEEK = ["2026-12-28T000000Z", "2026-12-31T120000Z", "2027-01-03T235959Z"]
PACK = f"{IN_WEEK[0]}_to_{IN_WEEK[-1]}.tar.zst"
NEXT_WEEK = "2027-01-04T000000Z"


def _tar(content: bytes) -> bytes:
    tar = io.BytesIO()
    with tarfile.open(fileobj=tar, mode="w") as archive:
        member = tarfile.TarInfo("work/file")
        member.size = len(content)
        archive.addfile(member, io.BytesIO(content))
    return tar.getvalue()


def _zstd(content: bytes, *options: str) -> bytes:
    """Compress with the real zstd, or decompress with -d."""
    return subprocess.run(["zstd", "-q", "-c", *options], input=content, stdout=subprocess.PIPE, check=True).stdout


class Kept:
    """A temporary home folder with kept tar files. No agent has a folder in claude_tmp, so a run only deletes and packs these."""

    def __init__(self, home: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.home, self.capsys = home, capsys
        self.top = home / ".local/state/nn-agents/agent_temp_files_kept"
        self.logs = home / "timeshift"
        self.logs.mkdir(parents=True)

    def add(self, folder: str, *times: str, size: int = 200_000) -> dict[str, bytes]:
        """Keep a tar file of each time, and return what is in each once it is unzipped, by the name that it has in a pack."""
        tars = {}
        for stamp in times:
            tars[f"{stamp}.tar"] = _tar(random.Random(folder + stamp).randbytes(size))
            path = self.top / folder / f"{stamp}.tar.gz"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(gzip.compress(tars[f"{stamp}.tar"]))
        return tars

    def session(self, folder: str, last_moment: datetime) -> None:
        self.top.joinpath(folder).mkdir(parents=True, exist_ok=True)
        for name in ("moments.jsonl", "temp_paths.json"):
            (self.top / folder / name).write_text("{}\n")
        os.utime(self.top / folder / "moments.jsonl", (last_moment.timestamp(),) * 2)

    def files(self) -> dict[str, bytes]:
        return {str(path.relative_to(self.top)): path.read_bytes() for path in self.top.rglob("*") if path.is_file()}

    def run(self, now: datetime, *arguments: str) -> tuple[int, dict[str, Any]]:
        before = self.files() if arguments else {}
        paths = AgentTempFilesPaths(home=self.home, timeshift_logs=self.logs)
        code = run_agent_temp_files_delete_cli(list(arguments), paths=paths, run=_run_nothing, now=lambda: now)
        output = read_command_output("agent_temp_files_delete", code, *self.capsys.readouterr())
        if arguments:
            assert self.files() == before
        return code, output


def _run_nothing(command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
    raise AssertionError(command)


@pytest.fixture
def kept(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Kept:
    return Kept(tmp_path / "home", capsys)


def _unpacked_by_commands(pack: Path, target: Path) -> dict[str, bytes]:
    """What the real tar, with the real zstd, takes out of a pack."""
    target.mkdir()
    subprocess.run(["tar", "--zstd", "-xf", pack, "-C", target], check=True)
    assert all(path.is_file() for path in target.iterdir())
    return {path.name: path.read_bytes() for path in target.iterdir()}


def test_tar_files_are_packed_by_week_7_days_after_the_weeks_end(kept: Kept, tmp_path: Path) -> None:
    folders = {name: kept.add(name, *IN_WEEK) for name in ("one", "files_outside_claude_tmp")}
    kept.add("one", NEXT_WEEK)
    single = kept.add("alone", IN_WEEK[1])
    for folder, name in (("one", "notes.txt"), ("mini_agent_requests/2026-12-29", "runs.jsonl")):
        (kept.top / folder).mkdir(parents=True, exist_ok=True)
        (kept.top / folder / name).write_text("{}\n")
    before = kept.files()
    code, output = kept.run(DUE - 2 * SECOND)
    assert (code, output["output_state"], output["changed"], kept.files()) == (0, "nothing_due", False, before)

    dry_code, dry = kept.run(DUE, "--dry-run")
    assert (dry_code, dry["output_state"], dry["changed"], bool(dry["planned_actions"])) == (0, "packed", True, True)
    umask = os.umask(0o022)
    try:
        code, output = kept.run(DUE)
    finally:
        os.umask(umask)
    assert (code, output["output_state"], output["changed"], output["expired"]) == (0, "packed", True, [])
    packs = {f"one/{PACK}", f"files_outside_claude_tmp/{PACK}", f"alone/{IN_WEEK[1]}_to_{IN_WEEK[1]}.tar.zst"}
    assert {path for path in kept.files() if path.endswith(".zst")} == packs
    others = {f"one/{NEXT_WEEK}.tar.gz", "one/notes.txt", "mini_agent_requests/2026-12-29/runs.jsonl"}
    assert {path: content for path, content in kept.files().items() if path not in packs} == {path: before[path] for path in others}
    for name, tars in (folders | {"alone": single}).items():
        (pack,) = (kept.top / name).glob("*.zst")
        assert _unpacked_by_commands(pack, tmp_path / name) == tars
        assert pack.stat().st_mode & 0o077 == 0  # only the user of ned-box can read it
    after = kept.files()
    assert (kept.run(DUE)[1]["output_state"], kept.files()) == ("nothing_due", after)


def test_a_sessions_tar_files_are_packed_together_7_days_after_its_last_moment(kept: Kept, tmp_path: Path) -> None:
    times = ["2026-12-20T100000Z", *IN_WEEK]  # of two weeks
    tars = kept.add("session_a", *times)
    kept.session("session_a", WEEK_END)
    assert kept.run(WEEK_END + timedelta(days=7) - SECOND)[1]["output_state"] == "nothing_due"

    def session_goes_on() -> None:
        kept.add("session_a", "2027-01-11T000001Z")

    with when_file_opened(f"{times[1]}.tar.gz", session_goes_on):  # while the others are being packed
        code, output = kept.run(DUE)
    assert (code, output["output_state"]) == (0, "packed")
    first = kept.top / "session_a" / f"{times[0]}_to_{times[-1]}.tar.zst"
    assert _unpacked_by_commands(first, tmp_path / "first") == tars
    first_bytes = first.read_bytes()
    assert set(kept.files()) == {f"session_a/{name}" for name in (first.name, "2027-01-11T000001Z.tar.gz", "moments.jsonl", "temp_paths.json")}

    later = kept.add("session_a", "2027-01-12T000000Z") | {"2027-01-11T000001Z.tar": _tar(random.Random("session_a2027-01-11T000001Z").randbytes(200_000))}
    kept.session("session_a", DUE + timedelta(days=1))
    assert kept.run(DUE + timedelta(days=2))[1]["output_state"] == "nothing_due"
    assert kept.run(DUE + timedelta(days=9))[1]["output_state"] == "packed"
    second = kept.top / "session_a/2027-01-11T000001Z_to_2027-01-12T000000Z.tar.zst"
    assert _unpacked_by_commands(second, tmp_path / "second") == later
    assert first.read_bytes() == first_bytes and not list(kept.top.rglob("*.tar.gz"))


def test_a_pack_is_deleted_90_days_after_its_last_time_and_a_sessions_with_its_folder(kept: Kept) -> None:
    kept.add("one", *IN_WEEK)
    kept.add("session_a", *IN_WEEK)
    kept.session("session_a", WEEK_END + timedelta(days=1))
    kept.run(DUE + timedelta(days=2))
    assert set(kept.files()) == {f"one/{PACK}", *(f"session_a/{name}" for name in (PACK, "moments.jsonl", "temp_paths.json"))}
    last = WEEK_END - SECOND + timedelta(days=90)
    assert kept.run(last)[1]["expired"] == []  # its first tar file is a week older
    for now, folder, expired in ((last + SECOND, "one", kept.top / "one" / PACK), (last + timedelta(days=2), "session_a", kept.top / "session_a")):
        assert kept.run(now, "--dry-run")[1]["expired"] == [str(expired)]
        code, output = kept.run(now)
        assert (code, output["output_state"], output["expired"]) == (0, "deleted", [str(expired)])
        assert not [path for path in kept.files() if path.startswith(f"{folder}/")]


DAMAGES: dict[str, Callable[[bytes], bytes]] = {
    "cut off": lambda content: content[:-1000],
    "one wrong byte": lambda content: content[: len(content) // 2] + bytes([content[len(content) // 2] ^ 1]) + content[len(content) // 2 + 1 :],
    "a wrong byte that breaks the compression": lambda content: content[:10] + b"\xff" + content[11:],  # right after gzip's header
    "no gzip file": lambda content: b"kept" + content[4:],
}


@pytest.mark.parametrize("damage", DAMAGES.values(), ids=DAMAGES)
def test_a_group_with_a_damaged_tar_file_stays_and_the_others_are_packed(kept: Kept, damage: Callable[[bytes], bytes]) -> None:
    for folder in ("a", "b", "c"):
        kept.add(folder, *IN_WEEK)
    damaged = kept.top / "b" / f"{IN_WEEK[1]}.tar.gz"
    whole = damaged.read_bytes()
    damaged.write_bytes(damage(whole))
    before = {path: content for path, content in kept.files().items() if path.startswith("b/")}
    code, output = kept.run(DUE)
    assert (code, output["output_state"]) == (2, "error") and any(str(damaged) in reason for reason in output["reasons"])
    assert {path: content for path, content in kept.files().items() if path.startswith("b/")} == before
    assert set(kept.files()) == {f"a/{PACK}", f"c/{PACK}", *before}
    damaged.write_bytes(whole)
    assert kept.run(DUE)[0] == 0 and set(kept.files()) == {f"{folder}/{PACK}" for folder in "abc"}


def test_a_pack_that_cannot_be_written_leaves_every_tar_file(kept: Kept) -> None:
    kept.add("large", *IN_WEEK)
    kept.add("small", *IN_WEEK, size=1000)
    before = {path: content for path, content in kept.files().items() if path.startswith("large/")}
    limits = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (300_000, limits[1]))  # a larger file fails partway, as on a full disk
    try:
        code, output = kept.run(DUE)
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, limits)
    assert (code, output["output_state"]) == (2, "error") and any("large" in reason for reason in output["reasons"])
    assert {path: content for path, content in kept.files().items() if path.startswith("large/")} == before  # and no part of a pack
    assert set(kept.files()) == {f"small/{PACK}", *before}


_when_read_back: list[tuple[Path, Callable[[Path], object]]] = []


def _audit(event: str, arguments: tuple[Any, ...]) -> None:
    if not _when_read_back:
        return
    opened = []
    if event == "open" and isinstance(arguments[0], str | os.PathLike) and arguments[1] in ("r", "rb"):
        opened = [arguments[0]]
    elif event == "subprocess.Popen":  # a program that gets the pack's path as an argument
        opened = list(arguments[1])
    folder, change = _when_read_back[0]
    for path in map(Path, opened):
        if path.parent == folder and not path.name.endswith(".tar.gz"):
            _when_read_back.clear()
            change(path)
            return


sys.addaudithook(_audit)  # Python can't remove it again. It does nothing while _when_read_back is empty.


@contextmanager
def _when_pack_read_back(folder: Path, change: Callable[[Path], object]) -> Iterator[None]:
    """Change the written pack, whatever its name is until it is finished, just before the program reads it."""
    _when_read_back.append((folder, change))
    try:
        yield
        assert not _when_read_back, "the command never read the pack"
    finally:
        _when_read_back.clear()


def _with_another_byte(content: bytes) -> bytes:
    """A whole pack, whose last tar file differs in one byte."""
    tars = _zstd(content, "-d")
    at = tars.rindex(b"work/file") + 1000
    return _zstd(tars[:at] + bytes([tars[at] ^ 1]) + tars[at + 1 :])


@pytest.mark.parametrize("change", [lambda content: content[:-1000], _with_another_byte], ids=["cut off", "another byte"])
def test_tar_files_stay_if_their_pack_does_not_give_the_same_bytes(kept: Kept, change: Callable[[bytes], bytes]) -> None:
    kept.add("one", *IN_WEEK)
    before = kept.files()
    with _when_pack_read_back(kept.top / "one", lambda path: path.write_bytes(change(path.read_bytes()))):
        code, output = kept.run(DUE)
    assert (code, output["output_state"]) == (2, "error") and output["reasons"]
    assert kept.files() == before
    assert kept.run(DUE)[0] == 0 and set(kept.files()) == {f"one/{PACK}"}


# A run that kills itself, as a crash or a restart of ned-box would, just before the given one
# of the steps in which it opens, renames or deletes a kept file or starts a program.
KILLED_RUN = """
import os, signal, sys
from datetime import datetime
from pathlib import Path
from nn.operations.maintenance.agent_temp_files_delete.agent_temp_files_delete import AgentTempFilesPaths, run_agent_temp_files_delete_cli
home, now, step, steps = Path(sys.argv[1]), datetime.fromisoformat(sys.argv[2]), int(sys.argv[3]), 0
def audit(event, arguments):
    global steps
    of_kept_file = event in ("open", "os.rename", "os.remove", "os.link", "os.truncate") and "agent_temp_files_kept/one/" in str(arguments[0])
    if of_kept_file or event == "subprocess.Popen":
        steps += 1
        if steps == step:
            os.kill(os.getpid(), signal.SIGKILL)
sys.addaudithook(audit)
sys.exit(run_agent_temp_files_delete_cli([], paths=AgentTempFilesPaths(home=home, timeshift_logs=home / "timeshift"), run=None, now=lambda: now))
"""


def _wait_for_group(group: int) -> None:
    """Wait until the programs that a killed run had started have ended too."""
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            os.killpg(group, 0)
        except ProcessLookupError:
            return
        time.sleep(0.01)
    raise AssertionError("a program of a killed run goes on")


def test_a_run_killed_at_any_step_loses_no_tar_file_and_the_next_one_goes_on(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    template = Kept(tmp_path / "template", capsys)
    tars = template.add("one", *IN_WEEK)
    steps = range(1, 41)
    runs = []
    for step in steps:
        home = tmp_path / str(step)
        shutil.copytree(template.home, home)
        command = [sys.executable, "-c", KILLED_RUN, str(home), DUE.isoformat(), str(step)]
        runs.append(subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True))
        if len(runs) % 8 == 0:  # not too many at once
            for run in runs:
                run.wait(60)
    codes = [run.wait(60) for run in runs]
    for run in runs:
        _wait_for_group(run.pid)
    killed = codes.count(-signal.SIGKILL)
    assert codes == [-signal.SIGKILL] * killed + [0] * (len(codes) - killed) and killed >= 8 and codes[-1] == 0

    for step in steps:
        kept = Kept.__new__(Kept)
        kept.__dict__ = template.__dict__ | {"home": tmp_path / str(step), "logs": tmp_path / str(step) / "timeshift"}
        kept.top = kept.home / ".local/state/nn-agents/agent_temp_files_kept"

        def given_back(kept: Kept = kept) -> dict[str, bytes]:
            """Every tar file that is still whole, whether it is in a finished pack or not."""
            found = {}
            for path, content in kept.files().items():
                if path.endswith(".tar.gz"):
                    found[Path(path).name.removesuffix(".gz")] = gzip.decompress(content)
                elif path.endswith(".tar.zst"):
                    with tarfile.open(fileobj=io.BytesIO(_zstd(content, "-d"))) as pack:
                        found |= {name: pack.extractfile(name).read() for name in pack.getnames()}  # type: ignore[union-attr]
            return found

        assert given_back() == tars, step
        assert kept.run(DUE)[0] == 0, step
        assert given_back() == tars, step
        assert all(path.endswith(".tar.zst") for path in kept.files()), (step, list(kept.files()))
