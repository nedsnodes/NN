"""Lets a test change something at the moment when the command under test opens a file."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

_when_opened: dict[str, Callable[[], object]] = {}


def _audit(event: str, arguments: tuple[Any, ...]) -> None:
    if event == "open" and _when_opened and isinstance(arguments[0], str | os.PathLike):
        change = _when_opened.pop(os.path.basename(os.fspath(arguments[0])), None)
        if change:
            change()


sys.addaudithook(_audit)  # Python can't remove it again. It does nothing while _when_opened is empty.


@contextmanager
def when_file_opened(name: str, change: Callable[[], object]) -> Iterator[None]:
    """Make this change once, just before a file with this name is opened. If none is, the test fails."""
    _when_opened[name] = change
    try:
        yield
        assert name not in _when_opened, f"the command never opened {name}"
    finally:
        _when_opened.clear()
