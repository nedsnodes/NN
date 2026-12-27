"""Where test runs keep their temporary files: in memory, where the computer has a folder for that.

One run makes about 260,000 small files. On ned-box's disk (btrfs), runs at the same time then wait for each other's changes to the file system:
on 2026-12-26 the same tests took 37 seconds there and 8 in memory.
"""

from __future__ import annotations

import os
from pathlib import Path

MEMORY_FOLDER = Path("/dev/shm")
MEMORY_FREE_MIN_BYTES = 2**30  # a whole run needs about 50 MB


def find_test_memory_folder(folder: Path = MEMORY_FOLDER) -> str | None:
    """The folder in memory, or None if there is none that can be used, as on a Mac: then the usual temporary folder does."""
    if not os.access(folder, os.W_OK | os.X_OK):
        return None
    system = os.statvfs(folder)
    if system.f_flag & os.ST_NOEXEC:  # tests' fake programs couldn't start there, and a test would then start the real ones
        return None
    return str(folder) if system.f_bavail * system.f_frsize >= MEMORY_FREE_MIN_BYTES else None
