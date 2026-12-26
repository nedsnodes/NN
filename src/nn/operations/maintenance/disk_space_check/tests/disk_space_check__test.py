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

SENDER_MODULE = "nn.agent_systems.named_agents.send_named_agent_message"
BLOCK = 4096
LIMIT = 1_000_000  # the limit of every measure, in blocks or files
TMP_TOTAL = 1_250_000  # blocks of /tmp, whose limit is 80% of them
RESERVED = 100_000  # what only root can use besides
TMP_SPACE, TMP_FILES, MAIN_SPACE = ("/tmp", "space"), ("/tmp", "files"), ("/", "space")
Measure = tuple[str, str]
Tree = dict[str, int]

# In each tree, more than half of the disk is in one folder, so the disk's own top isn't among the largest folders.
DEFAULT_TREES: dict[Measure, Tree] = {
    TMP_SPACE: {"/tmp": 900_000, "/tmp/claude": 700_000, "/tmp/pytest": 100_000},
    TMP_FILES: {"/tmp": 900, "/tmp/many": 731, "/tmp/few": 122},
    MAIN_SPACE: {"/": 9_000_000, "/srv": 8_000_000, "/opt": 500_000},
}


def _usage(disk: str, space: float, files: float | None = None) -> SimpleNamespace:
    """What os.statvfs says of the disk with these percentages used. files is None if it has no fixed number of files."""
    used = round(space * LIMIT / 100)
    used_files = round((files or 0) * LIMIT / 100)
    has_files = files is not None
    total, reserved = (TMP_TOTAL, 0) if disk == "/tmp" else (LIMIT + RESERVED, RESERVED)
    return SimpleNamespace(
        f_frsize=BLOCK,
        f_blocks=total,
        f_bfree=total - used,
        f_bavail=total - used - reserved,
        f_files=LIMIT + RESERVED if has_files else 0,
        f_ffree=LIMIT + RESERVED - used_files if has_files else 0,
        f_favail=LIMIT - used_files if has_files else 0,
    )


def _du_depth(command: list[str]) -> int | None:
    """How many levels du was told to list, or None for all."""
    found = re.search(r" (?:--max-depth[= ]|-d ?)(\d+)", " ".join(command))
    return int(found[1]) if found else None


def _level(folder: str) -> int:
    """How many levels a folder is below the top of its disk."""
    parts = [part for part in folder.split("/") if part]
    return len(parts) - (parts[:1] == ["tmp"])


class NedBox:
    """A temporary home folder, and fakes for the two disks, du and the message sender."""

    def __init__(self, home: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.home = home
        self.capsys = capsys
        self.state_file = home / ".local/state/nn-agents/maintenance_manager/disk-space-warned.json"
        self.disks: dict[str, SimpleNamespace | OSError] = {"/tmp": _usage("/tmp", 10, 10), "/": _usage("/", 10)}
        self.trees = dict(DEFAULT_TREES)
        self.du_answer: str | Exception | None = None  # given in place of a tree
        self.du_exit = 0
        self.send_failure: int | Exception = 0
        self.messages: list[str] = []  # each text that the sender was given, received or not
        self.send_commands: list[list[str]] = []
        self.other_commands: list[list[str]] = []  # of programs that the contract doesn't name
        self.hung_without_a_time_limit = False  # subprocess.run would never have returned
        self.stderr = ""

    def set(self, tmp: float = 10, tmp_files: float | None = 10, main: float = 10) -> None:
        self.disks = {"/tmp": _usage("/tmp", tmp, tmp_files), "/": _usage("/", main)}

    def _read_usage(self, disk: str) -> SimpleNamespace:
        answer = self.disks[disk]
        if isinstance(answer, OSError):
            raise answer
        return answer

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
        if Path(command[0]).name != "du":
            self.other_commands.append(command)
        if isinstance(self.du_answer, Exception):
            self._fail(self.du_answer, options)
        if self.du_answer is not None:
            return subprocess.CompletedProcess(command, self.du_exit, self.du_answer, "du: a complaint")
        depth = _du_depth(command)
        tree = self.trees[command[-1], "files" if "--inodes" in command else "space"]
        lines = [f"{size}\t{folder}\n" for folder, size in reversed(tree.items()) if depth is None or _level(folder) <= depth]
        return subprocess.CompletedProcess(command, self.du_exit, "".join(lines), "")

    def check(self, *arguments: str) -> tuple[int, dict[str, Any]]:
        """Run the command, and return its exit code and its JSON."""
        paths = DiskSpacePaths(home=self.home)
        code = run_disk_space_check_cli(list(arguments), paths=paths, run=self._run, read_usage=self._read_usage)
        printed = self.capsys.readouterr()
        self.stderr = printed.err
        return code, json.loads(printed.out)

    def warned(self, *arguments: str) -> list[tuple[str, str, int]]:
        """Run the command, and return the disk, measure and level of each warning that was due, sorted."""
        _, output = self.check(*arguments)
        return sorted((warning["disk"], warning["measure"], warning["level"]) for warning in output["new_warnings"])

    def files(self) -> dict[str, bytes | None]:
        return {str(path): path.read_bytes() if path.is_file() else None for path in self.home.rglob("*")}

    def assert_unread(self, code: int, output: dict[str, Any], *disks: str) -> None:
        """The run was an error with the full output, and a reason names each disk that couldn't be read."""
        self.assert_error(code, output)
        assert all(any(_names_disk(reason, disk) for reason in output["reasons"]) for disk in disks)
        assert {"dry_run", "changed", "measures", "new_warnings", "warnings"} <= set(output)
        assert not set(disks) & {measure["disk"] for measure in output["measures"]}

    def assert_error(self, code: int, output: dict[str, Any], *named: str) -> None:
        assert (code, output["output_state"]) == (2, "error")
        assert output["reasons"] and all(isinstance(reason, str) for reason in output["reasons"])
        assert all(name in " ".join(output["reasons"]) for name in named)
        assert self.stderr and all(line.startswith("disk_space_check") for line in self.stderr.splitlines())


@pytest.fixture
def box(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Iterator[NedBox]:
    box = NedBox(tmp_path, capsys)
    yield box
    assert box.other_commands == [] and not box.hung_without_a_time_limit


def _folders(output: dict[str, Any], number: int = 0) -> list[tuple[str, int]]:
    return [(folder["folder"], folder["used"]) for folder in output["new_warnings"][number]["largest_folders"]]


def _names_disk(message: str, disk: str) -> bool:
    return re.search(rf"(?<![\w/.]){re.escape(disk)}(?![\w/])", message) is not None


# States and measures


def test_enough_space(box: NedBox) -> None:
    box.set(tmp=79.9, tmp_files=79.9, main=79.9)
    code, output = box.check()
    assert (code, output["output_state"], output["dry_run"], output["changed"]) == (0, "enough_space", False, False)
    assert (output["new_warnings"], output["warnings"], box.messages) == ([], [], [])


def test_measures(box: NedBox) -> None:
    box.set(tmp=12.34, tmp_files=56.78, main=43.21)
    _, output = box.check()
    measures = {(measure["disk"], measure["measure"]): measure for measure in output["measures"]}
    assert len(output["measures"]) == 3
    assert {key: measure["percent"] for key, measure in measures.items()} == {TMP_SPACE: 12.3, TMP_FILES: 56.8, MAIN_SPACE: 43.2}
    assert {key: measure["used"] for key, measure in measures.items()} == {TMP_SPACE: 123_400 * BLOCK, TMP_FILES: 567_800, MAIN_SPACE: 432_100 * BLOCK}
    assert {key: measure["limit"] for key, measure in measures.items()} == {TMP_SPACE: LIMIT * BLOCK, TMP_FILES: LIMIT, MAIN_SPACE: LIMIT * BLOCK}


@pytest.mark.parametrize(
    ("total", "free", "available", "limit"),
    [
        (1_250_001, 1_150_001, 1_150_001, 4_096_003_276),  # 80% of the disk is 4,096,003,276.8 bytes
        (2_000_000, 1_900_000, 1_499_999, 1_599_999 * BLOCK),  # just less than 80% of the disk
        (2_000_000, 1_900_000, 1_500_001, 1_600_000 * BLOCK),  # just more than 80% of the disk
    ],
)
def test_limit_of_the_space_of_tmp(box: NedBox, total: int, free: int, available: int, limit: int) -> None:
    """The limit is used + available, or 80% of the disk's total size if that is less."""
    tmp = box.disks["/tmp"]
    assert isinstance(tmp, SimpleNamespace)
    tmp.f_blocks, tmp.f_bfree, tmp.f_bavail = total, free, available
    _, output = box.check()
    (measure,) = [each for each in output["measures"] if (each["disk"], each["measure"]) == TMP_SPACE]
    assert (measure["used"], measure["limit"]) == (100_000 * BLOCK, limit)


def test_space_of_tmp_can_pass_100_percent(box: NedBox) -> None:
    box.set(tmp=112.3)
    code, output = box.check()
    assert (code, output["output_state"]) == (1, "nearly_full")
    (warning,) = output["new_warnings"]
    assert (warning["percent"], warning["level"]) == (112.3, 90)
    assert "112.3" in box.messages[0]
    assert box.warned() == []


def test_main_disk_with_a_fixed_number_of_files_is_measured_in_files_too(box: NedBox) -> None:
    box.disks["/"] = _usage("/", 10, 85)
    box.trees["/", "files"] = {"/": 900, "/srv": 800}
    code, output = box.check()
    assert (code, len(output["measures"])) == (1, 4)
    assert [(warning["disk"], warning["measure"]) for warning in output["new_warnings"]] == [("/", "files")]


@pytest.mark.parametrize("measure", ["tmp", "tmp_files", "main"])
@pytest.mark.parametrize(("percent", "level"), [(80, 80), (89.9, 80), (90, 90), (100, 90)])
def test_one_measure_nearly_full(box: NedBox, measure: str, percent: float, level: int) -> None:
    box.set(**{measure: percent})
    code, output = box.check()
    assert (code, output["output_state"], output["dry_run"], output["changed"]) == (1, "nearly_full", False, True)
    (warning,) = output["new_warnings"]
    expected = {"tmp": TMP_SPACE, "tmp_files": TMP_FILES, "main": MAIN_SPACE}[measure]
    assert (warning["disk"], warning["measure"], warning["percent"], warning["level"]) == (*expected, percent, level)
    (same,) = [each for each in output["measures"] if (each["disk"], each["measure"]) == expected]
    assert (warning["used"], warning["limit"]) == (same["used"], same["limit"])
    assert len(box.messages) == 1


@pytest.mark.parametrize(("percent", "rounded", "levels"), [(79.94, 79.9, []), (79.96, 80.0, [80]), (89.94, 89.9, [80]), (89.96, 90.0, [90])])
def test_rounded_percentage_is_compared_with_the_levels(box: NedBox, percent: float, rounded: float, levels: list[int]) -> None:
    box.set(main=percent)
    code, output = box.check()
    assert (code, output["output_state"]) == ((1, "nearly_full") if levels else (0, "enough_space"))
    assert [measure["percent"] for measure in output["measures"] if measure["disk"] == "/"] == [rounded]
    assert [warning["level"] for warning in output["new_warnings"]] == levels


# When a warning is due


def test_warning_is_not_repeated_while_the_disk_stays_nearly_full(box: NedBox) -> None:
    box.set(tmp=82)
    assert box.warned() == [(*TMP_SPACE, 80)]
    for percent in (82, 80, 89.9):
        box.set(tmp=percent)
        before = box.files()
        code, output = box.check()
        assert (code, output["output_state"], output["changed"], output["new_warnings"]) == (1, "nearly_full", False, [])
        assert box.files() == before
    assert len(box.messages) == 1


def test_disk_that_hovers_around_90_percent_is_warned_about_once_for_each_level(box: NedBox) -> None:
    warnings = []
    for percent in (85, 91, 88, 92, 80, 95):
        box.set(main=percent)
        warnings.append(box.warned())
    assert warnings == [[(*MAIN_SPACE, 80)], [(*MAIN_SPACE, 90)], [], [], [], []]
    assert len(box.messages) == 2


def test_disk_that_goes_straight_past_90_percent_is_warned_about_once(box: NedBox) -> None:
    box.set(tmp_files=95)
    assert box.warned() == [(*TMP_FILES, 90)]
    for percent in (85, 95):
        box.set(tmp_files=percent)
        assert box.warned() == []
    assert len(box.messages) == 1


@pytest.mark.parametrize("first", [85, 95])
def test_disk_that_was_cleared_is_warned_about_again(box: NedBox, first: float) -> None:
    box.set(tmp=first)
    box.check()
    box.set(tmp=79.9)
    code, output = box.check()
    assert (code, output["output_state"], output["changed"]) == (0, "enough_space", True)  # the state file changed
    assert box.check()[1]["changed"] is False
    box.set(tmp=85)
    assert box.warned() == [(*TMP_SPACE, 80)]
    box.set(tmp=95)
    assert box.warned() == [(*TMP_SPACE, 90)]


def test_each_measure_is_warned_about_on_its_own(box: NedBox) -> None:
    box.set(tmp=85)
    assert box.warned() == [(*TMP_SPACE, 80)]
    box.set(tmp=85, tmp_files=85)
    assert box.warned() == [(*TMP_FILES, 80)]
    box.set(tmp=85, tmp_files=85, main=95)
    assert box.warned() == [(*MAIN_SPACE, 90)]
    box.set(tmp=10, tmp_files=85, main=95)
    assert box.warned() == []
    box.set(tmp=85, tmp_files=85, main=95)
    assert box.warned() == [(*TMP_SPACE, 80)]


def test_state_file_keeps_the_highest_level_of_each_measure(box: NedBox) -> None:
    box.set(tmp=85, main=95)
    box.check()
    levels = json.loads(box.state_file.read_text())
    assert isinstance(levels, dict)
    assert sorted(level for level in levels.values() if level) == [80, 90]


# The message


def test_all_warnings_go_in_one_message(box: NedBox) -> None:
    box.set(tmp=83.7, tmp_files=86.4, main=92.6)
    code, output = box.check()
    assert (code, len(output["new_warnings"])) == (1, 3)
    (command,), (message,) = box.send_commands, box.messages
    assert command[command.index("--from") + 1] == "disk-space-check"
    assert command[command.index("--to") + 1] == "maintenance_manager"
    assert all(percent in message for percent in ("83.7", "86.4", "92.6"))
    assert _names_disk(message, "/tmp") and _names_disk(message, "/")
    assert re.search(r"\bspace\b", message) and re.search(r"\bfiles\b", message)
    for tree in DEFAULT_TREES.values():
        largest, second = list(tree)[1:3]
        assert message.index(largest) < message.index(second)
    for folder, count in (("/tmp/many", "731"), ("/tmp/few", "122")):
        (line,) = [line for line in message.splitlines() if folder in line]
        assert re.search(rf"\b{count}\b", line)
    (space_line,) = [line for line in message.splitlines() if "/tmp/claude" in line]
    assert re.search(r"\d", space_line)


def test_message_has_only_the_warnings_that_are_due(box: NedBox) -> None:
    box.set(tmp=83.7)
    box.check()
    box.set(tmp=84.1, main=92.6)
    box.check()
    assert "92.6" in box.messages[1] and "/srv" in box.messages[1]
    assert "/tmp/claude" not in box.messages[1]


def _message(box: NedBox) -> str:
    """The one message that was sent, in lowercase on one line, without the home folder's path, which holds the test's name."""
    (message,) = box.messages
    return " ".join(message.replace(str(box.home), "HOME").lower().split())


def test_message_says_what_to_do_about_the_folders(box: NedBox) -> None:
    box.set(tmp=84.6)
    box.check()
    message = _message(box)
    assert "whose" in message or "who owns" in message
    assert re.search(r"\bask\b[^.]*\bowners?\b[^.]*\b(clear|delete|remove)\b[^.]*\bneed", message)


def test_message_says_that_some_folders_are_missing_or_shown_too_small(box: NedBox) -> None:
    box.set(tmp=84.6)
    box.check()
    message = _message(box)
    assert re.search(r"\b(can't|cannot|couldn't|not|unable to|isn't allowed to)\b[^.]*\bread\b", message)
    assert re.search(r"\bmissing\b", message) and re.search(r"\btoo (small|low)\b", message)


@pytest.mark.parametrize(("percent", "next_levels"), [(84.6, ["80", "90"]), (95.3, ["80"])])
def test_message_says_when_the_next_one_comes(box: NedBox, percent: float, next_levels: list[str]) -> None:
    """After a warning at 80%, the next comes at 90%, or at 80% once the measure has been under it. After 90%, only the second is left."""
    box.set(tmp=percent)
    box.check()
    sentences = [sentence for sentence in re.split(r"(?<=[.;])\s", _message(box)) if re.search(r"\b(next|again|another)\b", sentence)]
    about_next = " ".join(sentences)
    assert all(re.search(rf"\b{level}\s?%", about_next) for level in next_levels)


def test_message_says_to_find_the_folders_with_du_if_they_could_not_be_listed(box: NedBox) -> None:
    box.du_answer = ""
    box.set(tmp=84.6)
    box.check()
    assert re.search(r"\bfind\b[^.]*\bdu\b|\bdu\b[^.]*\bfind\b", _message(box))


# The largest folders


def test_space_is_listed_in_bytes_and_files_in_files(box: NedBox) -> None:
    box.set(tmp=85, tmp_files=85)
    _, output = box.check()
    listed = {warning["measure"]: _folders(output, number) for number, warning in enumerate(output["new_warnings"])}
    assert listed == {
        "space": [("/tmp/claude", 700_000), ("/tmp/pytest", 100_000)],
        "files": [("/tmp/many", 731), ("/tmp/few", 122)],
    }


def test_eight_largest_folders_largest_first(box: NedBox) -> None:
    sizes = {"/tmp/ant": 20, "/tmp/bee": 90, "/tmp/cat": 30, "/tmp/dog": 80, "/tmp/eel": 1000, "/tmp/fox": 40}
    sizes |= {"/tmp/gnu": 70, "/tmp/hen": 50, "/tmp/ibis": 60, "/tmp/jay": 10}
    box.trees[TMP_SPACE] = {"/tmp": sum(sizes.values()), **sizes}
    box.set(tmp=85)
    _, output = box.check()
    expected = ["/tmp/eel", "/tmp/bee", "/tmp/dog", "/tmp/gnu", "/tmp/ibis", "/tmp/hen", "/tmp/fox", "/tmp/cat"]
    assert [folder for folder, _ in _folders(output)] == expected
    (message,) = box.messages
    places = [message.index(folder) for folder in expected]
    assert places == sorted(places)
    assert "/tmp/ant" not in message and "/tmp/jay" not in message


@pytest.mark.parametrize(("inner", "outer_is_listed"), [(499, True), (500, True), (501, False)])
def test_folder_is_left_out_if_more_than_half_is_one_folder_inside_it(box: NedBox, inner: int, outer_is_listed: bool) -> None:
    box.trees[TMP_SPACE] = {"/tmp": 1100, "/tmp/outer": 1000, "/tmp/outer/inner": inner, "/tmp/outer/rest": 300}
    box.set(tmp=85)
    _, output = box.check()
    outer = ["/tmp/outer"] if outer_is_listed else []
    assert [folder for folder, _ in _folders(output)] == [*outer, "/tmp/outer/inner", "/tmp/outer/rest"]


@pytest.mark.parametrize(("disk", "top"), [("/tmp", "/tmp"), ("/", "")])
def test_top_of_the_disk_is_never_listed(box: NedBox, disk: str, top: str) -> None:
    folders = {f"{top}/ant": 400, f"{top}/bee": 300, f"{top}/cat": 200}
    box.trees[disk, "space"] = {disk: 1000, **folders}
    box.set(**{"tmp" if disk == "/tmp" else "main": 85})
    assert _folders(box.check()[1]) == list(folders.items())


def test_folder_is_left_out_because_of_one_that_is_itself_left_out(box: NedBox) -> None:
    box.trees[TMP_SPACE] = {"/tmp": 110, "/tmp/a": 100, "/tmp/a/b": 60, "/tmp/a/b/c": 36}
    box.set(tmp=85)
    assert _folders(box.check()[1]) == [("/tmp/a/b/c", 36)]


def test_folder_whose_name_begins_with_anothers_is_not_inside_it(box: NedBox) -> None:
    box.trees[TMP_SPACE] = {"/tmp": 1700, "/tmp/work": 1000, "/tmp/work-old": 600}
    box.set(tmp=85)
    assert _folders(box.check()[1]) == [("/tmp/work", 1000), ("/tmp/work-old", 600)]


def test_two_halves_do_not_leave_out_the_folder_that_holds_them(box: NedBox) -> None:
    box.trees[TMP_SPACE] = {"/tmp": 1100, "/tmp/outer": 1000, "/tmp/outer/left": 490, "/tmp/outer/right": 480}
    box.set(tmp=85)
    assert [folder for folder, _ in _folders(box.check()[1])] == ["/tmp/outer", "/tmp/outer/left", "/tmp/outer/right"]


@pytest.mark.parametrize(("disk", "top"), [("/tmp", "/tmp"), ("/", "")])
def test_folders_are_followed_down_to_seven_levels(box: NedBox, disk: str, top: str) -> None:
    names = ["one", "two", "three", "four", "five", "six", "seven", "eight"]
    chain = [f"{top}/{'/'.join(names[:level])}" for level in range(1, 9)]
    box.trees[disk, "space"] = {disk: 1000, **{folder: 990 - 10 * number for number, folder in enumerate(chain)}}
    box.set(**{"tmp" if disk == "/tmp" else "main": 85})
    assert _folders(box.check()[1]) == [(chain[6], 930)]


def test_lines_of_another_form_are_ignored(box: NedBox) -> None:
    box.du_answer = "\ngarbage\ndu: cannot read directory '/tmp/x'\n12K\t/tmp/k\n\t/tmp/none\n800\t/tmp/a folder\n900 /tmp/spaces\n1000\t/tmp\n"
    box.du_exit = 1
    box.set(tmp=85)
    code, output = box.check()
    assert (code, _folders(output), output["warnings"]) == (1, [("/tmp/a folder", 800)], [])


@pytest.mark.parametrize("du_exit", [0, 1])
@pytest.mark.parametrize(
    "answer",
    ["", "du: cannot access '/tmp'\n", FileNotFoundError("du"), PermissionError("du"), subprocess.TimeoutExpired("du", 1)],
    ids=["empty", "unusable", "missing", "not-allowed", "timeout"],
)
def test_warning_is_sent_without_folders_if_they_cannot_be_listed(box: NedBox, answer: str | Exception, du_exit: int) -> None:
    box.du_answer, box.du_exit = answer, du_exit
    box.set(tmp=84.6)
    code, output = box.check()
    assert (code, output["output_state"], output["changed"]) == (1, "nearly_full", True)
    assert output["warnings"] and _folders(output) == []
    (message,) = box.messages
    assert "84.6" in message and _names_disk(message, "/tmp")
    assert box.warned() == []  # it was recorded


# Failures


@pytest.mark.parametrize("failure", [1, 2, FileNotFoundError("python"), subprocess.TimeoutExpired("send", 1)], ids=["refused", "error", "missing", "timeout"])
def test_failed_message_is_sent_again_by_the_next_run(box: NedBox, failure: int | Exception) -> None:
    box.set(tmp=85)
    box.check()
    before = box.state_file.read_bytes()
    box.set(tmp=95, main=85)
    box.send_failure = failure
    for _ in range(2):
        code, output = box.check()
        box.assert_error(code, output)
        assert output["changed"] is False
        assert box.state_file.read_bytes() == before
    box.send_failure = 0
    assert box.warned() == [(*MAIN_SPACE, 80), (*TMP_SPACE, 90)]
    assert box.warned() == []
    assert len(box.messages) == 4


def test_disk_cleared_in_a_run_whose_message_fails_is_warned_about_again(box: NedBox) -> None:
    box.set(tmp=85)
    box.check()
    box.set(tmp=10, main=85)
    box.send_failure = 1
    box.assert_error(*box.check())
    box.send_failure = 0
    box.set(tmp=85, main=85)
    assert box.warned() == [(*MAIN_SPACE, 80), (*TMP_SPACE, 80)]


@pytest.mark.parametrize(("unread", "other"), [("/tmp", "/"), ("/", "/tmp")])
def test_disk_that_cannot_be_read(box: NedBox, unread: str, other: str) -> None:
    full = {"/tmp": _usage("/tmp", 85, 10), "/": _usage("/", 85)}
    box.disks[unread] = full[unread]
    assert box.warned() == [(unread, "space", 80)]
    box.disks = {unread: OSError(5, "Input/output error"), other: full[other]}
    code, output = box.check()
    box.assert_unread(code, output, unread)
    assert output["changed"] is True
    assert {measure["disk"] for measure in output["measures"]} == {other}
    assert [(warning["disk"], warning["level"]) for warning in output["new_warnings"]] == [(other, 80)]
    assert len(box.messages) == 2
    box.disks = full
    assert box.warned() == []  # what was recorded for the unread disk was kept, and the other's warning was recorded


def test_unread_disk_is_an_error_even_if_the_other_has_enough_space(box: NedBox) -> None:
    box.disks["/tmp"] = PermissionError(13, "Permission denied")
    code, output = box.check()
    box.assert_unread(code, output, "/tmp")
    assert (output["changed"], box.messages) == (False, [])


def test_neither_disk_can_be_read(box: NedBox) -> None:
    box.set(tmp=85)
    box.check()
    full, before = box.disks, box.files()
    box.disks = {"/tmp": OSError(5, "Input/output error"), "/": OSError(5, "Input/output error")}
    code, output = box.check()
    box.assert_unread(code, output, "/tmp", "/")
    assert (output["measures"], output["new_warnings"], output["changed"]) == ([], [], False)
    assert (box.files(), len(box.messages)) == (before, 1)
    box.disks = full
    assert box.warned() == []


def _assert_state_stops_the_run(box: NedBox, state: bytes, arguments: list[str]) -> None:
    box.state_file.parent.mkdir(parents=True, exist_ok=True)
    box.state_file.write_bytes(state)
    box.set(tmp=95)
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
    assert box.warned() == [(*TMP_SPACE, 90)]


@pytest.mark.parametrize("arguments", [[], ["--dry-run"]], ids=["real", "dry-run"])
@pytest.mark.parametrize("value", ["80", 80.0, 80.5, None, True, [80]], ids=repr)
def test_state_file_with_a_level_that_is_not_a_whole_number_stops_the_run(box: NedBox, value: object, arguments: list[str]) -> None:
    box.set(tmp=85)
    box.check()
    good = box.state_file.read_bytes()
    levels = json.loads(good)
    (key,) = [name for name, level in levels.items() if level == 80]
    _assert_state_stops_the_run(box, json.dumps(levels | {key: value}).encode(), arguments)
    box.state_file.write_bytes(good)
    assert box.warned() == [(*TMP_SPACE, 90)]


@pytest.mark.parametrize(("recorded", "percent", "levels"), [(-1, 85, [80]), (0, 85, [80]), (79, 85, [80]), (85, 89, []), (85, 95, [90]), (95, 99, [])])
def test_whole_number_that_is_not_a_level_is_accepted(box: NedBox, recorded: int, percent: float, levels: list[int]) -> None:
    box.set(tmp=85)
    box.check()
    state = json.loads(box.state_file.read_text())
    box.state_file.write_text(json.dumps({key: recorded if level == 80 else level for key, level in state.items()}))
    box.set(tmp=percent)
    code, output = box.check()
    assert (code, output["output_state"]) == (1, "nearly_full")
    assert [warning["level"] for warning in output["new_warnings"]] == levels


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write to any folder")
def test_state_file_that_cannot_be_written(box: NedBox) -> None:
    box.state_file.parent.mkdir(parents=True)
    box.state_file.parent.chmod(0o500)
    box.set(tmp=85)
    try:
        box.assert_error(*box.check())
    finally:
        box.state_file.parent.chmod(0o700)


# --dry-run and usage


def test_dry_run_sends_and_writes_nothing(box: NedBox) -> None:
    box.set(tmp=85)
    code, output = box.check("--dry-run")
    assert (code, output["output_state"], output["dry_run"], output["changed"]) == (1, "nearly_full", True, True)
    assert output["planned_actions"] and all(isinstance(action, str) for action in output["planned_actions"])
    assert (box.files(), box.messages) == ({}, [])
    assert box.warned() == [(*TMP_SPACE, 80)]  # the real run still sends it
    assert len(box.messages) == 1


@pytest.mark.parametrize(("percent", "changed"), [(85, False), (95, True), (10, True)])
def test_dry_run_answers_as_a_real_run_does(box: NedBox, percent: float, changed: bool) -> None:
    box.set(tmp=85)
    box.check()
    box.set(tmp=percent)
    before = box.files()
    dry_code, dry = box.check("--dry-run")
    assert (box.files(), len(box.messages)) == (before, 1)
    code, real = box.check()
    assert (dry_code, dry["output_state"], dry["changed"]) == (code, real["output_state"], real["changed"])
    assert (dry["changed"], dry["measures"], dry["new_warnings"]) == (changed, real["measures"], real["new_warnings"])
    assert isinstance(dry["planned_actions"], list)


def test_dry_run_with_a_disk_that_cannot_be_read(box: NedBox) -> None:
    box.set(main=85)
    box.disks["/tmp"] = OSError(5, "Input/output error")
    code, output = box.check("--dry-run")
    box.assert_unread(code, output, "/tmp")
    assert output["changed"] is True and output["planned_actions"]
    assert (box.files(), box.messages) == ({}, [])


@pytest.mark.parametrize(("arguments", "exit_code"), [(["--help"], 0), (["--unknown"], 2), (["--dry"], 2), (["--dry-run=yes"], 2), (["/tmp"], 2)])
def test_help_and_usage_errors(box: NedBox, arguments: list[str], exit_code: int) -> None:
    box.set(tmp=95)
    with pytest.raises(SystemExit) as exit_info:
        box.check(*arguments)
    printed = box.capsys.readouterr()
    assert exit_info.value.code == exit_code
    if exit_code:
        assert printed.out == "" and "usage" in printed.err.lower()
    else:
        assert "--dry-run" in printed.out
    assert (box.files(), box.messages) == ({}, [])
