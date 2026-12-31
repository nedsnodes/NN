"""How an NN program makes sure that only one run at a time does something."""

from __future__ import annotations

import fcntl
import os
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


@contextmanager
def refuse_second_writer(folder: Path) -> Iterator[None]:
    """Hold the lock of the folder itself, for a program that writes each new file there under one unfinished name first,
    or whose runs would mix up a file there that they add to.

    Raises BlockingIOError, an OSError, if another process holds it."""
    opened = os.open(folder, os.O_RDONLY)
    try:
        try:
            fcntl.flock(opened, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise BlockingIOError(f"another run is still writing in {folder}") from error
        yield
    finally:
        os.close(opened)
