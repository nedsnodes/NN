"""Let only a few test runs go at once on a computer, and none start while the merge gate tests (test_systems__contract, section 7).

A merge holds up others and has a time limit. Its tests can't be put first by priority alone: every program that starts, such as Python or git,
waits for the same locks of the file system, whatever its priority. On 2026-12-31, 13 test runs at once made merges run out of time.
"""

from __future__ import annotations

import fcntl
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TextIO

MERGE_TEST_USER = "nn-merge-test"  # the merge gate runs its tests as this Unix user
RUNS_AT_ONCE = 2
LONGEST_WAIT_S = 20 * 60
LOOK_EVERY_S = 1  # so that a run also gets the short time between two merges


def merge_gate_tests(run: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> bool:
    """Whether a program of the merge gate's test user runs. No, where there is no such user or no pgrep, as on GitHub."""
    try:
        return run(["pgrep", "-u", MERGE_TEST_USER], capture_output=True, timeout=10, check=False).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def take_free_place(folder: Path) -> TextIO | None:
    """The locked file of a free place, which is free again when the file is closed or this program ends."""
    for number in range(RUNS_AT_ONCE):
        place = (folder / f"affected_tests_run_{number}.lock").open("a")
        try:
            fcntl.flock(place, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            place.close()
        else:
            return place
    return None


@contextmanager
def wait_for_turn(
    folder: Path,
    gate_tests: Callable[[], bool] = merge_gate_tests,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> Iterator[None]:
    """Wait until this run may start, and keep its place until the block ends. After LONGEST_WAIT_S it starts all the same, and also
    if folder can't be used, because a test run is worth more than its turn."""
    began, told, place = clock(), False, None
    while True:
        try:
            folder.mkdir(parents=True, exist_ok=True)
            place = place or take_free_place(folder)
        except OSError as error:
            print(f"affected_tests_run: starts without waiting for its turn, because it can't use {folder}: {error}", file=sys.stderr)
            break
        if place and not gate_tests():
            break
        if clock() - began >= LONGEST_WAIT_S:
            print(f"affected_tests_run: starts now, after {LONGEST_WAIT_S // 60} minutes of waiting, although the computer is still busy", file=sys.stderr)
            break
        if not told:
            what = "the tests of a merge to end" if place else f"one of the {RUNS_AT_ONCE} test runs that go now to end"
            print(
                f"affected_tests_run: waits for {what}, so that merges don't run out of time. It isn't stuck: it starts by itself, "
                f"after {LONGEST_WAIT_S // 60} minutes at the latest. If your command has a shorter time limit, start it again in the background",
                file=sys.stderr,
                flush=True,
            )
            told = True
        sleep(LOOK_EVERY_S)
    if told:
        print(f"affected_tests_run: starts after waiting {clock() - began:.0f} seconds", file=sys.stderr, flush=True)
    try:
        yield
    finally:
        if place:
            place.close()
