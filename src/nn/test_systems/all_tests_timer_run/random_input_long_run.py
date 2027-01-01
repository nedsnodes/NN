"""Test main for an hour a day with new random input, while no run of all tests is due (test_systems__contract, section 9)."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath

from nn.test_systems.affected_tests_run.affected_tests_run import NN_GDOCS_PROJECT
from nn.test_systems.test_temp_folder__common import find_test_memory_folder

RANDOM_INPUT_SECONDS = 3600  # for all files together
RANDOM_INPUT_RUN_LIMIT_S = 2 * 3600
RANDOM_INPUT_DAY_STARTS_AT = timedelta(hours=4)

RANDOM_INPUT_REPORT = """Tests with random input found a failure on main, at {sha}:
{files}
{owner}: give this to the test_manager of each module, and not to its coder, because the output shows test code. Its end shows the
smallest input that was found, or why pytest couldn't run the file. The test_manager says whether the program or the test is wrong. A fault of the program gets a fixed test. No merge was looked for."""


def name_random_input_day(started: float) -> str:
    """The day to which a run that starts at this time counts."""
    return (datetime.fromtimestamp(started) - RANDOM_INPUT_DAY_STARTS_AT).date().isoformat()


def choose_random_input_files(files: Iterable[str]) -> list[str]:
    """Not the ordinary test of random_input_settings__common.py, whose name begins the same way."""
    return sorted(file for file in files if PurePosixPath(file).match("random_input_*__test.py") and not file.endswith("__common__test.py"))


def run_random_input_file(checkout: Path, file: str, seconds: float, output_file: Path, run: Callable, clock: Callable[[], float]) -> dict:
    """Run one file again and again until the seconds are used up or it fails. Its output is kept only if it fails."""
    project = NN_GDOCS_PROJECT if file.startswith(f"{NN_GDOCS_PROJECT}/") else ""
    command = ["uv", "run", "--frozen", "pytest", "-q", "-n", "0", "--tb=short", "-p", "no:cacheprovider", file.removeprefix(f"{project}/")]
    output_file.parent.mkdir(parents=True, exist_ok=True)
    began, runs, passed = clock(), 0, True
    while passed and (runs == 0 or clock() - began < seconds):
        with (
            tempfile.TemporaryDirectory(prefix="nn-random-input-", dir=find_test_memory_folder(), ignore_cleanup_errors=True) as temporary,
            output_file.open("w", encoding="utf-8") as output,
        ):
            environment = {**os.environ, "PYTEST_RANDOM_INPUT": "long", "PYTEST_DEBUG_TEMPROOT": temporary}
            try:
                outcome = run(command, cwd=checkout / project, env=environment, stdout=output, stderr=subprocess.STDOUT, timeout=RANDOM_INPUT_RUN_LIMIT_S)
                passed = outcome.returncode == 0
            except subprocess.TimeoutExpired:
                output.write(f"\nStopped after {RANDOM_INPUT_RUN_LIMIT_S // 3600} hours: an input probably makes the program or the test hang.\n")
                passed = False
        runs += 1
    if passed:
        output_file.unlink()
    return {"file": file, "runs": runs, "seconds": round(clock() - began), "output_state": "passed" if passed else "failed"}


if __name__ == "__main__":
    print("random_input_long_run: run uv run --project ~/NN python -m nn.test_systems.all_tests_timer_run instead", file=sys.stderr)
    sys.exit(2)
