"""Remember which tests have passed in an agent's worktree, so that affected_tests_run can leave them out until something they depend on changes.

The memory is one JSON file in the worktree's own Git folder: for each test file, and for nn_gdocs as a whole, the state in which it last passed.
A state is a hash of all that the test depends on. test_systems__contract, section 7, lists what that is.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

from nn.common.atomic_file_write__common import write_file_atomically

PASSED_TESTS_FILE_NAME = "affected_tests_passed.json"
# With any other option, such as -k or --lf, pytest can pass without having run every test of a file.
OPTION_THAT_LEAVES_OUT_NO_TEST = re.compile(r"--tb=\w+|-r\w+|--disable-warnings|-q+|-v+|-x|--durations=\d+")


def runs_every_test(pytest_options: Sequence[str]) -> bool:
    return all(OPTION_THAT_LEAVES_OUT_NO_TEST.fullmatch(option) for option in pytest_options)


def read_file_state(path: Path) -> str:
    """Changes with the file's content, and with whether it may be run as a program."""
    if not path.is_file():
        return "no file"
    return f"{hashlib.sha256(path.read_bytes()).hexdigest()} {path.stat().st_mode & 0o100}"


def read_test_states(root: Path, needed_files: Mapping[str, set[str]], repo_files: Iterable[str]) -> dict[str, str]:
    """The state of each test now. needed_files maps it to the files whose content counts; of repo_files, only the names do, for every test."""
    file_states = {path: read_file_state(root / path) for path in set().union(*needed_files.values())}
    shared = [sys.version, *sorted(repo_files)]
    return {
        test: hashlib.sha256(json.dumps([shared, [(path, file_states[path]) for path in sorted(paths)]]).encode()).hexdigest()
        for test, paths in needed_files.items()
    }


def read_passed_tests(memory_file: Path) -> dict[str, str]:
    """The state in which each test last passed."""
    return json.loads(memory_file.read_text(encoding="utf-8")) if memory_file.exists() else {}


def record_test_run(memory_file: Path, states: Mapping[str, str], *, passed: bool) -> None:
    """Remember the states in which the tests passed; after a failure, forget the earlier passes in the same states, which only a run that left nothing out can meet."""
    before = read_passed_tests(memory_file)
    after = before | dict(states) if passed else dict(before.items() - states.items())
    if after != before:
        write_file_atomically(memory_file, json.dumps(after, indent=0, sort_keys=True) + "\n", 0o600)


if __name__ == "__main__":
    print("passed_tests_memory: run uv run python -m nn.test_systems.affected_tests_run instead", file=sys.stderr)
    sys.exit(2)
