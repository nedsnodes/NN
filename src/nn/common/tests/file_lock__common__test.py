"""hold_lock: only one process at a time holds a lock, and it is free again however the work ends."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from nn.common.file_lock__common import hold_lock

HOLD_UNTIL_TOLD = """
import sys
from pathlib import Path
from nn.common.file_lock__common import hold_lock
with hold_lock(Path(sys.argv[1])) as held:
    print(held, flush=True)
    sys.stdin.readline()
    if sys.argv[2] == "error":
        raise ValueError("the work failed")
"""
TRY_ONCE = """
import sys
from pathlib import Path
from nn.common.file_lock__common import hold_lock
with hold_lock(Path(sys.argv[1])) as held:
    print(held)
"""


def _held_by_another_process(lock_file: Path) -> bool:
    done = subprocess.run([sys.executable, "-c", TRY_ONCE, str(lock_file)], check=True, capture_output=True, text=True, timeout=60)
    return done.stdout == "False\n"


@pytest.mark.parametrize("end", ["ordinary", "error"])
def test_a_lock_of_another_process_is_refused_and_can_be_waited_for(tmp_path: Path, end: str) -> None:
    lock_file = tmp_path / "new" / "folder" / "job.lock"
    other = subprocess.Popen(
        [sys.executable, "-c", HOLD_UNTIL_TOLD, str(lock_file), end], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True
    )
    try:
        assert other.stdout is not None and other.stdin is not None
        assert other.stdout.readline() == "True\n"
        for wait_s in (0, 0.2):
            with hold_lock(lock_file, wait_s) as held:
                assert held is False
        assert other.poll() is None, "a refused try must leave the other one's lock alone"
        other.stdin.write("\n")
        other.stdin.flush()
        with hold_lock(lock_file, wait_s=60) as held:
            assert held is True
    finally:
        other.kill()
        other.communicate()


def test_the_lock_is_free_after_the_block_and_after_an_error_in_it(tmp_path: Path) -> None:
    lock_file = tmp_path / "job.lock"
    with hold_lock(lock_file) as held:
        assert held is True and _held_by_another_process(lock_file)
    assert not _held_by_another_process(lock_file)
    with pytest.raises(ValueError, match="the work failed"), hold_lock(lock_file):
        raise ValueError("the work failed")
    assert not _held_by_another_process(lock_file)
