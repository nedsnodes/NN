"""How an NN program makes sure that only one run at a time does something."""

from __future__ import annotations

import fcntl
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

LOCK_POLL_S = 0.5


@contextmanager
def hold_lock(lock_file: Path, wait_s: float = 0) -> Iterator[bool]:
    """Yield True while this process holds the lock, False if another process still holds it after wait_s seconds."""
    deadline = time.monotonic() + wait_s
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    with lock_file.open("w") as lock:
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    yield False
                    return
                time.sleep(LOCK_POLL_S)
        try:
            yield True
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
