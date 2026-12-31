"""Tests of wait_for_turn, written from section 7 of test_systems__contract. The clock is a fake, so nothing really waits."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path

import pytest

import nn
from nn.test_systems.affected_tests_run.test_run_turn import merge_gate_tests, wait_for_turn

LIMIT = 20 * 60


class Computer:
    """One folder of places, a clock and the merge gate."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.now = 5000.0
        self.began = self.now
        self.gate_tests_until = self.now
        self.at_100_seconds: Callable[[], object] | None = None

    def sleep(self, seconds: float) -> None:
        assert seconds > 0
        self.now += seconds
        assert self.waited() < 2 * LIMIT, "the run waits for ever"
        if self.at_100_seconds and self.waited() >= 100:
            event, self.at_100_seconds = self.at_100_seconds, None
            event()

    def waited(self) -> float:
        return self.now - self.began

    def turn(self) -> AbstractContextManager[object]:
        """The next run. The seconds that it waits are counted from here."""
        self.began = self.now
        return wait_for_turn(self.folder, gate_tests=lambda: self.now < self.gate_tests_until, clock=lambda: self.now, sleep=self.sleep)


@pytest.fixture
def computer(tmp_path: Path) -> Computer:
    return Computer(tmp_path)


@pytest.mark.parametrize("error", [None, ValueError("zoo")], ids=["ends", "ends with an exception"])
def test_a_third_run_starts_when_one_of_two_ends(computer: Computer, error: Exception | None) -> None:
    first = computer.turn()
    first.__enter__()
    assert computer.waited() == 0
    with computer.turn():
        assert computer.waited() == 0
        computer.at_100_seconds = lambda: first.__exit__(type(error) if error else None, error, None)
        with computer.turn():
            assert 100 <= computer.waited() < 200
        with computer.turn():
            assert computer.waited() == 0, "the third run gave its place back"


def test_no_run_starts_while_the_merge_gate_tests(computer: Computer) -> None:
    computer.gate_tests_until = computer.now + 100
    with computer.turn():
        assert 100 <= computer.waited() < 200


@pytest.mark.parametrize("held_up_by", ["the places", "the merge gate", "both"])
def test_a_run_starts_after_20_minutes_in_any_case(computer: Computer, held_up_by: str) -> None:
    with computer.turn(), computer.turn():
        if held_up_by == "the merge gate":
            computer.folder /= "free"
            computer.folder.mkdir()
        if held_up_by != "the places":
            computer.gate_tests_until = computer.now + 10 * LIMIT
        for _ in range(2):  # The first one takes no place away from the two when it ends.
            with computer.turn():
                assert LIMIT <= computer.waited() < LIMIT + 60


def test_a_folder_that_cannot_be_used_stops_no_run(computer: Computer) -> None:
    computer.folder /= "file"
    computer.folder.write_text("")
    with computer.turn():
        assert computer.waited() == 0


def test_a_killed_run_leaves_its_place_free(computer: Computer) -> None:
    code = (
        "import os, sys, time\nfrom pathlib import Path\nfrom nn.test_systems.affected_tests_run.test_run_turn import wait_for_turn\n"
        "turns = [wait_for_turn(Path(sys.argv[1]), gate_tests=lambda: False, clock=time.monotonic, sleep=time.sleep) for _ in range(2)]\n"
        "for turn in turns:\n    turn.__enter__()\nos.kill(os.getpid(), 9)\n"
    )
    environment = os.environ | {"PYTHONPATH": str(Path(str(nn.__file__)).parents[1])}
    killed = subprocess.run([sys.executable, "-c", code, str(computer.folder)], env=environment, check=False, capture_output=True, text=True, timeout=30)
    assert killed.returncode == -9, killed.stderr[-300:]
    with computer.turn(), computer.turn():
        assert computer.waited() == 0


@pytest.mark.parametrize(
    ("outcome", "tests"),
    [(0, True), (1, False), (2, False), (FileNotFoundError("pgrep"), False), (subprocess.TimeoutExpired("pgrep", 10), False)],
    ids=["found", "none", "pgrep failed", "no pgrep", "too slow"],
)
def test_the_merge_gate_tests_only_if_pgrep_finds_its_programs(outcome: int | Exception, tests: bool) -> None:
    def run(command: list[str], **options: object) -> subprocess.CompletedProcess[str]:
        assert Path(command[0]).name == "pgrep" and "nn-merge-test" in command and options["timeout"] == 10
        if isinstance(outcome, Exception):
            raise outcome
        return subprocess.CompletedProcess(command, outcome, "", "")

    assert merge_gate_tests(run=run) is tests
