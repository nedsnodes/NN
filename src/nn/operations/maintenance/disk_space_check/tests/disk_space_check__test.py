from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from nn.operations.maintenance.disk_space_check.disk_space_check import DiskSpacePaths, run_disk_space_check_cli
from nn.operations.maintenance.tests.command_output__common import read_command_output

SENDER_MODULE = "nn.agent_systems.named_agents.send_named_agent_message"
BLOCK = 4096
LIMIT = 1_000_000  # blocks that an ordinary user can fill
RESERVED = 100_000  # blocks that only root can use besides
DEFAULT_TREE = {"/": 9_000_000, "/srv": 8_000_000, "/opt": 500_000}


def _usage(percent: float) -> SimpleNamespace:
    """What os.statvfs says of the disk when this percentage of it is used."""
    used = round(percent * LIMIT / 100)
    return SimpleNamespace(f_frsize=BLOCK, f_blocks=LIMIT + RESERVED, f_bfree=LIMIT + RESERVED - used, f_bavail=LIMIT - used)


def _du_depth(command: list[str]) -> int | None:
    """How many levels du was told to list, or None for all."""
    found = re.search(r" (?:--max-depth[= ]|-d ?)(\d+)", " ".join(command))
    return int(found[1]) if found else None


def _level(folder: str) -> int:
    """How many levels a folder is below /."""
    return len([part for part in folder.split("/") if part])


class NedBox:
    """A temporary home folder, and fakes for the disk, du and the message sender."""

    def __init__(self, home: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.home = home
        self.capsys = capsys
        self.state_file = home / ".local/state/nn-agents/maintenance_manager/disk-space-warned.json"
        self.disk: SimpleNamespace | OSError = _usage(10)
        self.tree = dict(DEFAULT_TREE)
        self.du_answer: str | Exception | None = None  # given in place of a tree
        self.du_exit = 0
        self.send_failure: int | Exception = 0
        self.messages: list[str] = []  # each text that the sender was given, received or not
        self.send_commands: list[list[str]] = []
        self.other_commands: list[list[str]] = []  # of programs that the contract doesn't name, or du of another folder
        self.other_disks: list[str] = []  # that were asked about, besides /
        self.hung_without_a_time_limit = False  # subprocess.run would never have returned
        self.stderr = ""
        self.disk_reads = 0  # of the last run

    def set(self, percent: float) -> None:
        self.disk = _usage(percent)

    def _read_usage(self, disk: str) -> SimpleNamespace:
        self.disk_reads += 1
        if disk != "/":
            self.other_disks.append(disk)
        if isinstance(self.disk, OSError):
            raise self.disk
        return self.disk

    def _fail(self, failure: Exception, options: dict[str, Any]) -> None:
        if isinstance(failure, subprocess.TimeoutExpired) and options.get("timeout") is None:
            self.hung_without_a_time_limit = True
        raise failure

    def _run(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        if SENDER_MODULE in command:
            self.send_commands.append(command)
            self.messages.append(options["input"])
            if isinstance(self.send_failure, Exception):
                self._fail(self.send_failure, options)
            answer = {"sent": [], "refused": {"maintenance_manager": "no"}, "unknown": {}} if self.send_failure else {"sent": ["maintenance_manager"]}
            return subprocess.CompletedProcess(command, self.send_failure, json.dumps(answer), "")
        stays_on_disk = any(re.fullmatch(r"--one-file-system|-[a-zA-Z]*x.*", option) for option in command[1:-1])
        if Path(command[0]).name != "du" or command[-1] != "/" or not stays_on_disk:
            self.other_commands.append(command)
        if isinstance(self.du_answer, Exception):
            self._fail(self.du_answer, options)
        if self.du_answer is not None:
            return subprocess.CompletedProcess(command, self.du_exit, self.du_answer, "du: a complaint")
        depth = _du_depth(command)
        lines = [f"{size}\t{folder}\n" for folder, size in reversed(self.tree.items()) if depth is None or _level(folder) <= depth]
        return subprocess.CompletedProcess(command, self.du_exit, "".join(lines), "")

    def check(self, *arguments: str) -> tuple[int, dict[str, Any]]:
        """Run the command, and return its exit code and its JSON."""
        paths = DiskSpacePaths(home=self.home)
        self.disk_reads = 0
        code = run_disk_space_check_cli(list(arguments), paths=paths, run=self._run, read_usage=self._read_usage)
        printed = self.capsys.readouterr()
        self.stderr = printed.err
        assert self.disk_reads <= 1
        return code, read_command_output("disk_space_check", code, *printed)

    def warned(self) -> int | None:
        """Run the command, and return the level of the warning that was due, or None."""
        warning = self.check()[1]["new_warning"]
        return warning["level"] if warning else None

    def record(self, state: object) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.state_file.write_text(json.dumps(state))

    def recorded(self) -> object:
        return json.loads(self.state_file.read_text())

    def files(self) -> dict[str, bytes | None]:
        return {str(path): path.read_bytes() if path.is_file() else None for path in self.home.rglob("*")}

    def assert_error(self, code: int, output: dict[str, Any], *named: str) -> None:
        assert (code, output["output_state"]) == (2, "error")
        assert output["reasons"] and all(isinstance(reason, str) for reason in output["reasons"])
        assert all(name in " ".join(output["reasons"]) for name in named)
        assert self.stderr and all(line.startswith("disk_space_check") for line in self.stderr.splitlines())


@pytest.fixture
def box(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Iterator[NedBox]:
    box = NedBox(tmp_path, capsys)
    yield box
    assert box.other_commands == [] and box.other_disks == [] and not box.hung_without_a_time_limit


def _folders(output: dict[str, Any]) -> list[tuple[str, int]]:
    return [(folder["folder"], folder["used"]) for folder in output["new_warning"]["largest_folders"]]


def _names_disk(message: str, disk: str) -> bool:
    return re.search(rf"(?<![\w/.]){re.escape(disk)}(?![\w/])", message) is not None


# States and what is measured


def test_enough_space(box: NedBox) -> None:
    box.set(79.9)
    code, output = box.check()
    assert (code, output["output_state"], output["dry_run"], output["changed"]) == (0, "enough_space", False, False)
    assert (output["new_warning"], output["warnings"], box.messages) == (None, [], [])


def test_used_limit_and_percent(box: NedBox) -> None:
    """Room that only root can use is in neither used nor limit."""
    box.set(43.21)
    _, output = box.check()
    assert (output["used"], output["limit"], output["percent"]) == (432_100 * BLOCK, LIMIT * BLOCK, 43.2)


@pytest.mark.parametrize(("files", "free"), [(1000, 10), (0, 0)], ids=["nearly-out", "no-fixed-number"])
def test_number_of_files_is_not_measured(box: NedBox, files: int, free: int) -> None:
    box.disk = SimpleNamespace(**vars(_usage(10)), f_files=files, f_ffree=free, f_favail=free)
    code, output = box.check()
    assert (code, output["output_state"], output["percent"], output["new_warning"]) == (0, "enough_space", 10, None)


@pytest.mark.parametrize(("percent", "level"), [(80, 80), (89.9, 80), (90, 90), (100, 90)])
def test_nearly_full(box: NedBox, percent: float, level: int) -> None:
    box.set(percent)
    code, output = box.check()
    assert (code, output["output_state"], output["dry_run"], output["changed"]) == (1, "nearly_full", False, True)
    assert (output["percent"], output["new_warning"]["level"]) == (percent, level)
    assert len(box.messages) == 1


@pytest.mark.parametrize(("percent", "rounded", "level"), [(79.94, 79.9, None), (79.96, 80.0, 80), (89.94, 89.9, 80), (89.96, 90.0, 90)])
def test_rounded_percentage_is_compared_with_the_levels(box: NedBox, percent: float, rounded: float, level: int | None) -> None:
    box.set(percent)
    code, output = box.check()
    assert (code, output["output_state"]) == ((1, "nearly_full") if level else (0, "enough_space"))
    assert output["percent"] == rounded
    assert (output["new_warning"] or {}).get("level") == level


# When a warning is due


def test_warning_is_not_repeated_while_the_disk_stays_nearly_full(box: NedBox) -> None:
    box.set(82)
    assert box.warned() == 80
    for percent in (82, 80, 89.9):
        box.set(percent)
        before = box.files()
        code, output = box.check()
        assert (code, output["output_state"], output["changed"], output["new_warning"]) == (1, "nearly_full", False, None)
        assert box.files() == before
    assert len(box.messages) == 1


def test_disk_that_hovers_around_90_percent_is_warned_about_once_for_each_level(box: NedBox) -> None:
    warnings = []
    for percent in (85, 91, 88, 92, 80, 95):
        box.set(percent)
        warnings.append(box.warned())
    assert warnings == [80, 90, None, None, None, None]
    assert len(box.messages) == 2


def test_disk_that_goes_straight_past_90_percent_is_warned_about_once(box: NedBox) -> None:
    box.set(95)
    assert box.warned() == 90
    for percent in (85, 95):
        box.set(percent)
        assert box.warned() is None
    assert len(box.messages) == 1


@pytest.mark.parametrize("first", [85, 95])
def test_disk_that_was_cleared_is_warned_about_again(box: NedBox, first: float) -> None:
    box.set(first)
    box.check()
    box.set(79.9)
    code, output = box.check()
    assert (code, output["output_state"], output["changed"]) == (0, "enough_space", True)  # the state file changed
    assert box.recorded() == {"level": 0}
    assert box.check()[1]["changed"] is False
    box.set(85)
    assert box.warned() == 80
    box.set(95)
    assert box.warned() == 90


def test_state_file_keeps_the_highest_level(box: NedBox) -> None:
    for percent, level in ((85, 80), (95, 90), (85, 90)):
        box.set(percent)
        box.check()
        assert box.recorded() == {"level": level}


# The message


def test_message_names_the_disk_the_percentage_and_the_largest_folders(box: NedBox) -> None:
    box.set(83.7)
    box.check()
    (command,), (message,) = box.send_commands, box.messages
    assert command[command.index("--from") + 1] == "disk-space-check"
    assert command[command.index("--to") + 1] == "maintenance_manager"
    assert "83.7" in message and _names_disk(message, "/")
    assert message.index("/srv") < message.index("/opt")
    for folder in ("/srv", "/opt"):
        (line,) = [line for line in message.splitlines() if folder in line]
        assert re.search(r"\d", line)


def _message(box: NedBox) -> str:
    """The one message that was sent, in lowercase on one line, without the home folder's path, which holds the test's name."""
    (message,) = box.messages
    return " ".join(message.replace(str(box.home), "HOME").lower().split())


def test_message_says_what_to_do_about_the_folders(box: NedBox) -> None:
    box.set(84.6)
    box.check()
    message = _message(box)
    assert "whose" in message or "who owns" in message
    assert re.search(r"\bask\b[^.]*\bowners?\b[^.]*\b(clear|delete|remove)\b[^.]*\bneed", message)


def test_message_says_that_some_folders_are_missing_or_shown_too_small(box: NedBox) -> None:
    box.set(84.6)
    box.check()
    message = _message(box)
    assert re.search(r"\b(can't|cannot|couldn't|not|unable to|isn't allowed to)\b[^.]*\bread\b", message)
    assert re.search(r"\bmissing\b", message) and re.search(r"\btoo (small|low)\b", message)


@pytest.mark.parametrize(("percent", "next_levels"), [(84.6, ["80", "90"]), (95.3, ["80"])])
def test_message_says_when_the_next_one_comes(box: NedBox, percent: float, next_levels: list[str]) -> None:
    """After a warning at 80%, the next comes at 90%, or at 80% once the disk has been under it. After 90%, only the second is left."""
    box.set(percent)
    box.check()
    sentences = [sentence for sentence in re.split(r"(?<=[.;])\s", _message(box)) if re.search(r"\b(next|again|another)\b", sentence)]
    about_next = " ".join(sentences)
    assert all(re.search(rf"\b{level}\s?%", about_next) for level in next_levels)


def test_message_says_how_to_free_the_space_that_snapshots_hold(box: NedBox) -> None:
    box.set(84.6)
    box.check()
    message = _message(box)
    assert re.search(r"\b48 hours\b", message)
    assert re.search(r"\bsudo (ls|btrfs subvolume list)( -\S+)* /\.snapshots(?![\w/])", message)
    assert re.search(r"\b(delete|remove)\b[^.]*\boldest\b[^.]*\bfirst\b", message)
    deletions = re.findall(r"\bsubvolume delete((?: -\S+)*(?: /\S+)*)", message)
    assert deletions and all(re.fullmatch(r" /\.snapshots/[\w.<>-]*\w[\w.<>-]*[`'\",;:)]*", paths) for paths in deletions)  # one snapshot, never all
    (before_another,) = [sentence for sentence in re.split(r"(?<=[.;])\s", message) if re.search(r"\bbefore\b.*\banother\b", sentence)]
    assert re.search(r"\bsudo btrfs subvolume sync /(?![\w.])", before_another) and re.search(r"\bdf\b", before_another)


def test_message_says_to_find_the_folders_with_du_if_they_could_not_be_listed(box: NedBox) -> None:
    box.du_answer = ""
    box.set(84.6)
    box.check()
    assert re.search(r"\bfind\b[^.]*\bdu\b|\bdu\b[^.]*\bfind\b", _message(box))


# The largest folders


def test_folders_are_listed_with_their_bytes(box: NedBox) -> None:
    box.set(85)
    assert _folders(box.check()[1]) == [("/srv", 8_000_000), ("/opt", 500_000)]


def test_eight_largest_folders_largest_first(box: NedBox) -> None:
    sizes = {"/ant": 20, "/bee": 90, "/cat": 30, "/dog": 80, "/eel": 1000, "/fox": 40}
    sizes |= {"/gnu": 70, "/hen": 50, "/ibis": 60, "/jay": 10}
    box.tree = {"/": sum(sizes.values()), **sizes}
    box.set(85)
    _, output = box.check()
    expected = ["/eel", "/bee", "/dog", "/gnu", "/ibis", "/hen", "/fox", "/cat"]
    assert [folder for folder, _ in _folders(output)] == expected
    (message,) = box.messages
    places = [message.index(folder) for folder in expected]
    assert places == sorted(places)
    assert "/ant" not in message and "/jay" not in message


@pytest.mark.parametrize(("inner", "outer_is_listed"), [(499, True), (500, True), (501, False)])
def test_folder_is_left_out_if_more_than_half_is_one_folder_inside_it(box: NedBox, inner: int, outer_is_listed: bool) -> None:
    box.tree = {"/": 1100, "/outer": 1000, "/outer/inner": inner, "/outer/rest": 300}
    box.set(85)
    _, output = box.check()
    outer = ["/outer"] if outer_is_listed else []
    assert [folder for folder, _ in _folders(output)] == [*outer, "/outer/inner", "/outer/rest"]


def test_top_of_the_disk_is_never_listed(box: NedBox) -> None:
    folders = {"/ant": 400, "/bee": 300, "/tmp": 200}
    box.tree = {"/": 1000, **folders}
    box.set(85)
    assert _folders(box.check()[1]) == list(folders.items())


def test_folder_is_left_out_because_of_one_that_is_itself_left_out(box: NedBox) -> None:
    box.tree = {"/": 110, "/a": 100, "/a/b": 60, "/a/b/c": 36}
    box.set(85)
    assert _folders(box.check()[1]) == [("/a/b/c", 36)]


def test_folder_whose_name_begins_with_anothers_is_not_inside_it(box: NedBox) -> None:
    box.tree = {"/": 1700, "/work": 1000, "/work-old": 600}
    box.set(85)
    assert _folders(box.check()[1]) == [("/work", 1000), ("/work-old", 600)]


def test_two_halves_do_not_leave_out_the_folder_that_holds_them(box: NedBox) -> None:
    box.tree = {"/": 1100, "/outer": 1000, "/outer/left": 490, "/outer/right": 480}
    box.set(85)
    assert [folder for folder, _ in _folders(box.check()[1])] == ["/outer", "/outer/left", "/outer/right"]


def test_folders_are_followed_down_to_seven_levels(box: NedBox) -> None:
    names = ["one", "two", "three", "four", "five", "six", "seven", "eight"]
    chain = [f"/{'/'.join(names[:level])}" for level in range(1, 9)]
    box.tree = {"/": 1000, **{folder: 990 - 10 * number for number, folder in enumerate(chain)}}
    box.set(85)
    assert _folders(box.check()[1]) == [(chain[6], 930)]


def test_lines_of_another_form_are_ignored(box: NedBox) -> None:
    box.du_answer = "\ngarbage\ndu: cannot read directory '/x'\n12K\t/k\n\t/none\n800\t/a folder\n900 /spaces\n1000\t/\n"
    box.du_exit = 1
    box.set(85)
    code, output = box.check()
    assert (code, _folders(output), output["warnings"]) == (1, [("/a folder", 800)], [])


@pytest.mark.parametrize("du_exit", [0, 1])
@pytest.mark.parametrize(
    "answer",
    ["", "du: cannot access '/'\n", FileNotFoundError("du"), PermissionError("du"), subprocess.TimeoutExpired("du", 1)],
    ids=["empty", "unusable", "missing", "not-allowed", "timeout"],
)
def test_warning_is_sent_without_folders_if_they_cannot_be_listed(box: NedBox, answer: str | Exception, du_exit: int) -> None:
    box.du_answer, box.du_exit = answer, du_exit
    box.set(84.6)
    code, output = box.check()
    assert (code, output["output_state"], output["changed"]) == (1, "nearly_full", True)
    assert output["warnings"] and _folders(output) == []
    (message,) = box.messages
    assert "84.6" in message and _names_disk(message, "/")
    assert box.warned() is None  # it was recorded


# Failures


@pytest.mark.parametrize("failure", [1, 2, FileNotFoundError("python"), subprocess.TimeoutExpired("send", 1)], ids=["refused", "error", "missing", "timeout"])
def test_failed_message_is_sent_again_by_the_next_run(box: NedBox, failure: int | Exception) -> None:
    box.set(85)
    box.check()
    before = box.state_file.read_bytes()
    box.set(95)
    box.send_failure = failure
    for _ in range(2):
        code, output = box.check()
        box.assert_error(code, output)
        assert (output["changed"], output["percent"], output["new_warning"]["level"]) == (False, 95, 90)
        assert box.state_file.read_bytes() == before
    box.send_failure = 0
    assert box.warned() == 90
    assert box.warned() is None
    assert len(box.messages) == 4


@pytest.mark.parametrize(("percent", "warned"), [(79, None), (80, 80)])
def test_failed_warning_is_sent_again_only_if_the_disk_is_still_nearly_full(box: NedBox, percent: float, warned: int | None) -> None:
    box.set(95)
    box.send_failure = 1
    box.check()
    box.send_failure = 0
    box.set(percent)
    assert box.warned() == warned
    assert len(box.messages) == (2 if warned else 1)


@pytest.mark.parametrize("arguments", [[], ["--dry-run"]], ids=["real", "dry-run"])
@pytest.mark.parametrize("failure", [OSError(5, "Input/output error"), PermissionError(13, "Permission denied")], ids=["broken", "not-allowed"])
def test_disk_that_cannot_be_read_stops_the_run(box: NedBox, failure: OSError, arguments: list[str]) -> None:
    box.set(85)
    box.check()
    before = box.files()
    box.disk = failure
    code, output = box.check(*arguments)
    box.assert_error(code, output)
    assert set(output) == {"output_state", "reasons"}
    assert (box.files(), len(box.messages)) == (before, 1)
    box.set(85)
    assert box.warned() is None  # what was recorded was kept


def _assert_state_stops_the_run(box: NedBox, state: bytes, arguments: list[str]) -> None:
    box.state_file.parent.mkdir(parents=True, exist_ok=True)
    box.state_file.write_bytes(state)
    box.set(95)
    before, sent = box.files(), len(box.messages)
    code, output = box.check(*arguments)
    box.assert_error(code, output, str(box.state_file))
    assert set(output) == {"output_state", "reasons"}
    assert (box.files(), len(box.messages)) == (before, sent)


@pytest.mark.parametrize("arguments", [[], ["--dry-run"]], ids=["real", "dry-run"])
@pytest.mark.parametrize("state", [b"", b"{", b"[]", b"80", b"null", b'"text"', b"\xff\xfe"], ids=repr)
def test_state_file_that_is_not_an_object_stops_the_run(box: NedBox, state: bytes, arguments: list[str]) -> None:
    _assert_state_stops_the_run(box, state, arguments)
    box.state_file.unlink()
    assert box.warned() == 90


@pytest.mark.parametrize("arguments", [[], ["--dry-run"]], ids=["real", "dry-run"])
@pytest.mark.parametrize("state", [{}, *({"level": value} for value in ("80", 80.0, 80.5, None, True, [80]))], ids=repr)
def test_state_file_without_a_whole_number_as_level_stops_the_run(box: NedBox, state: dict[str, object], arguments: list[str]) -> None:
    _assert_state_stops_the_run(box, json.dumps(state).encode(), arguments)


@pytest.mark.parametrize(("recorded", "percent", "level"), [(-1, 85, 80), (0, 85, 80), (79, 85, 80), (85, 89, None), (85, 95, 90), (95, 99, None)])
def test_whole_number_that_is_not_a_level_is_accepted(box: NedBox, recorded: int, percent: float, level: int | None) -> None:
    box.record({"level": recorded})
    box.set(percent)
    code, output = box.check()
    assert (code, output["output_state"]) == (1, "nearly_full")
    assert (output["new_warning"] or {}).get("level") == level


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write to any folder")
def test_state_file_that_cannot_be_written(box: NedBox) -> None:
    box.state_file.parent.mkdir(parents=True)
    box.state_file.parent.chmod(0o500)
    box.set(85)
    try:
        box.assert_error(*box.check())
    finally:
        box.state_file.parent.chmod(0o700)


# --dry-run and usage


def test_dry_run_sends_and_writes_nothing(box: NedBox) -> None:
    box.set(85)
    code, output = box.check("--dry-run")
    assert (code, output["output_state"], output["dry_run"], output["changed"]) == (1, "nearly_full", True, True)
    assert output["planned_actions"] and all(isinstance(action, str) for action in output["planned_actions"])
    assert (box.files(), box.messages) == ({}, [])
    assert box.warned() == 80  # the real run still sends it
    assert len(box.messages) == 1


@pytest.mark.parametrize(("percent", "changed"), [(85, False), (95, True), (10, True)])
def test_dry_run_answers_as_a_real_run_does(box: NedBox, percent: float, changed: bool) -> None:
    box.set(85)
    box.check()
    box.set(percent)
    before = box.files()
    dry_code, dry = box.check("--dry-run")
    assert (box.files(), len(box.messages)) == (before, 1)
    code, real = box.check()
    assert (dry_code, dry["output_state"], dry["changed"]) == (code, real["output_state"], real["changed"])
    assert (dry["changed"], dry["percent"], dry["new_warning"]) == (changed, real["percent"], real["new_warning"])
    assert isinstance(dry["planned_actions"], list)


@pytest.mark.parametrize(("arguments", "exit_code"), [(["--help"], 0), (["--unknown"], 2), (["--dry"], 2), (["--dry-run=yes"], 2), (["/"], 2)])
def test_help_and_usage_errors(box: NedBox, arguments: list[str], exit_code: int) -> None:
    box.set(95)
    with pytest.raises(SystemExit) as exit_info:
        box.check(*arguments)
    printed = box.capsys.readouterr()
    assert exit_info.value.code == exit_code
    if exit_code:
        assert printed.out == "" and "usage" in printed.err.lower()
    else:
        assert "--dry-run" in printed.out
    assert (box.files(), box.messages) == ({}, [])
