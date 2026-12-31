"""Let only a few test runs go at once on a computer, and none start while the merge gate tests (test_systems__contract, section 7).

A merge holds up others and has a time limit. Its tests can't be put first by priority alone: every program that starts, such as Python or git,
waits for the same locks of the file system, whatever its priority.
"""

from __future__ import annotations

import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path

from nn import log_unusual_event
from nn.common.file_lock__common import hold_lock

MERGE_TEST_USER = "nn-merge-test"  # the merge gate runs its tests as this Unix user
RUNS_AT_ONCE = 2
LONGEST_WAIT_S = 20 * 60
LOOK_EVERY_S = 1  # so that a run also gets the short time between two merges


def merge_gate_tests(run: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> bool:
    """Whether a program of the merge gate's test user runs. Where there is no such user, as on GitHub, none does."""
    try:
        return run(["pgrep", "-u", MERGE_TEST_USER], capture_output=True, timeout=10, check=False).returncode == 0
    except (OSError, subprocess.TimeoutExpired) as error:
        log_unusual_event(
            "5a3d6096155f46c1abcb0f04718f0675", "program_failed", "pgrep couldn't say whether the merge gate tests, so a test run doesn't wait for it", error
        )
        return False


def take_free_place(folder: Path, held: ExitStack) -> bool:
    """Take one of the places if one is free. held gives it back when it closes, and the system does when this program ends."""
    for number in range(RUNS_AT_ONCE):
        with ExitStack() as attempt:
            if attempt.enter_context(hold_lock(folder / f"affected_tests_run_{number}.lock")):
                held.push(attempt.pop_all())
                return True
    return False


@contextmanager
def wait_for_turn(
    folder: Path,
    gate_tests: Callable[[], bool] = merge_gate_tests,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> Iterator[None]:
    """Wait until this run may start, and keep its place until the block ends. After LONGEST_WAIT_S it starts all the same, and also
    if folder can't be used, because a test run is worth more than its turn."""
    began, told, has_place = clock(), False, False
    with ExitStack() as held:
        while True:
            try:
                has_place = has_place or take_free_place(folder, held)
            except OSError as error:
                print(f"affected_tests_run: starts without waiting for its turn, because it can't use {folder}: {error}", file=sys.stderr)
                break
            if has_place and not gate_tests():
                break
            if clock() - began >= LONGEST_WAIT_S:
                print(f"affected_tests_run: starts now, after {LONGEST_WAIT_S // 60} minutes of waiting, although the computer is still busy", file=sys.stderr)
                break
            if not told:
                what = "the tests of a merge to end" if has_place else f"a place: {RUNS_AT_ONCE} other runs test now, or wait for the tests of a merge"
                print(
                    f"affected_tests_run: waits for {what}. So merges don't run out of time. It isn't stuck: it starts by itself, "
                    f"after {LONGEST_WAIT_S // 60} minutes at the latest. If your command has a shorter time limit, start it again in the background",
                    file=sys.stderr,
                    flush=True,
                )
                told = True
            sleep(LOOK_EVERY_S)
        if told:
            print(f"affected_tests_run: starts after waiting {clock() - began:.0f} seconds", file=sys.stderr, flush=True)
        yield


if __name__ == "__main__":
    print("test_run_turn: run uv run python -m nn.test_systems.affected_tests_run instead", file=sys.stderr)
    sys.exit(2)
